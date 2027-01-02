# GPU notes

**Status: finished.** These are the results of tests done on 31 December 2026 and 1 January 2027.
Nothing here is still being tested or waiting to be built. Every GPU step listed under "Each step" is
in this branch and used automatically with an NVIDIA card, except that feature detection also needs
`--feature-type sift`. To set it up, see [Building and running ODM-o](build-odm-o.md).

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

## Tried and not included

These gave a small gain or were slower, and are not in the branch: orthophoto drawing, height grid,
camera solve, photo choice, face scoring and page edges in texturing, texture seams, mesh
simplification, track grouping. The work on the height grid and face scoring led to faster CPU
code, which is included.
