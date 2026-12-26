"""Command text of several lines, and text values that look like numbers."""

import json

import pytest

from codev_mcp import edits, inputs, snapshots


@pytest.mark.parametrize("text, sent", [
    ("THI S1 3; THI S2 4", "THI S1 3; THI S2 4"),
    ("THI S1 3\nTHI S2 4", "THI S1 3; THI S2 4"),
    ("THI S1 3;\r\n\r\n  THI S2 4\n", "THI S1 3; THI S2 4"),
    ("THI S1 3 ! first gap\n! a note\nTHI S2 4", "THI S1 3; THI S2 4"),
    ("YAN 0 5 &\n10\nTHI S2 4", "YAN 0 5 10; THI S2 4"),
    ('TIT "a!b"\nTHI S2 4', 'TIT "a!b"; THI S2 4'),
])
def test_lines_are_joined_into_one_command(text, sent):
    # CODE V runs only the first line of a command text and ignores the rest.
    assert inputs.one_line(text) == (sent, None)


def test_a_line_break_inside_quotes_is_refused():
    line, problem = inputs.one_line('TIT "two\nlines"\nTHI S2 4')
    assert line is None and "quote" in problem


@pytest.mark.parametrize("run", ["command", "async_start"])
def test_every_line_reaches_codev(make_engine, run):
    eng, factory = make_engine()
    eng.start()
    r = getattr(eng, run)("WARN 1\nWARN 2")
    assert r["ok"] is True and r["command"] == "WARN 1; WARN 2" and factory.last.commands == ["WARN 1; WARN 2"]
    bad = getattr(eng, run)('TIT "a\nb"')
    assert bad["ok"] is False and "quote" in bad["error_detail"] and len(factory.last.commands) == 1


@pytest.mark.parametrize("expression, raw, value", [
    ("(TIT)", "2024", "2024"),
    ("(tit)", "1E5", "1E5"),
    ("(GLA S1)", "517642", "517642"),
    ("(THI S1)", "517642", 517642.0),
    ("(THI S1)*2", "8", 8.0),
    ("(SOMETHING)", "Infinity", "Infinity"),  # not a number JSON can carry
    ("(SOMETHING)", "nan", "nan"),
])
def test_text_items_stay_text(make_engine, expression, raw, value):
    eng, factory = make_engine()
    eng.start()
    factory.last.values[expression.upper()] = raw
    single = eng.evaluate(expression)["value"]
    many = eng.evaluate_many({"x": expression})["values"]["x"]
    ops = eng.with_ops(lambda o: {"x": o.eva(expression)})["x"]
    assert [single, many, ops] == [value] * 3 and type(single) is type(value)
    json.dumps(single, allow_nan=False)


def test_a_glass_code_is_confirmed(make_engine):
    eng, factory = make_engine()
    eng.start()
    fake = factory.last
    fake.outputs["GLA S1 517642"] = ""
    fake.values["(GLA S1)"] = "517642"
    r = edits.set_surface(eng, 1, None, None, "517642", None, False)
    assert r["applied"][0]["to"] == "517642_SCHOTT" and "error_detail" not in r


def test_snapshots_saved_with_the_old_number_form_still_match():
    old = {"title": "2024.0", "surfaces": [[1.0, 2.0, "517642.0"]]}
    new = {"title": "2024", "surfaces": [[1.0, 2.0, "517642"]]}
    assert snapshots._differences(old, new) == []
    assert snapshots._differences(old, {**new, "title": "2025"})
