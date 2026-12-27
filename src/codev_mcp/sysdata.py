"""System data: fields, wavelengths and the aperture (pupil specification).

Each setter is confirmed by reading the result back. Two CODE V behaviours
are handled explicitly because they fail silently:

- Vignetting factors are stored per field number and do not follow the
  fields: change three fields to four and the old factors stay on fields 2
  and 3 (now different angles) while field 4 gets none. CODE V only warns.
  set_fields therefore recomputes them from the apertures (SET VIG) by
  default, or clears them, and reports them before and after.
- Object-space settings on an object at infinity are accepted but
  meaningless (object-height fields, object NA); they are refused.

The pupil type (which of EPD, FNO, NA, NAO is held fixed) has no database
item; it is read from the SPECIFICATION DATA section of the lens listing.
"""

from __future__ import annotations

import math
import re
from typing import Any

from codev_mcp import zooms
from codev_mcp.apertures import warn_enlarged_beams, warn_stop_aperture
from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.zooms import Key

FIELD_TYPES = {
    # name: (CODE V prefix, TYP FLD value)
    "angle": ("AN", "ANG"),
    "object_height": ("OB", "OBJ"),
    "image_height": ("IM", "IMG"),
    "real_image_height": ("RI", "RIH"),
}
TYPE_NAMES = {v[1]: k for k, v in FIELD_TYPES.items()}
PUPIL_TYPES = {"epd": "EPD", "fno": "FNO", "na": "NA", "nao": "NAO"}
UNITS = {"M": "mm", "C": "cm", "I": "inch"}
MAX_FIELDS, MAX_WAVELENGTHS = 25, 21
INFINITE = 1e9


def _num(x: float) -> str:
    return f"{float(x):.12g}"


def _close(a: Any, b: float, rel: float = 1e-9) -> bool:
    return isinstance(a, (int, float)) and math.isclose(float(a), float(b), rel_tol=rel, abs_tol=1e-9)


def _infinite_object(ops: Ops) -> bool:
    return float(ops.eva("(THI SO)")) >= INFINITE


def pupil_type(ops: Ops) -> str | None:
    text = ops.cmd("LIS")["output"]
    i = text.find("SPECIFICATION DATA")
    if i < 0:
        return None
    for line in text[i:].splitlines()[1:6]:
        word = line.split()[0] if line.split() else ""
        if word in PUPIL_TYPES.values():
            return word
    return None


def _fields(ops: Ops) -> dict:
    n = int(ops.cv.FieldCount)
    typ = str(ops.eva("(TYP FLD)")).strip()
    prefix = FIELD_TYPES.get(TYPE_NAMES.get(typ, "angle"))[0]
    rows = []
    for f in range(1, n + 1):
        row: dict[str, Any] = {"field": f, "x": ops.eva(f"(X{prefix} F{f})"), "y": ops.eva(f"(Y{prefix} F{f})"),
                               "weight": ops.eva(f"(WTF F{f})")}
        vig = {}
        for key in ("VUY", "VLY", "VUX", "VLX"):
            value, errors, _ = ops.soft(lambda key=key: ops.eva(f"({key} F{f})"))
            vig[key.lower()] = None if errors else value
        row["vignetting"] = vig
        rows.append(row)
    return {"type": TYPE_NAMES.get(typ, typ), "count": n, "fields": rows}


def _wavelengths(ops: Ops) -> dict:
    n = int(ops.cv.WavelengthCount)
    rows = [{"wavelength": w, "nm": ops.eva(f"(WL W{w})"), "weight": ops.eva(f"(WTW W{w})")} for w in range(1, n + 1)]
    return {"count": n, "wavelengths": rows, "reference": int(ops.eva("(REF)"))}


def _pupil(ops: Ops) -> dict:
    out = {"type": None}
    kind = pupil_type(ops)
    out["type"] = next((k for k, v in PUPIL_TYPES.items() if v == kind), kind)
    for key, item in PUPIL_TYPES.items():
        value, errors, _ = ops.soft(lambda item=item: ops.eva(f"({item})"))
        out[key] = None if errors else value
    return out


def system_data_in(ops: Ops) -> dict:
    thi_so = float(ops.eva("(THI SO)"))
    return {
        "units": UNITS.get(str(ops.eva("(DIM)")).strip(), str(ops.eva("(DIM)"))),
        "object_distance": None if thi_so >= INFINITE else thi_so,
        "object_at_infinity": thi_so >= INFINITE,
        "afocal": float(ops.eva("(AFC)")) == 1.0,
        "pupil": _pupil(ops),
        "fields": _fields(ops),
        "wavelengths": _wavelengths(ops),
    }


def get_system_data(engine: CodeVEngine) -> dict:
    def fn(ops: Ops) -> dict:
        warn_stop_aperture(ops)
        out = system_data_in(ops)
        if zoom := zooms.about(ops, engine.start_dir):
            out["zoom"] = zoom
        return out

    return engine.with_ops(fn)


# -- setters --------------------------------------------------------------------


def set_fields(engine: CodeVEngine, field_type: str, y: list[float], x: list[float] | None,
               weights: list[float] | None, vignetting: str) -> dict:
    if field_type not in FIELD_TYPES:
        raise ValueError(f"field_type must be one of {sorted(FIELD_TYPES)}.")
    if not 1 <= len(y) <= MAX_FIELDS:
        raise ValueError(f"Give 1 to {MAX_FIELDS} fields.")
    for name, values in (("x", x), ("weights", weights)):
        if values is not None and len(values) != len(y):
            raise ValueError(f"{name} must have one value per field ({len(y)}).")
    if weights is not None and any(float(w) < 0 for w in weights):
        raise ValueError("Field weights must not be negative.")
    if field_type == "angle" and any(abs(float(v)) >= 90 for v in list(y) + list(x or [])):
        raise ValueError("Field angles must be below 90 degrees (CODE V needs WID Y for wider fields).")
    if vignetting not in ("recompute", "clear", "keep"):
        raise ValueError("vignetting must be 'recompute', 'clear' or 'keep'.")
    prefix, typ = FIELD_TYPES[field_type]
    new_x = [0.0] * len(y) if x is None else x
    new_weights = [1.0] * len(y) if weights is None else weights

    def fn(ops: Ops) -> dict:
        if field_type == "object_height" and _infinite_object(ops):
            return {"ok": False, "error_detail": "The object is at infinity, so object heights are meaningless; "
                    "use field_type 'angle' (or 'image_height')."}
        zoomed = zooms.read(ops, engine.start_dir)
        if problem := zooms.refusal(zoomed, [k for k in zoomed if k.parameter in ("field_x", "field_y", "field_weight")]):
            return {"ok": False, "error_detail": problem + " set_fields can replace fields that are the same everywhere."}
        before = _fields(ops)
        errors: list[str] = []
        warnings: list[str] = []

        def run(text: str) -> None:
            r = ops.cmd(text)
            errors.extend(r["errors"])
            warnings.extend(w for w in r["warnings"] if "check your vignetting" not in w)

        if vignetting != "keep":  # CODE V does not take one factor per field for zoomed ones; SET VIG zooms them again
            for key in (k for k in zoomed if k.parameter in zooms.VIGNETTING):
                run(f"DEZ {key.parameter.upper()} F{key.number}")
        # Always enter X and the weights: when the number and type of fields stay
        # the same, CODE V keeps the old ones.
        run(f"Y{prefix} " + " ".join(_num(v) for v in y))
        run(f"X{prefix} " + " ".join(_num(v) for v in new_x))
        run("WTF " + " ".join(_num(w) for w in new_weights))
        n = len(y)
        if vignetting == "recompute":
            run("SET VIG")
        elif vignetting == "clear":
            for key in ("VUY", "VLY", "VUX", "VLX"):
                run(f"{key} " + " ".join(["0"] * n))
        after = _fields(ops)
        if vignetting == "recompute":
            warn_enlarged_beams(ops, after["fields"])

        problems = []
        if after["type"] != field_type:
            problems.append(f"field type reads back as {after['type']}, not {field_type}")
        if after["count"] != n:
            problems.append(f"{after['count']} fields read back, not {n}")
        else:
            for i, row in enumerate(after["fields"]):
                if not _close(row["y"], y[i], 1e-7):
                    problems.append(f"field {i + 1} y reads back as {row['y']}, not {y[i]}")
                if not _close(row["x"], new_x[i], 1e-7):
                    problems.append(f"field {i + 1} x reads back as {row['x']}, not {new_x[i]}")
                if not _close(row["weight"], new_weights[i]):
                    problems.append(f"field {i + 1} weight reads back as {row['weight']}")
        out: dict[str, Any] = {"before": before, "after": after, "vignetting": vignetting,
                               "codev_warnings": warnings}
        if vignetting == "keep" and before["count"] != n:
            out["warning"] = ("Vignetting factors are stored per field number and were kept, so they no longer "
                              "match the fields. Recompute them (vignetting='recompute') unless you set them yourself.")
        if errors or problems:
            out["ok"] = False
            out["error_detail"] = "; ".join(problems) or "CODE V reported errors"
        return out

    return engine.with_ops(fn)


def set_wavelengths(engine: CodeVEngine, nm: list[float], weights: list[int] | None, reference: int | None) -> dict:
    if not 1 <= len(nm) <= MAX_WAVELENGTHS:
        raise ValueError(f"Give 1 to {MAX_WAVELENGTHS} wavelengths.")
    if any(float(w) <= 0 for w in nm):
        raise ValueError("Wavelengths are in nm and must be positive.")
    if weights is not None:
        if len(weights) != len(nm):
            raise ValueError(f"weights must have one value per wavelength ({len(nm)}).")
        if any(int(w) != w or w < 0 for w in weights):
            raise ValueError("Wavelength weights are non-negative integers in CODE V.")
    if reference is not None and not 1 <= reference <= len(nm):
        raise ValueError(f"reference must be a wavelength number, 1..{len(nm)}.")

    def fn(ops: Ops) -> dict:
        zoomed = zooms.read(ops, engine.start_dir)
        if problem := zooms.refusal(zoomed, [k for k in zoomed if k.parameter in ("wavelength_weight", "reference_wavelength")]):
            return {"ok": False, "error_detail": problem + " set_wavelengths can then replace them."}
        before = _wavelengths(ops)
        errors, warnings = [], []
        for text in (["WL " + " ".join(_num(v) for v in nm)]
                     + (["WTW " + " ".join(str(int(w)) for w in weights)] if weights is not None else [])
                     + ([f"REF {int(reference)}"] if reference is not None else [])):
            r = ops.cmd(text)
            errors += r["errors"]
            warnings += r["warnings"]
        after = _wavelengths(ops)
        problems = []
        if after["count"] != len(nm):
            problems.append(f"{after['count']} wavelengths read back, not {len(nm)}")
        else:
            problems += [f"wavelength {i + 1} reads back as {row['nm']}" for i, row in enumerate(after["wavelengths"])
                         if not _close(row["nm"], nm[i], 1e-7)]
            if weights is not None:
                problems += [f"weight {i + 1} reads back as {row['weight']}" for i, row in enumerate(after["wavelengths"])
                             if not _close(row["weight"], weights[i])]
        if reference is not None and after["reference"] != reference:
            problems.append(f"reference reads back as {after['reference']}")
        out: dict[str, Any] = {"before": before, "after": after, "codev_warnings": warnings}
        if list(nm) != sorted(nm, reverse=True):
            out["note"] = "CODE V recommends entering wavelengths from red to blue (descending)."
        if errors or problems:
            out["ok"] = False
            out["error_detail"] = "; ".join(problems) or "CODE V reported errors"
        return out

    return engine.with_ops(fn)


def set_aperture(engine: CodeVEngine, kind: str, value: float) -> dict:
    if kind not in PUPIL_TYPES:
        raise ValueError(f"kind must be one of {sorted(PUPIL_TYPES)}.")
    if not float(value) > 0:
        raise ValueError("The aperture value must be positive.")
    if kind in ("na", "nao") and float(value) >= 1.5:
        raise ValueError("A numerical aperture of 1.5 or more is not physical here.")
    item = PUPIL_TYPES[kind]

    def fn(ops: Ops) -> dict:
        if kind == "nao" and _infinite_object(ops):
            return {"ok": False, "error_detail": "The object is at infinity, so an object-space NA is meaningless; "
                    "use 'epd', 'fno' or 'na'."}
        if problem := zooms.refusal(zooms.read(ops, engine.start_dir), [Key(name) for name in zooms.APERTURES]):
            return {"ok": False, "error_detail": problem}
        before = _pupil(ops)
        r = ops.cmd(f"{item} {_num(value)}")
        after = _pupil(ops)
        problems = []
        if after["type"] != kind:
            problems.append(f"pupil type reads back as {after['type']}, not {kind}")
        if not _close(after.get(kind), value, 1e-7):
            problems.append(f"{item} reads back as {after.get(kind)}, not {value}")
        out: dict[str, Any] = {"before": before, "after": after, "codev_warnings": r["warnings"],
                               "note": f"{item} is now the fixed aperture setting; the others follow from it."}
        if r["errors"] or problems:
            out["ok"] = False
            out["error_detail"] = "; ".join(problems) or "CODE V reported errors"
        return out

    return engine.with_ops(fn)


__all__ = ["get_system_data", "set_fields", "set_wavelengths", "set_aperture", "CodeVError"]
