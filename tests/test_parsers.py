"""Parsers and glass maths, on synthetic text in CODE V's listing formats."""

import math

from codev_mcp import analyses, build_data, edits

HEADER = "                RDY             THI     RMD       GLA           CCY   THC   GLC"


def _lis_row(label: str, rdy: str, thi: str, gla: str, codes: dict) -> str:
    """A LIS surface row with each code right-aligned under its header column."""
    row = f"{label:>6}{rdy:>16}{thi:>16}       {gla}"
    for code in ("CCY", "THC", "GLC"):
        if code in codes:
            end = HEADER.index(code) + 3
            row = row.ljust(end - len(codes[code])) + codes[code]
    return row


def _lis() -> str:
    return "\n".join([
        "     Synthetic test lens",
        HEADER,
        _lis_row("OBJ:", "INFINITY", "INFINITY", "", {"CCY": "100", "THC": "100"}),
        _lis_row("1:", "20.00000", "2.000000", "TESTBK7_CAT", {"CCY": "0", "THC": "100", "GLC": "0"}),
        _lis_row("> STO:", "-20.00000", "48.000000", "", {"CCY": "1", "THC": "PIM"}),
        _lis_row("IMG:", "INFINITY", "0.000000", "", {"CCY": "100", "THC": "0"}),
        "",
        "SPECIFICATION DATA",
    ])


def test_control_codes_from_lis(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.outputs["LIS"] = _lis()
    factory.last.stop = 2
    r = eng.with_ops(lambda ops: {"rows": edits.control_codes(ops)})
    rows = {row["surface"]: row for row in r["rows"]}
    assert rows[1] == {"surface": 1, "CCY": "0", "THC": "100", "GLC": "0"}
    assert rows[2]["THC"] == "PIM" and rows[2]["CCY"] == "1"  # STO resolves to its surface number
    assert rows[3]["THC"] == "0"  # IMG is the last surface


def test_describe_code():
    assert edits._describe_code("0") == "variable"
    assert edits._describe_code("100") == "frozen"
    assert edits._describe_code("-2") == "coupled (group -2)"
    assert edits._describe_code("PIM") == "solve PIM"
    assert edits._describe_code(None) == "not applicable"


FIE = """
           ROTATIONALLY SYMMETRIC FIELD ABERRATIONS

POSITION 1          Synthetic test lens

    WAVELENGTH     550.0 NM

      RELATIVE       ANGLE      X-FOCUS      Y-FOCUS      X-FOCUS      Y-FOCUS      DISTORTION
    FIELD HEIGHT     (DEG)      AT THE IMAGE SURFACE    (DISPLACED BY  0.000000)    (PER CENT)

        0.00          0.00    -0.010000    -0.010000    -0.010000    -0.010000        0.00000
        0.50         10.00    -0.110000    -0.060000    -0.110000    -0.060000        0.50000
        1.00         20.00    -0.310000    -0.410000    -0.310000    -0.410000       -1.25000

    Units of focus are MILLIMETERS
"""


def test_parse_fie_table():
    tables = analyses._parse_fie(FIE)
    t = tables[1]
    assert t["wavelength_nm"] == 550.0 and t["units"] == "millimeters" and t["field_column"] == "angle_deg"
    assert [r["relative_field"] for r in t["rows"]] == [0.0, 0.5, 1.0]
    assert t["rows"][2] == {"relative_field": 1.0, "field": 20.0, "x_focus": -0.31, "y_focus": -0.41,
                            "distortion_percent": -1.25}


def test_field_aberrations_derived_values(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.outputs["FIE; PLO NO; GO"] = FIE
    r = analyses.field_aberrations(eng, 1)
    edge = r["rows"][-1]
    assert r["ok"]
    assert math.isclose(edge["sagittal_field_curve"], -0.30)  # measured from the on-axis focus
    assert math.isclose(edge["astigmatism"], -0.10)  # tangential minus sagittal
    assert r["max_distortion"] == {"percent": -1.25, "relative_field": 1.0}
    assert "lens side" in r["sign_convention"]


def test_field_aberrations_on_axis_only_is_not_applicable(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.outputs["FIE; PLO NO; GO"] = (
        "Warning: Field values will not be calculated for zoom position  1.\n"
        "               Field calculations are not done unless at least one field has\n"
    )
    r = analyses.field_aberrations(eng, 1)
    assert r["ok"] is False and r["not_applicable"] is True and "on-axis" in r["error_detail"]


def test_field_aberrations_declines_a_decentered_system(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.outputs["FIE; PLO NO; GO"] = (
        "Warning: System is non-rotationally symmetric. The Field Curves (FIE) analysis is\n" + FIE)
    r = analyses.field_aberrations(eng, 1)
    assert r["ok"] is False and r["not_applicable"] is True and "FMA" in r["error_detail"]


def test_field_aberrations_refuses_a_field_map(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.outputs["FIE; PLO NO; GO"] = "FIELD MAP OF ASTIGMATISM\n"
    assert analyses.field_aberrations(eng, 1)["ok"] is False


# Textbook Sellmeier coefficients for N-BK7, in the catalog order K1, L1, K2, L2, K3, L3.
BK7 = [1.03961212, 0.00600069867, 0.231792344, 0.0200179144, 1.01046945, 103.560653]


def test_sellmeier_index_and_abbe_number():
    nd = build_data._index("Glass Manufacturer Sellmeier", BK7, build_data.LAMBDA_D)
    nf = build_data._index("Glass Manufacturer Sellmeier", BK7, build_data.LAMBDA_F)
    nc = build_data._index("Glass Manufacturer Sellmeier", BK7, build_data.LAMBDA_C)
    assert abs(nd - 1.51680) < 2e-5
    assert abs((nd - 1) / (nf - nc) - 64.17) < 0.02


def test_glass_code_and_cte_factor():
    assert build_data._from_code("517642") == (1.517, 64.2)
    assert build_data._from_code("not a code") == (None, None)
    # Catalogs write the factor as "10e-6", meaning 10^-6, not 1e-5.
    assert build_data._cte_factor("10e-6") == 1e-6
    assert build_data._cte_factor("10e-7") == 1e-7
