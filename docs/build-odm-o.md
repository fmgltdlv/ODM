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

Needs Docker Desktop with the WSL2 backend. An NVIDIA card is optional; the GPU image needs a
CUDA 12 capable driver.

```powershell
docker build -f gpu.Dockerfile -t odm-o .
```

Without an NVIDIA card, build `-f Dockerfile` instead and leave out `--gpus all` below.

### Give Docker enough memory

WSL2 takes only half of the PC's memory by default. A 729-photo job used about 21 GB of memory on
Windows (whole computer). To set the limit, create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=20GB
```

Then run `wsl --shutdown` and start Docker Desktop again.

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

The tests used drone photos with RTK positions. These options go after `site1`:

```
--sfm-algorithm triangulation --gps-accuracy 0.05 --feature-type sift --feature-quality high
--min-num-features 13000 --matcher-neighbors 8 --pc-quality medium --orthophoto-resolution 1.12
--tiles --max-concurrency 4
```

`--feature-type sift` is what lets feature detection use the card. Set `--max-concurrency` to the
number of processor cores.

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
