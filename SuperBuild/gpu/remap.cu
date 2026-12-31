// Undistorts 8 bit photos, with the arithmetic of OpenCV's bilinear remap:
// positions rounded to 1/32 of a pixel, integer weights, and black outside.
#include <cuda_runtime.h>

#include <algorithm>
#include <cstdint>
#include <mutex>
#include <string>

#ifdef _WIN32
#define ODM_GPU_API extern "C" __declspec(dllexport)
#else
#define ODM_GPU_API extern "C" __attribute__((visibility("default")))
#endif

namespace {

template <int CN>
__global__ void remapLinear(const uint8_t *src, int sw, int sh, const float *mapX,
                            const float *mapY, int dw, int dh, uint8_t *dst) {
  const int x = blockIdx.x * blockDim.x + threadIdx.x;
  const int y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x >= dw || y >= dh) return;
  const size_t i = (size_t)y * dw + x;
  const int ix = (int)rintf(mapX[i] * 32.0f), iy = (int)rintf(mapY[i] * 32.0f);
  const int sx = ix >> 5, sy = iy >> 5;
  const int ax = ix & 31, ay = iy & 31;
  const int w[4] = {(32 - ax) * (32 - ay), ax * (32 - ay), (32 - ax) * ay, ax * ay};
  int sum[CN] = {};
  for (int k = 0; k < 4; k++) {
    const int px = sx + (k & 1), py = sy + (k >> 1);
    if (px < 0 || py < 0 || px >= sw || py >= sh) continue;
    const uint8_t *p = src + ((size_t)py * sw + px) * CN;
    for (int c = 0; c < CN; c++) sum[c] += w[k] * p[c];
  }
  for (int c = 0; c < CN; c++) dst[i * CN + c] = (uint8_t)((sum[c] + 512) >> 10);
}

struct Buffer {
  uint8_t *ptr = nullptr;
  size_t capacity = 0;
  cudaError_t reserve(size_t n) {
    if (n <= capacity) return cudaSuccess;
    if (ptr) cudaFree(ptr);
    ptr = nullptr;
    capacity = 0;
    const cudaError_t e = cudaMalloc(&ptr, n);
    if (e == cudaSuccess) capacity = n;
    return e;
  }
};

struct Maps {
  Buffer x, y;
  int64_t key = -1;
  uint64_t used = 0;
};

std::mutex gpuMutex;
thread_local std::string lastError;

#define CHECK(call)                       \
  do {                                    \
    const cudaError_t e_ = (call);        \
    if (e_ != cudaSuccess) {              \
      lastError = cudaGetErrorString(e_); \
      return -1;                          \
    }                                     \
  } while (0)

}  // namespace

ODM_GPU_API const char *odm_gpu_remap_error() { return lastError.c_str(); }

// src: sh x sw x channels, dst: dh x dw x channels, both without row padding.
// The maps (dh x dw) stay on the GPU for as long as the same mapKey is used, as
// all photos of a camera share them. Returns 0, or -1 on a GPU error.
ODM_GPU_API int odm_gpu_remap(const uint8_t *src, int sw, int sh, int channels,
                              const float *mapX, const float *mapY, int64_t mapKey,
                              int dw, int dh, uint8_t *dst) {
  if (channels != 1 && channels != 3 && channels != 4) {
    lastError = "unsupported number of channels";
    return -1;
  }
  std::lock_guard<std::mutex> lock(gpuMutex);
  static Maps cache[2];
  static Buffer source, result;
  static uint64_t clock = 0;

  const size_t pixels = (size_t)dw * dh;
  Maps *maps = &cache[0];
  for (Maps &m : cache) {
    if (m.key == mapKey) { maps = &m; break; }
    if (m.used < maps->used) maps = &m;
  }
  if (maps->key != mapKey) {
    maps->key = -1;
    CHECK(maps->x.reserve(pixels * sizeof(float)));
    CHECK(maps->y.reserve(pixels * sizeof(float)));
    CHECK(cudaMemcpy(maps->x.ptr, mapX, pixels * sizeof(float), cudaMemcpyHostToDevice));
    CHECK(cudaMemcpy(maps->y.ptr, mapY, pixels * sizeof(float), cudaMemcpyHostToDevice));
    maps->key = mapKey;
  }
  maps->used = ++clock;

  const size_t inBytes = (size_t)sw * sh * channels, outBytes = pixels * channels;
  CHECK(source.reserve(inBytes));
  CHECK(result.reserve(outBytes));
  CHECK(cudaMemcpy(source.ptr, src, inBytes, cudaMemcpyHostToDevice));
  const dim3 block(32, 8), grid((dw + 31) / 32, (dh + 7) / 8);
  const float *mx = (const float *)maps->x.ptr, *my = (const float *)maps->y.ptr;
  if (channels == 1) remapLinear<1><<<grid, block>>>(source.ptr, sw, sh, mx, my, dw, dh, result.ptr);
  else if (channels == 3) remapLinear<3><<<grid, block>>>(source.ptr, sw, sh, mx, my, dw, dh, result.ptr);
  else remapLinear<4><<<grid, block>>>(source.ptr, sw, sh, mx, my, dw, dh, result.ptr);
  CHECK(cudaGetLastError());
  CHECK(cudaMemcpy(dst, result.ptr, outBytes, cudaMemcpyDeviceToHost));
  return 0;
}
