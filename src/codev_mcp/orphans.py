"""A ledger of the CODE V sessions this server started, to free seats a dead server left behind.

A background session's CODE V (``cvgui.exe -Embedding`` and its ``codevm.exe``)
is started by COM, outside the server's process tree. If the server is ended
before it can stop CODE V (a crash, or a client that kills it at once), CODE V
keeps running and keeps the licence seat. Measured with
``scripts/disconnect_test.py``: a clean disconnect, and Claude Code's 300 ms
kill on Windows, release the seat; an instant kill does not.

So each server writes ``<data folder>\\sessions\\<server pid>.json`` when it
starts CODE V, naming its own process and the CODE V processes, each with its
creation time (process ids are reused), and deletes it when it stops CODE V.
It names only a process shown to be its own (ownership.py), and says so
(``proven``). On its next start, a server ends the CODE V processes of any such
entry whose server is gone, then deletes the entry. Entries of servers still
running are left alone, so two clients can each run a server.

Versions up to 0.5.0 named every CODE V that appeared while they started one,
which could be the user's window. Their entries have no ``proven``, so nothing
in them is ended; they stay, for ``diagnose`` to report, until those processes
are gone.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from codev_mcp import procs, settings
from codev_mcp.logs import LOGGER
from codev_mcp.ownership import CODEV_EXE


def ledger_dir() -> Path:
    return settings.data_dir() / "sessions"


def _entry_path(server_pid: int) -> Path:
    return ledger_dir() / f"{server_pid}.json"


def record(codev: dict[int, int]) -> None:
    """Note the CODE V this server just started, as {pid: creation time}. Never raises."""
    try:
        me = os.getpid()
        entry = {
            "server": {"pid": me, "created": procs.creation_time(me)},
            "codev": [{"pid": pid, "created": created} for pid, created in sorted(codev.items())],
            "proven": True,
        }
        ledger_dir().mkdir(parents=True, exist_ok=True)
        # In one step: a server starting now would delete a half-written entry as damaged.
        half = _entry_path(me).with_suffix(".tmp")
        half.write_text(json.dumps(entry), encoding="utf-8")
        os.replace(half, _entry_path(me))
    except Exception:
        pass


def clear() -> None:
    """This server stopped its CODE V: forget it. Never raises."""
    try:
        _entry_path(os.getpid()).unlink(missing_ok=True)
    except Exception:
        pass


def _alive(proc: dict[str, Any]) -> bool:
    created = procs.creation_time(proc["pid"])
    return created is not None and created == proc.get("created")


def find() -> list[dict[str, Any]]:
    """Entries whose server is gone, each with the CODE V processes of it still ``running``.

    Those an earlier version named without proof are ``unproven`` instead.
    """
    found = []
    folder = ledger_dir()
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.json")):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            server = entry["server"]
            codev = entry["codev"]
            proven = entry.get("proven") is True
        except (OSError, ValueError, KeyError, TypeError):
            found.append({"path": path, "server_pid": None, "running": [], "unproven": []})
            continue
        if server.get("pid") == os.getpid() or _alive(server):
            continue  # this server, or another one still running
        left = [p for p in codev if _alive(p) and procs.exe_name(p["pid"]) == CODEV_EXE]
        found.append({"path": path, "server_pid": server.get("pid"), "running": left if proven else [],
                      "unproven": [] if proven else left})
    return found


def reap() -> list[int]:
    """End the CODE V processes that dead servers left running; return the pids ended. Never raises."""
    ended: list[int] = []
    try:
        for entry in find():
            for codev in entry["running"]:
                ended += procs.terminate_tree(codev["pid"], codev["created"])
            if entry["unproven"]:
                LOGGER.warning("left alone CODE V processes %s, which an earlier version may have started or the user "
                               "may have opened", [p["pid"] for p in entry["unproven"]])
                continue
            try:
                entry["path"].unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        pass
    return ended
