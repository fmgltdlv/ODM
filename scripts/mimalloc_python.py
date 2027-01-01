#!/usr/bin/env python3
"""
Make python_mimalloc.exe, a copy of an environment's Python that loads mimalloc
when it starts (see opendm/mimalloc.py).

    mimalloc_python.py <environment folder> <folder with mimalloc and minject>
"""
import os
import shutil
import subprocess
import sys


def main(env_dir, mimalloc_dir):
    for name in ('mimalloc.dll', 'mimalloc-redirect.dll'):
        shutil.copy(os.path.join(mimalloc_dir, name), env_dir)

    hooked = os.path.join(env_dir, 'python_mimalloc.exe')
    shutil.copy(os.path.join(env_dir, 'python.exe'), hooked)
    subprocess.run([os.path.join(mimalloc_dir, 'minject.exe'), '--inplace', '--force', hooked], check=True)

    leftover = hooked[:-4] + '-mi.exe'
    if os.path.isfile(leftover):
        os.remove(leftover)

    # mimalloc says so when it has really taken over
    check = subprocess.run([hooked, '-c', ''], env=dict(os.environ, MIMALLOC_VERBOSE='1'),
                           capture_output=True, text=True)
    if check.returncode != 0 or 'malloc is redirected' not in check.stderr:
        os.remove(hooked)
        sys.exit('mimalloc did not take over in %s:\n%s' % (hooked, check.stderr))
    print('Made %s' % hooked)


if __name__ == '__main__':
    main(*sys.argv[1:])
