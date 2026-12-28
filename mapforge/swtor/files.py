"""Files that something else may have open, and the locks that keep two runs apart."""
import itertools
import json
import os
import time

_count = itertools.count()


def replace(tmp, path, wait=10.0):
    """os.replace that waits: Windows refuses it for as long as an editor, a virus scanner or the interface reads the old file."""
    end = time.monotonic() + wait
    while True:
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.05)


def read_json(path, wait=2.0):
    """What a JSON file holds. Windows refuses to open it in the moment in which somebody puts a new one in its place: that is waited for."""
    end = time.monotonic() + wait
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except PermissionError:
            if time.monotonic() >= end or os.path.isdir(path):
                raise
            time.sleep(0.01)


def write_json(path, data, wait=10.0, **how):
    """The whole file or the old one, never a half: written beside it and put in its place. Each write has a file of its own beside it,
    so two at the same moment, in whatever threads and processes, do not write into each other's."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), next(_count))
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, **how)
            f.write("\n")
        replace(tmp, path, wait)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def try_lock(f):
    """Lock an open file for this process, or False when another one has it. The system gives it back when the file is closed or
    the process ends in whatever way."""
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(1 << 20)              # (far behind the text in it, which stays readable)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class Busy(Exception):
    """Somebody else has the lock."""


def hold(path, wait=0.0, first=None):
    """The lock file `path`, open, and locked against other processes and other threads until it is closed. Busy when somebody else
    still has it after `wait` seconds (None: as long as it takes). first() is called once, before the first wait."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    end = None if wait is None else time.monotonic() + wait
    f = open(path, "a+", encoding="ascii")
    try:
        while not try_lock(f):
            if end is not None and time.monotonic() >= end:
                raise Busy(path)
            if first:
                first()
                first = None
            time.sleep(0.1)
    except BaseException:
        f.close()
        raise
    return f
