"""Named lens snapshots: save before a risky change, restore if it goes wrong.

A snapshot is a CODE V .len file (it carries everything, including variable
codes, solves and apertures) plus a fingerprint of the lens taken at save
time. A restore is accepted only when the restored lens matches that
fingerprint, so "restored" means verified, not just "RES returned".

Snapshots live in ``<CODE V starting directory>/snapshots`` with an
``index.json`` beside them, so they survive a server restart. The default
starting directory is the ``work`` folder under ``~/codev-mcp`` (see paths.py);
snapshots from the old %TEMP% default are copied across the first time.
"""

from __future__ import annotations

import functools
import itertools
import json
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.paths import LEGACY_START_DIR, default_start_dir

AUTO_PREFIX = "auto-"
KEEP_AUTO = 20
READ_TRIES = 5  # an index another program holds open for a moment (OneDrive, a virus scanner)
_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")


# A search adds its solutions from its own thread; the index is read, changed and written as one step.
_index_lock = threading.RLock()


def _locked(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        with _index_lock:
            return fn(*args, **kwargs)
    return run


def _dir(engine: CodeVEngine) -> Path:
    d = Path(engine.start_dir) / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    _adopt_legacy(engine, d)
    return d


def _adopt_legacy(engine: CodeVEngine, d: Path) -> None:
    """Copy snapshots from the old %TEMP% location the first time, once.

    Only for the default starting directory, only when it has no snapshots of
    its own yet, and by copying: the old files are left where they are.
    """
    if (d / "index.json").exists() or Path(engine.start_dir) != Path(default_start_dir()):
        return
    old = Path(LEGACY_START_DIR) / "snapshots"
    if not (old / "index.json").is_file():
        return
    for f in old.iterdir():
        if f.suffix in (".len", ".json") and f.is_file():
            shutil.copy2(f, d / f.name)


class IndexUnreadable(Exception):
    """The snapshot index exists but could not be opened. Never carry on as if it were empty."""


def _load_index(engine: CodeVEngine) -> dict[str, dict]:
    path = _dir(engine) / "index.json"
    for attempt in range(1, READ_TRIES + 1):
        try:
            index = json.loads(path.read_text(encoding="utf-8"))
            break
        except FileNotFoundError:
            return {}
        except ValueError:
            index = None
            break
        except OSError as exc:
            if attempt >= READ_TRIES:
                raise IndexUnreadable(f"The snapshot index {path} could not be opened ({exc}). Nothing was changed; "
                                      "try again.") from exc
            time.sleep(0.1)
    entries = {k: v for k, v in index.items() if _valid(v)} if isinstance(index, dict) else {}
    if isinstance(index, dict) and len(entries) == len(index):
        return index
    return _rebuild_index(engine, path, entries)


def _valid(entry: Any) -> bool:
    return isinstance(entry, dict) and {"file", "saved_at", "note", "fingerprint"} <= entry.keys()


def _rebuild_index(engine: CodeVEngine, path: Path, entries: dict[str, dict]) -> dict[str, dict]:
    """Replace a damaged index: its readable ``entries``, plus every other snapshot file in the folder.

    The damaged file is kept beside it. A recovered snapshot has no
    fingerprint, so a restore of it cannot be verified.
    """
    shutil.copy2(path, path.with_name(f"index-damaged-{time.strftime('%Y%m%d-%H%M%S')}-{next(_copies)}.json"))
    index = dict(entries)
    listed = {v["file"].lower() for v in entries.values()}
    for f in sorted(path.parent.glob("*.len")):
        if f.name.lower() not in listed:
            index[f.stem] = {
                "file": f.name,
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.stat().st_mtime)),
                "note": "Recovered from its file: the snapshot index was damaged.",
                "fingerprint": None,
            }
    _save_index(engine, index)
    return index


def _find(index: dict[str, dict], label: str) -> str | None:
    """The label as the index has it. Windows file names ignore case, so labels do too."""
    if label in index:
        return label
    return next((k for k in index if k.lower() == label.lower()), None)


def _drop(engine: CodeVEngine, index: dict[str, dict], label: str) -> None:
    """Remove an entry, and its file unless another entry uses the same one."""
    file = index.pop(label)["file"]
    if not any(v["file"].lower() == file.lower() for v in index.values()):
        (_dir(engine) / file).unlink(missing_ok=True)


def _save_index(engine: CodeVEngine, index: dict[str, dict]) -> None:
    path = _dir(engine) / "index.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, indent=1), encoding="utf-8")
    tmp.replace(path)


_copies = itertools.count(1)


def work_copy(folder: Path, stem: str) -> Path:
    """A new .len path in ``folder`` for a temporary copy of the lens.

    Servers for two clients can share the folder, so the name carries this
    process's id, and a number so that a copy kept after a failed restore is
    never overwritten by the next one.
    """
    while True:
        path = folder / f"{stem}-{os.getpid()}-{next(_copies)}.len"
        if not path.exists():
            return path


def fingerprint(ops: Ops) -> dict:
    """Enough of the lens to tell whether a restore brought back the right one."""
    n = int(ops.cv.SurfaceCount)
    surfaces = []
    for s in range(n):
        q = "SO" if s == 0 else ("SI" if s == n - 1 else f"S{s}")
        surfaces.append([ops.eva(f"(RDY {q})"), ops.eva(f"(THI {q})"), str(ops.eva(f"(GLA {q})"))])
    return {
        "title": str(ops.eva("(TIT)")),
        "efl": ops.eva("(EFL)"),
        "stop": int(ops.eva("(STO)")),
        "fields": int(ops.cv.FieldCount),
        "wavelengths": int(ops.cv.WavelengthCount),
        "zooms": int(ops.cv.ZoomCount),
        "surfaces": surfaces,
    }


def _differences(want: dict, got: dict) -> list[str]:
    def same(a: Any, b: Any) -> bool:
        if isinstance(a, float) and isinstance(b, float):
            return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
        if isinstance(a, str) and isinstance(b, str) and a != b:
            # Up to 0.4.0 a title or glass code that looks like a number was
            # saved as one: 517642 as "517642.0".
            try:
                return a == str(float(b))
            except ValueError:
                return False
        return a == b

    diffs = [f"{k}: {want[k]!r} -> {got.get(k)!r}" for k in want if k != "surfaces" and not same(want[k], got.get(k))]
    ws, gs = want["surfaces"], got["surfaces"]
    if len(ws) != len(gs):
        diffs.append(f"surface count: {len(ws)} -> {len(gs)}")
    else:
        for i, (a, b) in enumerate(zip(ws, gs)):
            if not all(same(x, y) for x, y in zip(a, b)):
                diffs.append(f"surface {i}: {a} -> {b}")
    return diffs


def _summary(fp: dict | None) -> dict:
    if fp is None:  # recovered after the index was damaged
        return {"title": None, "efl": None, "surfaces": None, "stop": None}
    return {"title": fp["title"], "efl": fp["efl"], "surfaces": len(fp["surfaces"]), "stop": fp["stop"]}


@_locked
def save_in(engine: CodeVEngine, ops: Ops, label: str | None, note: str | None, overwrite: bool) -> dict:
    """Same as ``save_snapshot``, inside an existing COM call (used by the idle timeout)."""
    index = _load_index(engine)
    name = label
    if name is None:
        used = [int(m.group(1)) for k in index if (m := re.fullmatch(r"snap-(\d+)", k.lower()))]
        name = f"snap-{max(used, default=0) + 1:03d}"
    if not _LABEL.match(name):
        raise ValueError("Labels are 1-60 characters: letters, digits, '.', '_' or '-', starting with a letter or digit.")
    existing = _find(index, name)
    if existing is not None and not overwrite:
        return {"ok": False, "error_detail": f"Snapshot {existing!r} exists; pass overwrite to replace it."}

    path = _dir(engine) / f"{name}.len"
    fp = fingerprint(ops)
    # Set the file being replaced aside: it shows whether CODE V wrote a new
    # one, and it goes back if not.
    aside = path.with_suffix(".old")
    if path.is_file():
        path.replace(aside)
    written = False
    try:
        r = ops.cmd(f'sav "{path}"')
        written = not r["errors"] and path.is_file()
    finally:
        if written:
            aside.unlink(missing_ok=True)
        elif aside.is_file():
            aside.replace(path)
    if not written:
        kept = f" The earlier snapshot {existing!r} is unchanged." if existing is not None else ""
        return {"ok": False, "error_detail": f"CODE V did not write the snapshot file.{kept}",
                "codev_errors": r["errors"]}
    for old in [k for k in index if k.lower() == name.lower()]:
        del index[old]  # the same file, whatever the case of its label
    index[name] = {
        "file": path.name,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note or "",
        "fingerprint": fp,
    }
    _prune_auto(engine, index)
    _save_index(engine, index)
    return {"label": name, "saved": _summary(fp), "path": str(path)}


@_locked
def adopt(engine: CodeVEngine, label: str, file: Path, fp: dict, note: str) -> None:
    """Add a lens file from elsewhere as a snapshot, in place of any with that label. The file is copied.

    ``fp`` is its ``fingerprint``, taken with the file open in CODE V.
    """
    index = _load_index(engine)
    existing = _find(index, label)
    if existing is not None:
        _drop(engine, index, existing)
    path = _dir(engine) / f"{label}.len"
    shutil.copy2(file, path)
    index[label] = {"file": path.name, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note, "fingerprint": fp}
    _save_index(engine, index)


def save_snapshot(engine: CodeVEngine, label: str | None, note: str | None, overwrite: bool) -> dict:
    return engine.with_ops(lambda ops: save_in(engine, ops, label, note, overwrite))


def _prune_auto(engine: CodeVEngine, index: dict[str, dict]) -> None:
    autos = sorted((k for k in index if k.startswith(AUTO_PREFIX)), key=lambda k: index[k]["saved_at"])
    for k in autos[:-KEEP_AUTO]:
        _drop(engine, index, k)


def restore_in(engine: CodeVEngine, ops: Ops, label: str) -> dict:
    """Same as ``restore_snapshot``, inside an existing COM call (used by the idle timeout)."""
    index = _load_index(engine)
    found = _find(index, label)
    if found is None:
        return {"ok": False, "error_detail": f"No snapshot named {label!r}.", "available": sorted(index)}
    label, entry = found, index[found]
    path = _dir(engine) / entry["file"]
    if not path.is_file():
        return {"ok": False, "error_detail": f"Snapshot file is missing: {path}"}
    r = ops.cmd(f'res "{path}"')
    if r["errors"]:
        return {"ok": False, "error_detail": "CODE V could not restore the file; the current lens is unchanged.",
                "codev_errors": r["errors"]}
    got = fingerprint(ops)
    out: dict[str, Any] = {"label": label, "restored": _summary(got), "saved_at": entry["saved_at"]}
    if entry["fingerprint"] is None:
        out["verified"] = False
        out["warning"] = ("This snapshot was recovered after the index was damaged, so the restored lens could not be "
                          "checked against what was saved. Look at it before relying on it.")
        return out
    diffs = _differences(entry["fingerprint"], got)
    if diffs:
        out["ok"] = False
        out["error_detail"] = "The restored lens does not match the snapshot's fingerprint."
        out["differences"] = diffs[:20]
    return out


def put_back(ops: Ops, copy: Path, want: dict) -> dict[str, Any] | None:
    """Restore the session's lens from a work copy; what went wrong, or None."""
    r = ops.cmd(f'res "{copy}"')
    diffs = _differences(want, fingerprint(ops))
    if r["errors"] or diffs:
        return {"errors": r["errors"], "differences": diffs[:10], "copy": str(copy)}
    return None


def attempt(ops: Ops, copy: Path, change: Callable[[], dict]) -> dict:
    """Make a change to the lens in full or not at all.

    ``change`` returns the result. If that says ``ok`` is false, or ``change``
    raises, the lens is put back from ``copy``, which is saved first, and
    ``error_detail`` says so. The copy stays only if putting it back failed.
    """
    own = fingerprint(ops)
    r = ops.cmd(f'sav "{copy}"')
    if r["errors"] or not copy.is_file():
        return {"ok": False, "error_detail": "Could not save a copy of the lens to go back to, so nothing was changed."}
    try:
        out = change()
    except Exception as exc:
        out = {"ok": False, "error_detail": f"{type(exc).__name__}: {exc}."}
    if out.get("ok", True):
        copy.unlink(missing_ok=True)
        return out
    try:
        problem = put_back(ops, copy, own)
    except Exception as exc:
        problem = {"differences": [f"{type(exc).__name__}: {exc}"]}
    if problem:
        return {**out, **problem, "copy": str(copy), "error_detail": out["error_detail"]
                + f" The lens could not be put back. A copy from before is in {copy}: open it with open_lens."}
    copy.unlink(missing_ok=True)
    return {**out, "error_detail": out["error_detail"] + " The lens is as it was before the call."}


def borrow(ops: Ops, copy: Path, use: Callable[[], dict]) -> dict:
    """Let ``use`` change the lens to find something out, and put it back afterwards, whatever happens.

    Returns what ``use`` returns. If it raises, ``ok`` is false and
    ``error_detail`` says why. If the lens cannot be put back, ``copy`` is where it is.
    """
    own = fingerprint(ops)
    r = ops.cmd(f'sav "{copy}"')
    if r["errors"] or not copy.is_file():
        return {"ok": False, "error_detail": "Could not save a copy of the lens to go back to, so nothing was done."}
    try:
        out = use()
    except Exception as exc:
        out = {"ok": False, "error_detail": str(exc) if isinstance(exc, (CodeVError, ValueError))
               else f"{type(exc).__name__}: {exc}"}
    try:
        problem = put_back(ops, copy, own)
    except Exception as exc:
        problem = {"differences": [f"{type(exc).__name__}: {exc}"]}
    if problem:
        why = "" if out.get("ok", True) else f"{out['error_detail']} "
        return {"ok": False, **problem, "copy": str(copy), "error_detail": f"{why}The lens could not be put back as it was. A "
                f"copy from before is in {copy}: open it with open_lens."}
    copy.unlink(missing_ok=True)
    return out


def attempt_copy(engine: CodeVEngine, stem: str) -> Path:
    """Where ``attempt`` can save its copy."""
    folder = Path(engine.start_dir) / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    return work_copy(folder, stem)


def name_copy(result: dict, copy: Path) -> dict:
    """Say where the copy is when it was left, also when CODE V hung or stopped, and the lens went with it."""
    if not result["ok"] and copy.is_file():
        result.setdefault("copy", str(copy))
    return result


def restore_snapshot(engine: CodeVEngine, label: str) -> dict:
    return engine.with_ops(lambda ops: restore_in(engine, ops, label))


def _matching(index: dict[str, dict], pattern: str) -> list[str]:
    """The labels that begin as ``pattern`` does before its closing ``*``, in order."""
    start = pattern[:-1].lower()
    return sorted(k for k in index if k.lower().startswith(start)) if start and "*" not in start else []


def expand(engine: CodeVEngine, labels: list[str]) -> list[str]:
    """Labels, with one that ends in ``*`` standing for every snapshot that begins so. Each once."""
    index = _load_index(engine)
    out: list[str] = []
    for label in labels:
        found = _matching(index, label) if label.endswith("*") else [_find(index, label) or label]
        if not found:
            raise ValueError(f"No snapshot begins with {label[:-1]!r}. There are: {', '.join(sorted(index)) or 'none'}.")
        out += [k for k in found if k not in out]
    return out


def titles(engine: CodeVEngine, labels: list[str]) -> dict[str, str | None]:
    """Each named snapshot, by its label in the index, and its lens's title (None if the index had lost it)."""
    index = _load_index(engine)
    out: dict[str, str | None] = {}
    for label in labels:
        found = _find(index, label)
        if found is None:
            raise ValueError(f"No snapshot named {label!r}. There are: {', '.join(sorted(index)) or 'none'}.")
        if found in out:
            raise ValueError(f"Snapshot {found!r} is named twice.")
        out[found] = (index[found]["fingerprint"] or {}).get("title")
    return out


def list_snapshots(engine: CodeVEngine) -> dict:
    try:
        index = _load_index(engine)
    except IndexUnreadable as exc:
        return {"ok": False, "error_detail": str(exc)}
    rows = [
        {"label": k, "saved_at": v["saved_at"], "note": v["note"], **_summary(v["fingerprint"]),
         "file_present": (_dir(engine) / v["file"]).is_file()}
        for k, v in sorted(index.items(), key=lambda kv: kv[1]["saved_at"])
    ]
    return {"ok": True, "snapshots": rows, "directory": str(_dir(engine))}


@_locked
def delete_snapshot(engine: CodeVEngine, label: str) -> dict:
    try:
        index = _load_index(engine)
    except IndexUnreadable as exc:
        return {"ok": False, "error_detail": str(exc)}
    if label.endswith("*"):
        named = _matching(index, label)
        if not named:
            return {"ok": False, "error_detail": f"No snapshot is named by {label!r}. A pattern is the beginning of the labels "
                    "and one * at the end."}
        for name in named:
            _drop(engine, index, name)
        _save_index(engine, index)
        return {"ok": True, "deleted": named}
    found = _find(index, label)
    if found is None:
        return {"ok": False, "error_detail": f"No snapshot named {label!r}."}
    _drop(engine, index, found)
    _save_index(engine, index)
    return {"ok": True, "deleted": found}


def auto_label() -> str:
    return f"{AUTO_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"


__all__ = ["save_snapshot", "save_in", "work_copy", "restore_snapshot", "restore_in", "list_snapshots", "delete_snapshot", "auto_label", "CodeVError"]
