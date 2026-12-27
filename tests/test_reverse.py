"""reverse_system: CODE V's macro, what it gets wrong put right, and a proof that the lens was reversed."""

import math
from pathlib import Path

import pytest

from codev_mcp import reverse, server
from codev_mcp.engine import CodeVEngine
from fake_reverse import ReversibleCodeV


@pytest.fixture
def eng(tmp_path, monkeypatch):
    made = []

    def factory(handler_cls):
        made.append(ReversibleCodeV(handler_cls))
        return made[-1]

    engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=None, com_factory=factory)
    engine.start()
    engine.fakes = made
    engine.fake = made[-1]
    monkeypatch.setattr(server, "engine", engine)
    yield engine
    engine.shutdown()
    engine.stop()


def finite(fake):
    """The same lens with an object at 200 instead of at infinity."""
    fake.lens[0]["t"] = 200.0
    fake.field_type, fake.fy = "OBJ", [0.0, 12.0]
    fake.pupil = ("NAO", 0.04)
    fake.lens[3]["t"] = 0.0
    fake.focus()


def turned(**kwargs):
    r = server.reverse_system(**{"discard": True, **kwargs})
    assert r["ok"], r
    return r


def refused(eng, **kwargs):
    before = eng.fake._lens()
    r = server.reverse_system(**{"discard": True, **kwargs})
    assert not r["ok"] and eng.fake._lens() == before, r
    assert not list(Path(eng.start_dir).rglob("*.len"))
    return r["error_detail"]


def test_the_surfaces_come_back_the_other_way_round(eng):
    distance = eng.fake.lens[3]["t"] + 0.5
    turned()
    lens = eng.fake.lens
    assert [s["r"] for s in lens] == [0.0, 50.0, 60.0, -40.0, 0.0]
    assert [s["g"] for s in lens] == ["AIR", "F2_SCHOTT", "NBK7_SCHOTT", "AIR", "AIR"]
    assert lens[0]["t"] == pytest.approx(distance) and [s["t"] for s in lens[1:3]] == [3.0, 5.0]
    assert "STO" in lens[1]["s"] and "CCY 0" in lens[3]["s"] and "THC 0" in lens[1]["s"]


def test_the_apertures_that_the_macro_adds_go_and_the_lens_s_own_stay(eng):
    eng.fake.lens[2]["s"].append("CIR EDG 12.0")
    turned()
    assert [[t for t in s["s"] if t.startswith("CIR")] for s in eng.fake.lens] == [[], [], ["CIR EDG 12.0"], ["CIR 9.0"], []]


def test_an_aperture_on_the_image_goes_to_the_object(eng):
    eng.fake.lens[-1]["s"].append("CIR EDG 15.0")
    turned()
    assert eng.fake.lens[0]["s"] == ["CIR EDG 15.0", "THC 0"] and "CIR EDG 15.0" not in eng.fake.lens[-1]["s"]


def test_an_infinite_object_gives_an_afocal_lens_with_the_same_cone(eng):
    r = turned()
    assert eng.fake.afocal and r["after"]["afocal"]
    assert r["after"]["pupil"]["type"] == "nao" and r["after"]["pupil"]["nao"] == pytest.approx(r["before"]["pupil"]["na"])
    assert r["before"]["stop"] == 3 and r["after"]["stop"] == 1


def test_the_fields_are_where_the_chief_rays_reached_the_image(eng):
    y = eng.fake.EvaluateExpression("(Y R1 F2 SI Z1)")
    r = turned()
    assert r["after"]["fields"]["type"] == "object_height"
    assert [abs(f["y"]) for f in r["after"]["fields"]["fields"]] == pytest.approx([0.0, abs(y)])
    assert [f["weight"] for f in r["after"]["fields"]["fields"]] == [1.0, 2.0]


@pytest.mark.parametrize("change", [lambda fake: None, finite], ids=["infinite", "finite"])
def test_twice_reversed_is_the_lens_it_was(eng, change):
    change(eng.fake)
    before = eng.fake._lens()
    first, second = turned(), turned()
    now = eng.fake
    assert [s["r"] for s in now.lens] == [s["r"] for s in before["lens"]]
    assert [s["g"] for s in now.lens] == [s["g"] for s in before["lens"]]
    assert now.fy == pytest.approx(before["fy"]) and now.field_type == before["field_type"] and now.fw == before["fw"]
    assert second["after"]["pupil"]["na"] == pytest.approx(first["before"]["pupil"]["na"])
    for key, values in before["vig"].items():
        assert now.vig[key] == pytest.approx(values, abs=1e-6)
    assert now.afocal is False


def test_vignetting_is_that_of_the_same_edge_rays(eng):
    r = turned()
    f = r["after"]["fields"]["fields"]
    assert f[0]["vignetting"] == {"vuy": 0.0, "vly": 0.0, "vux": 0.0, "vlx": 0.0}
    assert sorted([f[1]["vignetting"]["vuy"], f[1]["vignetting"]["vly"]]) == pytest.approx([0.1, 0.2], abs=0.02)


def test_tolerances_move_with_their_surfaces_and_spaces(eng):
    eng.fake.extra = ["DLT S1 0.03", "DLR S1 0.1", "TRX S1..2 0.02"]
    turned()
    assert eng.fake.extra == ["DLT S2 0.03", "DLR S3 0.1", "TRX S3..2 0.02"]


# -- what cannot come through ---------------------------------------------------------


def test_solves_and_pickups_are_named_and_refused_unless_discarded(eng):
    eng.fake.extra = ["PIK RDY S2 Z1 RDY S1 Z1 -1.0"]
    r = server.reverse_system()
    assert not r["ok"] and r["needs_discard"] == ["the solve PIM on surface 3", "the pickup RDY S2 Z1 RDY S1 Z1 -1.0"]
    assert not any(c.startswith("in CV_MACRO") for c in eng.fake.commands)
    assert "PIM" in eng.fake.lens[3]["s"]
    assert turned()["discarded"] == r["needs_discard"]


def test_a_released_solve_does_not_become_a_variable(eng):
    eng.fake.lens[2]["s"].append("CUY UMY -0.1")
    turned()
    assert not any(t.startswith("CCY") for t in eng.fake.lens[2]["s"])


@pytest.mark.parametrize("fault, word", [
    (lambda fake: fake.lens[2]["s"].remove("K -0.5"), "K 0.5"),
    (lambda fake: fake.lens[2]["s"].append("GP2 1.0"), "GP2"),
    (lambda fake: fake.lens[1].update(g="NBK7_SCHOTT"), "surface"),
    (lambda fake: fake.lens[1].update(r=-50.0), "surface"),  # a radius with the wrong sign
    (lambda fake: fake.lens[1].update(t=3.001), "thickness 3.001"),
    (lambda fake: fake.extra.clear(), "DLT S2 0.03"),
])
def test_what_the_macro_gets_wrong_is_found_and_the_lens_put_back(eng, fault, word):
    eng.fake.extra = ["DLT S1 0.03"]
    eng.fake.macro_fault = fault
    assert word in refused(eng)


def test_what_the_macro_says_when_it_declines_is_passed_on(eng):
    eng.fake.macro_says = "Error: This system has a surface in contact with the image."
    assert "in contact with the image" in refused(eng)


def test_a_failing_chief_ray_is_refused(eng):
    real = eng.fake._light_item

    def item(e):
        if " R1 F2 " in e:
            eng.fake._events.OnCodeVError("Error: Ray missed surface 2")
            return 0.0
        return real(e)

    eng.fake._light_item = item
    assert "chief ray of field 2" in refused(eng)


@pytest.mark.parametrize("statement, word", [("AFI 80.0", "perfect lens"), ("ZOO AFC YES NO", "some zoom positions"),
                                             ("ZOO FOC S14 S4", "another surface")])
def test_systems_without_a_reverse_are_refused(eng, statement, word):
    eng.fake.extra = [statement]
    assert word in refused(eng)


def test_the_lens_comes_back_after_codev_stopped_in_the_macro(eng):
    before = eng.fake._lens()

    def gone(*args):
        raise OSError("(-2147023174, 'The RPC server is unavailable.', None, None)")

    def crash(fake):
        fake.Command = fake.EvaluateExpression = gone  # nor can the lens be put back in this session
        gone()

    eng.fake.macro_fault = crash
    r = server.reverse_system(discard=True)
    assert not r["ok"] and "as it was" in r["error_detail"] and "copy" not in r and "differences" not in r, r
    assert eng.fakes[-1]._lens() == before and not list(Path(eng.start_dir).rglob("*.len"))


# -- the pieces ------------------------------------------------------------------


def lens(first, second):
    return f"RDM;LEN\nTITLE 'x'\nSO 0.0 100.0\n{first}\n{second}\nSI 0.0 0.0\nGO\n"


def test_statements_of_a_lens_and_its_reverse_are_the_same():
    a = lens("S 10.0 2.0 NBK7_SCHOTT\n  CCY 0; GLC 5\n  STO", "S -20.0 50.0\n  CON\n  K -1.0")
    b = lens("S 20.0 2.0 NBK7_SCHOTT\n  GLC 5\n  CON\n  K -1.0", "S -10.0 100.0\n  CCY 0\n  STO")
    assert reverse._statements(a, 4, True) == reverse._statements(b, 4, False)
    assert reverse._statements(a, 4, True) != reverse._statements(b.replace("K -1.0", "K -1.1"), 4, False)


def test_an_aperture_off_centre_must_be_on_its_side_again():
    """No ray shows it: the macro's global way puts it on the other side."""
    a = lens("S 10.0 2.0\n  CIR 5.0\n  ADX 0.3; ADY 0.1", "S -20.0 50.0")
    b = lens("S 20.0 2.0", "S -10.0 100.0\n  CIR 5.0\n  ADX -0.3; ADY 0.1")
    assert reverse._statements(a, 4, True, flip=(-1, 1)) == reverse._statements(b, 4, False)
    assert reverse._statements(a, 4, True, flip=(1, -1)) != reverse._statements(b, 4, False)


def test_a_gradient_index_is_named_as_the_likely_reason(eng):
    eng.fake.extra = ["PRV", "  'GRIN' 1.5", "  URN C1 0.05", "END"]
    eng.fake.macro_fault = lambda fake: fake.lens[1].update(r=-50.0)
    assert "gradient-index material" in refused(eng)


def test_what_codev_says_late_about_a_ray_that_got_through_does_not_matter(eng):
    """RAYSIN can succeed, and CODE V still hand over an error of its own with the call after it."""
    fake, late = eng.fake, []
    launch, evaluate, command = fake.RAYSIN, fake.EvaluateExpression, fake.Command

    def raysin(*ray):
        failed = launch(*ray)
        late.append("Error: Ray missed surface   5 for zoom position  1")
        return failed

    def after(call):
        def run(text):
            if late:
                fake._events.OnCodeVError(late.pop())
            return call(text)
        return run

    fake.RAYSIN, fake.EvaluateExpression, fake.Command = raysin, after(evaluate), after(command)
    assert turned()["verified"]["rays_compared"] == 10


def test_edge_rays_that_no_longer_get_through_are_named(eng):
    real = eng.fake._light_item

    def item(e):
        if " R2 F2 " in e and eng.fake.where_stop == 1:
            eng.fake._events.OnCodeVError("Error: Ray missed surface 2")
            return 0.0
        return real(e)

    eng.fake._light_item = item
    r = turned()
    assert r["rays_failing"] == ["the +Y ray of field 2"] and "rays_failing" in r["note"]


def test_glass_before_a_mirror_is_still_there_behind_it():
    a = lens("S 10.0 2.0 NBK7_SCHOTT", "S -20.0 -2.0 REFL") .replace("SI", "S 10.0 -50.0\nSI")
    b = lens("S -10.0 2.0 NBK7_SCHOTT", "S -20.0 -2.0 REFL").replace("SI", "S -10.0 -100.0\nSI")
    assert reverse._statements(a, 5, True) == reverse._statements(b, 5, False)


def test_the_lens_is_only_turned_never_mirrored():
    for mirrors in (0, 1, 2, 3):
        for mode in (reverse.LOCAL, reverse.GLOBAL):
            was = reverse._Lens("", 5, 1, 1, "EPD", [], [], {}, mirrors)
            assert math.prod(was.turned(mode)) == 1
