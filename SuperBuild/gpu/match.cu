// Exact two-nearest-neighbour descriptor matching with Lowe's ratio test.
// Same tests as OpenSfM's FLANN and brute force matchers, without the
// approximation of FLANN.
#include <cuda_runtime.h>

#include <algorithm>
#include <cfloat>
#include <mutex>
#include <string>
#include <vector>

#ifdef _WIN32
#define ODM_GPU_API extern "C" __declspec(dllexport)
#else
#define ODM_GPU_API extern "C" __attribute__((visibility("default")))
#endif

namespace {

constexpr int DIM = 128;
constexpr int VEC = DIM / 4;           // float4 per descriptor
// Shape of the kernel, the fastest of those measured on a GTX 1050 Ti
constexpr int TILE_Q = 4, TILE_T = 2;  // queries x train descriptors per thread
constexpr int QUERIES = 64;            // queries per block
constexpr int TRAINS = 32;             // train descriptors held in shared memory
constexpr int QUERY_BATCH = 4096;      // keeps a launch far below the watchdog

struct Best {
  float d1, d2;  // squared distances to the nearest and second nearest
  int i1;
};

__device__ __forceinline__ void insert(Best &b, float d, int i) {
  if (d < b.d1) {
    b.d2 = b.d1;
    b.d1 = d;
    b.i1 = i;
  } else if (d < b.d2) {
    b.d2 = d;
  }
}

__device__ __forceinline__ float dot4(const float4 &a, const float4 &b) {
  return a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w;
}

// Each thread compares TQ queries with TT train descriptors, so that one shared
// memory read is used several times.
template <int TQ, int TT, int QUERIES, int TRAINS>
__global__ void nearestTwo(const float4 *query, const float *queryNorm, int nQuery,
                           const float4 *train, const float *trainNorm, int nTrain,
                           int first, Best *out) {
  __shared__ float4 q[VEC][QUERIES];
  __shared__ float4 t[VEC][TRAINS];
  constexpr int TEAM = TRAINS / TT;  // threads working on the same queries
  constexpr int THREADS = (QUERIES / TQ) * TEAM;

  const int base = first + blockIdx.x * QUERIES;
  const int lane = threadIdx.x % TEAM;
  const int quad = (threadIdx.x / TEAM) * TQ;

  for (int i = threadIdx.x; i < QUERIES * VEC; i += THREADS) {
    const int d = i / VEC, k = i % VEC;
    q[k][d] = base + d < nQuery ? query[(size_t)(base + d) * VEC + k] : make_float4(0, 0, 0, 0);
  }

  Best best[TQ];
  float qNorm[TQ];
#pragma unroll
  for (int i = 0; i < TQ; i++) {
    best[i] = {FLT_MAX, FLT_MAX, -1};
    qNorm[i] = base + quad + i < nQuery ? queryNorm[base + quad + i] : 0.0f;
  }

  for (int start = 0; start < nTrain; start += TRAINS) {
    __syncthreads();
    for (int i = threadIdx.x; i < TRAINS * VEC; i += THREADS) {
      const int d = i / VEC, k = i % VEC;
      t[k][d] = start + d < nTrain ? train[(size_t)(start + d) * VEC + k] : make_float4(0, 0, 0, 0);
    }
    __syncthreads();

    float dot[TQ][TT] = {};
    for (int k = 0; k < VEC; k++) {
      float4 a[TQ], c[TT];
#pragma unroll
      for (int i = 0; i < TQ; i++) a[i] = q[k][quad + i];
#pragma unroll
      for (int j = 0; j < TT; j++) c[j] = t[k][lane * TT + j];
#pragma unroll
      for (int i = 0; i < TQ; i++)
#pragma unroll
        for (int j = 0; j < TT; j++) dot[i][j] += dot4(a[i], c[j]);
    }
#pragma unroll
    for (int j = 0; j < TT; j++) {
      const int ti = start + lane * TT + j;
      if (ti >= nTrain) continue;
      const float tn = trainNorm[ti];
#pragma unroll
      for (int i = 0; i < TQ; i++)
        insert(best[i], fmaxf(qNorm[i] + tn - 2.0f * dot[i][j], 0.0f), ti);
    }
  }

  // the train tile is finished with, so its memory holds the team's results
  __syncthreads();
  static_assert(THREADS * TQ * sizeof(Best) <= sizeof(t), "team results do not fit");
  Best *team = reinterpret_cast<Best *>(t);
#pragma unroll
  for (int i = 0; i < TQ; i++) team[threadIdx.x * TQ + i] = best[i];
  __syncthreads();
  if (lane != 0) return;
#pragma unroll
  for (int i = 0; i < TQ; i++) {
    if (base + quad + i >= nQuery) continue;
    for (int m = 1; m < TEAM; m++) {
      const Best o = team[(threadIdx.x + m) * TQ + i];
      insert(best[i], o.d1, o.i1);
      insert(best[i], o.d2, -1);
    }
    out[base + quad + i] = best[i];
  }
}

// Device buffers, kept between pairs and only ever grown.
template <typename T>
struct Buffer {
  T *ptr = nullptr;
  size_t capacity = 0;
  cudaError_t reserve(size_t n) {
    if (n <= capacity) return cudaSuccess;
    if (ptr) cudaFree(ptr);
    ptr = nullptr;
    capacity = 0;
    const cudaError_t e = cudaMalloc(&ptr, n * sizeof(T));
    if (e == cudaSuccess) capacity = n;
    return e;
  }
};

struct Side {
  Buffer<float4> desc;
  Buffer<float> norm;
  Buffer<Best> best;
  std::vector<Best> host;
};

std::mutex gpuMutex;
thread_local std::string lastError;

#define CHECK(call)                              \
  do {                                           \
    const cudaError_t e_ = (call);               \
    if (e_ != cudaSuccess) {                     \
      lastError = cudaGetErrorString(e_);        \
      return false;                              \
    }                                            \
  } while (0)

bool upload(Side &s, const float *d, int n) {
  std::vector<float> norm(n);
  for (int i = 0; i < n; i++) {
    float sum = 0;
    for (int k = 0; k < DIM; k++) sum += d[(size_t)i * DIM + k] * d[(size_t)i * DIM + k];
    norm[i] = sum;
  }
  CHECK(s.desc.reserve((size_t)n * VEC));
  CHECK(s.norm.reserve(n));
  CHECK(s.best.reserve(n));
  CHECK(cudaMemcpy(s.desc.ptr, d, (size_t)n * DIM * sizeof(float), cudaMemcpyHostToDevice));
  CHECK(cudaMemcpy(s.norm.ptr, norm.data(), n * sizeof(float), cudaMemcpyHostToDevice));
  return true;
}

bool search(Side &query, int nQuery, const Side &train, int nTrain) {
  for (int first = 0; first < nQuery; first += QUERY_BATCH) {
    const int count = std::min(QUERY_BATCH, nQuery - first);
    nearestTwo<TILE_Q, TILE_T, QUERIES, TRAINS>
        <<<(count + QUERIES - 1) / QUERIES, (QUERIES / TILE_Q) * (TRAINS / TILE_T)>>>(
            query.desc.ptr, query.norm.ptr, nQuery, train.desc.ptr, train.norm.ptr,
            nTrain, first, query.best.ptr);
    CHECK(cudaGetLastError());
    CHECK(cudaDeviceSynchronize());
  }
  query.host.resize(nQuery);
  CHECK(cudaMemcpy(query.host.data(), query.best.ptr, nQuery * sizeof(Best), cudaMemcpyDeviceToHost));
  return true;
}

}  // namespace

ODM_GPU_API const char *odm_gpu_match_error() { return lastError.c_str(); }

// d1, d2: n1 and n2 row-major descriptors of 128 floats.
// symmetric != 0: keep pairs found from both sides.
// Otherwise the rows of d2 (query_first = 0) or d1 (query_first = 1) are the
// queries, matching OpenSfM's one-way FLANN and brute force matchers.
// pairs receives (index in d1, index in d2) and must hold max(n1, n2) pairs.
// Returns the number of pairs, or -1 on a GPU error.
ODM_GPU_API int odm_gpu_match(const float *d1, int n1, const float *d2, int n2,
                              float ratio, int symmetric, int query_first, int *pairs) {
  if (n1 < 2 || n2 < 2) return 0;
  std::lock_guard<std::mutex> lock(gpuMutex);
  static Side a, b;
  if (!upload(a, d1, n1) || !upload(b, d2, n2)) return -1;

  const float ratio2 = ratio * ratio;
  auto good = [ratio2](const Best &x) { return x.i1 >= 0 && x.d1 < ratio2 * x.d2; };

  const bool fromB = symmetric || !query_first;
  if (fromB && !search(b, n2, a, n1)) return -1;
  if (!symmetric && query_first && !search(a, n1, b, n2)) return -1;
  if (symmetric) {
    // Only the descriptors of d1 that passed from the other side can end up in
    // a pair, so only those are looked up in d2.
    static Side back;
    std::vector<char> chosen(n1, 0);
    for (int j = 0; j < n2; j++)
      if (good(b.host[j])) chosen[b.host[j].i1] = 1;
    std::vector<int> index;
    std::vector<float> desc;
    for (int i = 0; i < n1; i++) {
      if (!chosen[i]) continue;
      index.push_back(i);
      desc.insert(desc.end(), d1 + (size_t)i * DIM, d1 + (size_t)(i + 1) * DIM);
    }
    a.host.assign(n1, Best{FLT_MAX, FLT_MAX, -1});
    if (!index.empty()) {
      const int m = (int)index.size();
      if (!upload(back, desc.data(), m) || !search(back, m, b, n2)) return -1;
      for (int k = 0; k < m; k++) a.host[index[k]] = back.host[k];
    }
  }

  int n = 0;
  if (fromB) {
    for (int j = 0; j < n2; j++) {
      if (!good(b.host[j])) continue;
      const int i = b.host[j].i1;
      if (symmetric && !(good(a.host[i]) && a.host[i].i1 == j)) continue;
      pairs[2 * n] = i;
      pairs[2 * n + 1] = j;
      n++;
    }
  } else {
    for (int i = 0; i < n1; i++) {
      if (!good(a.host[i])) continue;
      pairs[2 * n] = i;
      pairs[2 * n + 1] = a.host[i].i1;
      n++;
    }
  }
  return n;
}
