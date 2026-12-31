"""Question structure that authors express without labels."""
from fivehive_mcp.fhm.mathconv import convert_prose
from fivehive_mcp.fhm.predraft import build_predraft
from fivehive_mcp.fhm.syntax import heading_text


def para(text, ordered=False, heading=None, bold=False):
    return {"kind": "paragraph", "nodeId": text, "style": {"namedStyleType": heading or "NORMAL_TEXT"},
            "runs": [{"content": text + "\n", "style": {"bold": True} if bold else {}}],
            **({"bullet": {"listId": "l", "nestingLevel": 0}, "listDefinition": {"glyphType": "decimal"}} if ordered else {})}


def draft(nodes, kind="article", document="d"):
    return build_predraft({"documentId": document, "title": "T", "normalized": nodes, "assets": []}, content_type=kind).text


def test_the_only_bold_choice_is_the_key():
    text = draft([para("Practice Problems", heading="HEADING_1"), para("Which gas is noble?"),
                  para("Oxygen", True), para("Neon", True, bold=True), para("Chlorine", True), para("Explanation:"), para("Its shell is full.")])
    assert "- [ ] Oxygen\n- [x] Neon\n- [ ] Chlorine\nexplanation:\nIts shell is full." in text


def test_an_unmarked_question_is_a_card_without_an_invented_key():
    text = draft([para("Practice Problems", heading="HEADING_1"), para("Which gas is noble?"),
                  para("Oxygen", True), para("Neon", True), para("Explanation: Its shell is full.")])
    assert "::: question mcq" in text and "[x]" not in text


def test_key_in_the_middle_of_a_set_covers_the_questions_above_it():
    text = draft([para("1. First?"), para("A. red"), para("B. blue"), para("2. Second?"), para("A. red"), para("B. blue"), para("Answers"),
                  para("1. A is correct because it fits."), para("B is incorrect because it does not."),
                  para("2. A is incorrect because of size."), para("B is correct because of charge."),
                  para("Next part", heading="HEADING_1"), para("3. Third?"), para("A. red"), para("B. blue"), para("Answer: A")], "mcq-set")
    assert text.count("::: question mcq") == 3
    assert [line for line in text.split("\n") if line.startswith("- [x]")] == ["- [x] red", "- [x] blue", "- [x] red"]


def test_a_set_is_named_by_its_opening_heading():
    text = draft([para("Kinematics Quiz", heading="HEADING_1"), para("1. First?"), para("A. x"), para("B. y"), para("Answer: A")], "mcq-set", "docx:1")
    assert "title: Kinematics Quiz" in text and text.count("Kinematics Quiz") == 1


def test_expressions_are_kept_whole():
    assert convert_prose("on [0, (1)/(2)] and (-∞, 3)") == r"on $@[0, \dfrac{1}{2}]$ and $@(-\infty, 3)$"
    assert convert_prose("Cell B at 0.1 M") == r"Cell B at $@\qty{0.1}{M}$"
    assert convert_prose("near 50 N/m") == r"near $@\qty{50}{N/m}$"
    assert convert_prose("int x = 7; x %= 4; print(x);") == "`int x = 7; x %= 4; print(x);`"


def test_headings_use_unicode_instead_of_latex():
    assert heading_text(r"## When $@f'\left(x\right)\geq x^{2}$") == "## When f'(x)≥x²"


def test_typed_brackets_and_tags_survive_conversion_and_a_second_pass():
    from fivehive_mcp.fhm.autofix import autofix_text
    text = convert_prose("equal: [HA] = 2, see [note]")
    assert text.startswith(r"equal: \[HA] =") and autofix_text(text)[0] == text
    assert convert_prose(r"by $K<sub>c</sub> = \frac{1}{2}$ here") == r"by $@K_{c} = \frac{1}{2}$ here"


def test_bold_that_gives_the_answer_away_is_not_shown():
    nodes = [para("1. Which lasts longer?"), para("A. The first"), para("B. The second", bold=True), para("Answer: B")]
    assert "- [ ] The first\n- [x] The second\n" in draft(nodes, "mcq-set")
