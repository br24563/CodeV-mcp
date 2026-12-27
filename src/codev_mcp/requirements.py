"""Spec sheets: a lens's requirements, recorded once and kept on disk.

A spec sheet belongs to one lens, known by its CODE V title, the only identity
that a lens keeps while it is being designed. A title can be shared, and the
lens behind it can be changed, so each requirement also keeps the conditions it
was recorded under (units, fields, wavelengths, aperture, zoom positions), and
a check says where they differ (see compliance.py).

Each sheet is a JSON file in ``<CODE V starting directory>/spec-sheets``,
beside ``snapshots``, so it survives a server restart.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from codev_mcp import sysdata
from codev_mcp.analyses import ANGLE_UNITS
from codev_mcp.engine import CodeVEngine, Ops

READ_TRIES = 5  # as for the snapshot index: another program can hold the file open for a moment
# CODE V gives every lens started from scratch this title.
_NOT_A_TITLE = re.compile(r"\s*$|New lens from CVMACRO:", re.IGNORECASE)
LIMITS = ("target", "tolerance", "min", "max")
OPTIONS = ("frequency", "frequency_space", "threshold", "azimuth", "wavelength", "fields", "zooms")


@dataclass(frozen=True)
class Quantity:
    """What a requirement can be about. How it is measured is in compliance.MEASURES."""

    unit: str = ""  # "length": lens units; "image": the same, or the angle unit of an afocal lens
    per_field: bool = False
    together: bool = False  # one value for the named fields together
    image: bool = False  # depends on the fields and the aperture
    options: tuple[str, ...] = ()
    lowest: float | None = 0.0  # None: may be negative
    highest: float | None = None


QUANTITIES = {
    "efl": Quantity("length", lowest=None),
    "fno": Quantity(),
    "na": Quantity(),
    "epd": Quantity("length"),
    "back_focus": Quantity("length", lowest=None),
    "overall_length": Quantity("length"),
    "total_track": Quantity("length"),
    "lens_diameter": Quantity("length", image=True),
    "edge_thickness": Quantity("length", image=True),
    "center_thickness": Quantity("length"),
    "magnification": Quantity(),
    "mtf": Quantity(per_field=True, image=True, options=("frequency", "frequency_space", "azimuth"), highest=1.0),
    "depth_of_focus": Quantity("length", together=True, image=True, options=("frequency", "frequency_space", "threshold")),
    "rms_spot_diameter": Quantity("image", per_field=True, image=True),
    "rms_wavefront": Quantity("waves", per_field=True, image=True, options=("wavelength",)),
    "strehl": Quantity(per_field=True, image=True, options=("wavelength",), highest=1.0),
    "distortion": Quantity("%", image=True),
}


class SheetError(Exception):
    """A spec sheet that is missing or cannot be read, said in words for the caller."""


# -- the lens a sheet belongs to -------------------------------------------------


def title_of(ops: Ops) -> str:
    return str(ops.eva("(TIT)"))


def conditions(ops: Ops) -> dict[str, Any]:
    """What the meaning of a requirement depends on, besides the lens itself."""
    data = sysdata.system_data_in(ops)
    pupil, fields, waves = data["pupil"], data["fields"], data["wavelengths"]
    angle = ANGLE_UNITS.get(str(ops.eva("(ADM)")).strip().upper(), "angular unit") if data["afocal"] else None
    return {
        "units": data["units"],
        "angle_unit": angle,  # of an afocal lens; None for a focal one
        "object_at_infinity": data["object_at_infinity"],
        "aperture": [pupil["type"], pupil.get(pupil["type"])] if pupil["type"] else None,
        "field_type": fields["type"],
        "fields": [[f["x"], f["y"]] for f in fields["fields"]],
        "wavelengths": [w["nm"] for w in waves["wavelengths"]],
        "wavelength_weights": [w["weight"] for w in waves["wavelengths"]],
        "reference": waves["reference"],
        "zooms": int(ops.cv.ZoomCount),
    }


def same(a: Any, b: Any) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9)
    return a == b


def unit_of(quantity: str, cond: dict[str, Any]) -> str:
    unit = QUANTITIES[quantity].unit if quantity in QUANTITIES else ""
    if unit == "image" and cond.get("angle_unit"):
        return cond["angle_unit"]
    return cond.get("units", "") if unit in ("length", "image") else unit


# -- entries ---------------------------------------------------------------------


def _numbers(values: list[int] | None, count: int, what: str, name: str) -> list[int] | None:
    if values is None:
        return None
    if not values:
        raise ValueError(f"{name}: {what}s is empty; leave it out for all {what}s.")
    if bad := [v for v in values if not 1 <= v <= count]:
        raise ValueError(f"{name}: {what} numbers {bad} are outside 1..{count}.")
    return sorted(set(values))


def entry_from(given: dict[str, Any], cond: dict[str, Any]) -> dict[str, Any]:
    """A checked entry, with its id, from what the caller gave. Raises ValueError with the reason."""
    name = str(given.get("quantity", ""))
    kind = QUANTITIES.get(name)
    if kind is None:
        raise ValueError(f"Quantity {name!r} is not one of {', '.join(QUANTITIES)}.")
    entry: dict[str, Any] = {"quantity": name}
    for key in (*LIMITS, "frequency", "threshold"):
        if given.get(key) is not None:
            entry[key] = float(given[key])
            if not math.isfinite(entry[key]):
                raise ValueError(f"{name}: {key} must be a finite number.")
    target, tolerance, low, high = (entry.get(k) for k in LIMITS)
    if target is None and low is None and high is None:
        raise ValueError(f"{name}: give a target with a tolerance, or min and/or max.")
    if target is not None and (low is not None or high is not None):
        raise ValueError(f"{name}: give a target with a tolerance, or min and/or max, not both.")
    if (target is not None or tolerance is not None) and (target is None or tolerance is None or tolerance <= 0):
        raise ValueError(f"{name}: a target needs a tolerance above 0, and a tolerance needs a target. "
                         "For limits that are not symmetric give min and max.")
    if low is not None and high is not None and low > high:
        raise ValueError(f"{name}: min {low:g} is above max {high:g}.")
    for value in (target, low, high):
        if value is not None and kind.highest is not None and not 0 <= value <= kind.highest:
            raise ValueError(f"{name}: limits run from 0 to 1, so 30% is 0.3; got {value:g}.")
        if value is not None and kind.lowest is not None and value < kind.lowest:
            raise ValueError(f"{name}: it is judged by its size, so a limit cannot be negative; got {value:g}.")

    for option in ("frequency", "frequency_space", "threshold", "azimuth", "wavelength"):
        if given.get(option) is not None and option not in kind.options:
            raise ValueError(f"{name} takes no {option}.")
    if "frequency" in kind.options and not entry.get("frequency", 0) > 0:
        raise ValueError(f"{name}: give a frequency above 0 (cycles/mm at the image, or in object space with frequency_space).")
    if given.get("frequency_space") not in (None, "image"):  # "image" is what leaving it out means
        if given["frequency_space"] != "object":
            raise ValueError(f"{name}: frequency_space is 'image' or 'object'.")
        entry["frequency_space"] = "object"
    if "threshold" in kind.options and not 0 < entry.get("threshold", 0) < 1:
        raise ValueError(f"{name}: give the threshold that the modulation must stay above, between 0 and 1, so 30% is 0.3.")
    if given.get("azimuth") is not None:
        if given["azimuth"] not in ("tan", "rad"):
            raise ValueError(f"{name}: azimuth is 'tan' or 'rad'; leave it out for the worse of both.")
        entry["azimuth"] = given["azimuth"]
    if given.get("wavelength") is not None:
        entry["wavelength"] = _numbers([int(given["wavelength"])], len(cond["wavelengths"]), "wavelength", name)[0]
    if given.get("fields") is not None and not (kind.per_field or kind.together):
        raise ValueError(f"{name} is not measured per field; leave fields out.")
    entry["fields"] = _numbers(given.get("fields"), len(cond["fields"]), "field", name)
    entry["zooms"] = _numbers(given.get("zooms"), cond["zooms"], "zoom", name)
    if str(given.get("note") or "").strip():
        entry["note"] = str(given["note"]).strip()
    entry = {k: v for k, v in entry.items() if v is not None}
    return {"id": _id(entry), **entry, "conditions": cond}


def _id(entry: dict[str, Any]) -> str:
    """What the requirement is on, without its limits: `mtf 50 tan F1,3 Z2`, `depth_of_focus 20 object at 0.3`."""
    parts = [entry["quantity"]]
    if "frequency" in entry:
        parts.append(f"{entry['frequency']:.12g}")
    if "frequency_space" in entry:
        parts.append(entry["frequency_space"])
    if "threshold" in entry:
        parts.append(f"at {entry['threshold']:.12g}")
    if "azimuth" in entry:
        parts.append(entry["azimuth"])
    for key, letter in (("wavelength", "W"), ("fields", "F"), ("zooms", "Z")):
        if key in entry:
            value = entry[key]
            parts.append(letter + ",".join(str(v) for v in (value if isinstance(value, list) else [value])))
    return " ".join(parts)


def limit_text(entry: dict[str, Any]) -> str:
    target, tolerance, low, high = (entry.get(k) for k in LIMITS)
    if target is not None:
        text = f"{target:.9g} +/- {tolerance:.9g}"
    elif low is not None and high is not None:
        text = f"{low:.9g} to {high:.9g}"
    else:
        text = f">= {low:.9g}" if low is not None else f"<= {high:.9g}"
    return f"{text} {unit_of(entry['quantity'], entry.get('conditions') or {})}".strip()


def public(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry as the tools return it."""
    keys = (*LIMITS, *OPTIONS, "note")
    return {"id": entry["id"], "quantity": entry["quantity"], "limit": limit_text(entry),
            **{k: entry[k] for k in keys if k in entry}}


# -- storage ---------------------------------------------------------------------


def folder(engine: CodeVEngine) -> Path:
    return Path(engine.start_dir) / "spec-sheets"


def _path(engine: CodeVEngine, title: str) -> Path:
    """A readable file name, and a hash for titles that would otherwise share one."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:40] or "lens"
    return folder(engine) / f"{slug}-{hashlib.sha256(title.encode('utf-8')).hexdigest()[:8]}.json"


def _read(path: Path) -> dict[str, Any] | None:
    """The sheet in a file, or None if there is no such file. A damaged one is an error, never an empty sheet."""
    for attempt in range(1, READ_TRIES + 1):
        try:
            sheet = json.loads(path.read_text(encoding="utf-8"))
            break
        except FileNotFoundError:
            return None
        except ValueError:
            sheet = None
            break
        except OSError as exc:
            if attempt >= READ_TRIES:
                raise SheetError(f"The spec sheet file {path} could not be opened ({exc}). Try again.") from exc
            time.sleep(0.1)
    if not _valid(sheet):
        raise SheetError(f"The spec sheet file {path} is damaged, so its requirements cannot be used. Nothing was "
                         "changed. Repair the file, or move it away and record the requirements again.")
    return sheet


def _valid(sheet: Any) -> bool:
    def entry_ok(e: Any) -> bool:
        return (isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("quantity"), str)
                and isinstance(e.get("conditions"), dict)
                and all(isinstance(e.get(k, 0.0), (int, float)) for k in LIMITS)
                and (("target" in e and "tolerance" in e) or "min" in e or "max" in e))

    return (isinstance(sheet, dict) and isinstance(sheet.get("lens"), str) and isinstance(sheet.get("requirements"), list)
            and bool(sheet["requirements"]) and all(entry_ok(e) for e in sheet["requirements"]))


def _write(path: Path, sheet: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(sheet, indent=1), encoding="utf-8")
    tmp.replace(path)


def _all(engine: CodeVEngine) -> tuple[list[tuple[Path, dict[str, Any]]], list[str]]:
    sheets, unreadable = [], []
    for path in sorted(folder(engine).glob("*.json")):
        try:
            if sheet := _read(path):
                sheets.append((path, sheet))
        except SheetError:
            unreadable.append(str(path))
    return sheets, unreadable


def sheet_of(engine: CodeVEngine, title: str) -> dict[str, Any]:
    """The spec sheet of the lens with this title, or SheetError. Never another lens's."""
    sheet = _read(_path(engine, title))
    if sheet is not None and sheet["lens"] == title:
        return sheet
    others = [s["lens"] for _, s in _all(engine)[0]]
    raise SheetError(
        f"No requirements are recorded for the lens titled {title!r}. "
        + (f"Lenses with requirements: {', '.join(repr(t) for t in others)}. If one of those is this lens under an "
           "earlier title, ask the user, then name it (`lens`) or carry its requirements over (set_requirements "
           "with `copy_from`)." if others else "Record them with set_requirements."))


# -- the tools -------------------------------------------------------------------


def set_requirements(engine: CodeVEngine, entries: list[dict[str, Any]], remove: list[str] | None = None,
                     copy_from: str | None = None) -> dict:
    remove = list(remove or [])

    def fn(ops: Ops) -> dict:
        title = title_of(ops)
        if _NOT_A_TITLE.match(title):
            return {"ok": False, "error_detail": f"The lens has no title of its own ({title!r}), and requirements are "
                    "kept under the lens's title. Give it one first, e.g. run_command(\"TIT 'My 50 mm f/2'\")."}
        if not entries and not remove and copy_from is None:
            raise ValueError("Give requirements to record, ids to remove, or a lens to copy from.")
        path = _path(engine, title)
        old = _read(path)
        kept = {e["id"]: e for e in old["requirements"]} if old else {}
        if missing := [i for i in remove if i not in kept]:
            raise ValueError(f"No requirement {missing} to remove. This lens has: {sorted(kept) or 'none'}.")
        removed = [public(kept.pop(i)) for i in dict.fromkeys(remove)]

        now = conditions(ops)
        copied = {}
        if copy_from is not None:
            for e in sheet_of(engine, copy_from)["requirements"]:
                if unit_of(e["quantity"], e["conditions"]) != unit_of(e["quantity"], now):
                    raise ValueError(f"{e['id']} of {copy_from!r} is {limit_text(e)}, and this lens is in "
                                     f"{now['units']}. Record the requirements in its units instead.")
                copied[e["id"]] = entry_from(e, now)
        new: dict[str, dict] = {}
        for given in entries:
            entry = entry_from(given, now)
            if entry["id"] in new:
                raise ValueError(f"{entry['id']} is given twice. Give min and max in one entry.")
            new[entry["id"]] = entry
        new = {**copied, **new}

        replaced = [public(kept[i]) for i in new if i in kept]
        added = [i for i in new if i not in kept]
        rows = list({**kept, **new}.values())
        if rows:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            _write(path, {"lens": title, "created_at": old["created_at"] if old and "created_at" in old else stamp,
                          "updated_at": stamp, "requirements": rows})
        else:
            path.unlink(missing_ok=True)
        return {"lens": title, "added": added, "replaced": replaced, "removed": removed,
                "requirements": [public(e) for e in rows], "file": str(path)}

    def guarded(ops: Ops) -> dict:
        try:
            return fn(ops)
        except (SheetError, ValueError) as exc:
            return {"ok": False, "error_detail": f"{exc} Nothing was recorded." if isinstance(exc, ValueError) else str(exc)}

    return engine.with_ops(guarded)


def list_requirements(engine: CodeVEngine, lens: str | None) -> dict:
    sheets, unreadable = _all(engine)
    out: dict[str, Any] = {"ok": True, "spec_sheets": [
        {"lens": s["lens"], "count": len(s["requirements"]), "updated_at": s.get("updated_at"), "file": str(path)}
        for path, s in sheets]}
    if unreadable:
        out["unreadable"] = unreadable
    title = lens
    if title is None:
        if not engine.running:
            out["note"] = "CODE V is not running, so there is no current lens. Pass `lens` for a lens's requirements."
            return out
        r = engine.with_ops(lambda ops: {"title": title_of(ops)})
        if not r["ok"]:
            return r
        title = r["title"]
    found = next((s for _, s in sheets if s["lens"] == title), None)
    if found is None and lens is not None:
        return {**out, "ok": False, "error_detail": f"No requirements are recorded for a lens titled {lens!r}."}
    out["lens"] = title
    out["requirements"] = [public(e) for e in found["requirements"]] if found else []
    if found is None:
        out["note"] = f"No requirements are recorded for the current lens, titled {title!r}."
    return out
