"""Which ``cvgui.exe`` is the one this server started.

The server ends CODE V processes: one that hangs, one whose start failed, one
a dead server left behind. It must never end the user's window or another
program's CODE V, and those can appear at the same moment as its own. So a
process is only taken as ours when the COM connection we hold names it:

- As soon as COM returns the object, and before StartCodeV, which can hang:
  the marshalled form of a COM proxy carries the id of the process that serves
  it. (The place of the pid in it is not documented by Microsoft; the
  documented CoDecodeProxy is refused for CODE V.)
- Once CODE V has started, its own answer to ``(PID UI)``, which has the last word.

The process named must also be new since the start began and have been
launched by COM (``-Embedding`` on its command line; a window the user opens
has none). If any of this fails, the process is not ours, and is left alone.
"""

from __future__ import annotations

import re
from typing import Any

from codev_mcp import procs

CODEV_EXE = "cvgui.exe"
_EMBEDDING = re.compile(r"[-/]Embedding\b", re.IGNORECASE)
_MSHCTX_LOCAL, _MSHLFLAGS_NORMAL = 0, 0
_IPID_AT = 48  # in a standard OBJREF: the header (24 bytes), then flags, references, OXID and OID (24)


def running() -> dict[int, int | None]:
    """Every ``cvgui.exe`` running now, with its creation time."""
    return {pid: procs.creation_time(pid) for pid in procs.pids(CODEV_EXE)}


def launched_by_com(pid: int) -> bool:
    return _EMBEDDING.search(procs.command_line(pid) or "") is not None


def of_connection(cv: Any, before: dict[int, int | None]) -> dict[int, int]:
    """The process serving ``cv``, as {pid: creation time}; empty if it cannot be shown to be ours."""
    word = _pid_word(cv)
    if word is None:
        return {}
    ours = {}
    for pid in running():
        if pid & 0xFFFF == word:  # the proxy carries only the low 16 bits
            ours.update(_if_ours(pid, before))
    return ours if len(ours) == 1 else {}


def of_session(cv: Any, before: dict[int, int | None], found: dict[int, int]) -> dict[int, int]:
    """The same for a started session, from what CODE V says; ``found`` if it does not say."""
    try:
        pid = int(float(cv.EvaluateExpression("(PID UI)")))
    except Exception:
        return found
    return found if pid in found else _if_ours(pid, before)


def _if_ours(pid: int, before: dict[int, int | None]) -> dict[int, int]:
    created = procs.creation_time(pid)
    if created is None or before.get(pid, 0) in (created, None):  # None: it ran before, but was not readable
        return {}
    return {pid: created} if procs.exe_name(pid) == CODEV_EXE and launched_by_com(pid) else {}


def _pid_word(cv: Any) -> int | None:
    """The low 16 bits of the id of the process serving a COM proxy, or None if it cannot be told."""
    try:
        import pythoncom

        stream = pythoncom.CreateStreamOnHGlobal()
        pythoncom.CoMarshalInterface(stream, pythoncom.IID_IDispatch, cv._oleobj_, _MSHCTX_LOCAL, _MSHLFLAGS_NORMAL)
        stream.Seek(0, 0)
        data = stream.Read(_IPID_AT + 16)
        stream.Seek(0, 0)
        pythoncom.CoReleaseMarshalData(stream)
    except Exception:
        return None
    standard = data[:4] == b"MEOW" and int.from_bytes(data[4:8], "little") == 1
    return int.from_bytes(data[_IPID_AT + 4:_IPID_AT + 6], "little") if standard else None
