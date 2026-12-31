"""What the source itself still says about its structure is used before anyone is asked."""
import pytest

from fivehive_mcp import repairs
from fivehive_mcp.docx_source import _unpacked
from fivehive_mcp.fhm import arrange
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.predraft import build_predraft, layout_lines
from test_arrange import snapshot


def items(source, spans):
    """Give the paragraphs in each (first, last, glyph) span the list settings Word keeps beside the text."""
    for count, (first, last, glyph) in enumerate(spans):
        for node in source["normalized"][first:last + 1]:
            node["bullet"] = {"listId": str(count), "nestingLevel": 0}
            node["listDefinition"] = {"startNumber": 1, "glyphType": glyph} if glyph else {"startNumber": 1, "glyphSymbol": "•"}
    return source


ARTICLE = ["# Tides", "The sea rises twice a day.", "# Causes", "Two bodies pull on it:", "The Moon", "The Sun",
           "# Practice Questions", "Which body pulls harder?", "Mars", "The Moon", "Venus", "The Sun",
           "Answer Explanation: It is the closest of them.",
           "Rank these by distance.", "Sun", "Moon", "Mars", "I > II > III", "II > I > III", "I > III > II", "III > I > II",
           "Answer Explanation: See the table above."]


def test_lettered_lists_are_choices_and_no_layout_is_asked_for():
    source = items(snapshot(*ARTICLE), [(4, 5, ""), (7, 7, "decimal"), (8, 11, "upperLetter"), (13, 13, "decimal"), (14, 16, "upperRoman"), (17, 20, "upperLetter")])
    found = layout_lines(source, "article")
    plan = arrange.own_layout(found, build_predraft(source, "article", title="T").text)
    page = parse_document(build_predraft(source, "article", title="T", layout=plan).text).blocks
    cards = [b for b in page if b["t"] == "question"]
    assert [(len(b["choices"]), b["choices"][0]["text"].strip("$@")) for b in cards] == [(4, "Mars"), (4, "I > II > III")]
    assert [v for _, v in cards[1]["stem"]] == ["Rank these by distance.", "I. Sun", "II. Moon", "III. Mars"]
    assert "Answer Explanation" not in cards[0]["explanation"][0][1]
    assert [b["text"] for b in page if b["t"] == "heading"] == ["Tides", "Causes", "Practice Questions"]


def test_without_its_own_marks_the_layout_is_still_asked_for():
    source = snapshot(*ARTICLE)
    assert arrange.own_layout(layout_lines(source, "article"), build_predraft(source, "article", title="T").text) is None


def test_problems_named_by_number_are_not_choices_and_keep_their_numbers():
    source = items(snapshot("# Practice Problems", "For Questions 7-9, factor the terms:", "ab+ac", "xy+xz", "mn+mp"), [(2, 4, "decimal")])
    text = build_predraft(source, "article", title="T").text
    assert "question mcq" not in text and "\n7. " in text and "\n9. " in text


SET = ["Directions: Choose one.", "1. Which floats?", "(A) Iron", "(B) Cork", "(C) Lead", "(D) Gold", "3. Which rusts?", "(A) Iron", "(B) Tin", "(C) Lead", "(D) Gold",
       "2. Which is liquid?", "(A) Iron", "(B) Tin", "(C) Mercury", "(D) Gold"]


def key(number, right, *reasons):
    return [["Q#", str(number)], ["Unit", f"{number}.4.A"]] + [[f"ANSWER {x}", ("Correct. " if x == right else "Incorrect. ") + why] for x, why in zip("ABCD", reasons)]


def test_a_key_of_its_own_is_matched_by_number_and_by_what_it_says():
    # The printed numbers 3 and 2 are swapped; the key follows the page.
    answers = snapshot(key(1, "B", "Iron sinks.", "Cork floats.", "Lead sinks.", "Gold sinks."),
                       key(2, "A", "Iron rusts in air.", "Tin never rusts.", "Lead never rusts.", "Gold never rusts."),
                       key(3, "C", "Iron is solid.", "Tin is solid.", "Mercury is liquid.", "Gold is solid."))
    assert arrange.is_key_only(layout_lines(answers, "mcq-set"))
    named = [{**n, "nodeId": f"key-{n['nodeId']}"} for n in answers["normalized"]]
    source = snapshot(*SET)
    joined = build_predraft({**source, "answerKey": True, "normalized": source["normalized"] + named}, "mcq-set", title="T")
    cards = [b for b in parse_document(joined.text).blocks if b["t"] == "question"]
    assert ["".join("ABCD"[i] for i, c in enumerate(b["choices"]) if c["correct"]) for b in cards] == ["B", "A", "C"]
    assert "ANSWER" not in joined.text and "Unit" not in joined.text and any("Out of order" in n for n in joined.notes)


def test_a_cover_page_does_not_become_part_of_the_first_question():
    text = build_predraft(snapshot("For the spring class.", "Time: 90 minutes", *SET), "mcq-set", title="T").text
    assert "spring class" not in text and "Choose one." in text


def test_tables_that_only_hold_questions_are_unpacked_with_what_they_contain():
    from xml.etree import ElementTree as E
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def node(tag, *children):
        out = E.Element(w + tag)
        out.extend(children)
        return out

    def said(text):
        run = E.Element(w + "t")
        run.text = text
        return node("p", node("r", run))
    data = node("tbl", node("tr", node("tc", said("Zinc")), node("tc", said("30"))))
    asked = node("tbl", node("tr", node("tc", data, said("1. Which?"), said("(A) a"), said("(B) b"), said("(C) c")), node("tc", said("2. Who?"))))
    assert _unpacked([data, asked])[:2] == [data, data] and len(_unpacked([data, asked])) == 7


@pytest.mark.parametrize("line, wanted", [("If @f'(c)=0 then @c is critical.", 2), ("Look at the graph of @f(x):", 1), ("Ask @mapleleaf about it.", 0)])
def test_an_at_sign_that_lost_its_dollar_opens_math(line, wanted):
    assert build_predraft(snapshot(line), "article", title="T").text.count("$@") == wanted


def test_a_title_cannot_be_refused():
    item = repairs.Item(0, "title", "the source has no title")
    assert repairs.judge(item, {"text": "?"})[0] is None and repairs.judge(item, {"text": "Ocean Tides"})[0] == "Ocean Tides"


def test_a_name_alone_at_the_top_is_the_author():
    text = build_predraft(snapshot("# mapleleaf", "# Introduction", "Trees grow."), "article", title="T").text
    assert "authors: mapleleaf" in text and "# mapleleaf" not in text


def test_a_line_named_for_dropping_leaves_the_range_it_is_in():
    found = layout_lines(snapshot("Find a.", "1 point", "Skill 1.C", "a = 1"), "frq-set")
    plan = arrange.read("frq: part A 1 | 1 point 2-4\ndrop: 3", found)
    assert plan.frqs == [[("A", [1]), (1.0, [2, 4])]] and arrange.check(plan, found, "frq-set") == []


QUIZ = ("---\ntype: article\ntitle: T\nauthors: A\n---\n\nCork floats because it is less dense than water.\n\nSoil is made of minerals and of humus.\n\n"
        "::: question mcq\ntopic:\nWhich material floats on water?\n- [ ] Lead\n- [ ] Cork\n- [ ] Iron\nexplanation:\n:::\n")


def test_an_unmarked_answer_is_shown_with_what_the_page_teaches():
    item = next(i for i in repairs.collect(QUIZ, [], False, []) if i.kind == "answer")
    assert "Cork floats because" in repairs.show(item, "1.1") and "humus" not in repairs.show(item, "1.1").split("/")[0]


def test_a_note_to_editors_is_asked_about_and_removed_on_yes():
    from fivehive_mcp.recheck import doubts
    page = QUIZ.replace("Soil is", "(make this a table, remove when porting) Soil is")
    doubt = doubts(page)[0]
    assert "note to whoever" in doubt.question and doubt.fixed == "Soil is made of minerals and of humus."
    assert not doubts(QUIZ)


def test_an_explanation_that_ends_on_a_choice_answers_the_question():
    solved = QUIZ.replace("explanation:\n", "explanation:\nCompare the densities.\n\nCork\n")
    item = next(i for i in repairs.collect(solved, [], False, []) if i.kind == "answer")
    assert item.evident == "B" and "- [x] Cork" in repairs.apply(solved, [(item, "B")])
    unsure = QUIZ.replace("explanation:\n", "explanation:\nCompare Cork and Iron.\n")
    assert next(i for i in repairs.collect(unsure, [], False, []) if i.kind == "answer").evident == ""


def test_a_placeholder_is_no_repair():
    item = repairs.Item(9, "formula", "a brace is missing", "$@\\dfrac}{a}{b$")
    assert "question mark" in repairs.judge(item, {"text": "$@\\dfrac{?}{a}$", "changed": "unknown"})[1]


def test_a_list_cut_out_of_a_deeper_one_starts_at_the_left():
    source = items(snapshot("Moving a graph", "It moves up.", "So does this."), [(1, 2, "decimal")])
    for node in source["normalized"][1:]:
        node["bullet"]["nestingLevel"] = 2
    assert "\n1. It moves up.\n" in build_predraft(source, "article", title="T").text


def test_a_ranking_is_one_expression():
    assert "$@I > II > III$" in build_predraft(snapshot("I > II > III"), "article", title="T").text


def test_what_several_questions_share_is_shown_with_each():
    page = QUIZ.replace("topic:\nWhich", "topic:\ncontent:\nA tank holds salt water.\nstem:\nWhich")
    assert "salt water" in next(i for i in repairs.collect(page, [], False, []) if i.kind == "answer").current


def test_a_title_line_above_arranged_questions_does_not_move_them():
    source = items(snapshot("AP Botany", "Topic 1.2 - Leaves", *ARTICLE), [(6, 7, ""), (9, 9, "decimal"), (10, 13, "upperLetter"), (15, 15, "decimal"), (16, 18, "upperRoman"), (19, 22, "upperLetter")])
    plan = arrange.own_layout(layout_lines(source, "article"), build_predraft(source, "article").text)
    page = parse_document(build_predraft(source, "article", title="Leaves", layout=plan).text)
    cards = [b for b in page.blocks if b["t"] == "question"]
    assert [b["stem"][0][1] for b in cards] == ["Which body pulls harder?", "Rank these by distance."] and page.blocks[0]["text"] == "Tides"
    assert "Venus" not in " ".join(b.get("text", "") for b in page.blocks if b["t"] == "para")


def test_an_answer_worked_out_is_read_again_and_can_be_corrected(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fivehive_mcp import batch
    config = SimpleNamespace(data_dir=tmp_path)
    draft = tmp_path / "draft.md"
    draft.write_text(QUIZ)
    (tmp_path / "source.txt").write_text(QUIZ)
    monkeypatch.setattr(batch.port, "resolve_job", lambda *_: (tmp_path, {"notes": []}))
    monkeypatch.setattr(batch.port, "check", lambda *_: {"_text": draft.read_text(), "_findings": [], "askUser": []})
    finish = lambda job: {"contentId": "c", "status": "staged", "editorUrl": "/c", "report": ""}
    numbers = batch.load(config)
    numbers.jobs["1"] = {"job": "j", "unnamed": False, "next": 1, "open": {}, "settled": [], "disclose": [], "saved": False}
    numbers.save()
    batch.advance(config, "1", "j", finish)
    assert "SAVED" in batch.repair(config, [{"id": "1.1", "answer": "A"}], finish) and "- [x] Lead" in draft.read_text()
    assert "Which material floats on water? -> Lead" in batch.read(config, 1)
    shown = batch.flag(config, [{"line": "1:12", "problem": "Cork floats"}], [])
    assert "[1.2] answer: Cork floats" in shown and "B. Cork" in shown
    batch.repair(config, [{"id": "1.2", "answer": "B"}], finish)
    assert "- [x] Cork" in draft.read_text() and "- [ ] Lead" in draft.read_text() and "->" not in batch.read(config, 1)


def test_emphasis_that_ends_inside_a_note_is_closed():
    from fivehive_mcp.recheck import doubts
    page = QUIZ.replace("Soil is made", "Use **soil (remove when porting)** Soil is made")
    assert doubts(page)[0].fixed.startswith("Use **soil** Soil is made")


def test_printed_awards_are_counted():
    lines_ = layout_lines(snapshot("Find a.", "1 point", "a = 1", "1 point", "It is even.", "Total for part A", "2 points"), "frq-set")
    merged = " ".join(arrange.check(arrange.read("frq: part A 1 | 1 point 2-7", lines_), lines_, "frq-set"))
    assert "part A has 1 points, but the source awards 2 there (lines 2, 4)" in merged
    assert arrange.check(arrange.read("frq: part A 1 | 1 point 3 | 1 point 5-7\ndrop: 2, 4", lines_), lines_, "frq-set") == []


def test_a_letter_that_became_a_file_mention_is_a_formula():
    source = snapshot("Here $@k=2$ and ")
    source["normalized"][0]["runs"] += [{"content": "@n", "style": {"link": {"url": "https://docs.google.com/document/d/abc"}}}, {"content": " is any integer.\n", "style": {}}]
    text = build_predraft(source, "article", title="T").text
    assert "docs.google" not in text and "$@n$ is any integer" in text


def test_the_parts_of_one_question_are_not_questions_of_their_own():
    found = layout_lines(snapshot("A. Find a.", "a = 1", "B.", "Find b.", "b = 2"), "frq-set")
    apart = " ".join(arrange.check(arrange.read("frq: part A 1 | 1 point 2\nfrq: part A 4 | 1 point 5\ndrop: 3", found), found, "frq-set"))
    assert "the source prints B there" in apart
    assert arrange.check(arrange.read("frq: part A 1 | 1 point 2 | part B 3-4 | 1 point 5", found), found, "frq-set") == []


def test_text_that_introduces_a_later_part_belongs_to_that_part():
    found = layout_lines(snapshot("A map is shown.", "A. Find a.", "a = 1", "B. A road is added.", "Find b.", "b = 2"), "frq-set")
    plan = arrange.read("frq: stimulus 1 | part A 2 | 1 point 3 | stimulus 4 | part B 5 | 1 point 6", found)
    assert plan.frqs == [[("stimulus", [1]), ("A", [2]), (1.0, [3]), ("B", [4, 5]), (1.0, [6])]] and arrange.check(plan, found, "frq-set") == []


def test_no_question_begins_with_part_b():
    found = layout_lines(snapshot("A. Find a.", "a = 1", "B. Find b.", "b = 2"), "frq-set")
    assert "begins with part B" in " ".join(arrange.check(arrange.read("frq: part A 1 | 1 point 2\nfrq: part B 3 | 1 point 4", found), found, "frq-set"))


def test_a_drawn_divider_is_not_a_line():
    assert [l.text for l in layout_lines(snapshot("Use the map.", "--------------------", "1. Where is it?"), "mcq-set")] == ["Use the map.", "1. Where is it?"]


def test_a_line_break_inside_a_list_item_does_not_start_another():
    lines_ = list(ARTICLE)
    lines_[4] = "The Moon\x0bIt is close."
    source = items(snapshot(*lines_), [(4, 5, "decimal"), (7, 7, "decimal"), (8, 11, "upperLetter"), (13, 13, "decimal"), (14, 16, "upperRoman"), (17, 20, "upperLetter")])
    plan = arrange.own_layout(layout_lines(source, "article"), build_predraft(source, "article", title="T").text)
    text = build_predraft(source, "article", title="T", layout=plan).text
    assert "1. The Moon It is close.\n2. The Sun" in text
