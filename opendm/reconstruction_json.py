"""
Load OpenSfM's reconstruction.json without parsing the same file over and over
"""
import json
import os

_kept = None  # (signature, content) of the last file kept in memory


def signature(path):
    """
    :return a value that stays the same when a file is moved, but not when it's changed
    """
    s = os.stat(path)
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def load(path, keep=False):
    """
    :param path path to a reconstruction.json
    :param keep keep the content in memory for the next calls, until clear() is called
    :return the content of the file. It's shared, so it must not be modified.
    """
    file_signature = signature(path)
    if _kept is not None and _kept[0] == file_signature:
        return _kept[1]

    with open(path, encoding='utf-8') as f:
        content = json.load(f)
    if keep:
        store(path, content)
    return content


def store(path, content):
    """
    Keep the content of a file that was just written
    """
    global _kept
    _kept = (signature(path), content)


def clear():
    global _kept
    _kept = None
