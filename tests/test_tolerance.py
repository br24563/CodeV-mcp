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
    assert f0["sensitivities"][1] == {"tolerance": "DSY S3..4", "value": 0.02, "variable": True,
                                      "change_plus": 0.0378, "change_minus": 0.0378,
                                      "compensator_moves": {"DLZ S5": 0.0, "DLT S2": 0.0}}
    assert f0["sensitivities"][3]["variable"] is False  # no "v": frozen for inverse mode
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
    # Worst by the value with tolerances (0.77 at full field), not by the largest change (on axis).
    assert rep["worst_field"]["field_relative"] == [0.0, 1.0] and rep["units"] == "waves RMS"
    assert rep["largest_change_field"]["field_relative"] == [0.0, 0.0]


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
    (("rms", None, "tan", "both"), "mode"),
    (("rms", None, "tan", "sensitivity", 0.02), "inverse"),
    (("rms", None, "tan", "inverse", -1), "positive"),
])
def test_build_command_validation(args, message):
    with pytest.raises(ValueError, match=message):
        tolerance.build_command(*args)


def test_build_command():
    assert tolerance.build_command("rms", None, "tan") == "TOR; SNS; GO"
    assert tolerance.build_command("mtf", 20, "rad") == "TOR; SNS; FRE 20; AZI RAD; GO"
    assert tolerance.build_command("rms", None, "tan", "inverse") == "TOR; INV; GO"
    assert tolerance.build_command("rms", None, "tan", "inverse", 0.02) == "TOR; INV 0.02; GO"


def _counting(fake, before: int, after: int, cmp_before: int = 0, cmp_after: int = 1):
    """NUM TOL / NUM CMP as DEF TOL and CMP change them."""
    fake.values["(NUM TOL)"], fake.values["(NUM CMP)"] = float(before), float(cmp_before)
    command = fake.Command

    def counting_command(text):
        if text.startswith("DEF TOL"):
            fake.values["(NUM TOL)"] = float(after)
        elif text.startswith("CMP "):
            fake.values["(NUM CMP)"] = float(cmp_after)
        return command(text)
    fake.Command = counting_command
    for c in ("DEL TOL S0..3 ALL", "DEL CMP S0..3", "DEF TOL S1..2", "CMP DLZ S3"):
        fake.outputs[c] = "Command End:"


def test_run_generates_defaults_and_removes_them(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = factory.last
    fake.async_text = listing_rms()
    _counting(fake, 0, 53)
    rep = tolerance.run(eng, "rms", None, "tan", 3, 5)
    assert rep["ok"] and rep["command"] == "TOR; SNS; GO" and len(rep["fields"]) == 2
    assert rep["fields"][0]["with_tolerances_97_7"] == 0.2
    assert "53 tolerances" in rep["tolerances_used"] and "DLZ S3" in rep["compensators_used"]
    # Explicit defaults before TOR (TOR only generates them once per session), removed after.
    assert fake.commands[:3] == ["DEF TOL S1..2", "CMP DLZ S3", "TOR; SNS; GO"]
    assert "DEL TOL S0..3 ALL" in fake.commands and "DEL CMP S0..3" in fake.commands


def test_run_keeps_the_lens_tolerances(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = factory.last
    fake.async_text = listing_rms()
    _counting(fake, 12, 12, 1, 1)
    rep = tolerance.run(eng, "rms", None, "tan", 3, 5)
    assert rep["ok"] and rep["tolerances_used"] == "the lens's own 12 tolerances"
    assert not any(c.startswith("DEL") for c in fake.commands)


def test_inverse_mode_restores_the_lens(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = factory.last
    fake.async_text = listing_rms()
    _counting(fake, 12, 12, 1, 1)
    fake.outputs["TLI SA FUL ALL"] = "                  TOLERANCES\n   1 DLT S2                        0.0500000 v\n"
    rep = tolerance.run(eng, "rms", None, "tan", 3, 5, mode="inverse")
    assert rep["ok"] and rep["mode"] == "inverse" and rep["note"].startswith("Inverse mode")
    saves = [c for c in fake.commands if c.lower().startswith("sav ")]
    restores = [c for c in fake.commands if c.lower().startswith("res ")]
    assert len(saves) == 1 and len(restores) == 1 and saves[0][4:] == restores[0][4:]


def test_sensitivity_mode_heading():
    # SNS heads each block "SENSITIVITY ANALYSIS" instead of "INVERSE SENSITIVITY".
    text = listing_rms().replace("I N V E R S E   S E N S I T I V I T Y", "S E N S I T I V I T Y   A N A L Y S I S")
    parsed = tolerance.parse_listing(text)
    assert len(parsed["fields"]) == 2 and parsed["fields"][0]["nominal"] == 0.11


def test_mtf_worst_field_is_the_lowest_value_with_tolerances():
    a = _block(1, 0.0, 0.60, ROWS[:1], -0.20, "0.1  0.0", CUM, 0.2, mtf=True)  # 0.40 as built
    b = _block(1, 1.0, 0.45, ROWS[:1], -0.10, "0.1  0.0", CUM, 0.2, mtf=True)  # 0.35 as built
    rep = tolerance._report(tolerance.parse_listing(a + b), 3)
    assert rep["worst_field"]["field_relative"] == [0.0, 1.0]
    assert rep["largest_change_field"]["field_relative"] == [0.0, 0.0]


def test_ranges_are_listed_low_to_high():
    row = "   RLY S8..7 R    0.0250000v      0.0300   -0.0200          0.010000"
    parsed = tolerance.parse_listing(_block(1, 0.0, 0.1, [row], 0.05, "0.1  0.0", CUM, 0.08))
    assert parsed["fields"][0]["sensitivities"][0]["tolerance"] == "RLY S7..8 R"


def test_inverse_budget_lists_every_tolerance_with_limits():
    parsed = tolerance.parse_listing(listing_rms())
    lens = [{"type": "DLT", "surface": 2, "value": 0.05}, {"type": "DSY", "surface": 3, "end_surface": 4, "value": 0.01}]
    b = {r["tolerance"]: r for r in tolerance.budget(parsed, lens, 0.01)}
    assert set(b) == {"DLR S1", "DSY S3..4", "CYN S3", "DLT S2"}
    assert b["DSY S3..4"]["worst_change"] == 0.0378 and b["DSY S3..4"]["lens_value"] == 0.01
    assert b["DSY S3..4"]["limited"].startswith("at its minimum")  # 0.0378 against a 0.01 target
    assert b["DLT S2"]["entry"] == {"type": "DLT", "surface": 2, "value": 0.02} and "limited" not in b["DLT S2"]
    assert b["DLT S2"]["lens_value"] == 0.05


def test_a_session_that_dies_during_tor_is_reported_and_no_new_one_is_touched(make_engine):
    eng, factory = make_engine(async_seconds=30)
    eng.start()
    fake = factory.last
    _counting(fake, 0, 3)

    def gone(*args):
        raise OSError("(-2147023174, 'The RPC server is unavailable.', None, None)")

    def crash():
        fake.on_read = None
        fake.EvaluateExpression = fake.Command = gone
        fake.StopCommand()
        gone()
    poll = eng.async_poll

    def crash_when_polled(ms):
        fake.on_read = crash
        return poll(ms)
    eng.async_poll = crash_when_polled
    r = tolerance.run(eng, "rms", None, "tan", 5, 20)
    assert r["ok"] is False and "stopped unexpectedly" in r["error_detail"] and r["command"].startswith("TOR")
    assert len(factory.instances) == 1
