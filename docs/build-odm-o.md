# Building and running ODM-o

ODM-o is built from source on the `ortho-speedups` branch. No programs or images are stored in the
repository. Most people should use Docker; the Windows build is for running without it.

## Get the code

Windows must not convert line endings, or the build and the Linux scripts break.

```powershell
git clone -c core.autocrlf=false -b ortho-speedups https://github.com/fmgltdlv/ODM.git odm-o
cd odm-o
```

## Docker (recommended)

Needs Docker Desktop on Windows, or Docker on Linux. An NVIDIA card is optional: the same image works
with and without one. To use a card, its driver must support CUDA 12, and Docker Desktop must use the
WSL2 backend (Settings > General). With the Hyper-V backend, Docker cannot reach the card and ODM-o runs
on the processor; you also have to [share your folders](#with-hyper-v-share-your-folders-first). On Linux,
using a card needs the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

```powershell
docker build -f gpu.Dockerfile -t odm-o .
```

This compiles everything from source, so it needs a lot of memory. It took 22 minutes on a 12-thread PC
and 27 to 29 minutes on a 4-thread one. If it stops for lack of memory, compile fewer files at a time by adding `--build-arg CMAKE_BUILD_PARALLEL_LEVEL=3`.

Without an NVIDIA card, leave out `--gpus all` below. `Dockerfile` builds an image without any card
support; most people do not need it.

### Give Docker enough memory

WSL2 takes only half of the PC's memory by default. A 729-photo job used about 21 GB of memory on
Windows (whole computer). To set the limit, create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=20GB
```

Then run `wsl --shutdown` and start Docker Desktop again. With the Hyper-V backend, set the memory in
Docker Desktop instead: Settings > Resources.

### With Hyper-V, share your folders first

With the Hyper-V backend, Docker can only open Windows folders that are shared with it. The first time a
command uses a new folder, Docker Desktop asks whether to share it, and the command waits without any
message until that is answered. To avoid this, add the folders in Settings > Resources > File sharing
before starting: the photos, the results folder, and this repository (WebODM needs it). WSL2 does not
need this.

### When a job runs out of memory

Try these in order:

1. Give Docker more memory, as above.
2. Add `--memory-saver`. It takes longer, and can lose fine detail in the full 3D model.
3. Add `--skip-3dmodel`, if you do not need the full 3D model.
4. Consider `--orthophoto-direct`. It makes no 2.5D mesh or textures, but its orthophoto differs from
   the usual one; see [Options added by ODM-o](#options-added-by-odm-o).

### Keep projects inside Docker

Reading and writing a Windows folder from Docker is slow (a 204-photo job took 970 s that way and
845 s from Docker's own storage). Copy the photos into a Docker volume, run there, copy the results out.
Replace `C:\photos\site1` with the folder of photos and `C:\results` with where the results go.

```powershell
docker volume create odm-data
```

```powershell
docker run --rm -v "C:\photos\site1:/src:ro" -v odm-data:/datasets --entrypoint bash odm-o -c "mkdir -p /datasets/site1/images && cp /src/* /datasets/site1/images/"
```

```powershell
docker run --rm --gpus all -v odm-data:/datasets odm-o --project-path /datasets site1
```

```powershell
docker run --rm -v odm-data:/datasets -v "C:\results:/out" --entrypoint bash odm-o -c "cp -r /datasets/site1 /out/"
```

Delete the volume when the results are safe: `docker volume rm odm-data`.

### Options used in the speed tests

The tests used drone photos with RTK positions. These options go after `site1`, on the same line:

```
--sfm-algorithm triangulation --gps-accuracy 0.05 --feature-type sift --feature-quality high --min-num-features 13000 --matcher-type flann --matcher-neighbors 8 --pc-quality medium --skip-3dmodel --mesh-size 400000 --mesh-octree-depth 12 --crop 3 --orthophoto-resolution 1.12 --orthophoto-compression DEFLATE --gltf --tiles --build-overviews --cog --max-concurrency 4
```

- Without RTK positions, leave out `--sfm-algorithm triangulation --gps-accuracy 0.05`.
- `--skip-3dmodel` leaves out the full 3D model. Remove it if you need one.
- `--feature-type sift` is what lets feature detection use the card.
- Set `--max-concurrency` to the number of processor cores.
- The tests also limited the map to an outline of the site, with `--boundary`.

### Options added by ODM-o

The [official list of options](https://docs.opendronemap.org/arguments/) also applies, but does not
have these. `docker run --rm odm-o --help` shows all of them in full.

| Option | What it does |
|---|---|
| `--best-resolution` | Makes the orthophoto at the best resolution the photos support |
| `--orthophoto-direct` | Draws the orthophoto without a 2.5D mesh and textures: faster, but moving objects are kept more often, and there is no 2.5D model |
| `--orthophoto-direct-agreement` | With `--orthophoto-direct`: how much of what moved during the flight is removed |
| `--orthophoto-direct-whole-objects` | With `--orthophoto-direct`: shows vehicles either whole or not at all |
| `--pc-depth-tries` | Fewer tries are faster but noisier. Processor only |
| `--pc-depth-maps-cover` | Computes fewer depth maps: much faster with high overlap, but heights are less accurate. Not for precise measurements. Processor only |
| `--skip-pointcloud-export` | Does not save the full point cloud |
| `--memory-saver` | Uses less memory and takes longer. Tests: [memory saver notes](memory-saver-notes.md) |

`scripts/early_features.py` is a separate program that
[starts while photos are uploading](../README.md#start-while-photos-are-uploading).

## The ODM-o app (Windows)

A small window for people who would rather not type commands: drop photos in, press Start, and the
maps appear in the project folder. It needs Docker Desktop and the `odm-o` image built above.

Double-click `tools\odm-o-app\ODM-o.cmd`.

- Drop photos or a folder of photos onto the window. A `.geojson` dropped with them is used as the
  boundary, and a `gcp_list.txt` as ground control.
- Each project is a folder holding `images` and `results`. Set where projects are stored under
  Settings.
- Processing uses temporary Docker storage, so it is not slowed by reading a Windows folder.
- One project runs at a time. Closing the window does not stop it; open the app again to collect the
  results.
- Settings start with the options used in the speed tests. Untick "RTK drone" for photos without RTK
  positions.

## WebODM with ODM-o

[WebODM](https://github.com/OpenDroneMap/WebODM) is OpenDroneMap's browser interface: upload photos,
watch progress, view and download the maps. Use it when several people share one computer for
processing. The files in `tools/webodm` start it with ODM-o doing the work, through
[NodeODM](https://github.com/OpenDroneMap/NodeODM). It needs Docker and the `odm-o` image built above.

From the code folder, go to the WebODM files:

```powershell
cd tools/webodm
```

Create the settings file, once. Keep it private and do not add it to the repository:

```powershell
"WO_SECRET_KEY=$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))" | Out-File -Encoding ascii .env
```

Start it. The first start downloads about 3 GB:

```powershell
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

Without an NVIDIA card, leave out `-f docker-compose.gpu.yml`.

Open http://localhost:8000 and create the administrator account. When adding photos, pick the
**ODM-o** node. The preset **ODM-o fast map (RTK)** holds the speed test options; it is for photos with
RTK positions.

- **Other computers:** only this computer can open WebODM at first. Create the administrator account,
  then add `WO_BIND=0.0.0.0` and `WO_HOST=` with this computer's name or address to `.env`, and run
  the start command again. The connection is not encrypted, so use it on a trusted network only.
- **Stop:** `docker compose down`. Projects are kept. Adding `-v` deletes every project and account.
- **After rebuilding `odm-o`:** run the start command again so that the node uses the new image.
- **Storage:** projects stay inside Docker's own storage. NodeODM removes its copy of a job after two days.

## Windows build, without Docker

Needs:

- Visual Studio 2022 or Build Tools with "Desktop development with C++" and a Windows SDK
- [pixi](https://pixi.sh) and git
- a short folder path for the code, such as `C:\odm-o`

From the code folder:

```powershell
$env:CONDA_OVERRIDE_CUDA = "12.0"
```

```powershell
pixi install -e gpu --frozen
```

```powershell
pixi run -e gpu --frozen build
```

`CONDA_OVERRIDE_CUDA` lets the build run on a PC without an NVIDIA card. If the NVIDIA CUDA
Toolkit is installed on the PC, remove its folders from `PATH` and unset `CUDA_PATH*` first.

Run a project from the code folder:

```powershell
pixi run -e gpu --frozen python run.py --project-path C:\datasets site1
```

Programs such as QGIS put their own map libraries on `PATH`, which can stop ODM from starting
("DLL load failed"). Run from a window with a plain Windows `PATH` if that happens.

### Making an installer (.exe)

```powershell
pixi install -e gpu-prod --frozen
```

```powershell
pixi run -e gpu --frozen dist
```

The installer is written to `dist\` as `ODM-o_Setup_<version>.exe`. It installs to `C:\ODM-o` with its
own name and app ID, so it sits beside an official ODM installation without replacing it.

## If something goes wrong

| What you see | Likely cause and fix |
|---|---|
| `bad interpreter` or `\r: command not found` when building or starting the image | Line endings were converted when cloning. Clone again with `-c core.autocrlf=false` |
| The image build is killed or runs out of memory | Add `--build-arg CMAKE_BUILD_PARALLEL_LEVEL=3` |
| A Docker error about the `nvidia` driver or `--gpus` | Docker cannot reach a card. Leave out `--gpus all`, or `-f docker-compose.gpu.yml` for WebODM |
| With Hyper-V, a command using `-v` or `docker compose` hangs without a message | Docker is waiting for a folder to be shared. See [With Hyper-V, share your folders first](#with-hyper-v-share-your-folders-first) |
| A job stops with exit code 137 or `Killed` | See [When a job runs out of memory](#when-a-job-runs-out-of-memory) |
| The card is not used | Check `docker run --rm --gpus all --entrypoint nvidia-smi odm-o`. Feature detection also needs `--feature-type sift`. `--no-gpu` turns the card off |
| The app or WebODM cannot find the image | It has to be named `odm-o` |
| `DLL load failed` in the Windows build | Another program's libraries are on `PATH`. Use a plain Windows `PATH` |
