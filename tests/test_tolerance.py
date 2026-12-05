"""TOR listing parser and tolerance tool, on synthetic listings in TOR's layout."""

import pytest

from codev_mcp import tolerance


def _block(position: int, field_y: float, nominal: float, rows: list[str], probable: float,
           comp_range: str, cumulative: list[tuple[str, float]], extreme: float, mtf: bool = False) -> str:
    kind = "MTF" if mtf else "RMS"
    title = "POLYCHROMATIC MODULATION TRANSFER FUNCTION" if mtf else "POLYCHROMATIC RMS WAVEFRONT ABERRATION"
    head = [
        f"     1-Jan-27                                    C O D E   V                                 POSITION  {position}",
        "",
        "                                    I N V E R S E   S E N S I T I V I T Y",
        f"                                    {title}",
        "",
        f"    FIELD (X,Y) = ( 0.00, {field_y:.2f})MAX, (  0.00, {field_y * 20:6.2f})DEG      550.0 NM       1         500",
        "    FIELD WEIGHT =  1.00",
        "",
    ]
    if mtf:
        head += ["       FREQUENCY =   10.00 L/MM", "       AZIMUTH   =  TANGENTIAL", "",
                 "       DIFFRACTION LIMITED MTF =  0.9500"]
    head += [f"       NOMINAL {kind}             =  {nominal:.4f}", "",
             f"    MANUFACTURING ERROR          CHANGES IN {kind} FOR         COMPENSATING PARAMETERS",
             "                                   PLUS AND MINUS",
             "   TYPE             CHANGE      MANUFACTURING ERRORS        DLZ S5    DLT S2", ""]
    tail = ["", f"    PROBABLE CHANGE IN {kind}        {probable:.4f}", "",
            f"             PROBABLE CHANGE OF COMPENSATORS (+/-)          {comp_range}", "",
            "          CUMULATIVE        CHANGE"]
    texts = ["* If it is assumed that the errors can", "  only take on the extreme values",
             "* of the tolerances, the 97.7 percent", f"  probable change in {kind} is   {extreme:.4f}"]
    for (pct, value), text in zip(cumulative, texts):
        tail.append(f"          {pct} PCT.         {value:.4f}        {text}")
    return "\r\n".join(head + rows + tail) + "\r\n"


ROWS = [
    "   DLR S1         0.0200000v      0.0100   -0.0090          0.075299  0.001000",
    "   DSY S3..4      0.0200000v      0.0378    0.0378          0.000000  0.000000",
    "   CYN S3         0.5000000v      0.0241   -0.0096          0.010000 -0.002000",
    "   DLT S2         0.0200000       -0.0170    0.0199         -0.068283  0.000000",
]
CUM = [("50.0", 0.04), ("84.1", 0.07), ("97.7", 0.09), ("99.9", 0.11)]


def listing_rms() -> str:
    blocks = [_block(1, 0.0, 0.1100, ROWS, 0.0900, "0.374053  0.010000", CUM, 0.1600),
              _block(1, 1.0, 0.7000, ROWS[:2], 0.0700, "0.374053  0.010000", CUM, 0.1300)]
    summary = ("            1-Jan-27      POSITION 1\r\n      P E R F O R M A N C E   S U M M A R Y\r\n\r\n"
               "             0.00, 0.00      1.00    0.1100  0.2000    0.374053  0.010000\r\n"
               "             0.00, 1.00      1.00    0.7000  0.7700    0.374053  0.010000\r\n")
    return "".join(blocks) + summary


def test_parse_rms_listing():
    parsed = tolerance.parse_listing(listing_rms())
    f0, f1 = parsed["fields"]
    assert f0["criterion"] == "rms" and f0["nominal"] == 0.11 and f0["field_relative"] == [0.0, 0.0]
    assert f0["compensators"] == ["DLZ S5", "DLT S2"] and f0["tolerances_listed"] == 4
    assert f0["sensitivities"][1] == {"tolerance": "DSY S3..4", "value": 0.02, "default": True,
                                      "change_plus": 0.0378, "change_minus": 0.0378,
                                      "compensator_moves": {"DLZ S5": 0.0, "DLT S2": 0.0}}
    assert f0["sensitivities"][3]["default"] is False  # no "v": a tolerance defined in the lens
    assert f0["probable_change"] == 0.09 and f0["compensator_range"] == {"DLZ S5": 0.374053, "DLT S2": 0.01}
    assert f0["cumulative"] == {"50.0%": 0.04, "84.1%": 0.07, "97.7%": 0.09, "99.9%": 0.11}
    assert f0["extreme_97_7"] == 0.16  # printed beside the cumulative table
    assert [s["design_plus_tolerances"] for s in parsed["summary"]] == [0.2, 0.77]
    assert f1["field_relative"] == [0.0, 1.0] and f1["tolerances_listed"] == 2


def test_report_ranks_and_names_the_worst_field():
    rep = tolerance._report(tolerance.parse_listing(listing_rms()), 2)
    f0 = rep["fields"][0]
    assert [r["tolerance"] for r in f0["top_sensitivities"]] == ["DSY S3..4", "CYN S3"]
    assert f0["with_tolerances_97_7"] == 0.2
    assert rep["worst_field"]["field_relative"] == [0.0, 0.0] and rep["units"] == "waves RMS"


def test_mtf_listing_and_summary_with_frequency_columns():
    text = _block(1, 0.0, 0.8963, ROWS[:2], -0.0955, "0.665318  0.000000", [(p, -v) for p, v in CUM], 0.2334, mtf=True)
    text += ("      P E R F O R M A N C E   S U M M A R Y\r\n"
             "    RELATIVE   FREQ   AZIM  WEIGHT   DESIGN  DESIGN   COMPENSATOR RANGE (+/-) *\r\n"
             "  0.00, 0.00   10.00   TAN   1.00    0.8963  0.8008    0.665318  0.000000\r\n")
    rep = tolerance._report(tolerance.parse_listing(text), 5)
    f = rep["fields"][0]
    assert rep["criterion"] == "mtf" and f["frequency"] == 10.0 and f["azimuth"] == "tangential"
    assert f["diffraction_limit"] == 0.95 and f["with_tolerances_97_7"] == 0.8008


def test_zoom_positions_are_kept():
    text = _block(1, 0.0, 0.1, ROWS[:1], 0.05, "0.1  0.0", CUM, 0.08) + _block(2, 0.0, 0.2, ROWS[:1], 0.06, "0.1  0.0", CUM, 0.09)
    assert [f["zoom"] for f in tolerance.parse_listing(text)["fields"]] == [1, 2]


def test_empty_listing_is_a_failure():
    assert tolerance._report(tolerance.parse_listing("no tables here"), 5)["ok"] is False


@pytest.mark.parametrize("args, message", [
    (("mtf", None, "tan"), "frequency"),
    (("mtf", 10, "diagonal"), "azimuth"),
    (("strehl", None, "tan"), "criterion"),
])
def test_build_command_validation(args, message):
    with pytest.raises(ValueError, match=message):
        tolerance.build_command(*args)


def test_build_command():
    assert tolerance.build_command("rms", None, "tan") == "TOR; GO"
    assert tolerance.build_command("mtf", 20, "rad") == "TOR; FRE 20; AZI RAD; GO"


def test_run_against_the_fake(make_engine):
    eng, factory = make_engine()
    eng.start()
    factory.last.async_text = listing_rms()
    rep = tolerance.run(eng, "rms", None, "tan", 3, 5)
    assert rep["ok"] and rep["command"] == "TOR; GO" and len(rep["fields"]) == 2
    assert rep["fields"][0]["with_tolerances_97_7"] == 0.2
