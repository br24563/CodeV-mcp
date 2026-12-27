"""Exercise the spec sheet tools against a live engine.

    .venv\\Scripts\\python.exe scripts\\requirements_test.py

Records requirements on the Cooke triplet and six other sample lenses, checks them, and compares each value
with the tool or database item it should agree with. Takes a CODE V licence
seat for about a minute, most of it CODE V starting.
"""

import json
import math
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def record(*entries: dict, **kwargs) -> dict:
    r = server.set_requirements([server.Requirement(**e) for e in entries], **kwargs)
    check(f"recorded {r.get('added')}", r["ok"], r)
    return r


def rows(r: dict) -> dict[str, dict]:
    return {x["id"]: x for x in r.get("requirements", [])}


def close(a, b, rel=1e-9) -> bool:
    return isinstance(a, (int, float)) and math.isclose(a, b, rel_tol=rel, abs_tol=1e-9)


def value(expression: str) -> float:
    return server.evaluate(expression)["value"]


def lens_as_commands(path: Path) -> str:
    """The whole lens written out by CODE V: variables, solves, apertures and tolerances included."""
    r = server.run_command(f'WRL "{path}"')
    text = path.read_text(encoding="utf-8", errors="replace") if r["ok"] else json.dumps(r)
    path.unlink(missing_ok=True)
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("!"))


def triplet(tmp: Path) -> None:
    server.open_lens("cv_lens:cooke1")
    r = server.check_requirements()
    check("a lens without requirements is refused, with no verdict", not r["ok"] and "verdict" not in r, r)
    record({"quantity": "efl", "target": 50, "tolerance": 0.5}, {"quantity": "fno", "max": 4.6},
           {"quantity": "total_track", "max": 50}, {"quantity": "back_focus", "min": 40},
           {"quantity": "lens_diameter", "max": 15}, {"quantity": "distortion", "max": 2},
           {"quantity": "mtf", "frequency": 20, "min": 0.1}, {"quantity": "rms_spot_diameter", "max": 0.1, "fields": [1]},
           {"quantity": "rms_wavefront", "max": 0.5}, {"quantity": "strehl", "min": 0.0})
    r = server.check_requirements()
    q = rows(r)
    check("triplet: a pass, a fail and a not-checked requirement; the verdict is fail", r["ok"] and r["verdict"] == "fail"
          and q["efl"]["status"] == "pass" and q["total_track"]["status"] == "fail" and q["strehl"]["status"] == "not_checked", r)
    check("EFL, f-number, length and back focus as CODE V has them", close(q["efl"]["value"], value("(EFL)"))
          and close(q["fno"]["value"], value("(FNO)")) and close(q["back_focus"]["value"], value("(IMD)"))
          and close(q["total_track"]["value"], value("(OAL)") + value("(IMD)")), q)
    diameters = [2 * s["semi_diameter"] for s in server.get_surface_table()["surfaces"][1:-1]]
    check("diameter as in the surface table", close(q["lens_diameter"]["value"], max(diameters)), [q["lens_diameter"], diameters])
    distortion = server.get_field_aberrations()["max_distortion"]["percent"]
    check("distortion as get_field_aberrations", close(q["distortion"]["value"], abs(distortion))
          and q["distortion"]["worst"]["relative_field"] == 1.0, q["distortion"])
    grid = {(m["field"], a): m[k]["modulation"] for m in server.get_mtf([20.0])["results"]
            for a, k in (("tan", "azimuth_90"), ("rad", "azimuth_0"))}
    worst = min(grid, key=grid.get)
    check("MTF as get_mtf, at its worst field and azimuth", close(q["mtf 20"]["value"], grid[worst])
          and q["mtf 20"]["worst"] == {"field": worst[0], "azimuth": worst[1]}, [q["mtf 20"], str(grid)])
    spot = server.get_rms_spot()["results"][0]["rms_spot_diameter"]
    check("spot as get_rms_spot, on the field named", close(q["rms_spot_diameter F1"]["value"], spot), q)
    wave = server.get_wavefront_error()
    check("wavefront as get_wavefront_error", close(q["rms_wavefront"]["value"], max(w["rms_waves"] for w in wave["results"]))
          and q["rms_wavefront"]["wavelength_nm"] == wave["results"][0]["wavelength_nm"], q["rms_wavefront"])
    doubted = [w["field"] for w in wave["results"] if not w["strehl_psf_reliable"]]
    check("Strehl ratios flagged unreliable are the ones not checked", bool(doubted) and doubted ==
          [m["field"] for m in q["strehl"]["not_checked"]] and "value" not in q["strehl"], q["strehl"])
    check("no warnings on the lens as shipped", r["warnings"] == [], r["warnings"])

    record(remove=["total_track", "rms_wavefront"])
    check("nothing failed but one not checked is incomplete", server.check_requirements()["verdict"] == "incomplete")
    record(remove=["strehl"])
    r = server.check_requirements()
    check("everything measured and met is a pass", r["verdict"] == "pass", r)

    # Versions of the lens, with variables and tolerances that must survive.
    server.set_variables([server.VariableChange(surface=1, parameter="radius", vary=True)])
    server.set_tolerances(defaults=server.SurfaceRange(first=1, last=6))
    server.save_snapshot("baseline")
    server.set_surface(2, thickness=5.0)
    server.save_snapshot("thin-gap")
    server.set_surface(2, thickness=6.5)
    before = lens_as_commands(tmp / "before.seq")
    r = server.compare_versions(["baseline", "thin-gap"])
    check("the lens is as it was: variables, solves and tolerances too", len(before) > 1000 and "DLT" in before.upper()
          and lens_as_commands(tmp / "after.seq") == before, before[:300])
    check("no copies left behind", not list(tmp.rglob("before-compare*")))
    cells = {v: c["efl"] for v, c in ((v["version"], {i: x["results"][v["version"]] for i, x in rows(r).items()})
                                      for v in r.get("versions", []))}
    check("three versions side by side, each with its own values", r["ok"] and list(cells) ==
          ["(current lens)", "baseline", "thin-gap"] and len({round(c["value"], 6) for c in cells.values()}) == 3, r)
    check("the current lens's value is the current lens's", close(cells["(current lens)"]["value"], value("(EFL)")), cells)
    server.restore_snapshot("thin-gap")
    check("a snapshot's value is that snapshot's", close(cells["thin-gap"]["value"], value("(EFL)")), cells)
    server.run_command("RDY S1 1.0")  # far too steep to trace
    r = server.check_requirements()
    check("a lens that cannot be traced is never a pass", r["ok"] and r["verdict"] != "pass"
          and rows(r)["mtf 20"]["status"] != "pass", r)

    server.restore_snapshot("baseline")
    server.set_fields([0, 14, 18])
    record({"quantity": "mtf", "frequency": 20, "min": 0.1, "fields": [3]})
    server.set_fields([0, 14, 20])
    server.set_aperture("fno", 8)
    r = server.check_requirements()
    check("a field that is no longer the one recorded is not checked", rows(r)["mtf 20 F3"]["status"] == "not_checked"
          and "18" in rows(r)["mtf 20 F3"]["not_checked"][0]["reason"], r)
    check("a changed aperture is said", any("FNO 4.5 to FNO 8" in w for w in r["warnings"]), r["warnings"])

    title = "Triplet of my own"
    server.run_command(f"TIT '{title}'")
    r = server.check_requirements()
    check("under another title the requirements are not applied", not r["ok"] and "Cooke Triplet" in r["error_detail"], r)
    r = record(copy_from="Cooke Triplet f/4.5")
    check("they can be carried to the new title", len(r["requirements"]) == 8 and server.check_requirements()["ok"], r)


def other_lenses() -> None:
    before = len(server.list_requirements()["spec_sheets"])
    server.open_lens("cv_lens:ballcouple")
    record({"quantity": "magnification", "target": 1, "tolerance": 0.01}, {"quantity": "na", "min": 0.14},
           {"quantity": "rms_wavefront", "max": 5}, {"quantity": "distortion", "max": 1})
    r = server.check_requirements()
    q = rows(r)
    check("finite object: magnification and working NA", q["magnification"]["status"] == q["na"]["status"] == "pass"
          and close(q["magnification"]["value"], 1.0, 1e-6), q)
    check("finite object: distortion of an on-axis lens is not checked", r["verdict"] == "incomplete"
          and "on-axis" in q["distortion"]["not_checked"][0]["reason"], r)

    server.open_lens("cv_lens:orasym12")
    record({"quantity": "magnification", "target": 1, "tolerance": 0.01, "zooms": [1]},
           {"quantity": "magnification", "target": 1.4, "tolerance": 0.01, "zooms": [2]},
           {"quantity": "magnification", "max": 1.2}, {"quantity": "rms_spot_diameter", "max": 1})
    r = server.check_requirements()
    q = rows(r)
    check("finite zoom: each position against its own target", q["magnification Z1"]["status"] ==
          q["magnification Z2"]["status"] == "pass", q)
    check("finite zoom: without zooms the worst position decides", q["magnification"]["status"] == "fail"
          and q["magnification"]["worst"] == {"zoom": 2}, q["magnification"])
    spots = {(z, s["field"]): s["rms_spot_diameter"] for z in (1, 2, 3) for s in server.get_rms_spot(zoom=z)["results"]}
    worst = max(spots, key=spots.get)
    check("finite zoom: the spot is the worst of all positions and fields", close(q["rms_spot_diameter"]["value"], spots[worst])
          and q["rms_spot_diameter"]["worst"] == {"zoom": worst[0], "field": worst[1]}, [q["rms_spot_diameter"], str(spots)])

    server.open_lens("cv_lens:threemir")
    record({"quantity": "fno", "max": 2.4}, {"quantity": "back_focus", "min": 100}, {"quantity": "total_track", "max": 100},
           {"quantity": "distortion", "max": 5})
    q = rows(server.check_requirements())
    check("three mirrors: the f-number and back focus are judged by their size", q["fno"]["status"] == "fail"
          and q["fno"]["value"] > 2.5 and q["back_focus"]["status"] == "pass", q)
    check("three mirrors: folded length and distortion are not checked", q["total_track"]["status"] ==
          q["distortion"]["status"] == "not_checked", q)

    server.open_lens("cv_lens:telescope1")
    record({"quantity": "efl", "min": 1}, {"quantity": "rms_spot_diameter", "max": 2}, {"quantity": "rms_wavefront", "max": 3})
    q = rows(server.check_requirements())
    check("afocal: no focal length, and spots in the lens's angle unit", q["efl"]["status"] == "not_checked"
          and q["rms_spot_diameter"]["limit"] == "<= 2 arcminute" and q["rms_wavefront"]["status"] == "pass", q)

    server.open_lens("cv_lens:lensarray")
    record({"quantity": "mtf", "frequency": 10, "min": 0})
    q = rows(server.check_requirements())
    check("an MTF that CODE V itself doubts is not checked", q["mtf 10"]["status"] == "not_checked"
          and "doubts" in q["mtf 10"]["not_checked"][0]["reason"], q)

    server.open_lens("cv_lens:oradbg26")
    record({"quantity": "rms_wavefront", "max": 1e6})
    r = server.check_requirements()
    q = rows(r)
    check("CODE V's doubt about field 3 leaves the other fields alone", r["warnings"] == []
          and [m["field"] for m in q["rms_wavefront"]["not_checked"]] == [3], r)

    server.run_command("LEN NEW")
    r = server.set_requirements([server.Requirement(quantity="efl", min=1)])
    check("a new lens needs a title first", not r["ok"] and "title" in r["error_detail"], r)
    listed = server.list_requirements()
    check("every lens keeps its own sheet", len(listed["spec_sheets"]) == before + 6, listed)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev mcp req ")  # space on purpose
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    try:
        triplet(Path(tmp))
        other_lenses()
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):  # CODE V keeps its starting directory open briefly after stopping
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("REQUIREMENTS TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
