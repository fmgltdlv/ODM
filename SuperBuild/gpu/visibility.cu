// Point visibility check of OpenMVS (Scene::PointCloudFilter) on the GPU.
//
// Every point p seen by a camera looks along a narrow cone (about one pixel
// wide) from that camera. Points in front of p lose votes, points just behind
// it gain votes. OpenMVS finds the points inside each cone with an octree. Here
// the points are sorted into bins of the camera's image plane that are at least
// as wide as the cone, so each cone only has to look at 3 x 3 bins.
//
// The cones are so narrow that rounding decides if points near their surface are
// inside. To give the same votes, the tests do the same operations in the same
// order as OpenMVS, in single precision (build with -fmad=false).
#include <cuda_runtime.h>
#include <thrust/device_ptr.h>
#include <thrust/execution_policy.h>
#include <thrust/scan.h>
#include <thrust/sequence.h>
#include <thrust/sort.h>

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <exception>
#include <string>
#include <vector>

#ifdef _WIN32
#define ODM_GPU_API extern "C" __declspec(dllexport)
#else
#define ODM_GPU_API extern "C" __attribute__((visibility("default")))
#endif

namespace {

constexpr int BLOCK = 256;            // neighbouring points that are culled together
constexpr int MAX_GRID = 4096;        // bins along each side of the image plane
constexpr int QUERY_BATCH = 1 << 17;  // keeps each launch well below the watchdog
constexpr int BLOCK_BATCH = 1 << 14;

struct Camera {
  float3 c, right, up, dir;
  float cosSq;      // squared cosine of the cone's angle
  float extent;     // half width of the binned part of the image plane
  float invBin;     // bins per unit of the image plane
  int grid;         // bins along each side
  float cosView, sinView;  // angle that contains everything that is binned
};

__host__ __device__ __forceinline__ float3 sub(float3 a, float3 b) {
  return make_float3(a.x - b.x, a.y - b.y, a.z - b.z);
}
__host__ __device__ __forceinline__ float dot(float3 a, float3 b) {
  return a.x * b.x + (a.y * b.y + a.z * b.z);  // the order used by Eigen
}
__device__ __forceinline__ float3 xyz(float4 a) { return make_float3(a.x, a.y, a.z); }

__device__ __forceinline__ int binOf(const Camera &cam, float3 d) {
  const float z = dot(d, cam.dir);
  if (z <= 0.0f) return -1;
  const float u = (dot(d, cam.right) / z + cam.extent) * cam.invBin;
  const float v = (dot(d, cam.up) / z + cam.extent) * cam.invBin;
  if (!(u >= 0.0f && v >= 0.0f && u < cam.grid && v < cam.grid)) return -1;
  return (int)v * cam.grid + (int)u;
}

__device__ __forceinline__ uint32_t spread(uint32_t v) {
  v &= 1023;
  v = (v | (v << 16)) & 0x030000FF;
  v = (v | (v << 8)) & 0x0300F00F;
  v = (v | (v << 4)) & 0x030C30C3;
  v = (v | (v << 2)) & 0x09249249;
  return v;
}

__global__ void mortonKeys(const float3 *p, int n, float3 low, float scale, uint32_t *key) {
  const int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
  const float3 d = sub(p[i], low);
  key[i] = spread((uint32_t)fminf(d.x * scale, 1023.0f)) |
           spread((uint32_t)fminf(d.y * scale, 1023.0f)) << 1 |
           spread((uint32_t)fminf(d.z * scale, 1023.0f)) << 2;
}

// sorted[i].w holds the position of the point in the chunk
__global__ void gatherPoints(const float3 *p, const uint32_t *order, int n, float4 *sorted) {
  const int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
  const float3 a = p[order[i]];
  sorted[i] = make_float4(a.x, a.y, a.z, __uint_as_float(order[i]));
}

// bounding sphere of every block of neighbouring points
__global__ void blockSpheres(const float4 *sorted, int n, int nBlocks, float4 *sphere) {
  const int b = blockIdx.x * blockDim.x + threadIdx.x;
  if (b >= nBlocks) return;
  float3 lo = make_float3(FLT_MAX, FLT_MAX, FLT_MAX);
  float3 hi = make_float3(-FLT_MAX, -FLT_MAX, -FLT_MAX);
  const int end = min(n, (b + 1) * BLOCK);
  for (int i = b * BLOCK; i < end; i++) {
    const float4 p = sorted[i];
    lo = make_float3(fminf(lo.x, p.x), fminf(lo.y, p.y), fminf(lo.z, p.z));
    hi = make_float3(fmaxf(hi.x, p.x), fmaxf(hi.y, p.y), fmaxf(hi.z, p.z));
  }
  const float3 c = make_float3((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2);
  const float3 r = sub(hi, c);
  sphere[b] = make_float4(c.x, c.y, c.z, sqrtf(dot(r, r)) * 1.0001f);
}

// blocks that may hold a point inside the camera's binned cone of view
__global__ void cullBlocks(Camera cam, const float4 *sphere, int nBlocks, int *list, int *count) {
  const int b = blockIdx.x * blockDim.x + threadIdx.x;
  if (b >= nBlocks) return;
  const float3 d = sub(xyz(sphere[b]), cam.c);
  const float r = sphere[b].w;
  const float along = dot(d, cam.dir);
  const float across = sqrtf(fmaxf(dot(d, d) - along * along, 0.0f));
  // signed distance from the sphere's centre to the surface of the cone
  if (across * cam.cosView - along * cam.sinView > r || along < -r) return;
  list[atomicAdd(count, 1)] = b;
}

__global__ void countBins(Camera cam, const float4 *sorted, int n, const int *list, int first,
                          uint32_t *bins) {
  const int i = list[first + blockIdx.x] * BLOCK + threadIdx.x;
  if (i >= n) return;
  const int b = binOf(cam, sub(xyz(sorted[i]), cam.c));
  if (b >= 0) atomicAdd(&bins[b], 1u);
}

// bins[b] is the start of bin b before, and the start of bin b + 1 after
__global__ void fillBins(Camera cam, const float4 *sorted, int n, const int *list, int first,
                         uint32_t *bins, float4 *binned) {
  const int i = list[first + blockIdx.x] * BLOCK + threadIdx.x;
  if (i >= n) return;
  const float3 d = sub(xyz(sorted[i]), cam.c);
  const int b = binOf(cam, d);
  if (b >= 0) binned[atomicAdd(&bins[b], 1u)] = make_float4(d.x, d.y, d.z, sorted[i].w);
}

// query: position and number of views of each point seen by this camera
__global__ void castVotes(Camera cam, const float4 *query, int nQuery, int first,
                          const uint32_t *bins, const float4 *binned,
                          const uint16_t *weight, int *votes) {
  const int i = first + blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= nQuery) return;
  float3 dir = sub(xyz(query[i]), cam.c);
  const int own = __float_as_int(query[i].w);
  const int b = binOf(cam, dir);
  if (b < 0) return;
  const float distance = sqrtf(dot(dir, dir));
  dir = make_float3(dir.x / distance, dir.y / distance, dir.z / distance);
  const float farthest = distance * 1.02f;

  const int bx = b % cam.grid, by = b / cam.grid;
  const int x0 = max(bx - 1, 0), x1 = min(bx + 1, cam.grid - 1);
  for (int y = max(by - 1, 0); y <= min(by + 1, cam.grid - 1); y++) {
    const int row = y * cam.grid;
    // after filling, bin b spans bins[b - 1] .. bins[b]
    const uint32_t begin = row + x0 ? bins[row + x0 - 1] : 0;
    const uint32_t end = bins[row + x1];
    for (uint32_t k = begin; k < end; k++) {
      const float4 q = binned[k];
      const float3 d = xyz(q);
      const float t = dot(dir, d);
      if (t < 1e-4f || t > farthest) continue;
      if (fabsf(distance - t) / distance < 0.01f) continue;  // same surface
      if (!(t * t > cam.cosSq * dot(d, d))) continue;         // outside the cone
      const uint32_t id = __float_as_uint(q.w);
      atomicAdd(&votes[id], t > distance ? (int)weight[id] : -own);
    }
  }
}

template <typename T>
struct Device {
  T *ptr = nullptr;
  size_t capacity = 0;
  ~Device() { if (ptr) cudaFree(ptr); }
  void reserve(size_t n);
};

struct GpuError : std::exception {
  std::string text;
  explicit GpuError(const std::string &t) : text(t) {}
  const char *what() const noexcept override { return text.c_str(); }
};

void check(cudaError_t e) {
  if (e != cudaSuccess) throw GpuError(cudaGetErrorString(e));
}

template <typename T>
void Device<T>::reserve(size_t n) {
  if (n <= capacity) return;
  if (ptr) cudaFree(ptr);
  ptr = nullptr;
  capacity = 0;
  check(cudaMalloc(&ptr, n * sizeof(T)));
  capacity = n;
}

Camera makeCamera(const float *c) {
  // c: centre (3), viewing direction (3), cone angle, half diagonal angle of view
  Camera cam;
  cam.c = make_float3(c[0], c[1], c[2]);
  const float len = std::sqrt(c[3] * c[3] + c[4] * c[4] + c[5] * c[5]);
  cam.dir = make_float3(c[3] / len, c[4] / len, c[5] / len);
  const float3 a = std::fabs(cam.dir.x) < 0.5f ? make_float3(1, 0, 0) : make_float3(0, 1, 0);
  float3 r = make_float3(a.y * cam.dir.z - a.z * cam.dir.y, a.z * cam.dir.x - a.x * cam.dir.z,
                         a.x * cam.dir.y - a.y * cam.dir.x);
  const float rl = std::sqrt(dot(r, r));
  cam.right = make_float3(r.x / rl, r.y / rl, r.z / rl);
  cam.up = make_float3(cam.dir.y * cam.right.z - cam.dir.z * cam.right.y,
                       cam.dir.z * cam.right.x - cam.dir.x * cam.right.z,
                       cam.dir.x * cam.right.y - cam.dir.y * cam.right.x);
  const float angle = c[6];
  cam.cosSq = std::cos(angle) * std::cos(angle);
  // a little wider than the photo, so that no cone reaches past the bins
  // rounding in the test makes cones reach a bit farther than their angle
  const float reach = std::sqrt(angle * angle + 5e-7f);
  const float half = c[7] * 1.02f + 2 * reach;
  if (!(half < 1.4f)) throw GpuError("the angle of view is too wide");
  cam.extent = std::tan(half);
  // the same angle covers more of the image plane near its edge
  const float cosEdge = std::cos(half + reach);
  float bin = reach / (cosEdge * cosEdge) * 1.01f;
  bin = std::max(bin, 2 * cam.extent / MAX_GRID);
  cam.grid = std::max(1, std::min(MAX_GRID, (int)std::ceil(2 * cam.extent / bin)));
  cam.invBin = cam.grid / (2 * cam.extent);
  if (1.0f / cam.invBin < bin * 0.999f) {  // rounding up made the bins too narrow
    cam.grid = std::max(1, cam.grid - 1);
    cam.invBin = cam.grid / (2 * cam.extent);
  }
  // the bins form a square, whose corners are the farthest from the axis
  const float view = std::atan(cam.extent * std::sqrt(2.0f)) * 1.001f;
  cam.cosView = std::cos(view);
  cam.sinView = std::sin(view);
  return cam;
}

int groups(int n, int size) { return (n + size - 1) / size; }

thread_local std::string lastError;

void run(const float *points, const uint16_t *weight, int64_t nPoints, const float *cameras,
         int nCameras, const int64_t *viewStart, const uint32_t *viewPoints, int *votes) {
  size_t freeMem = 0, total = 0;
  check(cudaMemGetInfo(&freeMem, &total));
  // Per point: 12 (input) + 8 (sort keys, order) + 8 (sort's own copy) + 16
  // (sorted) + 16 (binned) + 6 (weight, votes) bytes. The rest is for the bins,
  // the queries and other programs using the card.
  const size_t spare = (size_t)400 << 20;
  if (freeMem < spare + ((size_t)64 << 20)) throw GpuError("not enough free GPU memory");
  const int64_t chunk = std::min<int64_t>(
      nPoints, std::min<size_t>((freeMem - spare) / 70, (size_t)1 << 27));

  Device<float3> input;
  Device<uint32_t> key, order, bins;
  Device<float4> sorted, sphere, binned, query;
  Device<uint16_t> w;
  Device<int> v, list, count;
  std::vector<float> hostQuery;

  for (int64_t start = 0; start < nPoints; start += chunk) {
    const int n = (int)std::min(chunk, nPoints - start);
    input.reserve(n); key.reserve(n); order.reserve(n); sorted.reserve(n);
    w.reserve(n); v.reserve(n);
    check(cudaMemcpy(input.ptr, points + 3 * start, (size_t)n * sizeof(float3), cudaMemcpyHostToDevice));
    check(cudaMemcpy(w.ptr, weight + start, (size_t)n * sizeof(uint16_t), cudaMemcpyHostToDevice));
    check(cudaMemset(v.ptr, 0, (size_t)n * sizeof(int)));

    float lo[3] = {FLT_MAX, FLT_MAX, FLT_MAX}, hi[3] = {-FLT_MAX, -FLT_MAX, -FLT_MAX};
    for (int64_t i = start; i < start + n; i++)
      for (int k = 0; k < 3; k++) {
        lo[k] = std::min(lo[k], points[3 * i + k]);
        hi[k] = std::max(hi[k], points[3 * i + k]);
      }
    const float side = std::max(std::max(hi[0] - lo[0], hi[1] - lo[1]), std::max(hi[2] - lo[2], 1e-6f));
    mortonKeys<<<groups(n, 256), 256>>>(input.ptr, n, make_float3(lo[0], lo[1], lo[2]), 1023.0f / side, key.ptr);
    check(cudaGetLastError());
    thrust::sequence(thrust::device, order.ptr, order.ptr + n);
    thrust::sort_by_key(thrust::device, key.ptr, key.ptr + n, order.ptr);
    gatherPoints<<<groups(n, 256), 256>>>(input.ptr, order.ptr, n, sorted.ptr);
    const int nBlocks = groups(n, BLOCK);
    sphere.reserve(nBlocks); list.reserve(nBlocks); count.reserve(1);
    blockSpheres<<<groups(nBlocks, 256), 256>>>(sorted.ptr, n, nBlocks, sphere.ptr);
    check(cudaGetLastError());

    for (int c = 0; c < nCameras; c++) {
      const int64_t nQuery = viewStart[c + 1] - viewStart[c];
      if (nQuery == 0) continue;
      const Camera cam = makeCamera(cameras + 8 * c);

      int active = 0;
      check(cudaMemset(count.ptr, 0, sizeof(int)));
      cullBlocks<<<groups(nBlocks, 256), 256>>>(cam, sphere.ptr, nBlocks, list.ptr, count.ptr);
      check(cudaMemcpy(&active, count.ptr, sizeof(int), cudaMemcpyDeviceToHost));
      if (active == 0) continue;

      const int nBins = cam.grid * cam.grid;
      bins.reserve((size_t)nBins + 1);
      check(cudaMemset(bins.ptr, 0, ((size_t)nBins + 1) * sizeof(uint32_t)));
      for (int f = 0; f < active; f += BLOCK_BATCH)
        countBins<<<std::min(BLOCK_BATCH, active - f), BLOCK>>>(cam, sorted.ptr, n, list.ptr, f, bins.ptr);
      check(cudaGetLastError());
      thrust::exclusive_scan(thrust::device, bins.ptr, bins.ptr + nBins + 1, bins.ptr);
      uint32_t nBinned = 0;
      check(cudaMemcpy(&nBinned, bins.ptr + nBins, sizeof(uint32_t), cudaMemcpyDeviceToHost));
      if (nBinned == 0) continue;
      binned.reserve(nBinned);
      for (int f = 0; f < active; f += BLOCK_BATCH)
        fillBins<<<std::min(BLOCK_BATCH, active - f), BLOCK>>>(cam, sorted.ptr, n, list.ptr, f, bins.ptr, binned.ptr);
      check(cudaGetLastError());

      // The queries stay on the CPU, as they can come from any chunk
      for (int64_t q = 0; q < nQuery; q += QUERY_BATCH) {
        const int m = (int)std::min<int64_t>(QUERY_BATCH, nQuery - q);
        hostQuery.resize((size_t)m * 4);
        const uint32_t *ids = viewPoints + viewStart[c] + q;
        for (int i = 0; i < m; i++) {
          const float *p = points + 3 * (size_t)ids[i];
          const int own = weight[ids[i]];
          hostQuery[4 * (size_t)i] = p[0];
          hostQuery[4 * (size_t)i + 1] = p[1];
          hostQuery[4 * (size_t)i + 2] = p[2];
          std::copy_n(reinterpret_cast<const char *>(&own), 4,
                      reinterpret_cast<char *>(&hostQuery[4 * (size_t)i + 3]));
        }
        query.reserve(QUERY_BATCH);
        check(cudaMemcpy(query.ptr, hostQuery.data(), (size_t)m * sizeof(float4), cudaMemcpyHostToDevice));
        castVotes<<<groups(m, 128), 128>>>(cam, query.ptr, m, 0, bins.ptr, binned.ptr, w.ptr, v.ptr);
        check(cudaGetLastError());
      }
    }
    check(cudaDeviceSynchronize());
    check(cudaMemcpy(votes + start, v.ptr, (size_t)n * sizeof(int), cudaMemcpyDeviceToHost));
  }
}

}  // namespace

ODM_GPU_API const char *odm_gpu_visibility_error() { return lastError.c_str(); }

// points:     nPoints x 3 coordinates
// weight:     number of cameras that see each point
// cameras:    nCameras x 8: centre, viewing direction, angle of the cones, and
//             half the diagonal angle of view (radians)
// viewStart:  nCameras + 1 offsets into viewPoints
// viewPoints: the points seen by each camera
// votes:      receives the votes of each point (nPoints)
// Returns 0, or -1 on a GPU error, in which case votes is not to be used.
ODM_GPU_API int odm_gpu_visibility(const float *points, const uint16_t *weight, int64_t nPoints,
                                   const float *cameras, int nCameras, const int64_t *viewStart,
                                   const uint32_t *viewPoints, int *votes) {
  try {
    run(points, weight, nPoints, cameras, nCameras, viewStart, viewPoints, votes);
    return 0;
  } catch (const std::exception &e) {
    lastError = e.what();
    return -1;
  }
}
