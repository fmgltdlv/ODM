# mimalloc for finding features on Windows (see opendm/mimalloc.py): the
# conda-forge package, and Microsoft's tool that makes a program load it.
set(MI_DIR ${SB_DOWNLOAD_DIR}/mimalloc)

file(DOWNLOAD
    https://conda.anaconda.org/conda-forge/win-64/mimalloc-3.7.3-h6af0161_0.conda
    ${MI_DIR}/mimalloc.conda
    EXPECTED_HASH SHA256=96f97494c27c85df398ac82d243cb55a315609f6dbdfa5ab152e7d18b59a484a)
file(DOWNLOAD
    https://raw.githubusercontent.com/microsoft/mimalloc/1d78531a64e76ebb672d777edcbdce9bf819d93b/bin/minject.exe
    ${MI_DIR}/minject.exe
    EXPECTED_HASH SHA256=951882964a3660d83cce7211888fed7f955ba7a44b81bf7b6482ec0ec9fb6672)

file(ARCHIVE_EXTRACT INPUT ${MI_DIR}/mimalloc.conda DESTINATION ${MI_DIR}/conda)
file(GLOB MI_PACKAGE ${MI_DIR}/conda/pkg-*.tar.zst)
file(ARCHIVE_EXTRACT INPUT ${MI_PACKAGE} DESTINATION ${MI_DIR}/pkg)

file(COPY
    ${MI_DIR}/pkg/Library/bin/mimalloc.dll
    ${MI_DIR}/pkg/Library/bin/mimalloc-redirect.dll
    ${MI_DIR}/minject.exe
    DESTINATION ${SB_INSTALL_DIR}/bin/mimalloc)

# The environment ODM is built in, for running it from here. The installer gets
# the same in its own environment (scripts/dist.py).
execute_process(
    COMMAND $ENV{CONDA_PREFIX}/python.exe ${SB_ROOT_DIR}/../scripts/mimalloc_python.py
            $ENV{CONDA_PREFIX} ${SB_INSTALL_DIR}/bin/mimalloc
    COMMAND_ERROR_IS_FATAL ANY)
