"""Monte Carlo (TOLMONTE): listing and data-file parsing, statistics, yield, and the run."""

from pathlib import Path

import pytest

from codev_mcp import montecarlo

LISTING = """CODE V> out n
Warning: The 'Apertures Used' flag (CA Y|N) recognizes default

       AUTO variables used for compensation
          1      THI S7


                                Field         NOMINAL VALUE OF
                                              Geom. RMS spot dia.
                                  1               0.010000
                                  2               0.050000

                              Monte-Carlo analysis - 4 trials

                                     CUMULATIVE PROBABILITY
                                     Change in Geom. RMS spot dia.
               Field            50.0%       84.1%       97.7%       99.9%
                 1             0.002000    0.004000    0.006000    0.007000
                 2             0.001000    0.009000    0.012000    0.013000

Data for plotting saved in C:\\x\\monte-carlo.dat

Command End:
"""

ZOOM_LISTING = """Warning:  No AUTO variables defined for compensation

                              Monte-Carlo analysis - 2 trials
                                     CUMULATIVE PROBABILITY
     Zoom      Field            50.0%       84.1%       97.7%       99.9%
      1          1             0.000165    0.000372    0.000650    0.000695
                 2             0.009860    0.012323    0.012929    0.013027
      2          1             0.001881    0.003459    0.003610    0.003635
                 2             0.000100    0.000200    0.000300    0.000400
"""


def dat(degradation=1, zooms=1, rows=None):
    rows = rows or [[0.011, 0.052], [0.009, 0.061], [0.014, 0.048], [0.012, 0.055]]
    head = [f"Geom. RMS spot dia.\t5d.6d\t{degradation}\t0.05\t0.01\t{len(rows) // zooms}",
            f"{zooms}\t Zoom" + "".join(f"\t  {z + 1}" for z in range(zooms)),
            "2\tField\t  1\t  2"]
    summaries = [f"0.010000\t0.0015\t0.002\t0.050000\t0.004\t0.005\t0\t1\t0.1\t0.1\t0.1\t0.1\t0\t1\t0.1\t0.1\t0.1\t0.1"
                 for _ in range(zooms)]
    return "\n".join(head + summaries + ["\t".join(str(v) for v in r) for r in rows]) + "\n"


def test_parse_listing():
    out = montecarlo.parse_listing(LISTING)
    assert out["compensators"] == ["THI S7"] and out["trials_reported"] == 4
    assert out["cumulative"][1] == {"zoom": 1, "field": 2, "change": {"50.0%": 0.001, "84.1%": 0.009,
                                                                       "97.7%": 0.012, "99.9%": 0.013}}


def test_parse_listing_zoom_and_no_compensators():
    out = montecarlo.parse_listing(ZOOM_LISTING)
    assert out["compensators"] == []
    assert [(c["zoom"], c["field"]) for c in out["cumulative"]] == [(1, 1), (1, 2), (2, 1), (2, 2)]


def test_parse_dat_zoom_major():
    d = montecarlo.parse_dat(dat(zooms=2))
    assert d["trials"] == 2 and d["zooms"] == 2 and d["fields"] == 2
    # Trial t, zoom z is line t * zooms + z.
    assert d["values"][(1, 1)] == [0.011, 0.014] and d["values"][(2, 2)] == [0.061, 0.055]
    assert d["nominal"][(1, 2)] == 0.05 and d["description"] == "Geom. RMS spot dia."


def test_summary_and_yield_when_larger_is_worse():
    s = montecarlo.summarize(montecarlo.parse_dat(dat()), montecarlo.parse_listing(LISTING), threshold=0.0125)
    f1, f2 = s["fields"]
    assert f1["worst"] == 0.014 and f1["best"] == 0.009 and f1["yield"] == 0.75
    assert f2["yield"] == 0.0 and s["yield_all_fields"] == 0.0
    assert s["lowest_yield_field"] == {"zoom": 1, "field": 2, "yield": 0.0}
    assert f1["builds_at_least_this_good"]["50%"] == pytest.approx(0.0115)
    assert f1["codev_change_cumulative"]["97.7%"] == 0.006


def test_summary_when_smaller_is_worse():
    rows = [[0.70, 0.30], [0.60, 0.25], [0.80, 0.35]]
    s = montecarlo.summarize(montecarlo.parse_dat(dat(-1, rows=rows)), {}, threshold=0.65)
    f1 = s["fields"][0]
    assert s["larger_is_worse"] is False and f1["worst"] == 0.6 and f1["yield"] == pytest.approx(2 / 3, abs=1e-4)
    assert f1["builds_at_least_this_good"]["84.1%"] < f1["builds_at_least_this_good"]["50%"]


@pytest.mark.parametrize("kwargs, message", [
    ({"metric": "zernike"}, "metric"),
    ({"trials": 0}, "trials"),
    ({"metric": "mtf"}, "frequency"),
    ({"metric": "encircled_energy", "percent": 120}, "percent"),
])
def test_build_command_validation(kwargs, message):
    args = {"lens": "x.len", "metric": "spot", "trials": 10, "frequency": None, "azimuth": "tan", "percent": None}
    with pytest.raises(ValueError, match=message):
        montecarlo.build_command(**{**args, **kwargs})


def test_build_command():
    assert montecarlo.build_command("C:\\w\\m.len", "mtf", 50, 30, "tan", None) == \
        'in cv_macro:tolmonte "C:\\w\\m.len" tolmtf tolcomp 50 NNNNNNNYN 30 90 64'
    assert montecarlo.build_command("m.len", "encircled_energy", 5, None, "tan", None).endswith("tolenc tolcomp 5 NNNNNNNYN 80")


def _ready(factory, tolerances=53):
    fake = factory.last
    fake.values["(NUM TOL)"] = float(tolerances)
    fake.values["(ZOOMCOUNT)"] = 1.0
    fake.outputs["CCY SA 100; THC SA 100; GLC SA 100"] = "Command End:"
    fake.outputs["THC S2 0"] = "Command End:"
    fake.async_text = LISTING

    def write_dat(text):
        lens = text.split('"')[1]
        Path(lens).with_suffix(".dat").write_text(dat(), encoding="utf-8")
    fake.on_async = write_dat
    return fake


def test_run_against_the_fake(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _ready(factory)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, 0.0125, 5)
    assert rep["ok"], rep
    assert rep["trials"] == 4 and rep["compensators"] == ["THI S7"] and rep["yield_all_fields"] == 0.0
    # Back focus by default; the session goes back to the saved copy at the end.
    assert "THC S2 0" in fake.commands
    saves = [c for c in fake.commands if c.lower().startswith("sav ")]
    assert fake.commands[-1].lower().startswith("res ") and "before-monte-carlo" in fake.commands[-1]
    assert any("before-monte-carlo" in c for c in saves)
    assert montecarlo.result(eng, 0)["ok"] is False  # nothing pending any more


def test_refuses_a_lens_without_tolerances(make_engine):
    eng, factory = make_engine()
    eng.start()
    _ready(factory, tolerances=0)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, None, None, 5)
    assert rep["ok"] is False and "set_tolerances" in rep["error_detail"]


def test_bad_compensator(make_engine):
    eng, factory = make_engine()
    eng.start()
    _ready(factory)
    rep = montecarlo.start(eng, 4, "spot", None, "tan", None, [{"surface": 3, "parameter": "thickness"}], None, 5)
    assert rep["ok"] is False and "Compensator" in rep["error_detail"]
