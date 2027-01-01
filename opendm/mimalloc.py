"""
A faster memory manager for finding features on Windows.

The Linux builds run OpenSfM with tcmalloc. Windows' own memory manager keeps
giving memory back to the system and asking for it again, which makes finding
features slower. Running it with mimalloc, told to keep the memory it frees,
took 16% (77 photos, 5 processes) to 28% (204 photos, 12 processes) off that
step. It also holds more memory, about 0.4 GB for each process.

The build makes python_mimalloc.exe (scripts/mimalloc_python.py).
"""
import os
import sys

import yaml
from vmem import virtual_memory

from opendm import log

ENV = {'MIMALLOC_PURGE_DELAY': '-1'}
MEMORY_PER_PROCESS = 1.7 * 1024 ** 3


def python_for_features(project_path):
    """
    The Python to find features with, or None to use the usual one.

    It is not used on a computer where the extra memory it holds could make
    the step run out of memory, or when features are found on the graphics card.
    """
    if sys.platform != 'win32':
        return None

    try:
        with open(os.path.join(project_path, 'config.yaml'), 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f) or {}
        if config.get('feature_type') == 'SIFT_GPU':
            return None
        if virtual_memory().available < int(config.get('processes', 1)) * MEMORY_PER_PROCESS:
            return None
        hooked = os.path.join(os.path.dirname(sys.executable), 'python_mimalloc.exe')
        return hooked if os.path.isfile(hooked) else None
    except Exception as e:
        log.ODM_WARNING("Cannot use mimalloc: %s" % str(e))
        return None
