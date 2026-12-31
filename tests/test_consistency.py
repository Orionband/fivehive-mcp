"""The same thing is written the same way throughout a document."""
from fivehive_mcp.fhm.mathconv import SUB_C, SUB_O, convert_prose
from fivehive_mcp.fhm.parse import compile_document
from fivehive_mcp.fhm.predraft import build_predraft, without_repeated_title


def para(text, ordered=False, heading=None, bold=False, underline=False):
    return {"kind": "paragraph", "nodeId": text[:20], "style": {"namedStyleType": heading or "NORMAL_TEXT"},
            "runs": [{"content": text + "\n", "style": {"bold": bold, "underline": underline}}],
            **({"bullet": {"listId": "l", "nestingLevel": 0}, "listDefinition": {"glyphType": "decimal"}} if ordered else {})}


def image(name):
    return {"kind": "paragraph", "nodeId": name, "style": {"namedStyleType": "NORMAL_TEXT"}, "runs": [{"kind": "image", "assetId": name}]}


def draft(nodes, title="T"):
    assets = [{"assetId": n["nodeId"], "nodeId": n["nodeId"]} for n in nodes if n["runs"][0].get("kind") == "image"]
    return build_predraft({"documentId": "d", "title": title, "normalized": nodes, "assets": assets}).text.split("---\n", 2)[2].strip()


def test_main_sections_always_use_the_top_level():
    assert draft([para("Introduction:", bold=True, underline=True), para("Hello there."), para("What are cells?", bold=True), para("Small.")]) \
        == "# Introduction\n\nHello there.\n\n# What are cells?\n\nSmall."


def test_question_labels_do_not_become_headings():
    assert "#" not in draft([para("Note:", bold=True), para("Read this."), para("Part A:", bold=True), para("Do that.")])


def test_opening_line_that_repeats_the_title_is_dropped():
    assert without_repeated_title("---\ntitle: x\n---\n\n*Cells and Life*\n\nBody.\n", "Cells and Life") == "---\ntitle: x\n---\n\nBody.\n"
    assert "Other" in without_repeated_title("---\ntitle: x\n---\n\nOther\n\nBody.\n", "Cells and Life")


def test_a_sentence_broken_by_a_paragraph_mark_is_whole_again():
    assert draft([para("The membranes hold two systems that are used in"), para("photosynthesis every day.")]) == "The membranes hold two systems that are used in photosynthesis every day."
    assert draft([para("The first ends here."), para("photosynthesis starts another.")]).count("\n\n") == 1


def test_credits_become_captions_whichever_side_the_author_put_them():
    above = draft([para("Made using a tool"), image("a"), para("Text one."), image("b"), para("Made using a tool"), image("c"), para("End.")])
    assert above == "[image 1]\ncaption: Made using a tool\n\nText one.\n\n[image 2]\n\n[image 3]\ncaption: Made using a tool\n\nEnd."
    below = draft([image("a"), para("Made using a tool"), para("Text."), image("b"), para("Made using a tool")])
    assert below.count("caption: Made using a tool") == 2


def test_a_question_without_a_question_mark_is_its_own_card():
    nodes = [para("Practice Problems", heading="HEADING_1")]
    for stem in ("Which is larger?", "Did it speed? Assume the road is flat."):
        nodes += [para(stem), para("one", True), para("two", True, bold=True), para("three", True), para("Explanation:"), para("Because it is.")]
    text = draft(nodes)
    assert text.count("::: question mcq") == 2 and text.count("- [x] two") == 2


def test_ordered_lists_carry_the_number_style_the_website_needs():
    _, result = compile_document("---\ntype: article\ntitle: T\n---\n\n1. one\n2. two\n\n- dot\n")
    ordered, bullets = result.content["blocks"]
    assert ordered["data"]["meta"] == {"counterType": "numeric"} and bullets["data"]["meta"] == {}


def test_notation_is_uniform():
    assert convert_prose(f"6H{SUB_O}2{SUB_C}O") == r"$@\ce{6H2O}$"
    assert convert_prose("to reach max reaction rate") == "to reach max reaction rate"
    assert convert_prose(r"$4.10*10^{-4}$") == r"$@4.10\times 10^{-4}$"
    assert convert_prose("$f\u2019(x)$") == "$@f'(x)$"
    assert "related to 3.1," in draft([para("Topic 3.1 covers cells. Closely related to 3.1, this one is short.")])


def test_explanations_run_together_are_split_by_choice():
    text = build_predraft({"documentId": "d", "title": "T", "assets": [], "normalized": [
        para("1. Which?"), para("A. x1"), para("B. x2"), para("C. x3"), para("Answer: C"),
        para("Explanation: (C) is the correct answer. (A) is incorrect. (A) is wrong because of size. Choice (B) is incorrect as well.")]}, content_type="mcq-set").text
    assert "\nC is the correct answer.\n\nA is incorrect. (A) is wrong because of size.\n\nB is incorrect as well.\n:::" in text


def test_a_list_of_choice_letters_is_plain_text():
    assert convert_prose("Choices A, B, and D fail") == "Choices A, B, and D fail"
    assert convert_prose("Answers B and C use it") == "Answers B and C use it"
    assert convert_prose("Identify which inhibitor (A or B) wins") == "Identify which inhibitor (A or B) wins"
    assert convert_prose("The segments join A and B") == "The segments join $@A$ and $@B$"


def test_minutes_after_a_unit_are_not_a_function():
    from fivehive_mcp.fhm.autofix import fix_math
    assert fix_math(r"=125\text{meters}/\min")[0] == r"=125\text{ meters/min}"
    assert fix_math(r"1/\min\left(a,b\right)")[0] == r"1/\min\left(a,b\right)"


def test_an_opening_line_used_as_the_title_is_not_reported_missing():
    from fivehive_mcp.fhm.lint import align
    from fivehive_mcp.fhm.parse import parse_document
    page = "---\ntype: article\ntitle: {}\n---\n\n{}Plants make sugar.\n"
    source = parse_document(page.format("", "Green Leaves\n\n"))
    assert align(parse_document(page.format("Green Leaves", "")), source) == []
    assert align(parse_document(page.format("Other", "")), source) != []


def question_set(*nodes):
    return build_predraft({"documentId": "d", "title": "T", "assets": [], "normalized": list(nodes)}, content_type="mcq-set").text


def test_a_choice_explained_mid_paragraph_gets_its_own():
    text = question_set(para("1. Which?"), para("A. one"), para("B. two"), para("C. three"), para("D. four"), para("Answer: C"),
        para("Explanation: (C) is the correct answer. (A) is wrong here. (B) is wrong too, unlike (C). The process shown by (D) loses order. That rules out (D)."))
    assert "\nB is wrong too, unlike (C).\n\nThe process shown by (D) loses order. That rules out (D).\n:::" in text


def test_figure_labels_used_as_choices_are_plain_letters():
    text = question_set(para("1. Which picture shows it?"), {**image("x")}, para("2. Which?"), para("A. one"), para("B. two"), para("C. three"), para("D. four"),
        para("Answers"), para("1. (C) is the correct answer. (A) is wrong. (B) is wrong. (D) is wrong."), para("2. (A) is the correct answer. (B) is wrong."))
    assert "- [ ] A\n- [ ] B\n- [x] C\n- [ ] D" in text


def test_subject_label_is_not_part_of_a_question_however_it_is_styled():
    for heading in (None, "HEADING_2"):
        assert "AP Chemistry" not in question_set(para("AP Chemistry", heading=heading), para("1. Which?"), para("A. one"), para("B. two"), para("Answer: A"))


def test_unit_names_are_upright_wherever_they_appear():
    from fivehive_mcp.fhm.autofix import autofix_text
    fixed = lambda text: autofix_text(convert_prose(text))[0]
    assert fixed("is 0.0831 (L · bars)/(mol · K) here") == r"is $@\qty{0.0831}{\dfrac{\text{L}\cdot\text{bars}}{\text{mol}\cdot\text{K}}}$ here"
    assert fixed("is 8.314 J/(mol · K) here") == r"is $@\qty{8.314}{\text{J}/\left(\text{mol}\cdot\text{K}\right)}$ here"
    assert fixed("at 27°C when") == r"at $@27^{\circ}\text{C}$ when"
