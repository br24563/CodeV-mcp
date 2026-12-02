"""Exercise lens snapshots against a live engine, in a throwaway folder.

    .venv\\Scripts\\python.exe scripts\\snapshot_test.py

Takes a CODE V licence seat for a few seconds.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import edits, snapshots  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev mcp snap ")  # space on purpose
    if True:
        eng = CodeVEngine(start_dir=tmp)
        try:
            eng.command("res cv_lens:cooke1")
            edits.set_variables(eng, [{"surface": 1, "parameter": "radius", "vary": True}])

            r = snapshots.save_snapshot(eng, "base", "cooke1 with S1 radius variable", False)
            check("save labelled snapshot", r["ok"] and Path(r["path"]).is_file(), r)
            check("refuse to overwrite without flag", not snapshots.save_snapshot(eng, "base", None, False)["ok"])
            check("overwrite with flag", snapshots.save_snapshot(eng, "base", None, True)["ok"])
            r = snapshots.save_snapshot(eng, None, None, False)
            check("unlabelled snapshot gets snap-001", r["ok"] and r["label"] == "snap-001", r)
            check("bad label refused", not snapshots.save_snapshot(eng, "../escape", None, False)["ok"])

            # Wreck the lens, then restore.
            eng.command("RDY S1 99; THI S2 9; GLA S1 NBK7_SCHOTT; CCY S1 100")
            edits.delete_surface(eng, 4)
            r = snapshots.restore_snapshot(eng, "base")
            check("restore verified against fingerprint", r["ok"] and r["restored"]["surfaces"] == 8, r)
            got = {(v["surface"], v["parameter"]) for v in edits.list_variables(eng)["variables"]}
            check("variables come back with the lens", (1, "radius") in got, got)

            r = snapshots.restore_snapshot(eng, "nope")
            check("unknown label fails and lists labels", not r["ok"] and "base" in r["available"], r)

            # A restore that does not match the saved fingerprint must fail.
            idx_path = Path(tmp) / "snapshots" / "index.json"
            idx = json.loads(idx_path.read_text())
            idx["base"]["fingerprint"]["efl"] += 1.0
            idx_path.write_text(json.dumps(idx))
            r = snapshots.restore_snapshot(eng, "base")
            check("fingerprint mismatch is reported", not r["ok"] and any("efl" in d for d in r["differences"]), r)

            (Path(tmp) / "snapshots" / "snap-001.len").unlink()
            r = snapshots.restore_snapshot(eng, "snap-001")
            check("missing snapshot file reported", not r["ok"] and "missing" in r["error_detail"], r)

            for i in range(snapshots.KEEP_AUTO + 2):
                snapshots.save_snapshot(eng, f"auto-test-{i:02d}", None, True)
            autos = [s for s in snapshots.list_snapshots(eng)["snapshots"] if s["label"].startswith("auto-")]
            check(f"only the newest {snapshots.KEEP_AUTO} auto snapshots kept", len(autos) == snapshots.KEEP_AUTO
                  and autos[0]["label"] == "auto-test-02", [a["label"] for a in autos])
            check("pruned auto files deleted", not (Path(tmp) / "snapshots" / "auto-test-00.len").exists())

            labels = {s["label"] for s in snapshots.list_snapshots(eng)["snapshots"]}
            check("list includes manual snapshots", {"base", "snap-001"} <= labels, labels)
            check("delete snapshot", snapshots.delete_snapshot(eng, "base")["ok"]
                  and not (Path(tmp) / "snapshots" / "base.len").exists())
            check("delete unknown fails", not snapshots.delete_snapshot(eng, "base")["ok"])
        finally:
            eng.stop()
            # CODE V keeps its starting directory open briefly after stopping.
            for _ in range(20):
                shutil.rmtree(tmp, ignore_errors=True)
                if not Path(tmp).exists():
                    break
                time.sleep(0.5)
            else:
                print(f"note: could not remove {tmp}")

    print("SNAPSHOT TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
