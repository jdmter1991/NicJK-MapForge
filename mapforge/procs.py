"""Windows processes: list (with parents and image paths), process trees, suspend / resume / end.

Suspending is what pausing a step does: the whole process tree of the step (or wow.export's own processes during an
export) is frozen with NtSuspendProcess and later thawed with NtResumeProcess, so a long export can be held while a
recording runs and continue where it was."""
import ctypes
import os
import subprocess
from ctypes import wintypes

IS_WIN = os.name == "nt"

if IS_WIN:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    TH32CS_SNAPPROCESS = 0x2
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_SUSPEND_RESUME = 0x0800
    PROCESS_TERMINATE = 0x0001

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]


def processes():
    """[(pid, parent pid, exe name)]"""
    if not IS_WIN:
        return []
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    out = []
    e = PROCESSENTRY32W()
    e.dwSize = ctypes.sizeof(e)
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        out.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile))
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out


def image_path(pid):
    if not IS_WIN:
        return ""
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    n = wintypes.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else ""


def start_time(pid):
    """When the process started (Unix time), or None."""
    if not IS_WIN:
        return None
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    c, e, k, u = (wintypes.FILETIME() for _ in range(4))
    ok = k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    k32.CloseHandle(h)
    if not ok:
        return None
    ft = (c.dwHighDateTime << 32) | c.dwLowDateTime
    return ft / 1e7 - 11644473600.0


def tree(pid):
    """pid and all its descendants."""
    procs = processes()
    kids = {}
    for p, pp, _ in procs:
        kids.setdefault(pp, []).append(p)
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        if p in out:
            continue
        out.append(p)
        todo.extend(k for k in kids.get(p, []) if k != p)
    return out


def by_image(path):
    """pids whose executable is this file (case-insensitive full path)."""
    want = os.path.normcase(os.path.abspath(path))
    return [p for p, _, name in processes() if name.lower() == os.path.basename(want).lower()
            and os.path.normcase(image_path(p)) == want]


def by_name_prefix(prefix):
    return [(p, name) for p, _, name in processes() if name.lower().startswith(prefix.lower())]


def _each(pids, access, fn):
    n = 0
    for p in pids:
        h = k32.OpenProcess(access, False, p) if IS_WIN else None
        if not h:
            continue
        if fn(h) == 0:
            n += 1
        k32.CloseHandle(h)
    return n


def suspend(pids):
    return _each(pids, PROCESS_SUSPEND_RESUME, ntdll.NtSuspendProcess) if IS_WIN else 0


def resume(pids):
    return _each(pids, PROCESS_SUSPEND_RESUME, ntdll.NtResumeProcess) if IS_WIN else 0


def kill_tree(pid):
    if IS_WIN:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def kill(pids):
    return _each(pids, PROCESS_TERMINATE, lambda h: 0 if k32.TerminateProcess(h, 1) else 1) if IS_WIN else 0


def keep_awake(on):
    """While on, Windows does not go to sleep (the display may still turn off)."""
    if IS_WIN:
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        k32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))


def sleep_computer():
    """Put the computer to sleep (not hibernate)."""
    if IS_WIN:
        ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)
