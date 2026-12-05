"""Tolerance and compensator setup: TLI parsing, qualifiers, read-back, rollback."""

import pytest

from codev_mcp import toldata

TLI = """                  TOLERANCES
              On Surfaces 0 to 3
                  (  5 total)
 TOL
  #  TYPE                           VALUE
   1 DLR S1                        0.0250000 v
   2 DLT S2                        0.0500000
   3 DSY S1..2                     0.0100000 v
   4 DLF SI                        5.0000000 v
   5 RLY S2..1 R                   0.0250000 v
                  COMPENSATORS
              On Surfaces 0 to 3
                  (  1 total)

     TYPE                           VALUE
   1 DLZ S3                        0.5000000 v

              SVD threshold:   0.100000E-09     Maximum number of compensators:    1
Command End:
"""


def test_parse_tli():
    out = toldata.parse_tli(TLI, last=3)
    t = out["tolerances"]
    assert [toldata.describe(r) for r in t] == ["DLR S1", "DLT S2", "DSY S1..2", "DLF S3", "RLY S1..2 R"]
    assert t[1] == {"index": 2, "type": "DLT", "surface": 2, "value": 0.05, "units": "lens units", "variable": False}
    assert t[2]["end_surface"] == 2 and t[2]["variable"] is True
    assert t[3]["units"] == "fringes"
    assert t[4]["qualifiers"] == "R" and (t[4]["surface"], t[4]["end_surface"]) == (1, 2)  # range normalised
    assert out["compensators"][0]["type"] == "DLZ" and out["compensators"][0]["surface"] == 3
    assert out["max_compensators"] == 1


def test_parse_tli_empty():
    text = "              No tolerances are defined\r\n\r\n              No compensators are defined\r\n"
    assert toldata.parse_tli(text, 3) == {"tolerances": [], "compensators": []}


@pytest.mark.parametrize("text, expected", [
    (None, ("", None)),
    ("r", ("R", None)),
    ("F R Z2", ("Z2 R", "F")),
    ("L'cen' C1", ("C1 L'cen'", None)),
])
def test_normalize_qualifiers(text, expected):
    assert toldata.normalize_qualifiers(text) == expected


@pytest.mark.parametrize("text", ["0.01", "Q", "R R", "V F"])
def test_bad_qualifiers(text):
    with pytest.raises(ValueError):
        toldata.normalize_qualifiers(text)


def test_entry_command_puts_qualifiers_in_codev_order():
    entry = {"type": "RLY", "surface": 1, "end_surface": 2, "qualifiers": "R F Z1", "value": 0.01}
    assert toldata._entry_command("", entry) == "RLY S1..2 Z1 F R 0.01"


def _fake(factory, tli=TLI, tol=5, cmp=1):
    fake = factory.last
    fake.outputs["TLI SA FUL ALL"] = tli
    fake.values["(NUM TOL)"], fake.values["(NUM CMP)"] = float(tol), float(cmp)
    return fake


def _ok(fake, *commands):
    for c in commands:
        fake.outputs[c] = "Command End:"


def test_set_tolerances_reads_back(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _fake(factory)
    _ok(fake, "DEF TOL S1..2", "DLT S2 0.05", "DSY S1..2", "RLY S1..2 R 0.025", "CMP DLZ S3 0.5")
    r = toldata.set_tolerances(eng, {"first": 1, "last": 2},
                               [{"type": "DLT", "surface": 2, "value": 0.05},
                                {"type": "DSY", "surface": 1, "end_surface": 2},
                                {"type": "RLY", "surface": 1, "end_surface": 2, "qualifiers": "R", "value": 0.025}],
                               [{"type": "DLZ", "surface": 3, "value": 0.5}])
    assert r["ok"], r
    assert [a["command"] for a in r["applied"]] == ["DLT S2 0.05", "DSY S1..2", "RLY S1..2 R 0.025", "CMP DLZ S3 0.5"]
    assert "rolled_back" not in r and "notes" not in r


def test_a_mismatch_rolls_the_lens_back(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _fake(factory)
    _ok(fake, "DLR S1 0.01")
    r = toldata.set_tolerances(eng, None, [{"type": "DLR", "surface": 1, "value": 0.01}], [])
    assert r["ok"] is False and r["failed"][0]["reason"] == "read back 0.025"
    assert r["rolled_back"] is True and "put back" in r["note"]
    saved = [c for c in fake.commands if c.lower().startswith("sav ")]
    restored = [c for c in fake.commands if c.lower().startswith("res ")]
    assert len(saved) == 1 and restored == ["res " + saved[0][4:]]


def test_unqualified_entry_beside_a_qualified_row_is_flagged(make_engine):
    eng, factory = make_engine()
    eng.start()
    tli = TLI.replace("   5 RLY S2..1 R                   0.0250000 v",
                      "   5 RLY S2..1 R                   0.0250000 v\n   6 RLY S1..2                     0.0100000 v")
    fake = _fake(factory)
    command = fake.Command

    def adding(text):  # the new, unqualified row appears once the command runs
        if text == "RLY S1..2 0.01":
            fake.outputs["TLI SA FUL ALL"] = tli
        return command(text)
    fake.Command = adding
    _ok(fake, "RLY S1..2 0.01")
    r = toldata.set_tolerances(eng, None, [{"type": "RLY", "surface": 1, "end_surface": 2, "value": 0.01}], [])
    assert r["ok"] and "RLY S1..2 R" in r["notes"][0]


def test_set_tolerances_validation(make_engine):
    eng, factory = make_engine()
    eng.start()
    _fake(factory)
    bad = toldata.set_tolerances(eng, None, [{"type": "dlt", "surface": 2}, {"type": "DLT", "surface": 9},
                                             {"type": "DLT", "surface": 2, "value": -1},
                                             {"type": "DLT", "surface": 2, "qualifiers": "0.1"}], [])
    assert bad["ok"] is False and "tolerances[0]" in bad["error_detail"] and "tolerances[1]" in bad["error_detail"]
    assert "positive" in bad["error_detail"] and "tolerances[3]" in bad["error_detail"]
    assert toldata.set_tolerances(eng, None, [], [])["ok"] is False
    assert toldata.set_tolerances(eng, {"first": 2, "last": 1}, [], [])["ok"] is False
    assert toldata.set_tolerances(eng, None, [{"type": "DEL", "surface": 1}], [])["ok"] is False


def test_delete_matches_qualifiers_and_rolls_back_when_something_stays(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _fake(factory)
    _ok(fake, "DEL DLT S2", "DEL CMP S3", "DEL RLY S1..2")
    # The unqualified ref does not match the R row, so only DLT S2 and the compensator are checked.
    r = toldata.delete_tolerances(eng, [{"type": "DLT", "surface": 2}, {"type": "RLY", "surface": 1, "end_surface": 2}],
                                  [{"surface": 3}], False)
    # The fake's listing does not change, so both still show: read-back catches it and the lens is put back.
    assert r["ok"] is False and r["still_present"] == ["DLT S2", "CMP DLZ S3"] and r["rolled_back"] is True
    assert r["commands"] == ["DEL DLT S2", "DEL RLY S1..2", "DEL CMP S3"]


def test_delete_everything(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = _fake(factory, "              No tolerances are defined\r\n", 0, 0)
    _ok(fake, "DEL TOL S0..3 ALL", "DEL CMP S0..3")
    r = toldata.delete_tolerances(eng, [], [], True)
    assert r["ok"] and r["tolerance_count"] == 0 and r["compensator_count"] == 0 and "rolled_back" not in r
