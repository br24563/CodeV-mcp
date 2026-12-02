"""Check get_field_aberrations against CODE V's own FIE listing on cooke1.

    .venv\\Scripts\\python.exe scripts\\field_test.py

Takes a CODE V licence seat for a few seconds.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import analyses  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(a - b) <= tol


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-field-")
    eng = CodeVEngine(start_dir=tmp)
    try:
        eng.command("res cv_lens:cooke1")
        r = analyses.field_aberrations(eng, 1)
        rows = r.get("rows", [])
        check("eleven rows at 10% steps", r["ok"] and [x["relative_field"] for x in rows]
              == [round(0.1 * i, 2) for i in range(11)], r)
        edge = rows[-1]
        # Values from CODE V's FIE listing for cooke1 (reference wavelength 546.1 nm).
        check("edge angle 20 deg", edge["angle_deg"] == 20.0, edge)
        check("edge distortion 1.24963 %", close(edge["distortion_percent"], 1.24963), edge)
        check("edge sagittal focus -0.455803", close(edge["sagittal_focus"], -0.455803), edge)
        check("edge tangential focus -0.681918", close(edge["tangential_focus"], -0.681918), edge)
        check("astigmatism = tangential - sagittal", close(edge["astigmatism"], -0.681918 + 0.455803), edge)
        check("reference wavelength reported", r["wavelength_nm"] == 546.1 and r["focus_units"] == "millimeters", r)
        check("max distortion at the edge", r["max_distortion"]["relative_field"] == 1.0, r["max_distortion"])

        thi_si = eng.evaluate("(THI SI)")["value"]
        check("axial focus is minus the image defocus (sign convention)",
              close(rows[0]["sagittal_focus"], -thi_si, 1e-6), (rows[0], thi_si))

        # Moving the image surface must shift the foci but not the field curves.
        eng.command("THI SI 0.5")
        moved = analyses.field_aberrations(eng, 1)["rows"]
        check("image surface moved: axial focus now -0.5", close(moved[0]["sagittal_focus"], -0.5), moved[0])
        check("field curves independent of image position", all(
            close(a["sagittal_field_curve"], b["sagittal_field_curve"], 2e-4)
            and close(a["tangential_field_curve"], b["tangential_field_curve"], 2e-4)
            for a, b in zip(rows, moved)), (rows[-1], moved[-1]))

        # Finite object with fields given as object heights.
        eng.command("res cv_lens:cooke1")
        eng.command("THI SO 500; YOB F1 0; YOB F2 60; YOB F3 90")
        fin = analyses.field_aberrations(eng, 1)
        check("finite object reports object height", fin["ok"] and fin["field_column"] == "object_height"
              and fin["rows"][-1]["object_height"] == 90.0, fin.get("rows", [None])[-1])

        check("zoom out of range refused", not analyses.field_aberrations(eng, 5)["ok"])
        check("FIE listing does not leak warnings", not analyses.field_aberrations(eng, 1)["errors"])
    finally:
        eng.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("FIELD TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
