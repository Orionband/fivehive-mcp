"""Lists that lost their bullets."""
from types import SimpleNamespace

import pytest

from fivehive_mcp.fhm import arrange
from fivehive_mcp.fhm.listing import items_after


def found(*texts):
    out = []
    for t in texts:
        kind = "heading" if t.startswith("#") else "para"
        t = t.lstrip("#")
        out.append(arrange.Line(SimpleNamespace(kind=kind, bullet=None), t))
    return out


SOIL = found(
    "Soil", "Healthy soil depends on three things:", "Organic matter that feeds microbes", "Pore space that holds water",
    "Minerals released from rock", "Farmers measure each of these every spring, because a field that is short of any one of them gives a poor harvest.",
    "Then the crop is chosen.")


@pytest.mark.parametrize("texts, count", [
    (["Copper", "Iron", "Zinc", "Each of these metals was known long before anyone understood why it conducts electricity so well."], 3),
    (["the river rises quickly in spring", "the banks erode where trees are cut", "Because of this, the town moved its bridge twice in the last century and now inspects it every single year."], 2),
    (["The first settlers arrived by boat and stayed for one winter before moving further inland along the valley.", "Trade"], 0),
    (["$@v=u+at$", "$@v=2+3(4)$", "$@v=14$"], 0),       # steps of a calculation
    ([], 0),
])
def test_items_end_where_the_lines_stop_being_alike(texts, count):
    assert items_after(texts) == count


def test_the_outline_marks_the_items_and_the_page_keeps_them():
    offer = arrange.suggest(SOIL, "article")
    assert offer == "list: 3-5"
    shown = arrange.outline(SOIL, "article").split("\n")
    assert [line.split()[0] for line in shown if "-? " in line] == ["3", "4", "5"]
    assert arrange.read("title: 1", SOIL, offer).bullets == [3, 4, 5]


@pytest.mark.parametrize("reply, kept", [
    ("text: 5", [3, 4]), ("h2: 5", [3, 4]), ("steps: 3-5", []), ("list: 6", [3, 4, 5, 6]), ("text: 3-5", []),
    ("q: 2 | 3-5 | A", []),          # the lines were choices
])
def test_what_the_reader_says_about_a_line_wins(reply, kept):
    assert arrange.read(reply, SOIL, "list: 3-5").bullets == kept


def test_labelled_lines_and_practice_are_not_lists():
    assert arrange.suggest(found("Pick one:", "(a) copper", "(b) iron", "(c) zinc"), "article") == ""
    assert arrange.suggest(found("Practice Questions:", "Copper", "Iron", "Zinc"), "article") == ""


@pytest.mark.parametrize("reply, levels", [
    ("h1: 1, 7\nh2: 2, 3, 5\nh3: 4", {1: 1, 2: 1, 3: 1, 4: 2, 5: 1, 7: 1}),      # everything under the introduction
    ("h1: 1, 2, 7\nh2: 3, 4, 5", {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 7: 1}),
    ("h2: 1, 2\nh3: 3\nh1: 5\nh2: 7", {1: 1, 2: 1, 3: 2, 5: 1, 7: 2}),
    ("h1: 1, 5\nh2: 2, 3, 6, 7", {1: 1, 2: 2, 3: 2, 5: 1, 6: 2, 7: 2}),
])
def test_an_introduction_does_not_hold_the_article(reply, levels):
    assert arrange.read(reply, SOIL).headings == levels


RUBRIC = ["The graph of f is shown.", "## Part (A)", "Find f(2).", "P1: Reads f(2)=3 from the graph.", "P2: Shows the point.",
          "Part (B)", "Find f(4).", "P1: Reads f(4)=1."]


def frq(*lines):
    from test_arrange import snapshot
    from fivehive_mcp.fhm.parse import parse_document
    from fivehive_mcp.fhm.predraft import build_predraft, layout_lines
    source = snapshot(*lines)
    text = build_predraft(source, "frq-set", title="T").text
    return [b for b in parse_document(text).blocks if b["t"] == "frq"], arrange.lost(text, layout_lines(source, "frq-set"), "frq-set")


def test_a_part_label_styled_as_a_heading_still_opens_its_part():
    (question,), lost = frq(*RUBRIC)
    assert [(p["label"], len(p["criteria"])) for p in question["parts"]] == [("A", 2), ("B", 1)] and not lost


def test_a_part_that_ran_into_the_text_above_it_is_noticed():
    assert frq(*(l for l in RUBRIC if "Part (A)" not in l))[1]


def test_answers_nobody_attached_mean_the_layout_is_lost():
    from fivehive_mcp.fhm.predraft import layout_lines
    from test_arrange import snapshot
    head = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n"
    page = head + "# Practice\n\nWhich metal floats?\n\nLithium\n\nLead\n\n\\Explanation:\n\nIt is light.\n\nWhich one rusts?\n\nIron\n\nGold\n\n\\Explanation:\n\nIt meets oxygen.\n"
    found = layout_lines(snapshot("Practice", "Which metal floats?"), "article")
    assert arrange.lost(page, found, "article") and not arrange.lost(page.replace("\\Explanation:", "Reasons vary."), found, "article")


def test_a_table_in_a_solution_stays_and_a_page_level_repair_never_touches_the_header():
    from fivehive_mcp import repairs
    from fivehive_mcp.fhm.predraft import build_predraft, layout_lines
    from test_arrange import snapshot
    source = snapshot("Slopes", "Where does f rise?", "Take the sign of its slope.", [["x", "1"], ["slope", "+"]], "It rises at 1.")
    text = build_predraft(source, "article", layout=arrange.read("title: 1\nwritten: 2 | 3-5", layout_lines(source, "article"))).text
    assert text.index("explanation:") < text.index("text{slope}") < text.index("It rises")
    whole = repairs.apply(text, [(repairs.Item(1, "lines", "a table is missing"), "| a |\n| --- |")])
    assert whole.startswith(text.rstrip()) and whole.endswith("| a |\n| --- |\n")


def test_a_series_of_headings_is_completed():
    tour = found("Trail", "#Stop A", "Oaks grow here.", "Stop B", "A spring rises.", "#Stop C", "The view opens.", "Stop D", "Stop at the gate.", "Question 1", "Stop E")
    assert set(arrange.read("h1: 1\nh2: 2, 6\ndrop: 11", tour).headings) == {1, 2, 4, 6, 8}
    assert arrange.read("h2: 2\nh1: 1", tour).headings == {1: 1, 2: 2}


def test_an_explanation_with_two_titles_hides_a_question():
    quiz = ["Practice Questions"]
    for asked, *rest in (["Which metal floats?", "Iron", "Lead", "Lithium", "Gold"], ["Which gas glows?", "Neon", "Radon", "Air", "Steam"], ["A long story about a car is told here. Was it fast?", "Yes, by the first theorem.", "Yes, by the second theorem.", "No, by the first theorem.", "No, by the second theorem."]):
        quiz += [asked, *rest, "Explanation:", "Think about it once more."]
    offer = arrange.suggest(found(*quiz), "article")
    assert [l.split(" | ")[1] for l in offer.split("\n")] == ["3-6", "10-13", "17-20"]
    plan = arrange.read("q 1: 2 | 3-6 | C | 7-8\nq 2: 9 | 10-13 | A | 14-22", found(*quiz))
    assert any("second title in line 21" in w for w in arrange.check(plan, found(*quiz), "article"))


def test_a_total_over_two_lines_and_the_total_of_the_question_are_compared():
    marks = found("Find a.", "a=1", "Horizontal shift", "Total for part A", "2 points", "Note: b may vary.", "Total for Question 1", "2 points")
    right = arrange.read("frq: part A 1 | 1 point 2 | 1 point 3-8", marks)
    wrong = arrange.read("frq: part A 1 | 1 point 2 | 1 point 3 | 1 point 4-8", marks)
    assert not any("adds up" in w for w in arrange.check(right, marks, "frq-set"))
    said = " ".join(arrange.check(wrong, marks, "frq-set"))
    assert "part A adds up to 3 points, but the source says 2" in said and "whole question adds up to 3" in said


def test_each_subpart_has_its_own_solution_entry():
    lines_ = found("A.", "i. Find f(1).", "ii. Explain why.", "i. f(1)=2", "ii. It is even.")
    merged = " ".join(arrange.check(arrange.read("frq: part A 1-3 | 1 point 4-5", lines_), lines_, "frq-set"))
    assert "part A asks more than one thing" in merged
    assert "more than one thing" not in " ".join(arrange.check(arrange.read("frq: part A 1-3 | 1 point 4 | 1 point 5", lines_), lines_, "frq-set"))
