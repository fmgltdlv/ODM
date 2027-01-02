# Memory saver notes

**Status: finished.** These are the results of tests done from 28 to 31 December 2026. Nothing here is
still being tested or waiting to be built. `--memory-saver` and the other changes under "What was kept"
are in this branch. For what to do when a job runs out of memory, see
[Building and running ODM-o](build-odm-o.md#when-a-job-runs-out-of-memory).

## Measured

729 photos of 20.9 megapixels, in Docker with a 10 GB limit, without splitting, one run each:

| Run | Time |
|---|---|
| Without the full 3D model | 1:26 h |
| With the full 3D model, `--memory-saver`, octree depth 11 | 1:35 h |

Memory for building the 3D mesh depends on the octree depth much more than on the number of photos:

| Photos | Depth 11 | Depth 12 |
|---|---|---|
| 215 | 2.97 GiB | 10.56 GiB |
| 729 | 3.06 GiB | 11.22 GiB |

## What was kept

- `--memory-saver`, off by default: builds the 3D and 2.5D models one after the other, finishes the glTF
  export before the next heavy step, and limits `--mesh-octree-depth` to 11.
- Always on: lower memory use in feature detection, texturing and drawing the orthophoto, and trying
  again with less memory when a mesh or the orthophoto fails.

## Tried and not included: automatic splitting

Choosing the split automatically, running parts side by side and joining the 3D models were tried and
removed. They are not in the branch. Official ODM's `--split` still works.

- Two halves of a 204-photo site were about 1 m apart in height, because each part solves its own
  focal length.
- It was not faster: 1,518 s in two parts side by side, 1,469 s unsplit.
- It did not make the 3D model fit in 10 GB, because of the octree depth above.
