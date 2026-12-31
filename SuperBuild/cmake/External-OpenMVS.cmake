set(_proj_name openmvs)
set(_SB_BINARY_DIR "${SB_BINARY_DIR}/${_proj_name}")

# conda's vcglib installs its headers under include/vcglib, which OpenMVS's
# FindVCG.cmake does not search.
find_path(SB_VCG_ROOT vcg/complex/complex.h PATH_SUFFIXES vcglib REQUIRED)

externalproject_add(eigen34
    GIT_REPOSITORY  https://gitlab.com/libeigen/eigen.git
    GIT_TAG         7176ae16238ded7fb5ed30a7f5215825b3abd134
    UPDATE_COMMAND  ""
    SOURCE_DIR      ${SB_SOURCE_DIR}/eigen34
    CONFIGURE_COMMAND ""
    BUILD_IN_SOURCE 1
    BUILD_COMMAND   ""
    INSTALL_COMMAND ""
)

SET(ARM64_CMAKE_ARGS "")

if(${CMAKE_SYSTEM_PROCESSOR} STREQUAL "aarch64" OR ${CMAKE_SYSTEM_PROCESSOR} STREQUAL "arm64")
  SET(ARM64_CMAKE_ARGS -DOpenMVS_USE_SSE=OFF)
endif()

SET(GPU_CMAKE_ARGS "")
if(UNIX)
    # OpenMVS links libcuda, the NVIDIA driver library, which is absent wherever no
    # driver is installed. Fall back to the linker stub the CUDA toolkit ships: its
    # SONAME is libcuda.so.1 and the stubs directory holds no file of that name, so
    # the loader still resolves the real driver at runtime.
    find_library(SB_LIBCUDA cuda)
    if(NOT SB_LIBCUDA)
        foreach(_stubs "$ENV{CONDA_PREFIX}/lib/stubs" "/usr/local/cuda/lib64/stubs")
            if (EXISTS "${_stubs}/libcuda.so")
                SET(GPU_CMAKE_ARGS -DCMAKE_LIBRARY_PATH=${_stubs})
                break()
            endif()
        endforeach()
    endif()
endif()

if(WIN32)
  # On Windows systems without NVIDIA GPUs, OpenMVS will not launch
  # unless a CUDA DLL is available; we download a dummy DLL
  # generated with https://github.com/ykhwong/dummy-dll-generator.
  # Windows looks in the program's own folder before System32, so the dummy
  # must not be next to the programs, or it is loaded in place of the real one
  # and they crash. opendm adds its folder to the end of PATH.
  file(REMOVE "${SB_INSTALL_DIR}/bin/nvcuda.dll")
  file(DOWNLOAD "https://github.com/OpenDroneMap/windows-deps/releases/download/2.5.0/nvcuda_dummy.dll" "${SB_INSTALL_DIR}/bin/nvcuda_dummy/nvcuda.dll")
endif()

ExternalProject_Add(${_proj_name}
  DEPENDS           opencv
  PREFIX            ${_SB_BINARY_DIR}
  TMP_DIR           ${_SB_BINARY_DIR}/tmp
  STAMP_DIR         ${_SB_BINARY_DIR}/stamp
  #--Download step--------------
  DOWNLOAD_DIR      ${SB_DOWNLOAD_DIR}
  GIT_REPOSITORY    https://github.com/OpenDroneMap/openMVS
  GIT_TAG           v2.4.0-odm.2
  #--Update/Patch step----------
  UPDATE_COMMAND    ""
  PATCH_COMMAND     ${CMAKE_COMMAND} -P ${SB_ROOT_DIR}/cmake/apply-patch.cmake ${SB_ROOT_DIR}/cmake/openmvs.patch
  #--Configure step-------------
  SOURCE_DIR        ${SB_SOURCE_DIR}/${_proj_name}
  CMAKE_ARGS
    -DVCG_ROOT=${SB_VCG_ROOT}
    -DCMAKE_INSTALL_PREFIX=${SB_INSTALL_DIR}
    -DOpenMVS_ENABLE_TESTS=OFF
    -DOpenMVS_MAX_CUDA_COMPATIBILITY=ON
    -DINSTALL_USE_SUBDIR=OFF
    -DOpenMVS_USE_CUDA=${SB_ENABLE_CUDA}
    -DCMAKE_CUDA_ARCHITECTURES=OFF
    ${GPU_CMAKE_ARGS}
    ${SB_EP_CMAKE_ARGS}
    ${CONDA_CMAKE_ARGS}
    ${ARM64_CMAKE_ARGS}
  #--Build step-----------------
  BINARY_DIR        ${_SB_BINARY_DIR}
  #--Install step---------------
  INSTALL_DIR       ${SB_INSTALL_DIR}
  #--Output logging-------------
  LOG_DOWNLOAD      OFF
  LOG_CONFIGURE     OFF
  LOG_BUILD         OFF
)

# DensifyPointCloud spends most of the time of a CPU run. Build it a second time with
# AVX, as DensifyPointCloud_avx; opendm/context.py uses it if the processor supports AVX,
# and the regular one otherwise. CUDA builds use it when the GPU is turned off.
if(NOT APPLE AND "${CMAKE_SYSTEM_PROCESSOR}" MATCHES "^(x86_64|AMD64|amd64)$")
  ExternalProject_Add(${_proj_name}_avx
    DEPENDS           ${_proj_name}
    PREFIX            ${_SB_BINARY_DIR}_avx
    TMP_DIR           ${_SB_BINARY_DIR}_avx/tmp
    STAMP_DIR         ${_SB_BINARY_DIR}_avx/stamp
    # Same (already patched) source as above
    DOWNLOAD_COMMAND  ""
    UPDATE_COMMAND    ""
    SOURCE_DIR        ${SB_SOURCE_DIR}/${_proj_name}
    CMAKE_ARGS
      -DVCG_ROOT=${SB_VCG_ROOT}
      -DOpenMVS_ENABLE_TESTS=OFF
      -DOpenMVS_USE_CUDA=OFF
      -DENABLE_AVX=ON
      ${GPU_CMAKE_ARGS}
      ${SB_EP_CMAKE_ARGS}
      ${CONDA_CMAKE_ARGS}
    BINARY_DIR        ${_SB_BINARY_DIR}_avx
    BUILD_COMMAND     ${CMAKE_COMMAND} --build <BINARY_DIR> --config ${CMAKE_BUILD_TYPE} --target DensifyPointCloud
    INSTALL_COMMAND   ${CMAKE_COMMAND} -DBUILD_DIR=<BINARY_DIR> -DINSTALL_DIR=${SB_INSTALL_DIR}/bin -DPROGRAM=DensifyPointCloud -DSUFFIX=${CMAKE_EXECUTABLE_SUFFIX} -P ${SB_ROOT_DIR}/cmake/install-avx.cmake
  )
endif()
