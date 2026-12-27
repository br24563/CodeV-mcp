"""Run the core tools across representative CODE V sample lenses.

    .venv\\Scripts\\python.exe scripts\\coverage_test.py [lens ...]

Covers zoom, afocal, finite-object, mirror, aspheric and decentered systems.
With --sweep, runs the read-only tools on every sample lens in the install.
Each tool is called through the server's own functions, and its result is
checked for sense, not only for ok. Prints a matrix and the details of
anything unexpected. Takes a CODE V licence seat for a few minutes.
"""

import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server, variables  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

LENSES = {
    "dbgauss": "double Gauss (control)",
    "bindoub": "aspheric doublet",
    "orapho20": "zoom, aspheres",
    "beamex": "afocal zoom beam expander",
    "ballcouple": "finite object",
    "orasym12": "finite object, zoom",
    "cassrc": "Cassegrain mirrors",
    "schmidt": "Schmidt, mirror and asphere",
    "threemir": "decentered three-mirror",
}
# Not rotationally symmetric: FIE gives a field map, which the tool declines.
NON_SYMMETRIC = {"threemir"}
# Messages that mean CODE V could not trace rays through the lens as shipped.
RAY_FAILURES = ("Total reflection", "Ray missed", "ray trace failure", "no rays through")


def first_air_space(table: list[dict]) -> int | None:
    """An air thickness between elements that an edit can safely nudge."""
    for row in table[1:-2]:
        thi = row.get("thickness")
        if row.get("glass") in ("", "AIR") and isinstance(thi, float) and 0.5 < abs(thi) < 1e6:
            return row["surface"]
    return None


def check_lens(name: str, full: bool = True) -> dict:
    results: dict[str, tuple[str, str]] = {}

    def record(tool: str, ok: bool, note: str = "", expected_fail: bool = False) -> None:
        if ok:
            results[tool] = ("ok", note)
        elif any(k in note for k in RAY_FAILURES):
            results[tool] = ("rays", note)  # the tool reported a real ray failure in the lens
        elif expected_fail:
            results[tool] = ("declined", note)
        else:
            results[tool] = ("FAIL", note)

    r = server.open_lens(f"cv_lens:{name}")
    record("open", r["ok"], "; ".join(r.get("errors", []))[:120])
    if not r["ok"]:
        return results
    opened = r

    # CODE V's own list of variables, which is right just after loading; it cuts long composite names short.
    def by_codev(ops):
        return {"names": [str(ops.eva(f"(VAR I{i})")) for i in range(1, int(ops.eva("(NUM VAR)")) + 1)]}
    names = [re.findall(r"[A-Z]\w* +[SF]\d+(?: [CZ]\d+)*", v) for v in server.engine.with_ops(by_codev).get("names", [])]
    names = {" ".join(x.split()) for v in names for x in v}
    v = server.list_variables()
    listed = {x.strip("()").replace("RDY", "CUY").replace(" SO", " S0") for e in v.get("variables", []) + v.get("coupled", [])
              for x in variables.value_items(e).values()}
    # A variable glass is GLN and GLV to CODE V.
    names = {re.sub("^GL[NV]", "GLA", x) for x in names}
    missed = {x for x in names if x not in listed}
    extra = listed - names if not v.get("coupled") else set()  # partners of a coupling can be in the part cut off
    record("variables", v["ok"] and "unread" not in v and not missed and not extra,
           f"{len(listed)} listed, missed {sorted(missed)}, extra {sorted(extra)}, {v.get('unread', '')}")

    s = server.get_system_summary()
    counts = s.get("counts", {})
    record("summary", s["ok"] and isinstance(s.get("values", {}).get("efl"), float),
           f"zooms {counts.get('zooms')}, fields {counts.get('fields')}; " + json.dumps(s.get("failed", s.get("errors", [])))[:120])

    t = server.get_surface_table()
    table = t.get("surfaces", [])
    record("surface_table", t["ok"] and len(table) == counts.get("surfaces"),
           f"{len(table)} rows; " + json.dumps(t.get("failed", t.get("errors", [])))[:120])

    # Every glass by the name CODE V lists it under (a private glass is listed in quotes).
    listing = server.run_command("LIS")
    named = {row["glass"] for row in table} - {"", "AIR"}
    unlisted = [g for g in named if g not in listing.get("output", "")]
    record("glass_names", not unlisted or listing.get("output_truncated", False), f"not in the listing: {unlisted}")

    # Loading the lens again repeats what CODE V says about its glasses; that is reported on opening only.
    label = f"cov-notices-{name}"
    server.save_snapshot(label, None, True)
    again = server.restore_snapshot(label)
    server.delete_snapshot(label)
    raw = server.run_command(f"res cv_lens:{name}")
    said = [sorted(x.get("lens_notices", [])) for x in (opened, raw)]
    glass_warnings = [w for x in (opened, again) for w in x["warnings"]
                      if any(k in w for k in ("no longer available", "availability of Glass", "indices are measured"))]
    record("lens_notices", said[0] == said[1] and "lens_notices" not in again and not glass_warnings,
           f"opened {said[0]}, again {again.get('lens_notices')}, by command {said[1]}, in warnings {glass_warnings}"[:400])

    sp = server.get_rms_spot()
    vals = [row.get("rms_spot_diameter") for row in sp.get("results", [])]
    record("rms_spot", sp["ok"] and all(isinstance(v, float) and v > 0 for v in vals),
           json.dumps([row.get("error", round(v, 5) if isinstance(v, float) else v) for row, v in zip(sp.get("results", []), vals)])[:160]
           + " " + "; ".join(sp.get("errors", []))[:120]
           + " " + json.dumps(sp.get("exception", ""))[:120])

    if full:
        false_warnings = [w for w in sp.get("warnings", []) if "has a user aperture" in w]
        record("aperture_warning", not false_warnings, "; ".join(false_warnings)[:160])

    w = server.get_wavefront_error()
    st = [row.get("strehl_psf") for row in w.get("results", [])]
    record("wavefront", w["ok"] and all(v is None or 0 <= v <= 1 for v in st),
           json.dumps([(row.get("rms_waves") and round(row["rms_waves"], 3), v and round(v, 3), row.get("error"))
                       for row, v in zip(w.get("results", []), st)])[:160] + " " + json.dumps(w.get("exception", ""))[:100]
           + " " + "; ".join(w.get("errors", []))[:120])
    # Flagged fields are the ones CODE V's grid warnings name, and never those of a well-corrected lens.
    grid = [" ".join(x.split()) for x in w.get("warnings", []) if "PSF grid" in " ".join(x.split())]
    named = {int(m.group(1)) for x in grid if (m := re.search(r"for field (\d+)", x))}
    flagged = {row["field"] for row in w.get("results", []) if row.get("strehl_psf_reliable") is False}
    good = {row["field"] for row, v in zip(w.get("results", []), st) if v is not None and v >= 0.25}
    record("psf_grid_flag", flagged == named and not flagged & good,
           f"flagged {sorted(flagged)}, CODE V named {sorted(named)}, Strehl 0.25 or more {sorted(good)}")

    m = server.get_mtf([10.0])
    mods = [row.get(az, {}).get("modulation") for row in m.get("results", []) for az in ("azimuth_0", "azimuth_90")]
    mtf_errors = [row.get("error") for row in m.get("results", []) if row.get("error")]
    record("mtf", m["ok"] and all(isinstance(v, float) and 0 <= v <= 1.0001 for v in mods),
           json.dumps([round(v, 3) if isinstance(v, float) else v for v in mods])[:120] + " "
           + json.dumps(mtf_errors or m.get("exception", ""))[:120] + " " + "; ".join(m.get("errors", []))[:120],
           # Afocal: 10 cycles per angular unit can be past the cutoff, and the tool says so.
           expected_fail=bool(mtf_errors) and all("afocal" in e for e in mtf_errors))

    fa = server.get_field_aberrations()
    record("field_aberrations", fa["ok"] and len(fa.get("rows", [])) >= 2,
           (f"{len(fa.get('rows', []))} rows, max distortion {fa.get('max_distortion')}" if fa["ok"]
            else fa.get("error_detail", fa.get("exception", ""))[:120]),
           expected_fail=name in NON_SYMMETRIC or fa.get("not_applicable", False)
           or (not full and "field map" in fa.get("error_detail", "")))
    if not full:
        return results

    p = server.plot("layout", None, 800)
    images = [c for c in p[1:]]
    record("plot_layout", p[0]["ok"] and len(images) >= 1, p[0].get("error_detail", "")[:120])

    snap = server.save_snapshot(f"cov-{name}", None, True)
    record("save_snapshot", snap["ok"], snap.get("error_detail", "")[:120])

    air = first_air_space(table)
    if air is None:
        results["edit"] = ("skipped", "no plain air space")
    else:
        before = next(row["thickness"] for row in table if row["surface"] == air)
        e = server.set_surface(air, None, round(before + 0.1, 6), None, None, False)
        zoomed = next(row for row in table if row["surface"] == air).get("zoomed", {}).get("thickness")
        if zoomed:  # refused, as it would be set at every position; the other tool changes one
            z = server.set_zoom(changes=[server.ZoomChange(parameter="thickness", surface=air, value=before + 0.1, position=1)])
            after = next((v["values"] for v in z.get("zoom", {}).get("values", [])
                          if (v["parameter"], v.get("surface")) == ("thickness", air)), None)
            record("edit", not e["ok"] and "set_zoom" in e["error_detail"] and z["ok"] and after == [before + 0.1, *zoomed[1:]],
                   f"S{air} {zoomed} -> {after}; {z.get('error_detail') or ''}"[:160])
        else:
            record("edit", e["ok"], f"S{air} {before} -> {e.get('after', {}).get('thickness')}; "
                   + (e.get("error_detail") or "")[:100])

    back = server.restore_snapshot(f"cov-{name}")
    record("restore_snapshot", back["ok"], "; ".join(back.get("differences", [])[:2])[:160] or back.get("error_detail", "")[:120])
    server.delete_snapshot(f"cov-{name}")
    return results


def main() -> int:
    args = sys.argv[1:]
    sweep = "--sweep" in args
    names = [a for a in args if not a.startswith("--")]
    if sweep and not names:
        lens_dir = Path(server.reference.find_install_dir() or "C:/CODEV202503") / "lens"
        names = sorted(p.stem for p in lens_dir.glob("*.len"))
    names = names or list(LENSES)
    tmp = tempfile.mkdtemp(prefix="codev-coverage-")
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    all_results = {}
    try:
        for name in names:
            t0 = time.time()
            all_results[name] = check_lens(name, full=not sweep)
            print(f"{name:<11} {time.time() - t0:5.1f}s  {LENSES.get(name, '')}", flush=True)
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    tools = list(next(iter(all_results.values())).keys())
    mark = {"ok": "ok", "FAIL": "FAIL", "declined": "decl", "skipped": "skip", "rays": "rays"}
    print("\n" + f"{'lens':<11}" + "".join(f"{t[:9]:>10}" for t in tools))
    for name, res in all_results.items():
        print(f"{name:<11}" + "".join(f"{mark.get(res.get(t, ('-', ''))[0], '-'):>10}" for t in tools))
    failures = [(n, t, note) for n, res in all_results.items() for t, (status, note) in res.items() if status == "FAIL"]
    if failures:
        print("\nUnexpected results:")
        for n, t, note in failures:
            print(f"  {n} / {t}: {note}")
    print("\nCOVERAGE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
