# Copies the AVX version of a program next to the regular one, as <name>_avx
file(GLOB_RECURSE _found "${BUILD_DIR}/bin/${PROGRAM}${SUFFIX}")
list(LENGTH _found _count)
if(NOT _count EQUAL 1)
  message(FATAL_ERROR "Expected one ${PROGRAM}${SUFFIX} in ${BUILD_DIR}/bin, found: ${_found}")
endif()
file(MAKE_DIRECTORY "${INSTALL_DIR}")
configure_file("${_found}" "${INSTALL_DIR}/${PROGRAM}_avx${SUFFIX}" COPYONLY)
