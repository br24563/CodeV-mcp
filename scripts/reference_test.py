"""Check the reference database against known published values.

Needs the database built (`codev-mcp-build-data`) but no CODE V session or
licence:

    .venv\\Scripts\\python.exe scripts\\reference_test.py
"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import reference as r  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)


def main() -> int:
    st = r.status()
    if not st.get("built"):
        print("Reference data not built. Run codev-mcp-build-data first.")
        return 1

    # nd, Vd and CTE (ppm/K, -30 to 70 C) from the vendors' datasheets.
    known = {
        ("NBK7", "SCHOTT"): (1.51680, 64.17, 7.1),
        ("NSF6", "SCHOTT"): (1.80518, 25.36, None),
        ("F2", "SCHOTT"): (1.62004, 36.37, None),
        ("SF6", "SCHOTT"): (None, None, 8.1),
        ("SBAL11", "OHARA"): (1.57250, 57.74, None),
    }
    for (name, cat), (nd, vd, cte) in known.items():
        res = r.lookup_glass(name, cat)
        m = res["matches"][0] if res.get("ok") else {}
        if nd is not None:
            check(f"{name} nd {m.get('nd')} ~ {nd}", m.get("nd") is not None and abs(m["nd"] - nd) < 2e-5)
            check(f"{name} Vd {m.get('vd')} ~ {vd}", m.get("vd") is not None and abs(m["vd"] - vd) < 0.02)
        if cte is not None:
            got = m.get("cte_ppm_per_K")
            check(f"{name} CTE {got} ~ {cte} ppm/K", got is not None and abs(got - cte) < 0.05)

    check("N-BK7 spelling resolves to NBK7", r.lookup_glass("N-BK7").get("matches", [{}])[0].get("name") == "NBK7")
    sk16 = r.lookup_glass("SK16_SCHOTT")["matches"][0]
    check("SK16_SCHOTT form parsed; replacement NSK16", sk16["replacement"] == "NSK16")
    check("SK16 marked discontinued", "discontinued" in sk16.get("availability", "").lower())
    check("tiers: SK16 discontinued, NBK7 preferred or standard", sk16["availability_tier"] == "discontinued"
          and r.lookup_glass("NBK7_SCHOTT")["matches"][0]["availability_tier"] in ("preferred", "standard"))
    # Counts and code numbers only: the wording of the codes is CODE V's.
    con = sqlite3.connect(f"file:{r.db_path().as_posix()}?mode=ro", uri=True)
    meanings = dict(con.execute("SELECT code, meaning FROM availability"))
    glasses = con.execute("SELECT availability_code, count(*) FROM glasses GROUP BY 1").fetchall()
    con.close()
    tiers: dict[str, dict] = {}
    for code, count in glasses:
        tiers.setdefault(r.availability_tier(meanings.get(code)), {})[code] = count
    print("glasses per tier and code:", {t: (sum(c.values()), c) for t, c in tiers.items()})
    check("some glasses in each tier but inquiry, which few catalogs use", {"preferred", "standard", "discontinued"} <= set(tiers))
    check("unknown glass fails", r.lookup_glass("NOTAGLASS")["ok"] is False)

    near = r.search_glass(1.5168, 64.17, 0.005, 1.0, None, 50)
    names = {(x["catalog"], x["name"]) for x in near["results"]}
    check("search near N-BK7 finds NBK7", ("SCHOTT", "NBK7") in names)
    check("discontinued glasses skipped by default", ("SCHOTT", "BK7") not in names and near["discontinued_skipped"] > 0)
    with_old = r.search_glass(1.5168, 64.17, 0.005, 1.0, None, 50, include_discontinued=True)
    check("include_discontinued brings them back", ("SCHOTT", "BK7") in {(x["catalog"], x["name"]) for x in with_old["results"]})
    check("results sorted nearest first", near["results"][0]["name"] in ("NBK7", "NBK7HT", "NBK7HTI"))
    check("non-positive tolerance rejected", r.search_glass(1.5, 60, 0, 1, None, 5)["ok"] is False)

    hits = r.search_manual("RMSSPOT", "macroplus", 5)["results"]
    check("manual search finds RMSSPOT in Macro-PLUS", any("Optical Functions" in h["title"] for h in hits))
    hits = r.search_manual("maximum center thickness", "optimization", 5)["results"]
    check("manual search finds general constraints page", any("General Constraints" in h["title"] for h in hits))
    page = r.read_manual_page(hits[0]["page_id"], 0, 500)
    check("read_manual_page pages long text", page["ok"] and "next_offset" in page)
    check("empty query rejected", r.search_manual("!!!")["ok"] is False)
    check("bad page id fails", r.read_manual_page(10**9)["ok"] is False)

    print("REFERENCE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
