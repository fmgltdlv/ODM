cmake_minimum_required(VERSION 3.10)
project(direct_orthophoto CXX)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE "Release" CACHE STRING "Type of build" FORCE)
endif()

find_package(GDAL REQUIRED)
find_package(OpenMP REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs)

add_executable(direct_orthophoto main.cpp)
set_target_properties(direct_orthophoto PROPERTIES CXX_STANDARD 17 CXX_STANDARD_REQUIRED ON)
target_include_directories(direct_orthophoto PRIVATE ${GDAL_INCLUDE_DIR} ${OpenCV_INCLUDE_DIRS})
target_link_libraries(direct_orthophoto PRIVATE ${OpenCV_LIBS} ${GDAL_LIBRARY} OpenMP::OpenMP_CXX)

install(TARGETS direct_orthophoto RUNTIME DESTINATION bin)
