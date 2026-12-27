"""What in a lens is hard or impossible to make, from its thicknesses and diameters.

The measurements are in thickness.py. The default limits are common shop rules
of thumb, not facts about any supplier, and results say so. Whatever cannot be
judged is listed as such, apart from the verdict on what was: only a lens
that was judged throughout gets a plain pass.
"""

from __future__ import annotations

import math
from typing import Any

from codev_mcp import compliance, thickness
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.optimize import EQUALITY_TOLERANCE

NEAR = 0.10  # within this fraction of a limit counts as near it
# Millimetres. A small part can have a thinner edge, so the default follows the diameter between two bounds. These
# defaults flag 6% of the elements in CODE V's sample lenses; a flat 1 mm edge and a ratio of 20 flagged half the lenses.
EDGE_SHARE, EDGE_LEAST, EDGE_MOST = 0.01, 0.2, 0.5
CENTER = 0.3
RATIO = 30.0  # diameter to centre thickness
BLOCK = 3.0  # centre thickness to diameter
MATCH = 0.01  # difference in sag between two cemented surfaces, which the cement would have to fill
GROWTH = 10.0  # per cent
RULE = "rule of thumb"
NOTE = ("verdict is about what was judged: fail if something is impossible or beyond a limit that was given; review if it is "
        "only beyond a rule of thumb; pass if everything was judged and nothing is; pass_where_judged if nothing is, but "
        "not_judged lists parts of the lens that could not be judged and may not be fine; nothing_judged. Limits marked 'rule of "
        "thumb' are common shop values, not facts about the user's supplier: ask for the "
        "supplier's own and pass them. edge_thickness is that of the finished element: both surfaces at its full "
        "diameter, a concave one flat outside its clear aperture, with no allowance added for mounting. diameter_from "
        "says what set the diameter: a user aperture, the ray footprint (without a user aperture) or an edge aperture. "
        "codev_edge_thickness is CODE V's (ET), each surface at its own ray footprint, which optimize's min_edge holds. "
        "Only thicknesses, diameters, air gaps and whether cemented radii match are judged: not steepness, aspheric shape, "
        "tolerances, cost, the cement, or the stress between cemented glasses that expand differently.")
SEVERITY = ("impossible", "beyond_limit", "near_limit")


def check(engine: CodeVEngine, limits: dict[str, float | None], snapshot: str | None = None) -> dict:
    given = {k: v for k, v in limits.items() if v is not None}
    for name, value in given.items():
        if not math.isfinite(value) or value < 0 or (value == 0 and name.startswith("max_diameter")):
            return {"ok": False, "error_detail": f"{name} must be a positive number, not {value}."}

    def look(ops: Ops) -> dict:
        zooms = thickness.active_zooms(ops)
        parts = thickness.quietly(ops, lambda: thickness.measure(ops, zooms))
        unit = str(ops.eva("(DIM)")).strip()
        return {**parts, "unit": unit, "mm": thickness.UNITS_MM.get(unit, 1.0), "title": str(ops.eva("(TIT)"))}

    now = engine.with_ops(look)
    if not now["ok"]:
        return now
    judge = _Judge(given, now["mm"])
    not_judged = now["not_judged"]
    for e in now["elements"]:
        judge.element(e)
        not_judged += [{"surfaces": e["surfaces"], "reason": e.pop(k)} for k in ("unmeasured", "glass_not_judged") if k in e]
    for g in now["air_gaps"]:
        judge.gap(g)
        if "unmeasured" in g:
            not_judged.append({"surfaces": g["surfaces"], "reason": "the air gap: " + g.pop("unmeasured")})
    for i in now["cemented"]:
        judge.interface(i)
        if "unmeasured" in i:
            not_judged.append({"surfaces": i["surfaces"], "reason": "the cemented interface: " + i.pop("unmeasured")})
    if not now["elements"]:
        not_judged.append({"surfaces": [], "reason": "the lens has no elements of glass"})

    warnings = list(now["warnings"])
    if snapshot is not None:
        then = compliance.on_snapshot(engine, snapshot, look)
        if not then["ok"]:
            return then
        reason = then.get("failed") or _not_comparable(now, then)
        if then.get("failed") and "No snapshot named" in reason:
            return {"ok": False, "error_detail": reason}
        if reason:
            not_judged.append({"surfaces": [], "reason": f"diameters against snapshot {snapshot!r}: {reason}"})
        else:
            judge.growth(then["clear"], now["clear"], snapshot)
            if then["title"] != now["title"]:
                warnings.append(f"The snapshot is of a lens titled {then['title']!r}, and this one is {now['title']!r}.")

    findings = sorted(judge.findings, key=lambda f: SEVERITY.index(f["severity"]))
    counts = {s: sum(f["severity"] == s for f in findings) for s in SEVERITY}
    # A rule of thumb says what to look at. Only what cannot exist, or breaks a limit of the user's, fails.
    failed = any(f["severity"] == "impossible" or f["severity"] == "beyond_limit" and f["limit_from"] == "given"
                 for f in findings)
    parts = {"elements": now["elements"], "air_gaps": now["air_gaps"], "cemented_interfaces": now["cemented"]}
    judged = {"elements": sum(e["edge_thickness"] is not None for e in now["elements"]),
              "air_gaps": sum(g["edge"] is not None for g in now["air_gaps"]),
              "cemented_interfaces": sum(i["status"] != "not_judged" for i in now["cemented"])}
    verdict = ("fail" if failed else "review" if counts["beyond_limit"] else "nothing_judged" if not any(judged.values())
               else "pass_where_judged" if not_judged else "pass")
    return {
        "ok": True, "verdict": verdict, "summary": _summary(verdict, counts, parts, judged, not_judged),
        "counts": {"elements": len(now["elements"]), **counts, "not_judged": len(not_judged), "judged": judged},
        "findings": findings, "not_judged": not_judged, **parts,
        "limits": judge.limits(snapshot), "units": {"M": "mm", "C": "cm", "I": "in"}.get(now["unit"], now["unit"]),
        "note": NOTE, "errors": now["errors"], "warnings": warnings}


def _summary(verdict: str, counts: dict[str, int], parts: dict[str, list], judged: dict[str, int], not_judged: list[dict]) -> str:
    """The verdict in words, with what it does not cover."""
    of = ", ".join(f"{judged[k]} of {len(rows)} {k.replace('_', ' ')}" for k, rows in parts.items() if rows)
    found = ", ".join(f"{n} {kind.replace('_', ' ')}" for kind, n in counts.items() if n)
    if verdict == "nothing_judged":
        said = "Nothing could be judged."
    elif verdict in ("fail", "review"):
        said = f"Judged {of}: {found}. " + ("It cannot be made as it is, or breaks a limit given." if verdict == "fail" else
                                            "Beyond a rule of thumb: ask the supplier.")
    else:
        said = f"Judged {of}: nothing is beyond a limit" + (f" ({found})." if found else ".")
    if not_judged:
        said += " Not judged, and not to be taken as fine: " + "; ".join(dict.fromkeys(x["reason"] for x in not_judged)) + "."
    if judged["cemented_interfaces"]:
        said += " The cement, and stress between cemented glasses that expand differently, are not covered."
    return said


def _not_comparable(now: dict, then: dict) -> str | None:
    if now["unit"] != then["unit"]:
        return "it is in other units"
    # Changed glasses do not matter, a changed order of glass and air does.
    if [g in ("", "AIR") for g in now["glass"]] != [g in ("", "AIR") for g in then["glass"]]:
        return "it does not have the same elements at the same surface numbers"
    return None


class _Judge:
    def __init__(self, given: dict[str, float], mm: float) -> None:
        self.given, self.mm = given, mm
        self.findings: list[dict[str, Any]] = []

    def _length(self, name: str, default_mm: float) -> float:
        return self.given.get(name, default_mm / self.mm)

    def _min_edge(self, diameter: float) -> float:
        return self._length("min_edge", min(EDGE_MOST, max(EDGE_LEAST, EDGE_SHARE * diameter * self.mm)))

    def limits(self, snapshot: str | None) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "min_edge": f"{EDGE_SHARE:.0%} of the diameter, but at least {EDGE_LEAST:g} mm and at most {EDGE_MOST:g} mm",
            "min_center": CENTER / self.mm, "max_diameter_to_thickness": RATIO, "max_thickness_to_diameter": BLOCK,
            "min_air_gap": 0.0, "max_cemented_mismatch": MATCH / self.mm, **({"max_growth_percent": GROWTH} if snapshot is not None else {})}
        return {k: {"value": self.given[k], "from": "given"} if k in self.given else {"value": v, "from": RULE}
                for k, v in defaults.items()}

    def _source(self, name: str) -> str:
        return "given" if name in self.given else RULE

    def _add(self, row: dict[str, Any], name: str, what: str, value: float, limit: float, surfaces: list[int], message: str,
             highest: bool = False, impossible: str | None = None, **more: Any) -> float:
        """Record a finding if the value is beyond its limit or near it. Returns the margin."""
        margin = limit - value if highest else value - limit
        source = self._source(name)
        said = "limit given" if source == "given" else f"usual limit (a {RULE})"
        if impossible and (value < 0 or value == 0 and limit > 0 and what != "air_gap"):
            severity, message = "impossible", impossible
        elif margin < -EQUALITY_TOLERANCE * abs(limit):
            severity, message = "beyond_limit", f"{message} is {'above' if highest else 'below'} the {said}"
        elif margin <= NEAR * abs(limit):
            severity, message = "near_limit", f"{message} is at or near the {said}"
        else:
            return margin
        self.findings.append({"what": what, "severity": severity, "surfaces": surfaces, "value": value, "limit": limit,
                              "limit_from": source, "margin": margin, "message": message + ".", **more})
        if row["status"] not in SEVERITY or SEVERITY.index(severity) < SEVERITY.index(row["status"]):
            row["status"] = severity
        return margin

    def element(self, e: dict[str, Any]) -> None:
        e["status"] = "not_judged" if "unmeasured" in e or "glass_not_judged" in e else "ok"
        a, b = e["surfaces"]
        name, diameter, center = f"The element at surfaces {a}-{b}: its", e["diameter"], e["center_thickness"]
        if center is not None:
            self._add(e, "min_center", "center_thickness", center, self._length("min_center", CENTER), [a, b],
                      f"{name} centre thickness", impossible=f"{name} centre thickness is zero or negative")
            if center > 0 and diameter:
                self._add(e, "max_diameter_to_thickness", "diameter_to_thickness", diameter / center,
                          self.given.get("max_diameter_to_thickness", RATIO), [a, b],
                          f"{name} ratio of diameter to centre thickness (it bends while it is polished)", highest=True)
                self._add(e, "max_thickness_to_diameter", "thickness_to_diameter", center / diameter,
                          self.given.get("max_thickness_to_diameter", BLOCK), [a, b],
                          f"{name} ratio of centre thickness to diameter", highest=True)
        if e["edge_thickness"] is not None:
            e["edge_margin"] = self._add(
                e, "min_edge", "edge_thickness", e["edge_thickness"], self._min_edge(diameter), [a, b], f"{name} edge thickness",
                impossible=f"{name} surfaces cross or meet at the edge, inside its diameter of {diameter:.6g}")
        if "thinnest" in e:
            self._add(e, "min_center", "thinnest", e["thinnest"], self._length("min_center", CENTER), [a, b],
                      f"{name} smallest thickness, between centre and edge,",
                      impossible=f"{name} surfaces cross between centre and edge")

    def gap(self, g: dict[str, Any]) -> None:
        g["status"] = "not_judged" if "unmeasured" in g else "ok"
        if g["axial"] is None:
            return
        b, c = g["surfaces"]
        value, where = min((g[k], k) for k in ("axial", "edge") if g[k] is not None)
        name = f"The air gap between surfaces {b} and {c}, {'on the axis' if where == 'axial' else 'at the edge'},"
        if abs(value) <= thickness.TOUCH / self.mm:
            value, name = 0.0, f"{name} where they touch,"
        self._add(g, "min_air_gap", "air_gap", value, self._length("min_air_gap", 0.0), [b, c], name,
                  impossible=f"Surfaces {b} and {c} of neighbouring elements cross "
                             + ("on the axis" if where == "axial" else "at the edge"),
                  **({"zoom": g["zoom"]} if "zoom" in g else {}))

    def interface(self, i: dict[str, Any]) -> None:
        i["status"] = "not_judged" if "unmeasured" in i else "ok"
        if "radii_mismatch" not in i:
            return  # one shared surface: its radius matches itself
        b, c = i["surfaces"]
        crossing = i["thinnest"] < -thickness.TOUCH / self.mm
        self._add(i, "max_cemented_mismatch", "cemented_radii", i["thinnest"] if crossing else abs(i["radii_mismatch"]),
                  MATCH / self.mm, [b, c], f"The cemented surfaces {b} and {c} do not match: how much their distance varies, "
                  f"{abs(i['radii_mismatch']):.3g} within the clear aperture,", highest=True, impossible=f"The cemented surfaces "
                  f"{b} and {c} cross within the clear aperture: their radii do not match" if crossing else None)

    def growth(self, then: dict[int, float | None], now: dict[int, float | None], snapshot: str) -> None:
        most = self.given.get("max_growth_percent", GROWTH)
        for s, size in now.items():
            old = then.get(s)
            if size is None or not old:
                continue
            percent = 100 * (size / old - 1)
            if percent > most:
                self.findings.append({
                    "what": "diameter_growth", "severity": "beyond_limit", "surfaces": [s], "value": 2 * size,
                    "before": 2 * old, "percent": round(percent, 1), "limit": most,
                    "limit_from": self._source("max_growth_percent"), "margin": round(most - percent, 1),
                    "message": f"The clear diameter of surface {s} grew by {percent:.0f}% since snapshot {snapshot!r}."})
