"""Build a tiny reference database from synthetic help pages and a synthetic catalog."""

import sqlite3

import pytest

from codev_mcp import build_data, reference
from test_parsers import BK7

PAGE = """<html><head><title>{title}</title></head><body>
<div id="nav">navigation that must not be indexed</div>
<div id="page_content">{body}</div></body></html>"""

GLASS = """<?xml version="1.0" encoding="utf-8"?>
<Catalog><Name>TESTCAT</Name><Glasses>{glasses}</Glasses></Catalog>"""

ONE_GLASS = """<Glass><GlassName>{name}</GlassName><NumericName>517642</NumericName>
<EquationType>Glass Manufacturer Sellmeier</EquationType>
<LowWavelength>300</LowWavelength><HighWavelength>2500</HighWavelength>
<Availability>{avail}</Availability>
<DispersionCoefficients>{coeffs}</DispersionCoefficients>
<LowCTE><LowerTemperatureLimit>-30</LowerTemperatureLimit><UpperTemperatureLimit>70</UpperTemperatureLimit>
<Value>7.1</Value><ExpansionCoeffFactor>10e-6</ExpansionCoeffFactor></LowCTE>
{replacement}</Glass>"""


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    root = tmp_path_factory.mktemp("install")
    data = tmp_path_factory.mktemp("data")
    help_dir = root / "help" / "optimization"
    help_dir.mkdir(parents=True)
    (help_dir / "a.html").write_text(PAGE.format(
        title="Defining General Constraints",
        body="<p>MXT sets the maximum center thickness of elements during optimization.</p>" * 3))
    (help_dir / "b.html").write_text(PAGE.format(
        title="Material (Glass) Availability Codes",
        body="<p>Codes</p><p>Code</p><p>Definition</p><p>0</p><p>Preferred glass</p>"
             "<p>3</p><p>Discontinued</p><p>4</p><p>Discontinued with recommended replacement glass</p>"))
    glass_dir = root / "glass"
    glass_dir.mkdir()
    coeffs = "".join(f"<Coefficient>{c}</Coefficient>" for c in BK7)
    glasses = (ONE_GLASS.format(name="TESTBK7", avail="0", coeffs=coeffs, replacement="")
               + ONE_GLASS.format(name="OLDBK7", avail="4", coeffs=coeffs,
                                  replacement="<ReplacementGlass>TESTBK7</ReplacementGlass>"))
    (glass_dir / "TESTCAT.xml").write_text(GLASS.format(glasses=glasses))

    mp = pytest.MonkeyPatch()
    mp.setenv("CODEV_MCP_DATA", str(data))
    report = build_data.build(root, reference.build_path())
    yield report
    mp.undo()


def test_build_report(db):
    assert db["manual"]["pages"] == 2
    assert db["glass"] == {"catalogs": 1, "glasses": 2, "index_computed": 2, "index_from_code": 0, "index_unknown": 0}
    assert db["availability"]["codes"] == 3


def test_search_manual_ignores_navigation(db):
    hits = reference.search_manual("maximum center thickness", None, 5)["results"]
    assert hits and hits[0]["title"] == "Defining General Constraints"
    assert reference.search_manual("navigation", None, 5)["results"] == []


def test_lookup_glass_values_cte_and_spellings(db):
    g = reference.lookup_glass("TESTBK7")["matches"][0]
    assert abs(g["nd"] - 1.5168) < 2e-5 and abs(g["vd"] - 64.17) < 0.02
    assert g["cte_ppm_per_K"] == 7.1 and g["availability"] == "Preferred glass"
    assert reference.lookup_glass("TEST-BK7")["matches"][0]["name"] == "TESTBK7"
    assert reference.lookup_glass("OLDBK7_TESTCAT")["matches"][0]["replacement"] == "TESTBK7"


def test_search_glass_skips_discontinued_by_default(db):
    names = [g["name"] for g in reference.search_glass(1.5168, 64.17, 0.01, 1, None, 10)["results"]]
    assert names == ["TESTBK7"]
    both = reference.search_glass(1.5168, 64.17, 0.01, 1, None, 10, include_discontinued=True)
    assert {g["name"] for g in both["results"]} == {"TESTBK7", "OLDBK7"}


@pytest.mark.parametrize("meaning, tier", [
    ("Preferred glass", "preferred"), ("Highest frequency melt", "preferred"), ("High volume production", "preferred"),
    ("Standard glass", "standard"), ("Frequent production", "standard"),
    ("Low frequency melt", "inquiry"), ("Available on inquiry", "inquiry"),
    ("Discontinued", "discontinued"), ("Discontinued with recommended replacement glass", "discontinued"),
    ("Not a preferred glass", "unknown"), ("Non-standard glass", "unknown"), ("Something new", "unknown"),
    ("", "unknown"), (None, "unknown"),
])
def test_availability_tiers_are_never_guessed(meaning, tier):
    assert reference.availability_tier(meaning) == tier


def test_glasses_carry_a_tier_beside_the_catalogs_own_code(db):
    g = reference.lookup_glass("OLDBK7")["matches"][0]
    assert (g["availability_tier"], g["availability_code"]) == ("discontinued", "4")
    r = reference.search_glass(1.5168, 64.17, 0.01, 1, None, 10)
    assert [g["availability_tier"] for g in r["results"]] == ["preferred"]


def test_search_can_rank_by_tier_before_distance(ranked):
    def names(**kwargs):
        return [g["name"] for g in reference.search_glass(1.5168, 64.17, 0.01, 5, None, 10, **kwargs)["results"]]

    assert names() == ["NEARINQUIRY", "NEARUNKNOWN", "FARPREFERRED"]
    assert names(rank_by="availability") == ["FARPREFERRED", "NEARINQUIRY", "NEARUNKNOWN"]


@pytest.fixture
def ranked(tmp_path, monkeypatch):
    con = sqlite3.connect(tmp_path / "reference.db")
    con.executescript("CREATE TABLE availability (code TEXT, meaning TEXT);"
                      "INSERT INTO availability VALUES ('0', 'Preferred glass'), ('5', 'On inquiry');"
                      "CREATE TABLE IF NOT EXISTS glasses (catalog, name, glass_code, nd REAL, vd REAL, index_source, "
                      "availability_code, replacement);"
                      "INSERT INTO glasses VALUES ('T', 'NEARINQUIRY', '', 1.5168, 64.17, '', '5', NULL),"
                      "('T', 'NEARUNKNOWN', '', 1.5169, 64.17, '', '77', NULL),"
                      "('T', 'FARPREFERRED', '', 1.5200, 63.17, '', '0', NULL);")
    con.commit()
    con.close()
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path))
