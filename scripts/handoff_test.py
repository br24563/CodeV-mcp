"""Write handoff reports on a live engine, and check them against CODE V's own listings.

    .venv\\Scripts\\python.exe scripts\\handoff_test.py [triplet|zoom|asphere|mirrors] [--keep FOLDER]

``triplet`` runs the tolerance analysis and a Monte Carlo first, and compares
every number of its report that CODE V lists with that listing. The others
write the report of a zoom lens, of a lens with aspheres and of a mirror
system. The parts can run side by side, each with a licence seat. --keep puts
the reports in a folder, to look at them; they are deleted otherwise.
"""

import csv
import html
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server, settings  # noqa: E402

own_folder = settings.data_dir() / f"handoff-test-{os.getpid()}"
os.environ["CODEV_START_DIR"] = str(own_folder)
server.engine.start_dir = str(own_folder)
keep = Path(sys.argv[sys.argv.index("--keep") + 1]) if "--keep" in sys.argv else None
folder = keep or own_folder / "reports"
failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def words(cell: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split())


def sections(path: str) -> dict[str, str]:
    page = Path(path).read_text(encoding="utf-8")
    return {words(m[1]): m[2] for m in re.finditer(r"<section><h2>(.*?)</h2>(.*?)</section>", page, re.S)}


def tables(section: str) -> list[list[list[str]]]:
    return [[[words(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)] for row in re.findall(r"<tr>(.*?)</tr>", t, re.S)]
            for t in re.findall(r"<table.*?</table>", section, re.S)]


def number(text: str) -> float:
    return 1e18 if text.lower() in ("infinity", "inf") else float(text)


def listed_as(shown: str, listed: str) -> bool:
    """Whether the report's number, with its many digits, is the one CODE V lists with its few."""
    a, b = number(shown), number(listed)
    if abs(b) >= 1e10:
        return abs(a) >= 1e10
    digits = len(listed.split(".")[1]) if "." in listed and "E" not in listed.upper() else None
    return abs(a - b) <= (0.51 * 10 ** -digits if digits is not None else 1e-5 * abs(b)) + 1e-12


def write(name: str, **given) -> tuple[dict, dict[str, str], list[dict]]:
    folder.mkdir(parents=True, exist_ok=True)
    r = server.write_handoff_report(path=str(folder / f"{name}.html"), overwrite=True, **given)
    check(f"{name}: written", r["ok"], r)
    if not r["ok"]:
        return r, {}, []
    print("     ", {s["section"]: s["status"] for s in r["sections"]}, r["verdicts"])
    check(f"  no errors; CODE V's word on {len(r.get('glass_notices', []))} glass(es)", not r["errors"] and not [
        w for w in r["warnings"] if "no longer available" in w], r)
    rows = list(csv.DictReader(Path(r["prescription"]).read_text(encoding="utf-8-sig").splitlines()))
    table = server.get_surface_table()["surfaces"]
    units = server.get_system_data()["units"]
    same = all(float(a[f"radius_{units}"]) in (b["radius"], float("inf")) and (a["glass"] or "") == (b["glass"] or "")
               and float(a[f"thickness_{units}"]) in (b["thickness"], float("inf")) for a, b in zip(rows, table))
    check(f"  the table has all {len(table)} surfaces with every digit", same and len(rows) == len(table))
    shown = tables(sections(r["report"])["Prescription"])[0][1:]
    against_listing(shown)
    return r, sections(r["report"]), rows


def against_listing(shown: list[list[str]]) -> None:
    """Radius, thickness and glass of every surface, against CODE V's own listing (LIS)."""
    text = server.run_command("LIS")["output"].split("SPECIFICATION DATA")[0]
    rows = [m.groups() for m in re.finditer(r"^\s*>?\s*(OBJ|STO|IMG|\d+):\s+(\S+)\s+(\S+)(?:\s+(?:REFL|TIRO?))?(?:\s+([A-Z'][\w.':]*[A-Z0-9'][\w.':]*))?", text, re.M)]
    wrong = [(a, b) for a, b in zip(shown, rows) if not (listed_as(a[2], b[1]) and listed_as(a[3], b[2]))
             or b[3] and b[3] not in ("REFL",) and a[4] and a[4].strip("'") not in b[3].strip("'") and b[3].strip("'") not in a[4].strip("'")]
    check(f"  radii, thicknesses and glasses of {len(rows)} surfaces as in CODE V's listing", len(rows) == len(shown) and not wrong, wrong[:4])


def triplet() -> None:
    server.open_lens("cv_lens:cooke1")
    server.set_requirements([server.Requirement(quantity="efl", target=50, tolerance=0.5), server.Requirement(quantity="fno", max=4.6),
                             server.Requirement(quantity="rms_spot_diameter", max=0.045), server.Requirement(
                                 quantity="mtf", frequency=30, min=0.3)])
    server.set_tolerances(defaults=server.SurfaceRange(first=1, last=6),
                          compensators=[server.ToleranceEntry(type="DLZ", surface=7)])
    tor = server.tolerance_analysis()
    check("tolerance analysis", tor["ok"], tor)
    mc = server.monte_carlo(trials=60, threshold=0.06)
    check("Monte Carlo", mc["ok"], mc)
    r, page, rows = write("cooke-triplet", note="Sample report of codev-mcp, on CODE V's own sample lens.")
    status = {s["section"]: s["status"] for s in r["sections"]}
    check("  nothing is missing", r["complete"] and all(v in ("included", "none in the lens", "not zoomed") for v in status.values()), r)

    first = {row[0]: row[1] for row in tables(page["System"])[0]}
    text = server.run_command("LIS")["output"]
    conjugates = dict(re.findall(r"^\s+(EFL|FNO|OAL|IMG DIS|DIA)\s+(-?[\d.]+)", text.split("INFINITE CONJUGATES")[1].split("EXIT PUPIL")[0], re.M))
    pairs = {"Focal length (mm)": "EFL", "F-number": "FNO", "Length, first to last surface (mm)": "OAL", "Last surface to image (mm)": "IMG DIS",
             "Entrance pupil diameter (mm)": "DIA"}
    wrong = {a: (first[a], conjugates[b]) for a, b in pairs.items() if not listed_as(first[a], conjugates[b])}
    check(f"  first-order data as listed: {conjugates}", not wrong, wrong)
    spec = {k: v.split() for k, v in re.findall(r"^\s+(YAN|WL|WTW|VUY|VLY)\s+([-\d. ]+?)\s*$", text, re.M)}
    fields, waves = tables(page["Fields and wavelengths"])
    check("  fields, vignetting and wavelengths as listed", all(
        listed_as(row[k], v) for key, k in (("YAN", 2), ("VUY", 4), ("VLY", 5)) for row, v in zip(fields[1:], spec[key])) and all(
        listed_as(row[1], v) for row, v in zip(waves[1:], spec["WL"])), spec)
    glasses = {m[1]: m[2].split() for m in re.finditer(r"^\s+(\w+_\w+)\s+((?:\d\.\d+\s*)+)$", text.split("REFRACTIVE INDICES")[1], re.M)}
    shown = {row[0]: row[2:] for row in tables(page["Prescription"])[1][1:]}
    check(f"  indices of {len(glasses)} glasses as listed", glasses.keys() == shown.keys() and all(
        listed_as(a, b) for g in glasses for a, b in zip(shown[g], glasses[g])), [glasses, shown])
    listing = server.run_command("TLI SA FUL ALL")["output"]
    listed = re.findall(r"^\s*\d+\s+([A-Z]{3})\s+S([\dIO.]+)[^\d\n]*?\s(-?\d+\.\d*(?:E[-+]?\d+)?)", listing, re.M)
    found = [row for t in tables(page["Tolerances"]) for row in t[1:]]
    bad = [(a, b) for a, b in zip(found, listed) if a[0].split()[0] != b[0] or abs(float(a[3]) - float(b[2])) > 1e-6]
    check(f"  {len(listed)} tolerances and compensators as listed", len(found) == len(listed) > 30 and not bad, bad[:4])
    as_built = tables(page["Expected as-built performance"])[0][1:]
    check("  as-built performance is what TOR gave", all(float(a[3]) == round(f["with_tolerances_97_7"], 6) for a, f in zip(as_built, tor["fields"])))
    check(f"  the yield is Monte Carlo's: {mc['yield_all_fields']}", f"{100 * mc['yield_all_fields']:.4g}%" in words(page["Monte Carlo yield"]))
    edges = tables(page["Elements and air gaps"])[0][1:]
    mf = server.check_manufacturability()["elements"]
    check("  edge and centre thicknesses are check_manufacturability's", all(
        abs(float(a[3]) - e["center_thickness"]) < 1e-5 and abs(float(a[4]) - e["edge_thickness"]) < 1e-5 for a, e in zip(edges, mf)) and len(edges) == 3)
    check("  the spec sheet's verdict", r["verdicts"]["requirements"] == server.check_requirements()["verdict"])
    server.set_surface(2, thickness=5.3)
    r, page, _ = write("cooke-triplet-changed")
    check("  after a change of the lens, the old runs are not shown", "changed since" in words(page["Monte Carlo yield"]) and "%" not in words(
        page["Monte Carlo yield"]))


def zoom() -> None:
    server.open_lens("cv_lens:movie")
    r, page, rows = write("zoom-lens")
    data = server.get_system_data()["zoom"]
    shown = {row[0]: row[1:] for row in tables(page["Zoom positions"])[0][1:]}
    gaps = [v for v in data["values"] if v["parameter"] == "thickness" and "surface" in v]
    check(f"  {len(gaps)} moving spaces at {data['positions']} positions", gaps and all(
        abs(float(a) - b) < 1e-8 for v in gaps for a, b in zip(shown[f"thickness of surface {v['surface']}"], v["values"])), shown)
    listing = server.run_command("LIS")["output"]
    check("  as in CODE V's listing", all(re.search(rf"THI\s+S?{v['surface']}\b", listing) for v in gaps))
    check("  and in the table", all(float(rows[v["surface"]][f"thickness_mm Z{z}"]) == v["values"][z - 1] for v in gaps
                                    for z in range(2, data["positions"] + 1)))


def asphere() -> None:
    server.open_lens("cv_lens:cooke1")
    server.run_command("TIT 'Triplet with aspheres (made up)'")
    server.set_asphere(2, conic=-1.25, coefficients={"r^4": 1.2345678901234e-6, "r^6": -3.25e-9, "r^10": 4.5e-14})
    server.set_asphere(6, conic=-0.4)
    r, page, rows = write("aspheric-lens")
    cells = [row for t in tables(page["Aspheres"]) for row in t]
    check("  the coefficients have every digit", ["r^4", "1.2345678901234e-06", "A"] in cells, cells)
    listing = server.run_command("LIS")["output"]
    check("  as listed", "0.123457E-05" in listing.replace(" ", "") and float(rows[2]["r^4"]) == 1.2345678901234e-6)
    # The sags from the equation as the report states it, worked out here from the figures it prints.
    heights, sags = next(t for t in tables(page["Aspheres"]) if t[0][0].startswith("Height"))
    c, k, terms = 1 / float(rows[2]["radius_mm"]), float(rows[2]["conic"]), {4: 1.2345678901234e-6, 6: -3.25e-9, 10: 4.5e-14}
    off = []
    for h, z in zip(map(float, heights[1:]), map(float, sags[1:])):
        by_hand = c * h * h / (1 + (1 - (1 + k) * c * c * h * h) ** 0.5) + sum(a * h ** n for n, a in terms.items())
        off.append(abs(by_hand - z))
    check(f"  the stated equation gives the listed sags within {max(off):.1e} mm", max(off) < 1e-7)


def mirrors() -> None:
    server.open_lens("cv_lens:threemir")
    r, page, rows = write("mirror-system")
    table = server.get_surface_table()["surfaces"]
    tilted = [s["surface"] for s in table if "decenter" in s]
    check(f"  the tilts of surfaces {tilted}", [int(row[0]) for row in tables(page["Decenters and tilts"])[0][1:]] == tilted)
    check("  mirrors are marked", [int(x["surface"]) for x in rows if "mirror" in x["role"]] == [s["surface"] for s in table if s.get("mirror")])
    wide = {int(m[1]): (float(m[2]), float(m[3])) for m in re.finditer(r"surface (\d+): REX ([\d.]+), REY ([\d.]+)", words(page["Prescription"]))}
    check(f"  the clear diameters of rectangular mirrors {sorted(wide)} are the circle around them", wide and all(
        abs(float(rows[s]["clear_diameter_mm"]) - 2 * math.hypot(*sides)) < 1e-5 and rows[s]["clear_diameter_from"] == "other aperture"
        for s, sides in wide.items()), rows)
    check("  its length is not passed off as a size", "not a size" in words(page["System"]))
    check("  what was not run is said so", "not run" in words(page["Monte Carlo yield"]) and not r["complete"])


PARTS = {f.__name__: f for f in (triplet, zoom, asphere, mirrors)}


def main() -> int:
    names = [a for a in sys.argv[1:] if a in PARTS] or list(PARTS)
    try:
        for name in names:
            PARTS[name]()
    finally:
        server.stop_session()
        shutil.rmtree(own_folder, ignore_errors=True)
    print("HANDOFF", f"FAILED: {failures}" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
