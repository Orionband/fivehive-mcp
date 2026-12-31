"""Documents whose headings, bullets and labels are gone: outline, suggestion, checks, assembly."""
import pytest

from fivehive_mcp.fhm import arrange
from fivehive_mcp.fhm.mathconv import convert_prose
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.predraft import build_predraft, layout_lines


def snapshot(*items):
    nodes, assets = [], []
    for n, item in enumerate(items):
        if isinstance(item, list):
            nodes.append({"nodeId": f"n{n}", "kind": "table", "rows": [[{"paragraphs": [[{"content": c, "style": {}}]]} for c in row] for row in item]})
        elif item.startswith("[img]"):
            nodes.append({"nodeId": f"n{n}", "kind": "paragraph", "style": {"namedStyleType": "NORMAL_TEXT"}, "runs": [{"kind": "image", "assetId": f"a{n}"}]})
            assets.append({"assetId": f"a{n}", "nodeId": f"n{n}"})
        else:
            style = "NORMAL_TEXT"
            if item.startswith("#"):
                style, item = f"HEADING_{item.index(' ')}", item.split(" ", 1)[1]
            nodes.append({"nodeId": f"n{n}", "kind": "paragraph", "style": {"namedStyleType": style}, "runs": [{"content": item + "\n", "style": {}}]})
    return {"documentId": "docx:x", "normalized": nodes, "assets": assets}


def build(source, kind, reply, suggested=False):
    found = layout_lines(source, kind)
    plan = arrange.read(reply, found, arrange.suggest(found, kind) if suggested else "")
    assert arrange.check(plan, found, kind) == []
    return build_predraft(source, kind, layout=plan).text


SET = ["Oceans Quiz", "Which current is warm?", "Gulf Stream", "Labrador", "Humboldt", "Benguela",
       "What drives tides?", "Wind", "The Moon", "Salt", "Rain",
       "Name the deepest trench?", "Java", "Tonga", "Mariana", "Kuril", "KEY"]
KEY = [[["1.", "Explanations"], ["Answer A is correct", "It leaves the tropics."], ["Answer B is incorrect", "It is cold."], ["Answer C is incorrect", "It is cold."], ["Answer D is incorrect", "Cold too."]],
       [["2.", "Explanations"], ["Answer A is incorrect", "No."], ["Answer B is correct", "Its pull does."], ["Answer C is incorrect", "No."], ["Answer D is incorrect", "No."]],
       [["3.", "Explanations"], ["Answer A is incorrect", "No."], ["Answer B is incorrect", "No."], ["Answer C is correct", "11 km."], ["Answer D is incorrect", "No."]]]


def test_a_set_without_labels_is_suggested_whole_and_keyed():
    text = build(snapshot(*SET, *KEY), "mcq-set", "title: 1", suggested=True)
    questions = [b for b in parse_document(text).blocks if b["t"] == "question"]
    assert ["".join("ABCD"[i] for i, c in enumerate(q["choices"]) if c["correct"]) for q in questions] == ["A", "B", "C"]
    assert [len(q["choices"]) for q in questions] == [4, 4, 4]
    assert "title: Oceans Quiz" in text and "B is correct. Its pull does." in text and "Explanations" not in text


def test_a_corrected_entry_replaces_the_suggested_one():
    found = layout_lines(snapshot(*SET, *KEY), "mcq-set")
    plan = arrange.read("q 2: 7 | 8-10 | B", found, arrange.suggest(found, "mcq-set"))
    assert [q.number for q in plan.questions if len(q.choices) == 3] == [2] and len(plan.questions) == 3


@pytest.mark.parametrize("reply, reason", [
    ("q: 2 | 3-6 | C\nq: 7 | 8-11 | B\nq: 12 | 13-16 | C", "the source says A is correct, not C"),
    ("q: 2 | 3-6 | A\nq: 7 | 8-11 | B", "have no place"),
    ("q: 2 | 3-6 | A\nq: 6-7 | 8-11 | B\nq: 12 | 13-16 | C", "used more than once"),
])
def test_a_layout_that_contradicts_the_text_is_refused(reply, reason):
    found = layout_lines(snapshot(*SET, *KEY), "mcq-set")
    assert any(reason in problem for problem in arrange.check(arrange.read("title: 1\n" + reply, found), found, "mcq-set"))


def test_unreadable_entries_are_named():
    found = layout_lines(snapshot(*SET), "mcq-set")
    with pytest.raises(arrange.LayoutError, match="there are no lines 90"):
        arrange.read("h2: 90", found)
    with pytest.raises(arrange.LayoutError, match="does not begin with"):
        arrange.read("chapter: 3", found)


def test_choices_out_of_order_are_noticed():
    found = layout_lines(snapshot("Which?", "A. one", "C. three", "B. two", "D. four"), "article")
    assert any("labelled ACBD" in p for p in arrange.check(arrange.read("q: 1 | 2-5 | A", found), found, "article"))


def test_picture_questions_need_the_picture_to_be_read():
    source = snapshot("[img]", "[img]", *KEY[:2])
    found = layout_lines(source, "mcq-set")
    with pytest.raises(arrange.LayoutError, match="picture sheet"):
        arrange.read("q 1: 1 | A-D | ?", found)
    # The pictures stand in reverse order; the printed number decides.
    text = build(source, "mcq-set", "q 2: 1 | A-D | ? | What drives tides\nq 1: 2 | A-D | ? | Which current is")
    assert text.index("[image 2]") < text.index("[image 1]")
    assert text.count("- [x] A") == 1 and text.count("- [x] B") == 1


def test_free_response_parts_and_points():
    source = snapshot("Kite FRQ", "1. A kite climbs.", "[img]", "Credits: Mei Li", "A.", "i. How high?", "It reads 40 m", "1 point for the height", "B. How fast?", "Two each second", "1 point for the rate")
    text = build(source, "frq-set", "title: 1\nfrq: stimulus 2-3 | part A 5-6 | 1 point 7-8 | part B 9 | 1 point 10-11")
    frq = next(b for b in parse_document(text).blocks if b["t"] == "frq")
    assert [p["label"] for p in frq["parts"]] == ["A", "B"] and [len(p["criteria"]) for p in frq["parts"]] == [1, 1]
    assert frq["stimulus"][0][1] == "A kite climbs." and "Credits: Mei Li" in text      # a credit goes where its picture goes
    assert "part A: i. How high?" in text and "part B: How fast?" in text


def test_article_headings_lists_and_dropped_labels():
    source = snapshot("4.2 Glaciers", "# by Ana Ruiz; reviewed by Tom", "Forms", "Glaciers come as:", "Valley glaciers", "# Ice caps", "Motion", "They creep downhill all year.")
    text = build(source, "article", "title: 1\nauthors: 2\nh1: 3, 7\nlist: 5-6")
    assert "title: Glaciers" in text and "authors: Ana Ruiz\n" in text
    assert "# Forms" in text and "# Motion" in text and "- Valley glaciers\n- Ice caps" in text and "4.2" not in text


def test_question_with_its_explanation_under_it_is_suggested():
    source = snapshot("Intro text here.", "Practice Questions", "Which is a metal?", "Iron", "Sulfur", "Neon", "Iodine", "Answer (A): Iron conducts.", "Why does it rust?",
                      "Heat", "Oxygen", "Sound", "Light", "Answer (B): It oxidises. Heat alone does nothing.")
    assert arrange.suggest(layout_lines(source, "article"), "article") == "q 1: 3 | 4-7 | A | 8\nq 2: 9 | 10-13 | B | 14"


def test_key_that_restarts_is_left_to_the_reader():
    part = ["1. Hot?", "A. x", "B. y", "Answers", "1. A is correct because x.", "2. B is correct because y."]
    assert arrange.keyed(layout_lines(snapshot(*part, *part), "mcq-set")) == {}


def test_tabbed_paragraphs_become_a_table_only_when_regular():
    table = layout_lines(snapshot("t", "\t1", "\t2", "h", "\t5", "\t9"), "article")
    assert len(table) == 1 and table[0].record.kind == "table"
    label = layout_lines(snapshot("Step 1", "\tWrite the equation down and check that every term has the same unit", "Step 2", "\tSolve"), "article")
    assert len(label) == 4


@pytest.mark.parametrize("damaged, repaired", [
    ("where k$ is a constant", "where $@k$ is a constant"),
    ("There are 3 $different kinds", "There are $@3$ different kinds"),
    ("tickets cost $12 or 9 euros ($)", None),
    (r"iodine (\ce{I}$) and more", r"iodine ($@\ce{I}$) and more"),
    (r"$@begin{array}{c|c} 1 & 2 \\ \hline 3 & 4 \end{array}$", r"$@\begin{array}{c|c} 1 & 2 \\ \hline 3 & 4 \end{array}$"),
    (r"beginarray|c|c| hline a & 2 \\ hline 3 & 4 \\ hline endarray", r"$@\begin{array}{|c|c|} \hline a & 2 \\ \hline 3 & 4 \\ \hline \end{array}$"),
    ("B) First it falls", "B) First it falls"),
    ("the constants a and b in it", "the constants $@a$ and $@b$ in it"),
    ("your answer to part B(ii) here", "your answer to part B(ii) here"),
    (r"a $@\$80$@ fee", "a $80 fee"),
])
def test_notation_settled_without_asking(damaged, repaired):
    result = convert_prose(damaged)
    assert result == repaired if repaired else "$12 or" in result and "($)" in result


def test_choices_that_are_pictures_with_labels_on_their_own_line():
    source = snapshot("Pick the leaf?", "A.)", "[img]", "B.)", "[img]", "C.)", "Neither", "Answers", "B is correct. It is green.")
    text = build(source, "article", "q: 1 | 2-7 | B | 9\ndrop: 8")
    assert "- [ ]\n  [image 1]\n- [x]\n  [image 2]\n- [ ] Neither" in text
    text = build(snapshot("Pick the leaf?", "[img]", "[img]", "[img]", "A is correct. Yes."), "article", "q: 1 | 2-4 | A | 5")
    assert text.count("[image") == 3


def test_verdict_on_the_line_after_its_letter():
    source = snapshot("Which way?", "Up", "Down", "Left", "Answer Key", "1.", "A.", "Incorrect. It sinks.", "B.", "Correct. It falls.", "C.", "Incorrect. No.",
                      "2.", "A.", "Correct. Yes.", "B.", "Incorrect. No.")
    found = layout_lines(source, "article")
    assert [(o, said) for _, o, said in arrange._owners(found, arrange.keyed(found)[1])] == [("A", False), ("B", True), ("C", False)]


def test_brackets_of_the_sentence_stay_outside_its_formulas():
    assert convert_prose(r"acids ($@\ce{HF}$, and $@\ce{HCl})$ here") == r"acids ($@\ce{HF}$, and $@\ce{HCl}$) here"
    assert convert_prose(r"in the range ($@[0,2\pi)$ or so)") == r"in the range ($@[0,2\pi)$ or so)"


def test_solutions_may_not_stand_in_what_students_are_asked():
    source = snapshot("A pond fills.", "A.", "i. How deep?", "It is 3 m", "1 point for the depth", "ii. How wide?", "It is 9 m", "1 point for the width")
    found = layout_lines(source, "frq-set")
    shown = arrange.check(arrange.read("frq: stimulus 1 | part A 2-4, 6-7 | 1 point 5 | 1 point 8", found), found, "frq-set")
    assert any("lines 5, 8 only award points" in p for p in shown)
    assert arrange.check(arrange.read("frq: stimulus 1 | part A 2-3, 6 | 1 point 4-5 | 1 point 7-8", found), found, "frq-set") == []


def test_each_free_response_question_has_its_own_entry():
    found = layout_lines(snapshot("One.", "A. x?", "Two.", "A. y?"), "frq-set")
    assert any("more than one question" in p for p in arrange.check(arrange.read("frq: stimulus 1 | part A 2 | stimulus 3 | part A 4", found), found, "frq-set"))


def test_intervals_stay_whole():
    assert convert_prose(r"Domain: (2, \infty), Range: (-6, \infty)") == r"Domain: $@(2, \infty)$, Range: $@(-6, \infty)$"
    assert convert_prose(r"the domain, which is (-2, 8)$ and") == r"the domain, which is $@(-2, 8)$ and"


def test_written_practice_question_becomes_a_card_with_its_solution():
    text = build(snapshot("Practice", "Find the slope of the ramp.", "Solutions", "1.", "Rise over run gives 2."), "article", "h1: 1\nwritten: 2 | 5\ndrop: 3")
    card = next(b for b in parse_document(text).blocks if b["t"] == "question")
    assert card["kind"] == "frq" and "Rise over run" in " ".join(v for _, v in card["explanation"]) and text.count("Find the slope") == 1


def test_a_set_that_lost_questions_is_noticed_by_its_own_numbering():
    items = [x for n in range(1, 6) for x in (f"{n}.) Question {n}?", "A.) a", "B.) b", "Correct answer: A")]
    found = layout_lines(snapshot(*items), "mcq-set")
    assert arrange.numbered_questions(found) == 5
    four = "\n".join(f"q {n}: {4 * n - 3} | {4 * n - 2}-{4 * n - 1} | A | {4 * n}" for n in range(1, 5))
    assert any("counts 5 questions, but the layout has 4" in p for p in arrange.check(arrange.read(four, found), found, "mcq-set"))


def test_a_written_question_with_choices_in_its_figure_needs_no_picture_sheet():
    found = layout_lines(snapshot("Which diagram shows it?", "[img]", "A is correct. Yes."), "article")
    assert arrange.check(arrange.read("q: 1-2 | A-D | A | 3", found), found, "article") == []


def test_the_title_of_a_key_is_no_answer_choice():
    titled = SET[:-1] + ["Reasons for each answer:"]
    offer = arrange.suggest(layout_lines(snapshot(*titled, *KEY), "mcq-set"), "mcq-set")
    assert offer.split("\n")[-1].startswith("q 3: 12 | 13-16 | C")
