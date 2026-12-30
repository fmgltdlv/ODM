# Plan: processing on computers with little memory

Status: **planned, nothing here is built yet.**

The goal is for a dataset to finish on a computer with limited RAM, even if it
takes longer, instead of failing halfway through. Three features work together:

1. **Memory saver**: do the same work, with less of it in memory at a time.
2. **Tiles with shared cameras**: solve the cameras once, then do the heavy steps in tiles.
3. **Automatic split-merge**: when that is still not enough, process the dataset in parts.

## Where the memory goes today

One run on Windows with 16 threads: 204 photos of 20.9 megapixels, `--pc-quality medium`,
`--mesh-size 400000`, on a computer with 256 GB of RAM.

| Stage | Peak RAM |
|---|---|
| opensfm | 19.9 GB |
| odm_meshing | 9.2 GB |
| mvs_texturing | 5.8 GB |
| odm_orthophoto | 4.2 GB |
| openmvs | 3.6 GB |
| odm_filterpoints | 0.7 GB |

The opensfm peak is at the start of feature extraction, and it goes down as the photos are
processed. OpenSfM reads photos ahead into a queue of up to 200, sized to the free RAM
(`run_features_processing()` in `features_processing.py`). So on a computer with less RAM
this peak should already be lower, and part of it is probably not needed at all. After
feature extraction, opensfm stayed below 5 GB.

These numbers come from a single dataset. More are needed before relying on them (step 1).

## What already exists

- OpenSfM sizes its feature queue and processes, and its undistortion processes, to the
  free RAM. It also has `mem_ceiling` and `mem_ratio` settings, which ODM does not set.
- When OpenMVS runs out of memory, ODM tries again with tiling. When only its point
  filter does, the visibility checks are skipped.
- Tasks that run next to each other are run again on their own if one of them fails.
- `--split` processes a dataset in parts, but the user has to choose the size.

What is missing is deciding *before* a stage starts, instead of after it fails.

## Feature 1: memory saver

Proposed option: `--memory-saver auto|on|off`, with `auto` as the default. `auto` only
changes something when the estimate does not fit in the available RAM, so that computers
with enough memory keep their speed.

| Stage | What to do | Expected cost |
|---|---|---|
| Feature extraction | Queue only a few photos per process, not up to 200 | Probably small |
| Feature extraction, matching | Fewer processes | Slower |
| Early features during upload | Off, or a single process | Slower start |
| Tasks run side by side | Run them one after the other | Slower |
| openmvs | Fewer threads, and tiling from the start | Slower |
| odm_meshing | Fewer blocks at the same time in `dem2mesh`, smaller tiles | Slower |
| mvs_texturing | Fewer photos at the same time | Slower |
| odm_orthophoto | Smaller GDAL cache | Probably small |

Rules:

- It never lowers quality by itself. Resolution, `--pc-quality` and `--mesh-size` stay as
  the user set them. If a job can only fit with lower quality, say so and let them choose.
- The log says what was changed, and why.
- In Docker, the limit of the container counts, not the RAM of the computer.

## Feature 2: tiles with shared cameras

Split-merge solves the cameras of each part separately, so each part can settle at a
slightly different height. That is probably why the halves did not line up in our test.
Instead, solve the cameras once for the whole dataset, and only do the later steps in
tiles. All tiles then use the same camera positions, and memory should depend mostly on the
size of a tile, not on the size of the dataset.

| Step | Needs everything at once? | What to do |
|---|---|---|
| Solving the cameras | Yes, each photo depends on its neighbors across the whole site | Keep it whole. It works on matched points, not on photos: opensfm stayed below 5 GB after feature extraction with 204 photos |
| Depth maps | No, a photo only needs its neighbors | Already done per photo |
| Merging the depth maps | No, only nearby photos see the same points | Tiles with overlap. OpenMVS already has a tiling mode, which ODM only uses after running out of memory |
| Meshing | No, but the surface is fitted, and simplified, as a whole | Tiles with overlap, cut in the middle of it. `--orthophoto-direct` does not need this step |
| Texturing | Partly, the colors are evened out between all photos | To look into. `--orthophoto-direct` does not need this step |
| DEMs, orthophoto | No | Mostly done in tiles already |

- The size of the tiles comes from the estimate (step 3 below), and they are processed one
  at a time.
- Start with `--orthophoto-direct`: it skips the two steps that are hardest to tile.
- Risk: visible seams. Points, heights and colors have to match where tiles meet. Compare
  with a run without tiles, along the seams and elsewhere.
- Limit: the memory for solving the cameras still grows with the number of photos. Step 1
  has to show from how many photos on that matters.

## Feature 3: automatic split-merge

Used when the job would not fit even with the memory saver and tiles, most likely because
there are too many photos to solve the cameras at once.

- The split happens right after the photos are loaded, so the need has to be estimated from
  the number of photos, their size and the options. It cannot start halfway through a job.
- The size of the parts comes from the same estimate, with a margin.
- Parts are processed one at a time, as the point is to save memory.

**Blocker:** in our test, the two halves of a dataset did not line up in height where they
met. That has to be fixed first. Until then, only suggest `--split` in the log, and never
turn it on without the user asking for it.

## Order of work

1. **Measure.** Record the peak RAM of each stage with 50, 200, 500 and 1000 photos, with
   different photo sizes and thread counts. Limit the memory of a Docker container to 8, 16
   and 32 GB to find out what fails first.
2. **Shorten the feature queue.** It could help everyone, so test it on its own. Keep it for
   all computers if the speed does not change.
3. **Estimate.** Write one function that predicts the peak of each stage from the number of
   photos, their size, the threads and the options. Test it against the measurements.
4. **Memory saver.** Add the option, one stage at a time.
5. **Tiles with shared cameras**, first for the point cloud with `--orthophoto-direct`, then
   for meshing.
6. **Fix the height difference** between submodels.
7. **Automatic split-merge.**

## When it is done

- 200 photos of 20 megapixels finish on a computer with 16 GB of RAM. 8 GB is a goal to
  look into once there are measurements.
- With the same dataset, the memory saver gives an orthophoto as close to the normal one as
  two normal runs are to each other.
- Tiles do not leave visible seams, and heights where they meet differ no more than between
  two normal runs.
- With enough RAM, nothing gets slower.

## Packaging it for limited hardware

The memory saver could also ship as its own Windows program. Two ways to do it:

- **One installer for everybody**, where `auto` picks what fits. One build to test and update.
- **A separate "lite" installer**: the same code with `--memory-saver on` and fewer threads as
  its defaults. The installer currently ships the GPU environment, so a CPU-only one should
  also make the download smaller.

Starting with one installer is simpler. A lite one can be added later without changing the
code, only `settings.yaml` and `innosetup.iss`.

To check for either of them:

- `innosetup.iss` copies only some of the files in `scripts`. Add new ones to it.
- The programs built with AVX need the SSE version next to them, as older computers are
  the ones more likely to have little memory.
- Test on a real computer with 8 or 16 GB, and not only with a memory limit.
