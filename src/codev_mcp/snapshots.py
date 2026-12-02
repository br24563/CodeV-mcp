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

import json
import math
import re
import shutil
import time
from pathlib import Path
from typing import Any

from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.paths import LEGACY_START_DIR, default_start_dir

AUTO_PREFIX = "auto-"
KEEP_AUTO = 20
_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")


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


def _load_index(engine: CodeVEngine) -> dict[str, dict]:
    path = _dir(engine) / "index.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_index(engine: CodeVEngine, index: dict[str, dict]) -> None:
    path = _dir(engine) / "index.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, indent=1), encoding="utf-8")
    tmp.replace(path)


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


def _summary(fp: dict) -> dict:
    return {"title": fp["title"], "efl": fp["efl"], "surfaces": len(fp["surfaces"]), "stop": fp["stop"]}


def save_in(engine: CodeVEngine, ops: Ops, label: str | None, note: str | None, overwrite: bool) -> dict:
    """Same as ``save_snapshot``, inside an existing COM call (used by the idle timeout)."""
    index = _load_index(engine)
    name = label
    if name is None:
        used = [int(m.group(1)) for k in index if (m := re.fullmatch(r"snap-(\d+)", k))]
        name = f"snap-{max(used, default=0) + 1:03d}"
    if not _LABEL.match(name):
        raise ValueError("Labels are 1-60 characters: letters, digits, '.', '_' or '-', starting with a letter or digit.")
    if name in index and not overwrite:
        return {"ok": False, "error_detail": f"Snapshot {name!r} exists; pass overwrite to replace it."}

    path = _dir(engine) / f"{name}.len"
    fp = fingerprint(ops)
    r = ops.cmd(f'sav "{path}"')
    if r["errors"] or not path.is_file():
        return {"ok": False, "error_detail": "CODE V did not write the snapshot file.", "codev_errors": r["errors"]}
    index[name] = {
        "file": path.name,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note or "",
        "fingerprint": fp,
    }
    _prune_auto(engine, index)
    _save_index(engine, index)
    return {"label": name, "saved": _summary(fp), "path": str(path)}


def save_snapshot(engine: CodeVEngine, label: str | None, note: str | None, overwrite: bool) -> dict:
    return engine.with_ops(lambda ops: save_in(engine, ops, label, note, overwrite))


def _prune_auto(engine: CodeVEngine, index: dict[str, dict]) -> None:
    autos = sorted((k for k in index if k.startswith(AUTO_PREFIX)), key=lambda k: index[k]["saved_at"])
    for k in autos[:-KEEP_AUTO]:
        (_dir(engine) / index[k]["file"]).unlink(missing_ok=True)
        del index[k]


def restore_in(engine: CodeVEngine, ops: Ops, label: str) -> dict:
    """Same as ``restore_snapshot``, inside an existing COM call (used by the idle timeout)."""
    index = _load_index(engine)
    entry = index.get(label)
    if entry is None:
        return {"ok": False, "error_detail": f"No snapshot named {label!r}.", "available": sorted(index)}
    path = _dir(engine) / entry["file"]
    if not path.is_file():
        return {"ok": False, "error_detail": f"Snapshot file is missing: {path}"}
    r = ops.cmd(f'res "{path}"')
    if r["errors"]:
        return {"ok": False, "error_detail": "CODE V could not restore the file; the current lens is unchanged.",
                "codev_errors": r["errors"]}
    got = fingerprint(ops)
    diffs = _differences(entry["fingerprint"], got)
    out: dict[str, Any] = {"label": label, "restored": _summary(got), "saved_at": entry["saved_at"]}
    if diffs:
        out["ok"] = False
        out["error_detail"] = "The restored lens does not match the snapshot's fingerprint."
        out["differences"] = diffs[:20]
    return out


def restore_snapshot(engine: CodeVEngine, label: str) -> dict:
    return engine.with_ops(lambda ops: restore_in(engine, ops, label))


def list_snapshots(engine: CodeVEngine) -> dict:
    index = _load_index(engine)
    rows = [
        {"label": k, "saved_at": v["saved_at"], "note": v["note"], **_summary(v["fingerprint"]),
         "file_present": (_dir(engine) / v["file"]).is_file()}
        for k, v in sorted(index.items(), key=lambda kv: kv[1]["saved_at"])
    ]
    return {"ok": True, "snapshots": rows, "directory": str(_dir(engine))}


def delete_snapshot(engine: CodeVEngine, label: str) -> dict:
    index = _load_index(engine)
    if label not in index:
        return {"ok": False, "error_detail": f"No snapshot named {label!r}."}
    (_dir(engine) / index[label]["file"]).unlink(missing_ok=True)
    del index[label]
    _save_index(engine, index)
    return {"ok": True, "deleted": label}


def auto_label() -> str:
    return f"{AUTO_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"


__all__ = ["save_snapshot", "save_in", "restore_snapshot", "restore_in", "list_snapshots", "delete_snapshot", "auto_label", "CodeVError"]
