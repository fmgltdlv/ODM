cmake_minimum_required(VERSION 3.18)
project(odm_gpu CXX CUDA)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE "Release" CACHE STRING "Type of build" FORCE)
endif()

# Machine code (not just PTX) for Pascal and later, so that a driver older than
# the toolkit can still load the kernels. PTX for 90 covers newer cards.
set(ODM_GPU_ARCHITECTURES "61-real;70-real;75-real;80-real;86-real;90" CACHE STRING "CUDA architectures")

foreach(name match visibility remap knn)
  add_library(odm_gpu_${name} SHARED ${name}.cu)
  set_target_properties(odm_gpu_${name} PROPERTIES
    CXX_STANDARD 17
    CUDA_STANDARD 17
    CUDA_RUNTIME_LIBRARY Static
    CUDA_ARCHITECTURES "${ODM_GPU_ARCHITECTURES}")
  install(TARGETS odm_gpu_${name} RUNTIME DESTINATION bin LIBRARY DESTINATION lib)
endforeach()
# Same rounding as the CPU code
foreach(name visibility knn)
  target_compile_options(odm_gpu_${name} PRIVATE $<$<COMPILE_LANGUAGE:CUDA>:-fmad=false>)
endforeach()
