"""Minimal Windows process listing, used to clean up after a failed CODE V start.

When anything between creating the CODE V COM object and a healthy session
fails (an invalid starting directory, a licence error), the COM server
(``cvgui.exe -Embedding``) and its ``codevm.exe`` can stay running and hold a
licence seat. Releasing the COM reference does not reliably end them when an
event sink is attached, so the engine notes which ``cvgui.exe`` processes
existed before the start and ends the new ones if the start fails.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _Entry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def processes() -> list[tuple[int, int, str]]:
    """(pid, parent pid, lower-case exe name) for every process."""
    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return []
    out = []
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(_Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile.lower()))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def pids(name: str) -> set[int]:
    name = name.lower()
    return {pid for pid, _, exe in processes() if exe == name}


def terminate_tree(pid: int) -> list[int]:
    """End ``pid`` and its direct children; return the pids ended."""
    k32 = ctypes.windll.kernel32
    targets = [child for child, parent, _ in processes() if parent == pid] + [pid]
    ended = []
    for target in targets:
        handle = k32.OpenProcess(PROCESS_TERMINATE, False, target)
        if handle:
            try:
                if k32.TerminateProcess(handle, 1):
                    ended.append(target)
            finally:
                k32.CloseHandle(handle)
    return ended
