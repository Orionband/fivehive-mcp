"""Replies are used only when they render and say what the source said."""
from types import SimpleNamespace

import pytest

from fivehive_mcp import batch, port, repairs
from fivehive_mcp.repairs import Item


@pytest.fixture(autouse=True)
def renderer(monkeypatch):
    monkeypatch.setattr(repairs, "render_errors", lambda formulas: {})


def formula(current):
    return Item(1, "formula", "broken", current)


def test_notation_may_change_but_content_may_not():
    item = formula(r"$@K=\dfrac{a+1}{b^2 = 7$")
    assert repairs.judge(item, {"text": r"$@K=\dfrac{a+1}{b^2} = 7$"})[0] == r"$@K=\dfrac{a+1}{b^2} = 7$"
    value, why = repairs.judge(item, {"text": r"$@K=\dfrac{a+1}{b^2} = 8$"})
    assert value is None and '"7" became "8"' in why
    assert repairs.judge(item, {"text": r"$@K=\dfrac{a-1}{b^2} = 7$"})[0] is None
    assert repairs.judge(item, {"text": r"$@K=\dfrac{a+1}{b^2} = 8$", "changed": "7 was a damaged 8"})[0]


def test_still_broken_replies_are_refused():
    value, why = repairs.judge(formula(r"$@\dfrac{a}{b$"), {"text": r"$@\dfrac{a}{b$"})
    assert value is None and "brace" in why


def test_answers_are_letters_of_existing_choices():
    item = Item(1, "answer", "", "Which?", 3, 4, choices=["x", "y"])
    assert repairs.judge(item, {"answer": "b"})[0] == "B"
    assert repairs.judge(item, {"answer": "C"})[0] is None


def test_equivalent_typesetting_is_the_same_content():
    assert not repairs.content_change(r"$@a\rightarrow b$", r"$@a \to b$")
    assert not repairs.content_change("(1)/(2)π", r"\left(\dfrac{1}{2}\right)\pi")
    assert repairs.content_change("$@x=-2$", "$@x=2$")
    assert repairs.content_change("$@(29,1)$", r"$@(\sqrt{29},1)$")
    assert not repairs.content_change("√(74)", r"$@\sqrt{74}$")


def test_queue_round_trip(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    broken = r"So $@K=\dfrac{a+1}{b^2 = 7$ holds."
    snapshot = {"documentId": "d", "title": "Lesson", "tabs": [{"tabId": "t", "title": "Lesson"}], "assets": [], "normalized": [
        {"kind": "paragraph", "nodeId": "1", "style": {"namedStyleType": "NORMAL_TEXT"}, "runs": [{"content": broken + "\n", "style": {}}]}]}
    job = port.start(config, snapshot=snapshot, content_type="article", destination={"subjectSlug": "s", "unitId": "u"})["job"]
    finished = []

    def finish(job_id):
        finished.append(job_id)
        return {"contentId": "c1", "status": "staged", "editorUrl": "http://x/admin/c1", "report": ""}
    name = batch.open_batch(config).add(job, False)
    assert "[1.1] formula" in batch.advance(config, name, job, finish) and not finished
    again = batch.repair(config, [{"id": "1.1", "text": r"$@K=\dfrac{a+1}{b^2} = 9$"}], finish)
    assert "[1.2]" in again and '"7" became "9"' in again and not finished
    assert "SAVED" in batch.repair(config, [{"id": "1.2", "text": r"$@K=\dfrac{a+1}{b^2} = 7$"}], finish)
    assert finished == [job]
    assert r"$@K=\dfrac{a+1}{b^2} = 7$ holds." in (port.job_root(config, job) / "draft.md").read_text(encoding="utf-8")
    assert "not an open repair" in batch.repair(config, [{"id": "1.2", "text": "x"}], finish)


def test_only_real_cut_offs_are_reported():
    head = "---\ntype: article\ntitle: T\n---\n\n"
    assert batch.unfinished(head + "A student wishes to prepare a buffer with a\n\nThen more follows here.\n")
    assert not batch.unfinished(head + "The average rate of change of position is\n\n$@x=2$\n")
    assert not batch.unfinished(head + "::: question mcq\nThe potential of the battery is closest to\n- [x] one\n- [ ] two\n:::\n")


def test_emphasis_survives_a_repair():
    item = Item(1, "text", "", r"**Step 1:** find $@x$ now")
    assert repairs.judge(item, {"text": r"Step 1: find $@x$ now"})[0] is None
    assert repairs.judge(item, {"text": r"**Step 1:** find $@x$ now"})[0]


def test_brackets_must_pair_but_intervals_may_mix():
    assert repairs.formula_problem(r"\left(0.6-2x\right]^2")
    assert repairs.formula_problem(r"\ce{NH3}]_i=0.01")
    for fine in [r"\left[0,5\right)", r"f(g(x))", r"\sqrt[3]{x}", r"[\ce{Ag(NH3)2]+}]", r"\left[-2, 10\right)"]:
        assert not repairs.formula_problem(fine), fine


def test_a_refused_change_to_a_flagged_line_is_reported(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    snapshot = {"documentId": "d", "title": "Lesson", "tabs": [{"tabId": "t", "title": "Lesson"}], "assets": [], "normalized": [
        {"kind": "paragraph", "nodeId": "1", "style": {"namedStyleType": "NORMAL_TEXT"}, "runs": [{"content": "The value is 5 now.\n", "style": {}}]}]}
    job = port.start(config, snapshot=snapshot, content_type="article", destination={"subjectSlug": "s", "unitId": "u"})["job"]
    finish = lambda job_id: {"contentId": "c1", "status": "staged", "editorUrl": "", "report": ""}
    name = batch.open_batch(config).add(job, False)
    batch.advance(config, name, job, finish)
    line = next(n for n, l in enumerate((port.job_root(config, job) / "draft.md").read_text().split("\n"), 1) if "value is" in l)
    assert "[1.1]" in batch.flag(config, [{"line": f"1:{line}", "problem": "looks off"}], [])
    assert "NOT CHANGED" in batch.repair(config, [{"id": "1.1", "text": "The value is $@6$ now."}], finish)


def test_a_damaged_command_that_still_renders_is_caught():
    assert repairs.formula_problem(r"\c{O2}") and not repairs.formula_problem(r"\ce{O2}") and not repairs.formula_problem(r"\vec{ab}")


def test_formulas_cannot_be_replaced_by_the_notation_of_the_read():
    item = Item(1, "text", "", r"so $@x=\dfrac{1}{2}$ here")
    assert repairs.judge(item, {"text": "so ‹x=1/2› here"})[0] is None
    assert repairs.judge(item, {"text": "so x=1/2 here"})[0] is None
    words = Item(1, "text", "", r"so $@x=2 when$ it stops")
    assert repairs.judge(words, {"text": r"so $@x=2$ when it stops"})[0]
