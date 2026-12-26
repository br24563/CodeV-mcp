"""Render every plot kind against a live engine, from a deliberately long folder.

    .venv\\Scripts\\python.exe scripts\\plot_test.py

The long starting directory guards against CODE V truncating GRA file names
(about 80 characters). Takes a CODE V licence seat for half a minute or so.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import plots  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def summary(r: dict) -> dict:
    return {k: v for k, v in r.items() if k != "images"}


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev mcp plot test with a deliberately long folder name ")
    eng = CodeVEngine(start_dir=tmp)
    try:
        eng.command("res cv_lens:cooke1")
        for kind in plots.KINDS:
            r = plots.render(eng, kind, None, 1000)
            imgs = r.get("images", [])
            good = r["ok"] and imgs and all(
                data[:8] == b"\x89PNG\r\n\x1a\n" and max(info["returned_size"]) <= 1000
                and max(info["full_size"]) >= max(info["returned_size"]) and Path(info["file"]).is_file()
                for data, info in imgs
            )
            check(f"{kind}: PNG produced and scaled", bool(good), summary(r))

        r = plots.render(eng, "psf", None, 800)
        check("psf gives one image per field", [i["field"] for _, i in r["images"]] == [1, 2, 3], summary(r))

        r = plots.render(eng, "mtf", "MFR 50", 800)
        check("mtf with settings", r["ok"] and r["images"], summary(r))

        r = plots.render(eng, "spot", "NOTACOMMAND", 800)
        check("text that is no sub-command refused", not r["ok"] and "Plot settings" in r.get("error_detail", ""), summary(r))
        # Passes the text check, so the plot starts and CODE V itself rejects the sub-command.
        r = plots.render(eng, "spot", "NOTAC", 800)
        check("sub-command CODE V rejects reported as failure", not r["ok"] and r.get("errors"), summary(r))
        r = plots.render(eng, "layout", None, 800)
        check("graphics reset after a failed plot", r["ok"] and r["images"], summary(r))

        check("unknown kind refused", not plots.render(eng, "nope", None, 800)["ok"])
        check("no .plt intermediates left", not list((Path(tmp) / "plots").glob("*.plt")))
    finally:
        eng.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("PLOT TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
