"""Exercise the edit tools on the Cooke triplet sample against a live engine.

    .venv\\Scripts\\python.exe scripts\\edit_test.py

Takes a CODE V licence seat for a few seconds.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import analyses, edits, shape_edits, variables  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def mirrors(eng: CodeVEngine) -> None:
    """Fold the Cooke triplet behind its last element with the typed tools alone: the image must stay as good."""
    def make(s, mirror, thickness=None, glass=None):
        return edits.set_surface(eng, s, None, thickness, glass, None, False, mirror)

    def spots():
        return [round(x["rms_spot_diameter"], 7) for x in analyses.rms_spot(eng, 1, None)["results"]]

    eng.command("res cv_lens:cooke1; PIM NO")
    back = eng.evaluate("(THI S6)")["value"]
    straight = spots()
    edits.set_surface(eng, 6, None, 20.0, None, None, False)
    edits.insert_surface(eng, 7, None, back - 20.0, None)
    check("a flat dummy surface changes nothing", spots() == straight, [spots(), straight])
    r = make(7, True)
    signs = r.get("thickness_signs", {})
    check("S7 is a mirror, and its thickness is named as the wrong way round", r["ok"] and r["after"]["mirror"] is True
          and signs["check_surfaces"] == [7] and r["after"]["thickness"] == r["before"]["thickness"], r)
    defocus = signs.get("image_defocus", 0.0)
    check("... and the defocus on the image", defocus == eng.evaluate("(THI SI)")["value"] != 0, r)
    r = make(7, True, 20.0 - back)
    check("with the sign turned nothing is named", r["ok"] and r["thickness_signs"]["check_surfaces"] == [], r)
    edits.set_surface(eng, 8, None, -defocus, None, None, False)
    check("the mirror leaves the image as good", spots() == straight, [spots(), straight])
    r = shape_edits.set_decenter(eng, 7, "bend", {"tilt_alpha": 45.0}, None, False)
    check("a bend is accepted, the thickness stays negative, and the image is as good", r["ok"] and spots() == straight,
          [r, spots()])
    shape_edits.set_decenter(eng, 7, "none", {}, None, True)
    r = make(7, False, back - 20.0)
    edits.set_surface(eng, 8, None, defocus, None, None, False)
    check("back to refracting: as it was", r["ok"] and r["after"]["mirror"] is False and r["after"]["glass"] == ""
          and spots() == straight, [r, spots()])

    r = make(5, True)
    check("the glass a mirror replaces is reported", r["ok"] and r["applied"][1]["from"].startswith("SK16")
          and r["applied"][1]["because"] == "mirror" and r["after"]["glass"] in ("", "AIR"), r)
    r = make(5, False)
    check("... and that it does not come back", r["ok"] and "glass_note" in r and r["after"]["glass"] in ("", "AIR"), r)
    make(5, True)
    r = make(5, False, glass="SK16_SCHOTT")
    check("... unless it is given", r["ok"] and r["after"]["glass"] == "SK16_SCHOTT" and "glass_note" not in r
          and spots() == straight, r)
    make(7, True)
    for glass in ("NBK7_SCHOTT", "AIR"):
        r = make(7, None, glass=glass)
        now = eng.evaluate("(RMD S7)")["value"]
        check(f"{glass} put on a mirror: what became of the mirror is shown", r["after"]["mirror"] is (now == "REFL"), [r, now])
        make(7, True)
    eng.command("PIK GLA S5 S1")
    r = make(5, True)
    check("a glass pickup, for which CODE V ignores the change, is a failure", not r["ok"] and "pickup" in r["error_detail"], r)
    check("the image and object cannot be mirrors", not make(8, True)["ok"] and not make(0, True)["ok"])

    eng.command("res cv_lens:orapho20")
    r = make(3, True)
    check("on a zoom lens, at every zoom position", r["ok"]
          and all(eng.evaluate(f"(RMD S3 Z{z})")["value"] == "REFL" for z in (1, 2)), r)
    eng.command("ZOO RMD S3 REFL REFR")
    check("a mirror at some zoom positions only is refused", "zoom" in make(3, False).get("error_detail", ""))


def main() -> int:
    eng = CodeVEngine()
    try:
        r = eng.command("res cv_lens:cooke1")
        if not r["ok"]:
            print(json.dumps(r, indent=1, default=str))
            return 1

        # -- set_surface -------------------------------------------------------
        r = edits.set_surface(eng, 2, None, 6.0, None, None, False)
        check("thickness S2 -> 6", r["ok"] and r["after"]["thickness"] == 6.0, r)
        check("EFL reported after edit", r["ok"] and isinstance(r["first_order"]["efl"], float), r)

        r = edits.set_surface(eng, 6, None, 30.0, None, None, False)
        check("thickness held by PIM is refused", not r["ok"] and r["failed_field"] == "thickness", r)
        check("refused edit leaves value alone", r["after"]["thickness"] == r["before"]["thickness"], r)

        r = edits.set_surface(eng, 6, None, 30.0, None, None, True)
        check("release_solves removes PIM and sets 30", r["ok"] and r["after"]["thickness"] == 30.0
              and r["after"]["thickness_solve"] == "", r)
        check("no aperture warning from the read-back",
              not any("Aperture has not been defined" in w for w in r["warnings"]), r["warnings"])
        check("surface without an aperture reads as None", r["after"]["clear_aperture"] is None, r["after"])
        eng.command("PIM Yes")  # restore the image solve

        r = edits.set_surface(eng, 1, 0, None, None, None, False)
        check("radius 0 makes S1 flat", r["ok"] and r["after"]["radius"] >= 1e10, r)
        r = edits.set_surface(eng, 1, 21.48138, None, None, None, False)
        check("radius S1 restored", r["ok"] and abs(r["after"]["radius"] - 21.48138) < 1e-9, r)

        r = edits.set_surface(eng, 1, None, None, "NBK7_SCHOTT", None, False)
        check("glass S1 -> NBK7_SCHOTT", r["ok"] and r["after"]["glass"] == "NBK7_SCHOTT", r)
        r = edits.set_surface(eng, 1, None, None, "NOTAGLASS", None, False)
        check("unknown glass refused", not r["ok"] and r["failed_field"] == "glass", r)
        check("glass unchanged after refusal", r["after"]["glass"] == "NBK7_SCHOTT", r)
        for asked, reads in (("HF1_NHG", "HF1_NHG"), ("HF1_CDGM", "HF1_CDGM"), ("517642", "517642_SCHOTT"),
                             ("1.5168:64.17", "1.5168:64.17"), ("1.51680:64.170", "1.5168:64.17"),
                             ("517.642", "517000.642000"), ("855.236", "855000.236000")):
            r = edits.set_surface(eng, 1, None, None, asked, None, False)
            check(f"glass {asked} reads back as {reads}", r["ok"] and r["after"]["glass"] == reads, r)
        r = edits.set_surface(eng, 1, None, None, "017.642", None, False)
        check("a code whose leading zero CODE V drops is refused", not r["ok"] and r["failed_field"] == "glass"
              and r["after"]["glass"] == "170000.642000", r)
        r = edits.set_surface(eng, 1, None, None, "HF1", None, False)
        check("a bare name in two catalogs says which was used", r["ok"] and
              r["after"]["glass"] in ("HF1_NHG", "HF1_CDGM"), r)
        r = edits.set_surface(eng, 1, None, None, "NBK7_OHARA", None, False)
        check("a glass not in the catalog named is refused", not r["ok"] and r["failed_field"] == "glass", r)
        eng.command("res cv_lens:duncan")
        r = edits.set_surface(eng, 2, None, None, "'DUNCAN'", None, False)
        check("private glass keeps its name", r["ok"] and r["after"]["glass"] == "'DUNCAN'", r)
        eng.command("res cv_lens:cooke1")

        r = edits.set_surface(eng, 1, None, None, None, 7.5, False)
        check("clear aperture S1 -> 7.5", r["ok"] and r["after"]["clear_aperture"] == 7.5
              and r["before"]["clear_aperture"] == 7.0, r)

        r = edits.set_surface(eng, 2, 50.0, 5.0, "NOTAGLASS", None, False)
        applied = [a["field"] for a in r.get("applied", [])]
        check("multi-field edit stops at the failing field", not r["ok"] and applied == ["thickness", "radius"], r)

        check("surface out of range refused", not edits.set_surface(eng, 99, None, 1.0, None, None, False)["ok"])
        check("edit with no fields refused", not edits.set_surface(eng, 2, None, None, None, None, False)["ok"])

        # -- variables ---------------------------------------------------------
        eng.command("res cv_lens:cooke1")
        r = edits.list_variables(eng)
        base = {(v["surface"], v["parameter"]) for v in r["variables"]}
        check("fresh cooke1: only image defocus varies", base == {(7, "thickness")}, r)
        check("PIM solve listed", {"surface": 6, "parameter": "thickness", "solve": "PIM"} in r["solves"], r)

        r = edits.set_variables(eng, [
            {"surface": 1, "parameter": "radius", "vary": True},
            {"surface": 2, "parameter": "thickness", "vary": True},
            {"surface": 3, "parameter": "radius", "vary": True},
        ])
        check("three variables set and confirmed", r["ok"] and all(x["now"] == "variable" for x in r["results"]), r)
        r = edits.set_variables(eng, [{"surface": 3, "parameter": "radius", "vary": False}])
        check("freeze S3 radius confirmed", r["ok"] and r["results"][0]["now"] == "frozen", r)
        got = {(v["surface"], v["parameter"]) for v in edits.list_variables(eng)["variables"]}
        check("list_variables reflects the freeze", got == base | {(1, "radius"), (2, "thickness")}, got)

        r = edits.set_variables(eng, [
            {"surface": 4, "parameter": "radius", "vary": True},
            {"surface": 6, "parameter": "thickness", "vary": True},
        ])
        check("varying a solved thickness is refused", not r["ok"] and r["solve_conflicts"][0]["solve"] == "PIM", r)
        got = {(v["surface"], v["parameter"]) for v in edits.list_variables(eng)["variables"]}
        check("refusal applies none of the batch", (4, "radius") not in got, got)
        r = edits.set_variables(eng, [{"surface": 6, "parameter": "thickness", "vary": True}], release_solves=True)
        check("release_solves removes PIM and varies S6", r["ok"] and r["results"][0]["now"] == "variable"
              and r["notes"], r)
        eng.command("THC S6 100; PIM Yes")
        r = edits.set_variables(eng, [{"surface": 2, "parameter": "glass", "vary": True}])
        check("varying glass on an air space fails", not r["ok"], r)

        eng.command("CCY S5 1; CCY S6 -1")
        coupled = edits.list_variables(eng)["coupled"]
        check("couplings listed with groups", {"surface": 5, "parameter": "radius", "group": 1} in coupled
              and {"surface": 6, "parameter": "radius", "group": -1} in coupled, coupled)
        eng.command("CCY S5 100; CCY S6 100")

        # The optimizer must move what is variable and nothing that is frozen.
        before = eng.evaluate_many({"r1": "(RDY S1)", "t2": "(THI S2)", "r3": "(RDY S3)", "r4": "(RDY S4)"})["values"]
        eng.command("aut; mxc 3; go")
        after = eng.evaluate_many({"r1": "(RDY S1)", "t2": "(THI S2)", "r3": "(RDY S3)", "r4": "(RDY S4)"})["values"]
        check("AUT changed variable S1 radius", after["r1"] != before["r1"], (before, after))
        check("AUT kept frozen S3 and S4 radii", after["r3"] == before["r3"] and after["r4"] == before["r4"], (before, after))

        r = edits.set_variables(eng, [{"surface": 1, "parameter": "glass", "vary": True}])
        check("variable glass confirmed with a note", r["ok"] and r["notes"], r)

        # Kinds of variable that radius, thickness and glass do not cover. CODE V's own list
        # (VAR Ik) is right just after a lens is loaded, so it is what to compare with.
        def named(entries: list[dict]) -> set[str]:
            """As CODE V names them: a varying radius is a curvature."""
            return {x.strip("()").replace("RDY", "CUY") for e in entries for x in variables.value_items(e).values()}

        def by_codev() -> set[str]:
            def fn(ops):
                n = int(ops.eva("(NUM VAR)"))
                return {"names": [str(ops.eva(f"(VAR I{i})")) for i in range(1, n + 1)]}
            # A composite variable is named by its first value; "A   S1" is A at S1.
            return {" ".join(re.match(r"\w+\s+\w+(?: [CZ]\d+)*", v).group().split())
                    for v in eng.with_ops(fn)["names"]}

        eng.command("res cv_lens:bindoub")
        r = edits.list_variables(eng)
        check("aspheric and grating variables are listed", r["ok"] and named(r["variables"]) == by_codev() >= {
              "A S1", "B S1", "C S1", "HCO S2 C1", "HCO S2 C3", "CUY S3", "THI S5"}, r)
        check("... and the solve behind the aspheric surface",
              {"surface": 4, "parameter": "thickness", "solve": "PIM"} in r["solves"], r["solves"])
        r = edits.set_variables(eng, [{"surface": 4, "parameter": "radius", "vary": True}])
        check("an edit behind an aspheric surface is confirmed", r["ok"] and r["results"][0]["now"] == "variable", r)
        eng.command("res cv_lens:beamex")
        r = edits.list_variables(eng)
        check("per-zoom variables are listed by position", named(r["variables"]) == by_codev()
              and {"surface": 3, "parameter": "thickness", "zooms": [1, 2, 3, 4, 5]} in r["variables"], r)
        eng.command("THC S3 Z2 100")
        check("one zoom position frozen", {"surface": 3, "parameter": "thickness", "zooms": [1, 3, 4, 5]}
              in edits.list_variables(eng)["variables"])

        # Every other kind, on one lens: conic, tilt, tilt offset, blaze (which the listing leaves out),
        # special surface, field accommodation, couplings, a coefficient varied at some zoom positions only.
        eng.command("res cv_lens:cooke1; FRZ SA; ASP S1; KC S1 0; AC S1 3; ADE S4 1; ADC S4 0; XOC S4 0; BDC S4 -3")
        eng.command("DIF GRT S6; GRO S6 1; GSP S6 .01; RSC S6 0; BLC S6 0; SPS ZRN S5; SCO S5 C4 1E-5; SCC S5 C4 0")
        eng.command("ZOO 3; ZOO B S1 1E-9 2E-9 3E-9; ZOO BC S1 100 0 0; THC SO 0")
        r = edits.list_variables(eng)
        expected = {"K S1", "ADE S4", "XOD S4", "GSP S6", "BLD S6", "SCO S5 C4", "B S1 Z2", "B S1 Z3", "THI SO"}
        check("every kind of variable is listed", r["ok"] and named(r["variables"]) == expected, r)
        check("... and couplings", {(c["code"], c["group"]) for c in r["coupled"]} == {("AC S1", 3), ("BDC S4", -3)},
              r["coupled"])
        values = eng.evaluate_many({x: x for e in r["variables"] for x in variables.value_items(e).values()})
        check("their values can be read", values["ok"] and len(values["values"]) == len(expected), values)
        eng.command("FRZ SA")
        r = edits.list_variables(eng)
        check("nothing varies after FRZ SA", r["variables"] == r["coupled"] == [] and "Everything not listed" in r["note"], r)
        eng.command("res cv_lens:telescope1")
        r = edits.list_variables(eng)
        check("variables of a field are listed", {"field": 1, "parameter": "ACM", "code": "CCM F1"} in r["variables"]
              and "ACM F1" in by_codev(), r)
        left = [str(p) for p in Path(eng.start_dir).rglob("variables-*")]
        check("no written lens is left behind", not left, left)

        # -- surfaces and stop -------------------------------------------------
        eng.command("res cv_lens:cooke1")
        r = edits.insert_surface(eng, 4, None, 1.0, None)
        check("insert before S4 with thickness 1", r["ok"] and r["surfaces"] == 9
              and r["set"]["after"]["thickness"] == 1.0, r)
        check("stop unchanged by insert after it", r["ok"] and r["stop_surface"] == {"before": 3, "after": 3}, r)
        r = edits.delete_surface(eng, 4)
        check("delete S4 restores count", r["ok"] and r["surfaces"] == 8, r)
        check("cannot delete the image", not edits.delete_surface(eng, 7)["ok"])
        check("cannot insert at the object", not edits.insert_surface(eng, 0, None, None, None)["ok"])

        r = edits.set_stop(eng, 2)
        check("stop moved to S2", r["ok"] and r["stop_surface"]["after"] == 2, r)
        check("stop on the object refused", not edits.set_stop(eng, 0)["ok"])
        r = edits.delete_surface(eng, 2)
        check("deleting the stop warns", r["ok"] and "warning" in r, r)

        mirrors(eng)
    finally:
        eng.stop()

    print("EDIT TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
