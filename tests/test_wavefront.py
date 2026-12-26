"""get_wavefront_error: Strehl values from an overfilled PSF grid, and what a polychromatic wave is.

CODE V hands over a PSF's grid warning only on the next request, so a row must not take its neighbour's.
"""

from codev_mcp import analyses


def _run(make_engine, *, edge=None, wavelength=0, best_focus=False, wavelengths=None):
    eng, factory = make_engine()
    eng.start()
    fake = factory.last
    fake.surfaces[1]["cir"] = None  # no user aperture on the stop, which has a warning of its own
    fake.psf_edge = edge or {}
    if wavelengths:
        fake.wl, fake.wtw = wavelengths
    result = analyses.wavefront_error(eng, 1, wavelength, 0, best_focus, None)
    assert result["ok"] and result["errors"] == [], result
    return result, fake


def test_only_the_fields_whose_psf_overfills_the_grid_are_flagged(make_engine):
    result, _ = _run(make_engine, edge={1: 1.2, 3: 48.1})
    assert [row["strehl_psf_reliable"] for row in result["results"]] == [False, True, False]
    assert all(row["strehl_psf"] == 0.6 for row in result["results"])  # still given


def test_a_flagged_row_says_how_much_light_is_at_the_edge(make_engine):
    first, second, _ = _run(make_engine, edge={1: 48.1})[0]["results"]
    assert "48.1%" in first["strehl_psf_note"] and "grid" in first["strehl_psf_note"]
    assert "strehl_psf_note" not in second


def test_codev_s_own_grid_warnings_are_still_passed_on(make_engine):
    result, _ = _run(make_engine, edge={1: 1.2, 3: 48.1})
    assert [w.split()[-1] for w in result["warnings"]] == ["1", "3"]


def test_best_focus_computes_no_psf(make_engine):
    result, fake = _run(make_engine, edge={1: 48.1}, best_focus=True)
    assert fake.psf_calls == 0 and result["warnings"] == []
    assert not any("strehl_psf" in key for row in result["results"] for key in row)


def test_polychromatic_waves_are_explained(make_engine):
    note = _run(make_engine)[0]["note"]
    assert "wavelength_nm" in note and "not the reference wavelength" in note


def test_one_wavelength_needs_no_explanation(make_engine):
    assert "wavelength_nm" not in _run(make_engine, wavelength=2)[0]["note"]
    assert "wavelength_nm" not in _run(make_engine, wavelengths=([500.0], [1.0]))[0]["note"]
