"""Exercise tolerance_analysis (TOR) against a live engine.

    .venv\\Scripts\\python.exe scripts\\tolerance_test.py

Cooke triplet (RMS and MTF), a zoom lens, and a decentered mirror system.
Takes a CODE V licence seat for about a minute.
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


def consistent(rep: dict) -> bool:
    """value with tolerances = nominal + probable change, as CODE V's summary states."""
    return all(abs(f["with_tolerances_97_7"] - (f["nominal"] + f["probable_change"])) <= 2e-4 for f in rep["fields"])


def ranked(rep: dict) -> bool:
    for f in rep["fields"]:
        size = [max(abs(r["change_plus"]), abs(r["change_minus"])) for r in f["top_sensitivities"]]
        if size != sorted(size, reverse=True):
            return False
    return True


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-tolerance-")
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    try:
        server.open_lens("cv_lens:cooke1")
        before = [(r["radius"], r["thickness"]) for r in server.get_surface_table()["surfaces"]]
        r = server.tolerance_analysis()
        check("RMS run on the Cooke triplet", r["ok"] and r["criterion"] == "rms" and len(r["fields"]) == 3, r)
        check("with tolerances = nominal + probable change", consistent(r), r.get("fields"))
        check("top contributors ranked by effect", ranked(r) and len(r["fields"][0]["top_sensitivities"]) == 10)
        check("cumulative table and compensator range", all(len(f["cumulative"]) == 4 and f["compensator_range"]
                                                            for f in r["fields"]) and r["compensators"] == ["DLZ S7"], r)
        f0 = r["fields"][0]
        print(f"     on axis: {f0['nominal']} -> {f0['with_tolerances_97_7']} waves at 97.7%; "
              f"biggest: {f0['top_sensitivities'][0]['tolerance']}")
        after = [(x["radius"], x["thickness"]) for x in server.get_surface_table()["surfaces"]]
        check("TOR does not change the lens", before == after)
        check("... nor leave tolerances in it", server.list_tolerances()["tolerance_count"] == 0)
        again = server.tolerance_analysis()
        # TOR generates defaults itself only once per session; a second run must not differ.
        check("a second run on the same lens agrees", again["ok"] and [f["with_tolerances_97_7"] for f in again["fields"]]
              == [f["with_tolerances_97_7"] for f in r["fields"]], again.get("fields", again))

        m = server.tolerance_analysis(criterion="mtf", frequency=20)
        check("MTF run at 20 cycles/mm", m["ok"] and m["criterion"] == "mtf" and m["fields"][0]["frequency"] == 20
              and m["fields"][0]["azimuth"] == "tangential" and m["fields"][0]["diffraction_limit"] > 0.9, m)
        check("MTF falls with tolerances", consistent(m) and all(f["probable_change"] < 0 for f in m["fields"]), m.get("fields"))
        rad = server.tolerance_analysis(criterion="mtf", frequency=20, azimuth="rad", top=3)
        check("radial azimuth", rad["ok"] and rad["fields"][0]["azimuth"] == "radial"
              and len(rad["fields"][0]["top_sensitivities"]) == 3, rad)

        server.open_lens("cv_lens:orapho20")
        z = server.tolerance_analysis(top=3)
        zooms = sorted({f["zoom"] for f in z.get("fields", [])})
        check("zoom lens: every zoom position reported", z["ok"] and zooms == [1, 2, 3], {"zooms": zooms, "ok": z["ok"]})

        server.open_lens("cv_lens:threemir")
        d = server.tolerance_analysis(top=3)
        print(f"     decentered three-mirror: ok={d['ok']}, fields={len(d.get('fields', []))}, "
              f"errors={d.get('errors', [])[:1]}, detail={d.get('error_detail')}")
        check("decentered system gives a result or a clear reason", d["ok"] or d.get("error_detail") or d.get("errors"), d)
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("TOLERANCE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
