"""The handoff report: a page to print and the prescription as a table, with nothing in it that no tool measured."""

import csv
import html
import io
import re
from pathlib import Path

import pytest

from codev_mcp import handoff, plots, server
from codev_mcp.engine import CodeVEngine
from fake_zoom import ZoomCodeV

PNG = b"\x89PNG made up"
TOR = {"ok": True, "criterion": "rms", "units": "waves RMS", "mode": "sensitivity", "tolerances_used": "the lens's own 12 tolerances",
       "compensators": ["DLZ S3"], "fields": [
           {"zoom": 1, "field_value": [0.0, 14.0], "field_units": "deg", "nominal": 0.05, "probable_change": 0.03, "with_tolerances_97_7": 0.08,
            "top_sensitivities": [{"tolerance": "DLT S1", "change_plus": 0.02, "change_minus": 0.01}]}]}
MC = {"ok": True, "metric": "spot", "units": "lens units", "trials": 200, "threshold": 0.03, "yield_all_fields": 0.935, "tolerances": 12,
      "larger_is_worse": True, "metric_description": "Geom. RMS spot dia.", "fields": [
          {"zoom": 1, "field": 1, "nominal": 0.01, "mean": 0.012, "worst": 0.034, "yield": 0.95,
           "builds_at_least_this_good": {"50%": 0.011, "84.1%": 0.02, "97.7%": 0.029}}]}


@pytest.fixture
def eng(tmp_path, monkeypatch):
    fakes = []

    def factory(handler_cls):
        fakes.append(ZoomCodeV(handler_cls))
        return fakes[-1]

    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path / "data"))
    engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory)
    monkeypatch.setattr(server, "engine", engine)
    monkeypatch.setattr(plots, "render", lambda engine, kind, settings, pixels, zoom=None: {
        "ok": True, "kind": kind, "images": [(PNG, {"file": "x.png"})]})
    handoff.forget()
    engine.start()
    fake = engine.fake = fakes[-1]
    fake.values.update({"(OAL)": 50.0, "(IMD Z1)": 48.0, "(NUM TOL)": 0.0, "(NUM CMP)": 0.0})
    fake.outputs["TLI SA FUL ALL"] = ""
    fake.values.update({f"(IND S1 W{w})": 1.5 + w / 100 for w in (1, 2, 3)})
    fake.title = "Synthetic lens"
    fake.surfaces[1]["cir"] = 6.0
    fake.pupil = ("EPD", 12.0)
    yield engine
    handoff.forget()
    engine.shutdown()
    engine.stop()


def write(eng, **given):
    r = server.write_handoff_report(**given)
    assert r["ok"], r
    return r, Path(r["report"]).read_text(encoding="utf-8"), list(csv.DictReader(io.StringIO(Path(r["prescription"]).read_text(encoding="utf-8-sig"))))


def words(page):
    """The text of the page as a reader sees it."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<style.*?</style>", "", page, flags=re.S))))


def test_the_page_says_what_it_is_and_of_which_lens(eng):
    r, page, _ = write(eng, note="For quotation only")
    text = words(page)
    assert "Synthetic lens" in text and "Design summary, not a certified drawing" in text and "For quotation only" in text
    assert "CODE V fake 0.1" in text and r["lens_version"]["snapshot"] in text and r["lens_version"]["fingerprint"] in text
    assert Path(r["report"]).parent == Path(eng.start_dir).parent / "data" / "reports"
    assert server.restore_snapshot(r["lens_version"]["snapshot"])["ok"]
    assert "http" not in page.replace("http-equiv", "") and "<script" not in page  # opens anywhere, loads nothing


def test_the_prescription_is_on_the_page_and_in_the_table(eng):
    eng.fake.surfaces[1]["rdy"] = 20.123456789012
    _, page, rows = write(eng)
    assert [r["surface"] for r in rows] == ["0", "1", "2", "3"] and [r["role"] for r in rows] == ["object", "stop", "", "image"]
    assert float(rows[1]["radius_mm"]) == 20.123456789012 and rows[1]["glass"] == "NBK7_SCHOTT" and rows[0]["thickness_mm"] == "Infinity"
    assert float(rows[1]["clear_diameter_mm"]) == 12.0 and rows[1]["clear_diameter_from"] == "user aperture"
    assert rows[3]["radius_mm"] == "Infinity"
    text = words(page)
    assert "20.123456789" in text and "NBK7_SCHOTT" in text and "centre of curvature" in text and "1.52" in text


def test_a_discontinued_glass_is_on_the_page(eng):
    eng.fake.lens_warnings = ["Warning: Glass NBK7 is no longer available from SCHOTT\r\n         A replacement glass is OTHER"]
    before = eng.fake._lens()
    r, page, _ = write(eng)
    assert "Glass NBK7 is no longer available from SCHOTT A replacement glass is OTHER" in words(page)
    assert r["glass_notices"] and eng.fake._lens() == before


def test_aspheric_coefficients_have_all_their_digits_and_a_stated_sign(eng):
    eng.fake.surfaces[2].update({"typ sur": "ASP", "shape": {("K", 0): -1.0712345678901, ("A", 0): 1.2345678901234568e-07}})
    _, page, rows = write(eng)
    text = words(page)
    assert "1.2345678901234568e-07" in text and "-1.0712345678901" in text and "r^4" in text
    assert "positive sag" in text.lower() and "conic" in text.lower()
    assert float(rows[2]["r^4"]) == 1.2345678901234568e-07 and float(rows[2]["conic"]) == -1.0712345678901 and rows[2]["shape"] == "even_asphere"


def test_an_off_axis_rectangle_is_named_and_the_sags_reach_it(eng, monkeypatch):
    eng.fake.surfaces[2].update({"typ sur": "ASP", "shape": {("K", 0): -1.0, ("A", 0): 1e-9}, "sd": 5.0, "rdy": -200.0})
    real = eng.fake._write
    eng.fake._write = lambda: real().replace("  ASP\n", "  ASP\n  REX L'SET' 3.00000000001; REY L'SET' 4.0; ADY L'SET' 20.0\n")
    _, page, rows = write(eng)
    text = words(page)
    assert rows[2]["clear_diameter_from"] == "other aperture" and "surface 2: REX 3, REY 4, ADY 20" in text and "SET" not in text
    heights = re.search(r"Height r \(mm\) ([\d. ]+)Sag", text)[1].split()
    assert float(heights[-1]) == 25.0  # 20 off the axis, and 5 more


def test_what_was_not_run_is_said_so_and_never_estimated(eng):
    r, page, _ = write(eng)
    text = words(page)
    state = {s["section"]: s["status"] for s in r["sections"]}
    assert state["Expected as-built performance"] == state["Monte Carlo yield"] == "not run"
    assert state["Requirements"] == "not recorded" and state["Tolerances"] == "none in the lens"
    assert "Tolerance analysis was not run" in text and "Monte Carlo was not run" in text and "No requirements are recorded" in text
    assert r["complete"] is False and "tolerance_analysis" in r["hint"] and "monte_carlo" in r["hint"]


def test_runs_on_this_very_lens_are_in_it(eng, monkeypatch):
    monkeypatch.setattr(server.tolerancing, "run", lambda *a, **k: dict(TOR))
    monkeypatch.setattr(server.montecarlo, "result", lambda *a, **k: dict(MC))
    assert server.tolerance_analysis()["ok"] and server.get_monte_carlo_result()["ok"]
    r, page, _ = write(eng)
    text = words(page)
    assert {s["section"]: s["status"] for s in r["sections"]}["Monte Carlo yield"] == "included"
    assert "93.5% of the builds reach at most 0.03 on every field (mm)" in text and "200" in text and "0.08" in text and "DLT S1" in text
    # The lens moved on: what was found for the old one is not shown for the new one.
    eng.fake.surfaces[2]["thi"] = 47.0
    r, page, _ = write(eng, path=str(Path(eng.start_dir) / "second.html"))
    text = words(page)
    assert "93.5%" not in text and "changed since" in text
    assert {s["section"]: s["status"] for s in r["sections"]}["Monte Carlo yield"] == "out of date"


@pytest.mark.parametrize("extra, said", [
    ({"metric": "mtf", "units": "MTF modulation", "frequency": 40.0, "azimuth": "rad", "larger_is_worse": False},
     "reach at least 0.03 on every field (MTF modulation at 40 cycles/mm, radial azimuth)"),
    ({"metric": "encircled_energy", "units": "diameter enclosing the given energy, lens units", "percent": 80.0},
     "diameter enclosing 80% of the energy, mm")])
def test_the_yield_says_what_it_was_measured_on(eng, monkeypatch, extra, said):
    monkeypatch.setattr(server.montecarlo, "result", lambda *a, **k: {**MC, **extra})
    server.get_monte_carlo_result()
    assert said in words(write(eng)[1])


def test_a_run_that_failed_or_only_sized_tolerances_is_not_kept(eng, monkeypatch):
    for result in ({**TOR, "ok": False}, {**TOR, "mode": "inverse"}, {"executing": True}):
        monkeypatch.setattr(server.tolerancing, "run", lambda *a, r=result, **k: dict(r))
        server.tolerance_analysis()
    r, _, _ = write(eng)
    assert {s["section"]: s["status"] for s in r["sections"]}["Expected as-built performance"] == "not run"


def test_default_tolerances_are_not_passed_off_as_the_lenss(eng, monkeypatch):
    monkeypatch.setattr(server.tolerancing, "run", lambda *a, **k: {
        **TOR, "tolerances_used": "CODE V's default set (20 tolerances), generated for this run and removed after"})
    server.tolerance_analysis()
    assert "CODE V's default set" in words(write(eng)[1])


def test_the_requirements_and_the_manufacturability_verdicts(eng):
    server.set_requirements([server.Requirement(quantity="rms_spot_diameter", max=0.5),
                             server.Requirement(quantity="overall_length", max=1.0)])
    r, page, _ = write(eng, min_edge=1.9)
    text = words(page)
    assert r["verdicts"]["requirements"] == "fail" and "<= 1 mm" in text and "overall_length" in text
    assert r["verdicts"]["manufacturability"] == "fail" and "is below the limit given" in text


def test_zoom_positions_have_their_spacings(eng):
    eng.fake.Command("ZOO 2")
    eng.fake.Command("ZOO THI S1 2.0 2.5")
    eng.fake.Command("ZOO PIM YES YES")
    _, page, rows = write(eng)
    text = words(page)
    assert "paraxial image solve yes yes" in text and "Zoom positions" in text and "2.5" in text and rows[1]["thickness_mm Z2"] == "2.5" and rows[1]["thickness_mm"] == "2.0"


def test_an_existing_file_is_never_overwritten_unasked(eng, tmp_path):
    path = tmp_path / "out" / "lens.html"
    path.parent.mkdir()
    r, _, _ = write(eng, path=str(path))
    assert Path(r["prescription"]) == path.with_suffix(".csv")
    again = server.write_handoff_report(path=str(path))
    assert not again["ok"] and "overwrite" in again["error_detail"]
    write(eng, path=str(path), overwrite=True)
    path.write_text("my notes")  # not ours
    r = server.write_handoff_report(path=str(path), overwrite=True)
    assert not r["ok"] and "not written by codev-mcp" in r["error_detail"] and path.read_text() == "my notes"
    path.unlink()
    r = server.write_handoff_report(path=str(path))  # the table alone is still there
    assert not r["ok"] and ".csv" in r["error_detail"] and not path.exists()


def test_two_reports_of_one_lens_get_two_names(eng):
    assert write(eng)[0]["report"] != write(eng)[0]["report"]


@pytest.mark.parametrize("path, words", [("report.pdf", ".html"), ("nowhere/x.html", "folder"), ("x.html", "absolute")])
def test_paths_that_do_not_work(eng, tmp_path, path, words):
    where = path if path == "x.html" else str(tmp_path / path)
    r = server.write_handoff_report(path=where)
    assert not r["ok"] and words in r["error_detail"]


def test_text_from_the_lens_and_the_caller_is_text_on_the_page(eng):
    eng.fake.title = '<script>alert(1)</script> & "co"'
    r, page, _ = write(eng, note="<b>bold</b>")
    assert "<script" not in page and "&lt;script&gt;" in page and "&lt;b&gt;" in page
    assert Path(r["report"]).is_file()


def test_the_lens_is_not_changed_and_a_failed_drawing_is_said_so(eng, monkeypatch):
    monkeypatch.setattr(plots, "render", lambda *a, **k: {"ok": False, "error_detail": "CODE V produced no image.", "images": []})
    before = eng.fake._lens()
    r, page, _ = write(eng)
    assert "CODE V produced no image" in words(page) and eng.fake._lens() == before
    assert {s["section"]: s["status"] for s in r["sections"]}["Layout"] == "failed"
