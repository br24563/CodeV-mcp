"""Exercise find_catalog_lens and insert_catalog_lens on the CODE V install and a live engine.

    .venv\\Scripts\\python.exe scripts\\catalog_lens_test.py [read|insert|neighbours|every [K/N]]

Turns CODEV_REFERENCE_TOOLS on for its own process only, and prints counts and
pass or fail, never the catalogs' data, except for the Edmund part that issue
15 names. ``read`` needs no licence. ``every`` inserts a sample of parts of
every vendor both ways round and counts those that read back exactly.
"""

import json
import math
import os
import random
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import catalog_lenses, reference, server, settings  # noqa: E402

own_folder = settings.data_dir() / f"catalog-test-{os.getpid()}"
os.environ["CODEV_START_DIR"] = str(own_folder)
server.engine.start_dir = str(own_folder)
PART = "49353"  # the achromat of issue 15
failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def value(expression: str) -> float:
    return server.evaluate(expression)["value"]


def read() -> None:
    install = reference.find_install_dir()
    t0 = time.time()
    every = catalog_lenses.catalogs(install)
    parts = [p for ps in every.values() for p in ps]
    print(f"     {len(every)} catalogs, {len(parts)} parts, read in {time.time() - t0:.1f} s:", {v: len(p) for v, p in every.items()})
    readable = [p for p in parts if len(p.surfaces()) >= 2]
    check(f"{len(readable)} of {len(parts)} parts are read as lenses", len(readable) > 0.97 * len(parts),
          Counter(p.vendor for p in parts if len(p.surfaces()) < 2))
    check("every vendor has a name and a dated catalog", all(len(p[0].vendor_name) > 3 and any(c.isdigit() for c in p[0].catalog)
                                                             for p in every.values()), {v: p[0].vendor_name for v, p in every.items()})
    print("     forms:", Counter(p.form() for p in parts))
    sized = [p for p in readable if all("clear_aperture" in r or "clear_half_width_x" in r for r in p.surfaces())]
    check(f"{len(sized)} have a clear aperture on every surface", len(sized) > 0.95 * len(readable))
    r = server.find_catalog_lens(part="49-353", vendor="Edmund")
    rows = r["parts"][0]["surfaces"] if r["ok"] else []
    check("Edmund 49-353 as in issue 15: 24.470, 11.000, SBaH11, clear 12.000, edge 12.500", r["ok"] and rows[0] == {
        "radius": 24.47, "thickness": 11.0, "glass": "SBaH11", "clear_aperture": 12.0, "edge_aperture": 12.5} and len(rows) == 3, r)
    r = server.find_catalog_lens(part="47-122", vendor="Edmund")
    check("the cube beamsplitter 47-122 is not there, with a clear answer", not r["ok"] and "cube" in r["error_detail"])
    r = server.find_catalog_lens(efl=-100, diameter=25, form="biconcave")
    check(f"biconcave near -100 mm, 25 mm: {r['found']} found", r["ok"] and r["found"] > 0 and all(
        abs(p["efl"] + 100) <= 10 and p["form"] == "biconcave" for p in r["parts"]))
    os.environ.pop("CODEV_REFERENCE_TOOLS")
    check("off without the setting", not server.find_catalog_lens(part=PART)["ok"] and not server.insert_catalog_lens(PART, 1)["ok"])
    os.environ["CODEV_REFERENCE_TOOLS"] = "true"


def bench() -> None:
    """Collimated light on a stop, for one lens in front of the image."""
    server.run_command("LEN NEW; DIM M; EPD 10; WL 587.6; YAN 0; THI S1 5")
    server.run_command("PIM")


def insert() -> None:
    focus = {}
    for turned in (False, True):
        bench()
        r = server.insert_catalog_lens(PART, 2, reversed=turned, space_before=5)
        check(f"Edmund {PART} inserted, reversed {turned}: {r.get('orientation', {}).get('faces_object')}", r["ok"], r)
        focus[turned] = value("(THI S4)")
        check("  its real size is in the lens", value("(CIR S2)") == 12.0 and value("(CIR EDG S2)") == 12.5 and value("(CIR EDG S4)") == 12.5)
        check("  the element is drawn at its real size", server.check_manufacturability()["elements"][0]["diameter"] == 25.0)
        check("  the image solve was kept", server.get_surface_table()["surfaces"][4]["thickness"] == focus[turned] and focus[turned] > 10, focus)
        if not turned:
            check("  focal length 35 mm as listed", abs(value("(EFL)") - 35) < 0.1, value("(EFL)"))
    check(f"turning it moves the paraxial focus by {focus[True] - focus[False]:.2f} mm, as in the issue (34.97 - 28.14)",
          abs(focus[True] - focus[False] - 6.83) < 0.01, focus)
    server.open_lens("cv_lens:cooke1")
    table = server.get_surface_table()["surfaces"]
    r = server.insert_catalog_lens(PART, 5, space_after=1.5)
    now = server.get_surface_table()["surfaces"]
    keep = ("radius", "glass")
    check("between two elements of the triplet, the rest unchanged", r["ok"] and len(now) == len(table) + 3 and all(
        now[k if k < 5 else k + 3][key] == table[k][key] for k in range(len(table)) for key in keep) and now[7]["thickness"] == 1.5, r)
    r = server.insert_catalog_lens(PART, 2)
    check("inside an element: refused", not r["ok"] and "inside" in r["error_detail"], r)
    server.run_command("DIM I")
    r = server.insert_catalog_lens(PART, 5, reversed=True)
    check("in a lens in inches", r["ok"] and math.isclose(r["inserted"][-1]["radius"], -24.47 / 25.4, rel_tol=1e-9), r)
    server.open_lens("cv_lens:cooke1")
    server.set_zoom(positions=2, changes=[server.ZoomChange(parameter="thickness", surface=2, values=[5.26, 6.0]),
                                          server.ZoomChange(parameter="paraxial_image_solve", value=True)])
    r = server.insert_catalog_lens(PART, 7, space_before=30)
    check("behind a zoom lens refocused at both positions", r["ok"] and value("(THI S9 Z1)") != value("(THI S9 Z2)")
          and value("(THI S6 Z1)") == value("(THI S6 Z2)") == 30, r)


def neighbours() -> None:
    """The lens around an inserted part is the same, statement for statement, once the part is deleted again."""
    from testplate_test import written

    for name, at in (("cooke1", 3), ("dbgauss", 6), ("cooke1", 1)):
        server.open_lens(f"cv_lens:{name}")
        start = written()
        r = server.insert_catalog_lens(PART, at, reversed=at == 6)
        check(f"{name}: inserted before surface {at}", r["ok"], r)
        for _ in range(3):
            server.delete_surface(at)
        now = written()
        check("  and the rest is as it was", now == start, [x for x in zip(start.splitlines(), now.splitlines()) if x[0] != x[1]][:4])


def every(part: str = "1/1") -> None:
    k, n = map(int, part.split("/"))
    install = reference.find_install_dir()
    random.seed(7)
    result, wrong = Counter(), []
    t0 = time.time()
    for vendor, parts in catalog_lenses.catalogs(install).items():
        by_form = {}
        for p in random.sample(parts, len(parts)):
            by_form.setdefault(p.form(), []).append(p)
        chosen = [p for ps in by_form.values() for p in ps[:3]]
        for j, p in enumerate(chosen):
            if j % n != k - 1:
                continue
            for turned in (False, True):
                bench()
                r = server.insert_catalog_lens(p.number, 2, vendor=vendor, reversed=turned, space_before=5)
                result["exact" if r["ok"] else "refused"] += 1
                if not r["ok"]:
                    # The reason with its figures taken out, as they are the catalog's.
                    wrong.append((vendor, p.form(), turned, "".join("#" if c.isdigit() else c for c in r["error_detail"])[:170]))
    print(f"     {sum(result.values())} insertions in {time.time() - t0:.0f} s: {dict(result)}")
    for w in wrong[:40]:
        print("     ", w)
    check("at least 95% read back exactly", result["exact"] >= 0.95 * sum(result.values()))


PARTS = {"read": read, "insert": insert, "neighbours": neighbours, "every": every}


def main() -> int:
    os.environ["CODEV_REFERENCE_TOOLS"] = "true"  # for this process
    name, *rest = sys.argv[1:] or [""]
    try:
        for part in [name] if name else PARTS:
            PARTS[part](*rest)
    finally:
        server.stop_session()
        shutil.rmtree(own_folder, ignore_errors=True)
    print("CATALOG LENSES", f"FAILED: {failures}" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
