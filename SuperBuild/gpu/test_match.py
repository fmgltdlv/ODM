"""Check the GPU matcher against exact matching in NumPy.

    python test_match.py <odm_gpu_match library> [features.npz features.npz]
"""
import ctypes
import sys
import time

import numpy as np


def one_way(query, train, ratio):
    d = (query ** 2).sum(1)[:, None] + (train ** 2).sum(1) - 2 * query @ train.T
    two = np.argpartition(d, 1, axis=1)[:, :2]
    v = np.take_along_axis(d, two, 1)
    nearest = np.take_along_axis(two, v.argmin(1)[:, None], 1)[:, 0]
    good = v.min(1) < ratio ** 2 * v.max(1)
    return {q: nearest[q] for q in np.flatnonzero(good)}


def exact(d1, d2, ratio):
    a, b = one_way(d1, d2, ratio), one_way(d2, d1, ratio)
    return {(i, int(j)) for i, j in a.items() if b.get(int(j)) == i}


def main():
    lib = ctypes.CDLL(sys.argv[1])
    lib.odm_gpu_match_error.restype = ctypes.c_char_p
    floats = ctypes.POINTER(ctypes.c_float)
    lib.odm_gpu_match.argtypes = [floats, ctypes.c_int, floats, ctypes.c_int,
                                  ctypes.c_float, ctypes.c_int, ctypes.c_int,
                                  ctypes.POINTER(ctypes.c_int)]

    if len(sys.argv) > 3:
        sets = [tuple(np.load(p)["descriptors"].astype(np.float32) for p in sys.argv[2:4])]
    else:
        rng = np.random.default_rng(1)
        sets = []
        # sizes that are not multiples of the kernel's blocks, and over one batch
        for n1, n2 in [(2, 2), (33, 31), (1000, 1337), (9001, 8000)]:
            d1 = rng.random((n1, 128), dtype=np.float32)
            d2 = rng.random((n2, 128), dtype=np.float32)
            same = min(n1, n2) // 2
            d2[:same] = d1[:same] + rng.normal(0, 0.05, (same, 128)).astype(np.float32)
            d1 /= np.linalg.norm(d1, axis=1)[:, None]
            d2 /= np.linalg.norm(d2, axis=1)[:, None]
            sets.append((d1, d2))

    failed = 0
    for d1, d2 in sets:
        pairs = np.empty((max(len(d1), len(d2)), 2), np.int32)
        t = time.time()
        n = lib.odm_gpu_match(d1.ctypes.data_as(floats), len(d1), d2.ctypes.data_as(floats), len(d2),
                              0.85, 1, 0, pairs.ctypes.data_as(ctypes.POINTER(ctypes.c_int)))
        elapsed = time.time() - t
        # again, without the first call's allocations
        t = time.time()
        for _ in range(5):
            lib.odm_gpu_match(d1.ctypes.data_as(floats), len(d1), d2.ctypes.data_as(floats), len(d2),
                              0.85, 1, 0, pairs.ctypes.data_as(ctypes.POINTER(ctypes.c_int)))
        elapsed = (time.time() - t) / 5
        if n < 0:
            sys.exit("GPU error: " + lib.odm_gpu_match_error().decode())
        got = {(int(i), int(j)) for i, j in pairs[:n]}
        want = exact(d1, d2, 0.85)
        # rounding can flip a pair that sits exactly on the ratio threshold
        different = len(got ^ want)
        ok = different <= max(1, len(want) // 1000)
        failed += not ok
        print("%6d x %6d: %6d matches, %d differ, %.0f ms %s" %
              (len(d1), len(d2), n, different, elapsed * 1000, "ok" if ok else "FAILED"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
