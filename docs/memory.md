# Memory use in ODM-o

What ODM-o does to finish on computers with little memory, and what was tried and dropped.

## What to do when memory runs out

1. Check how much memory Docker may use: see
   [Give Docker enough memory](build-odm-o.md#give-docker-enough-memory).
2. Add `--memory-saver`.
3. Leave out the full 3D model with `--skip-3dmodel`, if it is not needed.
4. Consider `--orthophoto-direct`, which makes no 2.5D mesh or textures. Its orthophoto differs from
   the usual one; see [Options added by ODM-o](build-odm-o.md#options-added-by-odm-o).

## What ODM-o does on its own

- Tasks that run side by side are run again one at a time if one of them fails.
- A mesh that still fails is built again with `--mesh-octree-depth 11`, when the 3D model is on and a
  higher depth was set.
- If drawing the orthophoto fails while the glTF export is running, it is tried again after the export.
- Photos waiting for feature detection, textures and the orthophoto take less memory than in official ODM.

## `--memory-saver`

Off by default. It is an on/off option without a value. It:

- builds the 3D and 2.5D models one after the other;
- finishes the glTF export before the next heavy step;
- limits `--mesh-octree-depth` to 11, which can lose fine detail in the 3D model.

It does not change `--pc-quality`, `--mesh-size` or the resolution. It takes longer.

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

## Tried and dropped: automatic splitting

Official ODM's `--split` still works. Choosing the split automatically, running parts side by side and
joining the 3D models were tried and removed:

- Two halves of a 204-photo site were about 1 m apart in height, because each part solves its own
  focal length.
- It was not faster: 1,518 s in two parts side by side, 1,469 s unsplit.
- It did not make the 3D model fit in 10 GB, because of the octree depth above.

Solving all cameras together and splitting only the later steps should avoid most of the height
difference. That has not been built.
