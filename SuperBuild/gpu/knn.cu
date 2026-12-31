// Point filter: mean distance of every point to its nearest neighbours, for
// FPCFilter. Exact search, and the same double precision arithmetic in the same
// order as FPCFilter's k-d tree search, so the result is the same.
//
// Points are sorted into square columns (x, y). A search looks at growing squares
// of columns until no closer point is possible. Points that would need many
// steps (far away from everything) are searched again with larger columns.
#include <cuda_runtime.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

#ifdef _WIN32
#define ODM_GPU_API extern "C" __declspec(dllexport)
#else
#define ODM_GPU_API extern "C" __attribute__((visibility("default")))
#endif

namespace {

constexpr int MAX_K = 64;
constexpr int BATCH = 1 << 19;  // points per kernel run, keeps each run short

struct Grid {
  double ox, oy, cell;
  int w, h;
};

__global__ void search(const float *xyz, const int *start, const int *order, const int *queries,
                       int first, int count, Grid g, int k, int maxRing, double *out) {
  const int t = blockIdx.x * blockDim.x + threadIdx.x;
  if (t >= count) return;
  // queries: position in the sorted points
  const int self = queries ? queries[first + t] : first + t;
  const double x = xyz[3 * (size_t)self], y = xyz[3 * (size_t)self + 1], z = xyz[3 * (size_t)self + 2];
  const double gx = (x - g.ox) / g.cell, gy = (y - g.oy) / g.cell;
  const int cx = min((int)gx, g.w - 1), cy = min((int)gy, g.h - 1);
  // distance from the point to the nearest side of its own column
  const double side = max(0.0, min(min(gx - cx, cx + 1 - gx), min(gy - cy, cy + 1 - gy))) * g.cell;

  double best[MAX_K + 1];
  int found = 0;
  bool done = false;
  for (int ring = 0; ring <= maxRing && !done; ring++) {
    for (int r = max(0, cy - ring); r <= min(g.h - 1, cy + ring); r++) {
      const bool full = r == cy - ring || r == cy + ring;
      // a full row of columns is one range of points; else only the two ends
      for (int part = 0; part < (full || ring == 0 ? 1 : 2); part++) {
        int a = full ? cx - ring : (part ? cx + ring : cx - ring);
        int b = full ? cx + ring : a;
        a = max(a, 0);
        b = min(b, g.w - 1);
        if (a > b) continue;
        const size_t row = (size_t)r * g.w;
        const int last = start[row + b + 1];
        for (int i = start[row + a]; i < last; i++) {
          const double d0 = x - xyz[3 * (size_t)i], d1 = y - xyz[3 * (size_t)i + 1],
                       d2 = z - xyz[3 * (size_t)i + 2];
          const double d = d0 * d0 + d1 * d1 + d2 * d2;
          if (found == k && d >= best[k - 1]) continue;
          int j = found < k ? found++ : k - 1;
          for (; j > 0 && best[j - 1] > d; j--) best[j] = best[j - 1];
          best[j] = d;
        }
      }
    }
    if (found == k) {
      const double reach = (side + ring * g.cell) * (1 - 1e-9);
      done = best[k - 1] <= reach * reach;
    }
    if (cx - ring <= 0 && cy - ring <= 0 && cx + ring >= g.w - 1 && cy + ring >= g.h - 1) done = true;
  }
  double mean = -1;
  if (done) {
    mean = 0;
    for (int j = 1; j < found; j++) mean += (sqrt(best[j]) - mean) / j;
  }
  out[t] = mean;
}

std::mutex mutex;
std::string lastError;

struct Memory {
  void *ptr = nullptr;
  ~Memory() { if (ptr) cudaFree(ptr); }
};

#define CHECK(call)                       \
  do {                                    \
    const cudaError_t e_ = (call);        \
    if (e_ != cudaSuccess) {              \
      lastError = cudaGetErrorString(e_); \
      return -1;                          \
    }                                     \
  } while (0)

}  // namespace

ODM_GPU_API const char *odm_gpu_knn_error() { return lastError.c_str(); }

// xyz: n points. queries: indices of the points to search for, or null for all.
// k includes the point itself. out: mean distance to the other k - 1 points.
// Returns the number of passes, or -1.
ODM_GPU_API int odm_gpu_knn_mean(const float *xyz, int64_t n, const int64_t *queries, int64_t nq,
                                 int k, double *out) {
  if (n <= 0 || n > INT32_MAX || k < 2 || k > MAX_K) {
    lastError = "unsupported size";
    return -1;
  }
  std::lock_guard<std::mutex> lock(mutex);
  double lo[2] = {xyz[0], xyz[1]}, hi[2] = {xyz[0], xyz[1]};
  for (int64_t i = 0; i < n; i++)
    for (int c = 0; c < 2; c++) {
      lo[c] = std::min(lo[c], (double)xyz[3 * i + c]);
      hi[c] = std::max(hi[c], (double)xyz[3 * i + c]);
    }
  const double dx = std::max(hi[0] - lo[0], 1e-6), dy = std::max(hi[1] - lo[1], 1e-6);
  Grid g;
  g.ox = lo[0];
  g.oy = lo[1];
  // about four points per column if the points were spread evenly
  g.cell = std::max(std::sqrt(dx * dy * 4.0 / n), std::max(dx, dy) / 30000);

  std::vector<int64_t> left;  // points still to search for, empty = all
  bool all = queries == nullptr;
  if (queries) left.assign(queries, queries + nq);
  std::vector<int> start, column((size_t)n), order((size_t)n), where((size_t)n), sortedQueries;
  std::vector<int64_t> slots;  // result position per query
  if (queries) {
    slots.resize((size_t)nq);
    for (int64_t i = 0; i < nq; i++) slots[i] = i;
  }
  std::vector<float> sorted((size_t)n * 3);
  std::vector<double> part(BATCH);
  Memory pMem, sMem, qMem, oMem;
  CHECK(cudaMalloc(&pMem.ptr, (size_t)n * 3 * sizeof(float)));
  CHECK(cudaMalloc(&oMem.ptr, (size_t)BATCH * sizeof(double)));

  for (int pass = 1;; pass++) {
    g.w = (int)(dx / g.cell) + 1;
    g.h = (int)(dy / g.cell) + 1;
    const size_t cells = (size_t)g.w * g.h;
    start.assign(cells + 1, 0);
#pragma omp parallel for
    for (int64_t i = 0; i < n; i++) {
      const int x = std::min((int)((xyz[3 * i] - g.ox) / g.cell), g.w - 1);
      const int y = std::min((int)((xyz[3 * i + 1] - g.oy) / g.cell), g.h - 1);
      column[i] = (int)((size_t)y * g.w + x);
    }
    for (int64_t i = 0; i < n; i++) start[(size_t)column[i] + 1]++;
    for (size_t i = 0; i < cells; i++) start[i + 1] += start[i];
    for (int64_t i = 0; i < n; i++) {
      const int s = start[column[i]]++;
      order[s] = (int)i;
      where[i] = s;
    }
    for (size_t i = cells; i > 0; i--) start[i] = start[i - 1];
    start[0] = 0;
#pragma omp parallel for
    for (int64_t i = 0; i < n; i++)
      for (int c = 0; c < 3; c++) sorted[3 * i + c] = xyz[3 * (size_t)order[i] + c];

    if (sMem.ptr) cudaFree(sMem.ptr);
    sMem.ptr = nullptr;
    CHECK(cudaMalloc(&sMem.ptr, (cells + 1) * sizeof(int)));
    CHECK(cudaMemcpy(sMem.ptr, start.data(), (cells + 1) * sizeof(int), cudaMemcpyHostToDevice));
    CHECK(cudaMemcpy(pMem.ptr, sorted.data(), (size_t)n * 3 * sizeof(float), cudaMemcpyHostToDevice));
    const int64_t todo = all ? n : (int64_t)left.size();
    if (!all) {
      sortedQueries.resize((size_t)todo);
      for (int64_t i = 0; i < todo; i++) sortedQueries[i] = where[left[i]];
      if (qMem.ptr) cudaFree(qMem.ptr);
      qMem.ptr = nullptr;
      CHECK(cudaMalloc(&qMem.ptr, (size_t)todo * sizeof(int)));
      CHECK(cudaMemcpy(qMem.ptr, sortedQueries.data(), (size_t)todo * sizeof(int), cudaMemcpyHostToDevice));
    }
    std::vector<int64_t> nextLeft, nextSlots;
    for (int64_t first = 0; first < todo; first += BATCH) {
      const int count = (int)std::min<int64_t>(BATCH, todo - first);
      search<<<(count + 127) / 128, 128>>>((float *)pMem.ptr, (int *)sMem.ptr, nullptr, all ? nullptr : (int *)qMem.ptr,
                                           (int)first, count, g, k, 6, (double *)oMem.ptr);
      CHECK(cudaGetLastError());
      CHECK(cudaMemcpy(part.data(), oMem.ptr, (size_t)count * sizeof(double), cudaMemcpyDeviceToHost));
      for (int i = 0; i < count; i++) {
        const int64_t point = all ? order[first + i] : left[first + i];
        const int64_t slot = all ? point : slots[first + i];
        if (part[i] >= 0) {
          out[slot] = part[i];
        } else {
          nextLeft.push_back(point);
          nextSlots.push_back(slot);
        }
      }
    }
    if (nextLeft.empty()) return pass;
    left.swap(nextLeft);
    slots.swap(nextSlots);
    all = false;
    g.cell *= 6;
  }
}
