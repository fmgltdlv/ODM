# GPU use in ODM-o

Which steps use an NVIDIA card, what that gains, and the rules for adding more. For setup, see
[Building and running ODM-o](build-odm-o.md).

## Whole jobs

The same PC, native Windows, one run each:

| Photos | Card on | Card off |
|---|---|---|
| 204 | 15:17 | 29:32 |
| 729 | 59:14 | 1:54:40 |

In Docker the 729 photos took 57:09 with the card. Horizontal accuracy was the same. Maps made with
the card sat about 6 cm higher against 18 surveyed points.

## Each step, measured alone

GTX 1050 Ti 4 GB, 4 threads, native Windows:

| Step | Photos | CPU | GPU |
|---|---|---|---|
| Depth maps (already in ODM) | 204 | 891 s | 262 s |
| SIFT feature extraction (already in ODM) | 729 | 839-843 s | 526-532 s |
| Feature matching, GPU and CPU together | 729 | 691 s | 455 s |
| Undistortion | 729 | 226 s | 186-189 s |
| Point visibility check | 204 | 156-173 s | 25 s |
| Point cloud filtering | 204 | 20 s | 5 s |

Undistortion, visibility check and point filter give the same output as the CPU. Matching finds
other matches, but camera positions move no more than between two CPU runs (median 0.01 cm
horizontal, 0.06 cm height).

Tried and left out, because the gain was small or negative: orthophoto drawing, height grid,
camera solve, photo choice, face scoring and page edges in texturing, texture seams, mesh
simplification, track grouping. The work on the height grid and face scoring led to faster CPU
code, which is included.

## Turning steps off

`--no-gpu`, or the environment variable `ODM_NO_GPU`, turns all GPU steps off. These variables turn off
one step each, for comparisons: `ODM_NO_GPU_MATCHING`, `ODM_NO_GPU_UNDISTORT`,
`ODM_NO_GPU_VISIBILITY` and `ODM_NO_GPU_POINT_FILTER`.

## Rules for GPU steps

- CUDA only, without OpenGL or a display, so that Docker and Windows behave the same.
- CUDA 12.x. CUDA 13 does not support older cards such as the GTX 10 series.
- Work in tiles or batches sized from the free memory of the card. 4 GB has to be enough.
- Fall back to the CPU on any GPU error, and say so in the log.
- A build without CUDA still compiles and works.

The code is in `SuperBuild/gpu/`, built only when `ODM_ENABLE_CUDA=ON` (the `gpu` environment sets it).
Changes to OpenSfM, OpenMVS and the other programs are patch files in `SuperBuild/cmake/`.

In Docker, the image also works without an NVIDIA driver: `SuperBuild/gpu/no_driver.cpp` stands in for
the driver library, and is only used when the real one cannot be loaded.
