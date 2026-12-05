"""Tolerances and compensators stored in the lens (LDM), with read-back.

Commands: ``DEF TOL Si..j`` generates CODE V's default set for a centred
system; ``<type> Sk|Si..j [Zk] [C] [V|F] [R] [L'label'] [value]`` enters one
tolerance (without a value, its default); ``CMP <type> ...`` enters a
compensator; ``DEL <type> ...``, ``DEL TOL Si..j ALL`` and ``DEL CMP ...``
delete. There is no database item per tolerance, so read-back parses
``TLI SA FUL ALL``.

Qualifiers are part of a tolerance's identity: CODE V's defaults include
rolls of cemented groups with ``R`` (``RLY S7..8 R``), and entering
``RLY S7..8`` adds a second, separate tolerance rather than changing it.

The ``v`` after a value in TLI and TOR listings marks a tolerance that TOR's
inverse-sensitivity mode may resize (qualifier ``V``, the default); without it
the tolerance is frozen at its value (``F``).

Changes are all or nothing: the lens is saved first and put back if any
command is rejected or any read-back disagrees.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from codev_mcp import snapshots
from codev_mcp.engine import CodeVEngine, Ops

NUM = r"-?\d+\.\d*(?:[eE][-+]?\d+)?"
ROW = re.compile(rf"^\s*(\d+)\s+([A-Z]{{2,4}})\s+S([\dIO]+)(?:\.\.([\dIO]+))?((?:\s+[A-Z][\w'.]*)*?)\s+({NUM})(?:\s*([a-z]))?\s*$")
TYPE = re.compile(r"^[A-Z]{2,4}$")
RESERVED = {"TOL", "CMP", "DEF", "DEL", "TLI", "TOR", "SAV", "RES", "LIS", "GO", "CAN", "END", "IN", "OUT"}
# Qualifier tokens in the order CODE V's syntax gives them.
QUALIFIER_ORDER = [("Z", re.compile(r"^Z\d+$")), ("C", re.compile(r"^C\d*$")), ("VF", re.compile(r"^[VF]$")),
                   ("R", re.compile(r"^R$")), ("L", re.compile(r"^L'[^']{0,3}'$"))]
UNITS = {
    **dict.fromkeys(("DLF", "IRR", "CYD", "CYN"), "fringes"),
    **dict.fromkeys(("BTX", "BTY", "BTI"), "radians"),
    **dict.fromkeys(("TRX", "TRY", "TIR"), "lens units (TIR)"),
    "DLN": "index", "DLV": "fraction of the V-number",
}


def units_of(kind: str) -> str:
    return UNITS.get(kind, "lens units")


def _last(ops: Ops) -> int:
    return int(ops.cv.SurfaceCount) - 1


def _surface_number(token: str, last: int) -> int:
    if token == "O":
        return 0
    if token == "I":
        return last
    return int(token)


def normalize_qualifiers(text: str | None) -> tuple[str, str | None]:
    """Qualifiers in CODE V's order, and the V/F flag split out (None if not given).

    Raises ValueError for a token CODE V would not take as a qualifier.
    """
    tokens = re.findall(r"L'[^']*'|\S+", (text or "").strip())
    slots: dict[str, str] = {}
    for raw in tokens:
        tok = raw if raw.startswith("L'") else raw.upper()
        for slot, pattern in QUALIFIER_ORDER:
            if pattern.match(tok):
                if slot in slots:
                    raise ValueError(f"qualifier {tok!r} repeats {slots[slot]!r}.")
                slots[slot] = tok
                break
        else:
            raise ValueError(f"{raw!r} is not a tolerance qualifier (Zk, C, V, F, R or L'abc').")
    flag = slots.pop("VF", None)
    return " ".join(slots[s] for s, _ in QUALIFIER_ORDER if s in slots), flag


def parse_tli(text: str, last: int) -> dict[str, Any]:
    """Tolerance and compensator rows from a ``TLI ... FUL`` listing."""
    out: dict[str, Any] = {"tolerances": [], "compensators": []}
    section = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "TOLERANCES":
            section = "tolerances"
            continue
        if stripped == "COMPENSATORS":
            section = "compensators"
            continue
        if m := re.search(r"Maximum number of compensators:\s*(\d+)", line):
            out["max_compensators"] = int(m.group(1))
        if section is None or not (m := ROW.match(line)):
            continue
        first = _surface_number(m.group(3), last)
        end = _surface_number(m.group(4), last) if m.group(4) else None
        if end is not None and end < first:
            first, end = end, first
        row: dict[str, Any] = {
            "index": int(m.group(1)),
            "type": m.group(2),
            "surface": first,
            "value": float(m.group(6)),
            "units": units_of(m.group(2)),
            "variable": m.group(7) == "v",
        }
        if end is not None:
            row["end_surface"] = end
        if m.group(5).strip():
            row["qualifiers"] = " ".join(m.group(5).split())
        out[section].append(row)
    return out


def _surfaces(first: int, end: int | None) -> str:
    return f"S{first}" if end is None or end == first else f"S{first}..{end}"


def describe(row: dict) -> str:
    text = f"{row['type']} {_surfaces(row['surface'], row.get('end_surface'))}"
    return f"{text} {row['qualifiers']}" if row.get("qualifiers") else text


def _read(ops: Ops) -> dict[str, Any]:
    last = _last(ops)
    parsed = parse_tli(ops.cmd("TLI SA FUL ALL")["output"], last)
    parsed["tolerance_count"] = int(ops.eva("(NUM TOL)"))
    parsed["compensator_count"] = int(ops.eva("(NUM CMP)"))
    return parsed


def _validate(entry: dict, last: int, what: str, need_type: bool = True) -> str | None:
    kind = entry.get("type")
    if not (kind is None and not need_type) and (not isinstance(kind, str) or not TYPE.match(kind) or kind in RESERVED):
        return f"{what}: type must be a CODE V tolerance code such as DLT, DLR, DSY (got {kind!r})."
    s, e = entry.get("surface"), entry.get("end_surface")
    if not isinstance(s, int) or not 0 <= s <= last:
        return f"{what}: surface must be 0..{last}."
    if e is not None and (not isinstance(e, int) or not s <= e <= last):
        return f"{what}: end_surface must be {s}..{last}."
    v = entry.get("value")
    if v is not None and not float(v) > 0:
        return f"{what}: value must be positive (tolerances apply as plus and minus)."
    try:
        normalize_qualifiers(entry.get("qualifiers"))
    except ValueError as exc:
        return f"{what}: {exc}"
    return None


def _find(rows: list[dict], kind: str | None, first: int, end: int | None, qualifiers: str | None,
          any_qualifiers: bool = False) -> list[dict]:
    """Rows with this type, range and qualifiers (V/F aside: TLI shows them as the 'v' flag)."""
    end = None if end == first else end
    want = normalize_qualifiers(qualifiers)[0]
    return [r for r in rows if (kind is None or r["type"] == kind) and r["surface"] == first
            and r.get("end_surface") == end and (any_qualifiers or r.get("qualifiers", "") == want)]


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 + 1e-6 * abs(b)


def _entry_command(prefix: str, entry: dict) -> str:
    quals, flag = normalize_qualifiers(entry.get("qualifiers"))
    parts = [prefix + entry["type"], _surfaces(entry["surface"], entry.get("end_surface"))]
    # CODE V's order: Zk C V|F R L'label'.
    tokens = quals.split()
    head = [t for t in tokens if t[0] in "ZC" and not t.startswith("L'")]
    tail = [t for t in tokens if t not in head]
    parts += head + ([flag] if flag else []) + tail
    if entry.get("value") is not None:
        parts.append(f"{float(entry['value']):.12g}")
    return " ".join(parts)


def _backup(engine: CodeVEngine) -> Path:
    folder = Path(engine.start_dir) / "tolerancing"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "before-tolerance-change.len"


def _atomic(engine: CodeVEngine, ops: Ops, change: Callable[[], dict]) -> dict:
    """Run ``change``; if it reports rejected or failed steps, put the lens back."""
    backup = _backup(engine)
    backup.unlink(missing_ok=True)
    fingerprint = snapshots.fingerprint(ops)
    r = ops.cmd(f'sav "{backup}"')
    if r["errors"] or not backup.is_file():
        return {"ok": False, "error_detail": "Could not save a copy of the lens before the change; nothing was changed.",
                "codev_errors": r["errors"]}
    out = change()
    if out.get("rejected") or out.get("failed") or out.get("still_present"):
        _, errors, warnings = ops.soft(lambda: ops.cmd(f'res "{backup}"'))
        diffs = snapshots._differences(fingerprint, snapshots.fingerprint(ops))
        state = _read(ops)
        out.update(ok=False, tolerance_count=state["tolerance_count"], compensator_count=state["compensator_count"])
        if errors or diffs:
            out["rolled_back"] = False
            out["restore_problem"] = {"errors": errors, "differences": diffs[:10], "copy": str(backup)}
        else:
            out["rolled_back"] = True
            out["note"] = "Nothing was changed: the lens was put back as it was before this call."
    if out.get("rolled_back") is not False:
        backup.unlink(missing_ok=True)
    return out


def list_tolerances(engine: CodeVEngine) -> dict:
    def fn(ops: Ops) -> dict:
        out = _read(ops)
        out["note"] = ("variable: TOR's inverse-sensitivity mode may resize it; otherwise it is frozen at its value. "
                       "qualifiers are part of a tolerance's identity (e.g. R on a cemented roll): give them to "
                       "set_tolerances or delete_tolerances to address that row. index is the number TLI gives; it "
                       "shifts when tolerances are deleted.")
        return out
    return engine.with_ops(fn)


def set_tolerances(engine: CodeVEngine, defaults: dict | None, tolerances: list[dict],
                   compensators: list[dict]) -> dict:
    def fn(ops: Ops) -> dict:
        last = _last(ops)
        problems = []
        if defaults is not None:
            a, b = defaults.get("first"), defaults.get("last")
            if not (isinstance(a, int) and isinstance(b, int) and 0 <= a <= b <= last):
                problems.append(f"defaults: first and last must satisfy 0 <= first <= last <= {last}.")
        problems += [p for i, t in enumerate(tolerances) if (p := _validate(t, last, f"tolerances[{i}]"))]
        problems += [p for i, c in enumerate(compensators) if (p := _validate(c, last, f"compensators[{i}]"))]
        if problems:
            return {"ok": False, "error_detail": " ".join(problems)}
        if not (defaults or tolerances or compensators):
            return {"ok": False, "error_detail": "Nothing to set: give defaults, tolerances or compensators."}

        steps: list[tuple[str, str, dict | None]] = []
        if defaults is not None:
            steps.append(("defaults", f"DEF TOL S{defaults['first']}..{defaults['last']}", None))
        steps += [("tolerance", _entry_command("", t), t) for t in tolerances]
        steps += [("compensator", _entry_command("CMP ", c), c) for c in compensators]

        def change() -> dict:
            initial = _read(ops)
            rejected = []
            for _kind, command, _entry in steps:
                r = ops.cmd(command)
                if r["errors"]:
                    rejected.append({"command": command, "errors": r["errors"]})
            state = _read(ops)
            applied, failed, notes = [], [], []
            for kind, command, entry in steps:
                if kind == "defaults":
                    continue
                section = "tolerances" if kind == "tolerance" else "compensators"
                rows = state[section]
                found = _find(rows, entry["type"], entry["surface"], entry.get("end_surface"), entry.get("qualifiers"))
                flag = normalize_qualifiers(entry.get("qualifiers"))[1]
                if not found:
                    failed.append({"command": command, "reason": "not in the lens after the command"})
                elif entry.get("value") is not None and not _same(found[0]["value"], float(entry["value"])):
                    failed.append({"command": command, "reason": f"read back {found[0]['value']}"})
                elif flag is not None and found[0]["variable"] != (flag == "V"):
                    failed.append({"command": command, "reason": f"read back as {'variable' if found[0]['variable'] else 'frozen'}"})
                else:
                    applied.append({"command": command, "read_back": found[0]})
                    # Same type and range under other qualifiers: usually a duplicate by mistake.
                    others = [r for r in _find(initial[section], entry["type"], entry["surface"],
                                               entry.get("end_surface"), None, any_qualifiers=True)
                              if r.get("qualifiers", "") != found[0].get("qualifiers", "")]
                    if others:
                        notes.append(f"{command}: the lens also has {', '.join(describe(o) for o in others)}; "
                                     "pass its qualifiers to change that one instead of adding another.")
            out: dict[str, Any] = {"applied": applied, "tolerance_count": state["tolerance_count"],
                                   "compensator_count": state["compensator_count"]}
            if defaults is not None:
                out["defaults_added"] = state["tolerance_count"] - initial["tolerance_count"]
            for key, value in (("rejected", rejected), ("failed", failed), ("notes", notes)):
                if value:
                    out[key] = value
            return out

        return _atomic(engine, ops, change)
    return engine.with_ops(fn)


def delete_tolerances(engine: CodeVEngine, tolerances: list[dict], compensators: list[dict],
                      everything: bool) -> dict:
    def fn(ops: Ops) -> dict:
        last = _last(ops)
        problems = [p for i, t in enumerate(tolerances) if (p := _validate(t, last, f"tolerances[{i}]", False))]
        problems += [p for i, c in enumerate(compensators) if (p := _validate(c, last, f"compensators[{i}]", False))]
        if problems:
            return {"ok": False, "error_detail": " ".join(problems)}
        if not (everything or tolerances or compensators):
            return {"ok": False, "error_detail": "Nothing to delete: give tolerances, compensators or everything."}
        commands = [f"DEL TOL S0..{last} ALL", f"DEL CMP S0..{last}"] if everything else []
        # DEL takes no V|F flag.
        tol_refs = [{**t, "qualifiers": normalize_qualifiers(t.get("qualifiers"))[0]} for t in tolerances]
        cmp_refs = [{**c, "qualifiers": normalize_qualifiers(c.get("qualifiers"))[0]} for c in compensators]
        for t in tol_refs:
            commands.append(_entry_command("DEL ", t) if t.get("type") else
                            f"DEL TOL {_surfaces(t['surface'], t.get('end_surface'))}")
        for c in cmp_refs:
            commands.append(_entry_command("DEL CMP ", c) if c.get("type") else
                            f"DEL CMP {_surfaces(c['surface'], c.get('end_surface'))}")

        def change() -> dict:
            rejected = []
            for command in commands:
                r = ops.cmd(command)
                if r["errors"]:
                    rejected.append({"command": command, "errors": r["errors"]})
            state = _read(ops)
            remaining = []
            for section, refs, prefix in (("tolerances", tol_refs, ""), ("compensators", cmp_refs, "CMP ")):
                for t in refs:
                    remaining += [prefix + describe(r) for r in _find(
                        state[section], t.get("type"), t["surface"], t.get("end_surface"), t.get("qualifiers"),
                        any_qualifiers=not t.get("type"))]
            if everything and (state["tolerance_count"] or state["compensator_count"]):
                remaining.append(f"{state['tolerance_count']} tolerances and {state['compensator_count']} compensators")
            out: dict[str, Any] = {"commands": commands, "tolerance_count": state["tolerance_count"],
                                   "compensator_count": state["compensator_count"]}
            if rejected:
                out["rejected"] = rejected
            if remaining:
                out["still_present"] = remaining
            return out

        return _atomic(engine, ops, change)
    return engine.with_ops(fn)


__all__ = ["parse_tli", "list_tolerances", "set_tolerances", "delete_tolerances", "describe",
           "normalize_qualifiers", "units_of"]
