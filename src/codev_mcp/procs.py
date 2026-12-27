"""Minimal Windows process listing, used to clean up after a failed CODE V start.

When anything between creating the CODE V COM object and a healthy session
fails (an invalid starting directory, a licence error), the COM server
(``cvgui.exe -Embedding``) and its ``codevm.exe`` can stay running and hold a
licence seat. Releasing the COM reference does not reliably end them when an
event sink is attached, so the engine works out which ``cvgui.exe`` it started
(ownership.py) and ends that one if the start fails.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_COMMAND_LINE_INFORMATION = 60  # for NtQueryInformationProcess, since Windows 8.1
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


def terminate_tree(pid: int, created: int) -> list[int]:
    """End the process ``pid`` that started at ``created``, and its direct children; return the pids ended.

    Process ids are reused, so nothing is ended if ``pid`` is another process
    by now, and one older than its supposed parent is not its child. If ``pid``
    has ended by itself, a ``codevm.exe`` it left behind still is.
    """
    k32 = ctypes.windll.kernel32
    access = PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
    parent = k32.OpenProcess(access, False, pid)
    ended = []
    try:  # an open handle keeps the id from being reused
        now = _created(parent) if parent else None
        if now not in (created, None):
            return []
        for child in [p for p, of, exe in processes() if of == pid and p != pid and (now or exe == "codevm.exe")]:
            handle = k32.OpenProcess(access, False, child)
            if handle:
                try:
                    if (_created(handle) or 0) >= created and k32.TerminateProcess(handle, 1):
                        ended.append(child)
                finally:
                    k32.CloseHandle(handle)
        if now and k32.TerminateProcess(parent, 1):
            ended.append(pid)
    finally:
        if parent:
            k32.CloseHandle(parent)
    return ended


def creation_time(pid: int) -> int | None:
    """When ``pid`` started (FILETIME ticks), or None if it is not running or cannot be read.

    Process ids are reused, so a pid is only "the same process" if its
    creation time also matches. A process that has exited is not running even
    while another process still holds a handle to it (CODE V's COM server holds
    one to its client), so a set exit time also gives None.
    """
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        return _created(handle)
    finally:
        k32.CloseHandle(handle)


def _created(handle: int) -> int | None:
    created, exited, kernel, user = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
    if not ctypes.windll.kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                                  ctypes.byref(kernel), ctypes.byref(user)):
        return None
    if exited.dwHighDateTime or exited.dwLowDateTime:
        return None
    return (created.dwHighDateTime << 32) | created.dwLowDateTime


class _UnicodeString(ctypes.Structure):
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", ctypes.c_void_p)]


def command_line(pid: int) -> str | None:
    """The command line ``pid`` was started with, or None if it cannot be read."""
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        def query(buffer, size):
            return ctypes.windll.ntdll.NtQueryInformationProcess(
                wt.HANDLE(handle), PROCESS_COMMAND_LINE_INFORMATION, buffer, wt.ULONG(size), ctypes.byref(needed))

        needed = wt.ULONG(0)
        query(None, 0)
        if needed.value < ctypes.sizeof(_UnicodeString):
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if query(buffer, len(buffer)) != 0:
            return None
        text = _UnicodeString.from_buffer(buffer)
        return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
    finally:
        k32.CloseHandle(handle)


def exe_name(pid: int) -> str | None:
    """Lower-case executable name of ``pid``, or None if it is not running."""
    return next((exe for p, _, exe in processes() if p == pid), None)
