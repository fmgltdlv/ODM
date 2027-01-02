// Stand-in for the NVIDIA driver library (libcuda.so.1). OpenMVS is linked against
// that library, so without it its programs do not start, even to work on the CPU.
// Every function reports that there is no card. opendm/system.py only offers this
// file to programs when the real library is not installed.
#define EXPORT extern "C" __attribute__((visibility("default")))

namespace { const int NO_DEVICE = 100; }  // CUDA_ERROR_NO_DEVICE

EXPORT int cuGetErrorName(int, const char **text) { *text = "CUDA_ERROR_NO_DEVICE"; return 0; }
EXPORT int cuGetErrorString(int, const char **text) { *text = "no CUDA driver is installed"; return 0; }
EXPORT int cuDeviceGetCount(int *count) { *count = 0; return NO_DEVICE; }

#define NONE(name) EXPORT int name() { return NO_DEVICE; }
NONE(cuInit)
NONE(cuArray3DCreate_v2)
NONE(cuArrayDestroy)
NONE(cuCtxCreate_v2)
NONE(cuCtxDestroy_v2)
NONE(cuDeviceComputeCapability)
NONE(cuDeviceGetAttribute)
NONE(cuDeviceGetName)
NONE(cuDeviceGetProperties)
NONE(cuDeviceTotalMem_v2)
NONE(cuFuncSetBlockShape)
NONE(cuLaunchGrid)
NONE(cuLaunchGridAsync)
NONE(cuLinkAddData_v2)
NONE(cuLinkAddFile_v2)
NONE(cuLinkComplete)
NONE(cuLinkCreate_v2)
NONE(cuLinkDestroy)
NONE(cuMemAlloc_v2)
NONE(cuMemFree_v2)
NONE(cuMemcpy2D_v2)
NONE(cuMemcpyDtoH_v2)
NONE(cuMemcpyHtoD_v2)
NONE(cuMemsetD32_v2)
NONE(cuModuleGetFunction)
NONE(cuModuleGetSurfRef)
NONE(cuModuleGetTexRef)
NONE(cuModuleLoadData)
NONE(cuModuleUnload)
NONE(cuParamSetSize)
NONE(cuParamSetv)
NONE(cuStreamDestroy_v2)
NONE(cuSurfRefSetArray)
NONE(cuTexRefSetAddressMode)
NONE(cuTexRefSetArray)
NONE(cuTexRefSetFilterMode)
NONE(cuTexRefSetFormat)
