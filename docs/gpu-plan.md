# Plan: run more of the pipeline on an NVIDIA GPU

Status: **built on Windows and tested part by part on 2026-12-31. Whole runs and a Docker
build are still to do.** The rest of this file is the plan as it was written before that.

## Result

GTX 1050 Ti 4 GB, 4 threads, native Windows. Kept:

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

`--no-gpu` or `ODM_NO_GPU` turns all GPU steps off.

## Goal

Every step that can gain from the GPU uses it, on a Windows native build and on
a Docker/Linux build, from one set of source. Outputs and quality stay as they
are now. A small gain is worth keeping if it is larger than run-to-run variation.

## Where the time goes

OptiPlex 3050 (i5-7500, GTX 1050 Ti 4 GB), 729 photos, one Docker run, CPU only,
4 threads, `--feature-type sift --pc-quality medium --skip-3dmodel`, 1 h 45 min.
Times inside the first two stages come from log timestamps and are approximate.

| Step | Time | GPU code today |
|---|---|---|
| Depth maps | 50 min | Yes (OpenMVS CUDA) |
| SIFT feature extraction | 10.5 min | Yes (PopSift) |
| Texturing | 8.7 min | No |
| Feature matching | 8.4 min | No |
| Undistortion and OpenMVS export | 6.2 min | No |
| Orthophoto | 5.7 min | No |
| Point visibility check | 4.8 min | No |
| Camera position solving | 3.5 min | No |
| Loading and choosing photos for the dense step | 2.3 min | No |
| Meshing | 2.1 min | No |
| Point cloud filtering | 0.6 min | No |
| DSM/DTM (not made in this run; 1.2 min on the Z640) | - | No |

## Rules for every GPU step

- Uses CUDA. Works headless (no OpenGL or display), so Docker behaves like Windows.
- Pinned to CUDA 12.x: CUDA 13 no longer supports this card's generation (Pascal).
- Fits in 4 GB: work in tiles or batches sized from the free memory at run time.
  One step uses the card at a time.
- Falls back to the CPU code on any GPU error, and says so in the log.
- Has its own off switch for A/B tests; `--no-gpu` turns all of them off.
- A build without CUDA still compiles and behaves as it does now.

New kernels go in one place, `SuperBuild/gpu/`, built only when
`ODM_ENABLE_CUDA=ON`. Changes to OpenSfM, OpenMVS, mvs-texturing and
odm_orthophoto stay as patch files in `SuperBuild/cmake/`, as today.

## Phase 0: build what exists

1. Windows: `pixi run -e gpu build` in a short path (this checkout is `C:\odm-gpu`).
2. Docker: build `gpu.Dockerfile`. It builds without a GPU.
3. Run `pixi run -e gpu test` and `smoke` on both.
4. On a machine with the card, confirm in the log and `nvidia-smi` that depth
   maps and SIFT really run on it. A failure falls back to the CPU quietly.
5. A/B on Aukerman (77 photos), then the 729-photo set with the 18 check points.
6. Add per-step timing to the log, so later phases are measured, not estimated.

## Phase 1: no new GPU code

- Texturing: stop decoding and undistorting every photo only to discard it
  (`from_nvm_scene` in `libs/tex/generate_texture_views.cpp`). It was 103 of
  214 s of texturing on the Z640. Output must be identical.
- Profile every step below: share of time in calculation, disk and waiting.
  A step dominated by disk is not rewritten.

## Phase 2: good fits

Ordered by time and how well the work suits a GPU.

| Order | Step | Approach | Main risk |
|---|---|---|---|
| 1 | Feature matching | Brute-force descriptor matching in CUDA, with the same ratio and symmetry tests, in place of FLANN (`matching.py`). Look at PopSift's own matcher first. | Exact matching gives different matches from FLANN, so camera positions must be re-checked |
| 2 | Orthophoto | CUDA triangle rasterizer in `odm_orthophoto`, drawing in tiles. Then the same kernel for `direct_orthophoto`. | Edge pixels and seams differ from the CPU |
| 3 | Undistortion | nvJPEG decode and a CUDA remap (`undistort.py`). The bundled OpenCV has no CUDA, so the kernel is ours. | Disk writes may dominate |
| 4 | Point visibility check | CUDA version of `Scene::PointCloudFilter` using a voxel grid in place of the octree, in spatial blocks. First check the CPU version uses all cores. | 46 million points do not fit in 4 GB at once |
| 5 | Texturing | Data costs (image gradients and visibility), then patch generation and seam leveling. View selection stays on the CPU. | Largest code change in this phase |

## Phase 3: smaller or less certain

| Step | Approach | Note |
|---|---|---|
| Dense step photo loading | Reuse the nvJPEG loader from undistortion | Partly disk |
| DSM/DTM | CUDA point gridding and gap filling in `renderdem` | |
| Point cloud filtering | GPU neighbour search over a voxel grid (`FPCFilter`) | At most 0.6 min |
| AI sky and background masks | GPU build of onnxruntime | About 4 GB of packages; only used with those options |

## Phase 4: prototype first, keep only if faster

| Step | Approach | Why uncertain |
|---|---|---|
| Camera position solving | Ceres with CUDA solvers | Needs a CUDA Ceres build (the repo pins CPU); may lose at this size |
| Meshing | Profile `dem2mesh` and `ReconstructMesh`; port the gridding part | Mesh simplification suits a GPU poorly |
| Track building, export, tiles, report | None planned | Little calculation |

## How a step is accepted

On the same build, GPU step off and on:

- faster by more than run-to-run variation (at least two runs each);
- horizontal error at the 18 check points no more than 0.5 cm worse, height no
  more than 2 cm worse;
- no visible new gaps, seams, noise or lost detail;
- finishes on 729 photos within 4 GB;
- the fallback works when the card is made unavailable;
- passes on Windows and in Docker.

The speed and accuracy limits above are proposals.

## What testing needs

On the OptiPlex 3050, both builds:

1. Windows build first. It does not need any change to Docker.
2. Switch Docker Desktop there from Hyper-V to WSL2, then test the Docker image
   with the GPU. Before switching: record the current settings and back up the
   existing containers, images and volumes. Delete none of them.
