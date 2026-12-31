import os
import sys
import multiprocessing

if sys.platform == "win32":
    def _add_windows_dll_dir(path):
        if path and os.path.isdir(path):
            os.add_dll_directory(os.path.abspath(path))

    _add_windows_dll_dir(os.path.join(os.path.dirname(__file__), "..", "SuperBuild", "install", "bin"))
    _conda = os.environ.get("CONDA_PREFIX")
    if _conda:
        for _sub in ("Library/bin", "bin", ""):
            _add_windows_dll_dir(os.path.join(_conda, _sub) if _sub else _conda)

# Define some needed locations
current_path = os.path.abspath(os.path.dirname(__file__))
root_path, _ = os.path.split(current_path)

superbuild_path = os.path.join(root_path, 'SuperBuild')
superbuild_bin_path = os.path.join(superbuild_path, 'install', 'bin')

# add OpenSfM to python path (avoid overriding conda-provided python packages)
python_packages_paths = [os.path.join(superbuild_path, p) for p in [
    'install/bin/opensfm',
]]
for p in python_packages_paths:
    sys.path.append(p)


# define opensfm path
opensfm_path = os.path.join(superbuild_bin_path, "opensfm")

poisson_recon_path = os.path.join(superbuild_bin_path, 'PoissonRecon')
dem2mesh_path = os.path.join(superbuild_bin_path, 'dem2mesh')
dem2points_path = os.path.join(superbuild_bin_path, 'dem2points')

# define mvstex path
mvstex_path = os.path.join(superbuild_bin_path, "texrecon")

# openmvs paths

def _cpu_has_avx():
    try:
        if sys.platform == "win32":
            import ctypes
            PF_AVX_INSTRUCTIONS_AVAILABLE = 39
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(PF_AVX_INSTRUCTIONS_AVAILABLE))
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("flags"):
                    return "avx" in line.split()
    except (OSError, AttributeError):
        pass
    return False

def _densify_cpu_path():
    # The AVX version is only built for x86-64, and never uses the GPU
    path = os.path.join(superbuild_bin_path, "DensifyPointCloud")
    avx_path = path + "_avx"
    if os.path.isfile(avx_path + (".exe" if sys.platform == "win32" else "")) and _cpu_has_avx():
        return avx_path
    return path

def _is_gpu_build():
    lib = "odm_gpu_visibility.dll" if sys.platform == "win32" else "libodm_gpu_visibility.so"
    return any(os.path.isfile(os.path.join(superbuild_path, 'install', d, lib)) for d in ("bin", "lib"))

omvs_densify_cpu_path = _densify_cpu_path()
# Used when the GPU is on
omvs_densify_path = os.path.join(superbuild_bin_path, "DensifyPointCloud") if _is_gpu_build() else omvs_densify_cpu_path
omvs_reconstructmesh_path = os.path.join(superbuild_bin_path, "ReconstructMesh")

fpcfilter_path = os.path.join(superbuild_bin_path, "FPCFilter")

odm_orthophoto_path = os.path.join(superbuild_bin_path, "odm_orthophoto")
direct_orthophoto_path = os.path.join(superbuild_bin_path, "direct_orthophoto")
settings_path = os.path.join(root_path, 'settings.yaml')

# Define supported image extensions
supported_extensions = {'.jpg','.jpeg','.png', '.tif', '.tiff', '.bmp', '.raw', '.dng', '.nef', '.jxl'}
supported_video_extensions = {'.mp4', '.mov', '.lrv', '.ts'}

# Define the number of cores
num_cores = multiprocessing.cpu_count()


# Print python paths if invoked as a script
if __name__ == "__main__":
    print("export PYTHONPATH=" + os.pathsep.join(python_packages_paths))
