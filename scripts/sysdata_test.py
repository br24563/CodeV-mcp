"""Exercise the system-data tools against a live engine.

    .venv\\Scripts\\python.exe scripts\\sysdata_test.py

Uses the Cooke triplet (object at infinity) and ballcouple (finite object).
Takes a CODE V licence seat for under a minute.
"""

import json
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


def ys(data: dict) -> list:
    return [round(f["y"], 6) for f in data["fields"]]


def aperture_warnings(result: dict) -> str:
    return " ".join(w for w in result["warnings"] if "has a user aperture" in w)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-sysdata-")
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    try:
        server.open_lens("cv_lens:cooke1")
        d = server.get_system_data()
        check("read: units, pupil, fields, wavelengths", d["ok"] and d["units"] == "mm" and d["object_at_infinity"]
              and d["pupil"]["type"] == "fno" and abs(d["pupil"]["fno"] - 4.5) < 1e-9
              and d["fields"]["type"] == "angle" and ys(d["fields"]) == [0, 14, 20]
              and [w["nm"] for w in d["wavelengths"]["wavelengths"]] == [656.3, 546.1, 486.1]
              and d["wavelengths"]["reference"] == 2, d)
        old_f3 = d["fields"]["fields"][2]["vignetting"]

        r = server.set_fields([0, 10, 15, 20], weights=[1, 1, 2, 1])
        f4 = r["after"]["fields"][3]["vignetting"] if r.get("after") else {}
        check("four angle fields with weights", r["ok"] and ys(r["after"]) == [0, 10, 15, 20]
              and [f["weight"] for f in r["after"]["fields"]] == [1, 1, 2, 1], r)
        check("vignetting recomputed for the new fields", f4.get("vuy", 0) > 0.1 and
              r["after"]["fields"][2]["vignetting"] != old_f3, r.get("after"))
        spot = server.get_rms_spot()
        check("analyses see four fields", spot["ok"] and len(spot["results"]) == 4, spot)

        k = server.set_fields([0, 12, 20], vignetting="keep")
        check("keeping vignetting after a field change warns", k["ok"] and "no longer match" in k.get("warning", ""), k)

        im = server.set_fields([0, 9, 18], field_type="image_height")
        check("image-height fields", im["ok"] and im["after"]["type"] == "image_height" and ys(im["after"]) == [0, 9, 18], im)
        ob = server.set_fields([0, 5], field_type="object_height")
        check("object heights refused for an object at infinity", not ob["ok"] and "infinity" in ob.get("error_detail", ""), ob)

        w = server.set_wavelengths([656.3, 587.6, 486.1, 435.8], weights=[1, 2, 1, 1], reference=2)
        check("four wavelengths, weights and reference", w["ok"] and w["after"]["count"] == 4
              and [x["weight"] for x in w["after"]["wavelengths"]] == [1, 2, 1, 1] and w["after"]["reference"] == 2, w)

        a = server.set_aperture("epd", 10)
        check("aperture fixed by EPD", a["ok"] and a["after"]["type"] == "epd" and abs(a["after"]["epd"] - 10) < 1e-9, a)
        a = server.set_aperture("fno", 4)
        check("aperture fixed by f-number", a["ok"] and a["after"]["type"] == "fno" and abs(a["after"]["fno"] - 4) < 1e-9
              and a["after"]["epd"] > 12, a)
        a = server.set_aperture("na", 0.12)
        check("aperture fixed by image NA", a["ok"] and a["after"]["type"] == "na" and abs(a["after"]["na"] - 0.12) < 1e-9, a)
        a = server.set_aperture("nao", 0.1)
        check("object NA refused for an object at infinity", not a["ok"] and "infinity" in a.get("error_detail", ""), a)

        server.open_lens("cv_lens:ballcouple")
        d = server.get_system_data()
        check("finite object read", d["ok"] and not d["object_at_infinity"] and d["pupil"]["type"] == "nao", d)
        a = server.set_aperture("nao", 0.2)
        check("object NA on a finite object", a["ok"] and abs(a["after"]["nao"] - 0.2) < 1e-9, a)
        f = server.set_fields([0, 0.05], field_type="real_image_height")
        check("real-image-height fields", f["ok"] and f["after"]["type"] == "real_image_height", f)
        f = server.set_fields([0, 0.1, 0.2], field_type="object_height")
        check("object heights on a finite object", f["ok"] and ys(f["after"]) == [0, 0.1, 0.2], f)

        # Apertures that override the aperture specification (#18, #19).
        server.open_lens("cv_lens:cooke1")
        stop = server.engine.counts()["stop_surface"]
        beam = abs(server.evaluate(f"(HMY S{stop})")["value"])
        plain = server.get_rms_spot()
        check("no aperture warning on the lens as shipped", not aperture_warnings(plain)
              and not aperture_warnings(server.get_mtf([20.0])) and not aperture_warnings(server.get_system_data()), plain)
        server.run_command(f"CIR S{stop} {beam * 1.5}")
        wide = server.get_rms_spot()
        check("a larger aperture on the stop changes the spot and warns", wide["ok"] and "larger" in aperture_warnings(wide)
              and wide["results"][0]["rms_spot_diameter"] > 1.2 * plain["results"][0]["rms_spot_diameter"], [plain, wide])
        check("MTF, wavefront error and system data warn too", all("larger" in aperture_warnings(r) for r in (
              server.get_mtf([20.0]), server.get_wavefront_error(), server.get_system_data())))
        v = server.set_fields([0, 14, 20])
        check("recomputed vignetting that enlarges the beam warns", v["ok"]
              and v["after"]["fields"][0]["vignetting"]["vuy"] < -0.1
              and any("negative vignetting" in w for w in v["warnings"]), v)
        v = server.set_fields([0, 14, 20], vignetting="clear")
        check("cleared vignetting does not warn", v["ok"] and not any("negative" in w for w in v["warnings"]), v)
        server.run_command("CA NO")
        check("no aperture warning when user apertures are ignored", not aperture_warnings(server.get_rms_spot()))
        server.run_command(f"CA YES; DEL APE S{stop}; REX S{stop} {beam * 2}; REY S{stop} {beam * 2}")
        check("a rectangular aperture on the stop warns", "larger" in aperture_warnings(server.get_rms_spot()))
        server.open_lens("cv_lens:wideang")
        v = server.set_fields([0, 25.2, 36])
        check("negative factors from pupil aberration alone do not warn", v["ok"]
              and v["after"]["fields"][2]["vignetting"]["vuy"] < -0.1
              and not any("negative vignetting" in w for w in v["warnings"]), v)
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("SYSDATA TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
