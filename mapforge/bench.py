"""Coordinate MapForge workers while keeping the shared, line-based bench.lock protocol."""
import os
import time
import uuid
from contextlib import contextmanager


@contextmanager
def _locked(path):
    # Serialize only the check/append and read/remove operations. Other tools
    # still need to read our line throughout a long build or game test.
    with open(path, "a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        yield f  # closing the file releases the OS lock, including on exceptions


def release(path, mine):
    """Preserve every other owner's line, including its original encoding and newline."""
    with _locked(path) as f:
        lines = f.readlines()
        own = mine.encode("utf-8")
        keep = [line for line in lines if line.rstrip(b"\r\n") != own]
        if len(keep) != len(lines):
            f.seek(0)
            f.truncate()
            f.writelines(keep)


def try_claim(path, tag, description, settle, before=None):
    """Return a unique claim or None if another session owns the bench. before(line) is called ahead of writing the line, so that
    a caller that is ended during `settle` has left a note of it."""
    mine = "%s: %s [%s]" % (tag, description, uuid.uuid4().hex)
    mine = " ".join(mine.splitlines())
    with _locked(path) as f:
        if f.read().strip():
            return None
        if before:
            before(mine)
        f.write((mine + "\n").encode("utf-8"))

    # Other tools may append without using OS locks. Check for a collision
    # after their usual grace period, even when they use our exact same tag.
    acquired = False
    try:
        time.sleep(settle)
        with _locked(path) as f:
            acquired = [line.rstrip(b"\r\n") for line in f if line.strip()] == [mine.encode("utf-8")]
        return mine if acquired else None
    finally:
        if not acquired:
            release(path, mine)
