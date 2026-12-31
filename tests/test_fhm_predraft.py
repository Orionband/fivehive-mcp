"""Synthetic Google Docs snapshots converted to FiveHive Markdown."""

from fivehive_mcp.fhm.parse import compile_document
from fivehive_mcp.fhm.predraft import build_predraft


def image_url(number: int) -> str:
    return f"https://example.test/img{number}.png"


def run(content, **style):
    return {"content": content, "style": style}


def paragraph(content, style="NORMAL_TEXT", node_id="n", runs=None):
    if runs is None:
        text = content if content.endswith("\n") else content + "\n"
        runs = [run(text)]
    return {"nodeId": node_id, "kind": "paragraph", "style": {"namedStyleType": style}, "runs": runs}


def image(asset_id, node_id):
    return {
        "nodeId": node_id,
        "kind": "paragraph",
        "style": {"namedStyleType": "NORMAL_TEXT"},
        "runs": [{"kind": "image", "assetId": asset_id}],
    }


def cell(text, bold=False):
    style = {"bold": True} if bold else {}
    body = text if str(text).endswith("\n") else f"{text}\n"
    return {"paragraphs": [[run(body, **style)]]}


def table(rows, node_id):
    return {"kind": "table", "nodeId": node_id, "rows": rows}


def snapshot(nodes, title="Ignored Snapshot", assets=None):
    return {"title": title, "assets": assets or [], "normalized": nodes}


def draft_of(nodes, **kwargs):
    draft = build_predraft(snapshot(nodes, **kwargs))
    _, result = compile_document(draft.text, image_url)
    assert result.problems == [], [(problem.line, problem.message) for problem in result.problems]
    return draft, result


def test_emphasized_word_fragments_stay_prose_but_variables_stay_math():
    from fivehive_mcp.fhm.predraft import Group, inline_fhm
    text = inline_fhm([Group('Use '), Group('C', bold=True), Group('hange and '),
                       Group('re'), Group('ad', italic=True), Group('ing; '),
                       Group('x', bold=True), Group(' is a variable.')])
    assert '**C**hange' in text
    assert 're*ad*ing' in text
    assert r'$@\boldsymbol{x}$' in text
    assert r'\boldsymbol{C}' not in text


def test_split_word_run_can_also_contain_a_formula():
    from fivehive_mcp.fhm.predraft import Group, inline_fhm
    text = inline_fhm([Group('C', bold=True), Group('hange with x = 2.')])
    assert text.startswith('**C**hange with ')
    assert '$@' in text


def test_title_paragraph_becomes_front_matter():
    draft, _ = draft_of([paragraph("Acids and Bases", "TITLE", node_id="title")])
    assert draft.text.startswith("---\ntype: article\ntitle: Acids and Bases\n")
    assert "Ignored Snapshot" not in draft.text
    assert "# Acids" not in draft.text


def test_snapshot_title_is_used_when_the_body_has_no_title_style():
    draft, _ = draft_of([paragraph("Hello there.", node_id="p")], title="Fallback Title")
    assert "title: Fallback Title" in draft.text
    assert "Hello there." in draft.text


def test_removed_topic_title_does_not_prevent_main_heading_promotion():
    draft = build_predraft(snapshot([
        paragraph('7.7: Equilibrium', 'HEADING_1'),
        paragraph('Introduction', 'HEADING_2'),
        paragraph('Welcome to Topic 7.7. Previously in Topic 7.3, we compared constants.'),
        paragraph('Details', 'HEADING_3'),
    ], title='Equilibrium'))
    assert '# Introduction' in draft.text.splitlines()
    assert '## Details' in draft.text.splitlines()
    assert 'topics: 7.7\n' in draft.text
    assert 'topics: 7.7, 7.3' not in draft.text


def test_heading_levels():
    draft, _ = draft_of([
        paragraph("Acids and Bases", "TITLE", node_id="title"),
        paragraph("Overview", "HEADING_1", node_id="h1"),
        paragraph("Details", "HEADING_2", node_id="h2"),
        paragraph("Fine print", "HEADING_3", node_id="h3"),
    ])
    assert "\n# Overview\n" in draft.text
    assert "\n## Details\n" in draft.text
    assert "\n### Fine print\n" in draft.text


def test_written_by_bylines_become_metadata_without_a_duplicate_body_byline():
    draft, _ = draft_of([
        paragraph("Acids and Bases", "TITLE", node_id="title"),
        paragraph("Written by Ada Lovelace and Alan Turing.", node_id="by"),
    ])
    assert "authors: Ada Lovelace, Alan Turing" in draft.text
    assert "Written by Ada Lovelace and Alan Turing." not in draft.text


def test_figure_caption_and_url_citation():
    assets = [
        {"assetId": "crystal", "nodeId": "i1", "description": "crystal"},
        {"assetId": "web", "nodeId": "i2", "description": ""},
    ]
    draft, _ = draft_of([
        image("crystal", "i1"),
        paragraph("Figure 1: Crystal lattice", node_id="cap1"),
        image("web", "i2"),
        paragraph("https://example.test/photo.png", node_id="cap2"),
    ], assets=assets)
    assert "[image 1]\ncaption: Figure 1: Crystal lattice" in draft.text
    assert "[image 2]\ncaption: [Image Source](https://example.test/photo.png)" in draft.text
    assert draft.text.count("Crystal lattice") == 1
    assert draft.text.count("https://example.test/photo.png") == 1
    assert draft.images[0]["assetId"] == "crystal"
    assert draft.images[0]["description"] == "crystal"
    assert draft.images[1]["n"] == 2
    assert isinstance(draft.images[0]["line"], int)
    assert draft.images[0]["line"] < draft.images[1]["line"]


def test_chemistry_ions_and_formula():
    draft, _ = draft_of([paragraph(None, node_id="chem", runs=[
        run("Dissolve "),
        run("Na"),
        run("+", baselineOffset="SUPERSCRIPT"),
        run(" and "),
        run("NO"),
        run("3", baselineOffset="SUBSCRIPT"),
        run("-", baselineOffset="SUPERSCRIPT"),
        run(" in H2O.\n"),
    ])])
    assert r"Dissolve $@\ce{Na+}$ and $@\ce{NO3-}$ in $@\ce{H2O}$." in draft.text


def test_unicode_math_becomes_latex():
    draft, _ = draft_of([paragraph("Then x² ≤ θ and √9.", node_id="uni")])
    assert r"Then $@x^{2} \leq \theta$ and $@\sqrt{9}$." in draft.text


def test_numbers_are_wrapped_except_after_unit_and_figure():
    draft, _ = draft_of([paragraph("See Unit 4 and Figure 2 after 15 days.", node_id="num")])
    assert "See Unit 4 and Figure 2 after $@15$ days." in draft.text
    assert "$@4$" not in draft.text and "$@2$" not in draft.text


def test_bold_single_variable_becomes_boldsymbol():
    draft, _ = draft_of([paragraph(None, node_id="var", runs=[
        run("Let "),
        run("x", bold=True),
        run(" vary.\n"),
    ])])
    assert r"Let $@\boldsymbol{x}$ vary." in draft.text
    assert "**" not in draft.text.split("---", 2)[-1]


def test_math_table_becomes_katex_array_and_prose_table_stays_native():
    draft, _ = draft_of([
        table([
            [cell("x"), cell("2")],
            [cell("y"), cell("θ")],
        ], "math-table"),
        table([
            [cell("Name", bold=True), cell("Role", bold=True)],
            [cell("Ada"), cell("Guide")],
        ], "prose-table"),
    ])
    assert r"$@\begin{array}{|c|c|} \hline x & 2\\ \hline y & \theta\\ \hline \end{array}$" in draft.text
    assert """| Name | Role |
|---|---|
| Ada | Guide |""" in draft.text


def test_practice_mcq_marks_the_answer():
    draft, result = draft_of([
        paragraph("1. What is two plus two?", node_id="q"),
        paragraph("Topic: Bonds", node_id="topic"),
        paragraph("A. three", node_id="a"),
        paragraph("B. four", node_id="b"),
        paragraph("C. five", node_id="c"),
        paragraph("Answer: B", node_id="ans"),
        paragraph("A is incorrect. Too small.", node_id="e1"),
        paragraph("B is correct. It matches.", node_id="e2"),
    ])
    assert """::: question mcq
topic: Bonds
What is two plus two?
- [ ] three
- [x] four
- [ ] five
explanation:
A is incorrect. Too small.

B is correct. It matches.
:::""" in draft.text
    question = result.content["blocks"][0]["data"]["questions"][0]
    assert question["type"] == "mcq"
    assert question["topic"] == "Bonds"
    assert [option["id"] for option in question["options"]] == ["1", "2", "3"]
    assert question["answers"] == ["2"]
    assert question["options"][1]["value"]["value"] == "four"


def test_combined_snapshot_compiles_without_problems():
    assets = [
        {"assetId": "crystal", "nodeId": "i1", "description": "crystal"},
        {"assetId": "web", "nodeId": "i2", "description": "web"},
    ]
    draft, result = draft_of([
        paragraph("Acids and Bases", "TITLE", node_id="title"),
        paragraph("Written by Ada Lovelace and Alan Turing.", node_id="by"),
        paragraph("Overview", "HEADING_1", node_id="h1"),
        paragraph("Details", "HEADING_2", node_id="h2"),
        paragraph(None, node_id="chem", runs=[
            run("Dissolve "),
            run("Na"),
            run("+", baselineOffset="SUPERSCRIPT"),
            run(" and "),
            run("NO"),
            run("3", baselineOffset="SUBSCRIPT"),
            run("-", baselineOffset="SUPERSCRIPT"),
            run(" in H2O.\n"),
        ]),
        paragraph("Then x² ≤ θ and √9.", node_id="uni"),
        paragraph("See Unit 4 and Figure 2 after 15 days.", node_id="num"),
        paragraph(None, node_id="var", runs=[run("Let "), run("x", bold=True), run(" vary.\n")]),
        image("crystal", "i1"),
        paragraph("Figure 1: Crystal lattice", node_id="cap1"),
        image("web", "i2"),
        paragraph("https://example.test/photo.png", node_id="cap2"),
        table([[cell("x"), cell("2")], [cell("y"), cell("θ")]], "math-table"),
        table([
            [cell("Name", bold=True), cell("Role", bold=True)],
            [cell("Ada"), cell("Guide")],
        ], "prose-table"),
        paragraph("1. What is two plus two?", node_id="q"),
        paragraph("Topic: Bonds", node_id="topic"),
        paragraph("A. three", node_id="a"),
        paragraph("B. four", node_id="b"),
        paragraph("C. five", node_id="c"),
        paragraph("Answer: B", node_id="ans"),
        paragraph("A is incorrect. Too small.", node_id="e1"),
        paragraph("B is correct. It matches.", node_id="e2"),
    ], assets=assets)
    assert "title: Acids and Bases" in draft.text
    assert "authors: Ada Lovelace, Alan Turing" in draft.text
    assert "# Overview" in draft.text and "## Details" in draft.text
    assert r"$@\ce{H2O}$" in draft.text
    assert r"$@\boldsymbol{x}$" in draft.text
    assert "[Image Source](https://example.test/photo.png)" in draft.text
    assert r"\begin{array}" in draft.text
    assert "| Name | Role |" in draft.text
    assert "- [x] four" in draft.text
    question = result.content["blocks"][-1]["data"]["questions"][0]
    assert question["answers"] == ["2"]

def test_topic_number_heading_is_removed():
    draft, _ = draft_of([
        paragraph("Molecules", "TITLE", node_id="t"),
        paragraph("3.4 - Bond Polarity", "HEADING_2", node_id="h"),
        paragraph("Electrons are shared unevenly.", node_id="p"),
    ])
    assert "Bond Polarity" not in draft.text
    assert "Electrons are shared unevenly." in draft.text
    assert any("3.4 - Bond Polarity" in note for note in draft.notes)


def bullet(text, node_id):
    return {**paragraph(text, node_id=node_id), "bullet": {"listId": "L"}}


def test_numbered_step_with_sub_bullets_stays_prose_in_articles():
    draft, _ = draft_of([
        paragraph("1. Solve for t.", node_id="s"),
        bullet("Isolate the variable.", "b1"),
        bullet("Divide both sides.", "b2"),
    ])
    assert "::: question" not in draft.text
    assert "Isolate the variable." in draft.text
    assert any("Kept as a list" in note and "Solve for t" in note for note in draft.notes)


def test_bullet_choices_with_a_marked_answer_still_become_a_question():
    draft, result = draft_of([
        paragraph("1. Which is a noble gas?", node_id="q"),
        bullet("Neon", "b1"),
        bullet("Sodium", "b2"),
        paragraph("Answer: A", node_id="ans"),
    ])
    assert "::: question mcq" in draft.text and "- [x] Neon" in draft.text


def frq_nodes(before):
    return [paragraph("Written by Ada Lovelace", node_id="by")] + before + [
        paragraph("Part (A)", node_id="pa"),
        paragraph("Find the limit.", node_id="pp"),
        paragraph("P1: Gives the correct limit.", node_id="p1"),
    ]


def test_article_frq_takes_a_short_setup_and_reports_it():
    draft, _ = draft_of(frq_nodes([paragraph("The graph of g is shown.", node_id="g")]))
    block = draft.text[draft.text.index("::: question frq"):]
    assert "is shown." in block
    assert any("took 1 item(s)" in note for note in draft.notes)


def test_article_frq_leaves_long_prose_before_it_alone():
    prose = [paragraph(f"Article paragraph {word}.", node_id=word) for word in ("one", "two", "three", "four", "five")]
    draft, _ = draft_of(frq_nodes(prose))
    assert draft.text.index("Article paragraph five.") < draft.text.index("::: question frq")
    assert any("left as prose" in note for note in draft.notes)


def test_identifier_numbers_years_and_decades_stay_text():
    from fivehive_mcp.fhm.mathconv import convert_prose
    for text in ["Federalist No. 10", "see pp. 12-15", "Grade 9-12", "from 1914-1918", "the 1960s", "Fig. 3"]:
        assert "$@" not in convert_prose(text), text
    assert convert_prose("It has 3 bonds.") == "It has $@3$ bonds."
    assert "$@" in convert_prose("Compute 5-3.")


def test_emoji_arrow_becomes_plain_math_arrow():
    draft, _ = draft_of([paragraph("Draw arrows (\u2194\ufe0f) between them.", node_id="p")])
    assert "\\leftrightarrow" in draft.text
    assert "\ufe0f" not in draft.text

def set_draft(nodes, content_type):
    draft = build_predraft(snapshot(nodes), content_type=content_type)
    assert "\ntime:\n" in draft.text
    _, result = compile_document(draft.text.replace("\ntime:\n", "\ntime: 30\n"), image_url)
    assert result.problems == [], [(problem.line, problem.message) for problem in result.problems]
    return draft, result


def test_mcq_set_reads_unit_topic_answer_line_and_rationale():
    draft, result = set_draft([
        paragraph("Practice Set", "TITLE", node_id="t"),
        paragraph("Section One", node_id="label"),
        paragraph("1.) Which value is largest?", node_id="q"),
        paragraph("A.) one", node_id="a"), paragraph("B.) two", node_id="b"), paragraph("C.) three", node_id="c"),
        paragraph("Unit: 1.2, 1.3", node_id="u"),
        paragraph("Correct answer: C", node_id="k"),
        paragraph("", node_id="blank"),
        paragraph("Rationale: Three is the largest.", node_id="r"),
    ], "mcq-set")
    question = result.content["questions"][0]
    assert question["answers"] == ["3"] and question["topic"] == "1.2, 1.3"
    assert "Three is the largest." in question["explanation"]["value"] and "Rationale" not in draft.text
    assert "Section One" not in draft.text and any("Section One" in note for note in draft.notes)


def test_image_choices_take_explanations_from_answers_section():
    draft, result = set_draft([
        paragraph("1.) Pick the diagram.", node_id="q"),
        paragraph("A.)", node_id="a"), image("i1", "ia"),
        paragraph("B.)", node_id="b"), image("i2", "ib"),
        paragraph("Answers", node_id="h"),
        paragraph("1.) A is incorrect because it is mixed.", node_id="e1"),
        paragraph("B is correct because it is uniform.", node_id="e2"),
    ], "mcq-set")
    question = result.content["questions"][0]
    assert question["answers"] == ["2"]
    assert [len(option["value"]["files"]) for option in question["options"]] == [1, 1]
    assert "Answers" not in draft.text and "1.)" not in draft.text


def test_unlettered_bullet_choices_get_answer_from_explanation_and_passage_becomes_content():
    draft, result = set_draft([
        paragraph("Written by Ada Lovelace", node_id="by"),
        paragraph("A particle moves along a line with velocity given below.", node_id="s"),
        paragraph("2. Which statement is true?", node_id="q"),
        {**paragraph("It speeds up.", node_id="c1"), "bullet": {"listId": "L"}},
        {**paragraph("It slows down.", node_id="c2"), "bullet": {"listId": "L"}},
        paragraph("Explanation:", node_id="x"),
        paragraph("A is incorrect. The speed falls.", node_id="xa"),
        paragraph("", node_id="blank"),
        paragraph("B is correct. The speed falls.", node_id="xb"),
    ], "mcq-set")
    question = result.content["questions"][0]
    assert question["answers"] == ["2"]
    assert "velocity given below" in question["content"]["value"]
    assert "authors: Ada Lovelace" in draft.text


def test_frq_set_builds_parts_and_criteria_with_continuations():
    draft, result = set_draft([
        paragraph("Authored by Grace Hopper", node_id="by"),
        paragraph("A tank drains over time.", node_id="s"),
        paragraph("Part (A)", node_id="pa"),
        paragraph("Find the rate.", node_id="pa1"),
        paragraph("P1: Sets up the rate.", node_id="c1"),
        paragraph("P2 (2 points): Finds the value with units:", node_id="c2"),
        paragraph("and states the units.", node_id="c2b"),
        paragraph("Part(B)", node_id="pb"),
        paragraph("Explain the trend.", node_id="pb1"),
        paragraph("P1: Says it decreases.", node_id="c3"),
    ], "frq-set")
    question = result.content["questions"][0]
    assert "tank drains" in question["stimulus"]
    assert [part["title"] for part in question["parts"]] == ["Part A", "Part B"]
    points = [[c["points"] for c in part["criteria"]] for part in question["parts"]]
    assert points == [[1, 2], [1]]
    assert "states the units" in question["parts"][0]["criteria"][1]["description"]
    assert any("1 point each" in note for note in draft.notes)
    assert "authors: Grace Hopper" in draft.text


def test_numbered_list_with_definition_stays_numbered():
    numbered = {"bullet": {"listId": "N"}, "listDefinition": {"glyphType": "DECIMAL"}}
    draft, _ = draft_of([{**paragraph("Step one.", node_id="n1"), **numbered}, {**paragraph("Step two.", node_id="n2"), **numbered}])
    assert "1. Step one." in draft.text and "2. Step two." in draft.text


def test_colored_text_stays_plain_and_is_reported():
    blue = {"foregroundColor": {"color": {"rgbColor": {"red": 0.1, "green": 0.3, "blue": 0.9}}}}
    draft, _ = draft_of([paragraph("", node_id="p", runs=[run("Read "), run("THIS", **blue), run(" article.\n")])])
    assert "Read THIS article." in draft.text and "__" not in draft.text
    assert any('"THIS"' in note for note in draft.notes)


def test_math_table_after_equals_becomes_one_matrix():
    draft, _ = draft_of([
        paragraph("R\u03b8 =", node_id="lhs"),
        table([[cell("cos \u03b8"), cell("\u2212sin \u03b8")], [cell("sin \u03b8"), cell("cos \u03b8")]], "t"),
    ])
    assert "\\begin{bmatrix}" in draft.text and "=\\begin{bmatrix}" in draft.text.replace(" ", "")
    assert "\\hline" not in draft.text


def test_standalone_plus_and_minus_signs_become_math():
    draft, _ = draft_of([paragraph("Remember this grid of + and - signs.", node_id="p")])
    assert "of $@+$ and $@-$ signs" in draft.text


def test_labeled_outline_without_question_mark_stays_prose_in_articles():
    draft, _ = draft_of([
        paragraph("1. Causes", node_id="q"),
        paragraph("A. Economic", node_id="a"),
        paragraph("B. Political", node_id="b"),
        paragraph("C. Social", node_id="c"),
    ])
    assert "::: question" not in draft.text
    assert "Causes" in draft.text and "Economic" in draft.text
    assert any("Kept as a list" in note and "Causes" in note for note in draft.notes)


def test_labeled_mcq_with_question_mark_still_converts_without_answer():
    draft = build_predraft(snapshot([
        paragraph("1. What is two plus two?", node_id="q"),
        paragraph("A. three", node_id="a"),
        paragraph("B. four", node_id="b"),
        paragraph("C. five", node_id="c"),
    ]))
    assert "::: question mcq" in draft.text
    assert "What is two plus two?" in draft.text


def test_single_bold_bullet_stays_a_bullet():
    draft, _ = draft_of([
        {**paragraph("", node_id="b", runs=[run("Overview\n", bold=True)]), "bullet": {"listId": "L"}},
    ])
    assert "## Overview" not in draft.text
    assert "1. **Overview**" in draft.text or "- **Overview**" in draft.text or "1. Overview" in draft.text


def test_bold_paragraph_label_still_becomes_subheading():
    draft, _ = draft_of([paragraph("Main", node_id="h", style="HEADING_1"), paragraph("", node_id="p", runs=[run("Overview\n", bold=True)])])
    assert "## Overview" in draft.text


def test_ordered_then_unordered_lists_do_not_merge():
    numbered = {"bullet": {"listId": "N"}, "listDefinition": {"glyphType": "DECIMAL"}}
    unordered = {"bullet": {"listId": "U"}, "listDefinition": {"glyphSymbol": "●"}}
    draft, _ = draft_of([
        {**paragraph("First step.", node_id="n1"), **numbered},
        {**paragraph("A note.", node_id="u1"), **unordered},
    ])
    assert "1. First step." in draft.text
    assert "- A note." in draft.text
    assert "2. A note." not in draft.text


def test_same_kind_lists_with_different_ids_still_merge():
    draft, _ = draft_of([
        {**paragraph("One.", node_id="a"), "bullet": {"listId": "A"}},
        {**paragraph("Two.", node_id="b"), "bullet": {"listId": "B"}},
    ])
    assert "1. One." in draft.text and "2. Two." in draft.text


def test_bare_answers_heading_in_article_is_not_an_answer_key():
    draft, _ = draft_of([
        paragraph("1. What is two plus two?", node_id="q"),
        paragraph("A. three", node_id="a"),
        paragraph("B. four", node_id="b"),
        paragraph("Answers", node_id="h"),
        paragraph("1. The result follows from addition.", node_id="e"),
    ])
    start = draft.text.index("::: question")
    end = draft.text.index(":::", start + 3) + 3
    assert "Answers" in draft.text
    assert "The result follows from addition." in draft.text
    assert "addition" not in draft.text[start:end]


def test_answer_key_heading_in_article_still_attaches():
    draft, _ = draft_of([
        paragraph("1. What is two plus two?", node_id="q"),
        paragraph("A. three", node_id="a"),
        paragraph("B. four", node_id="b"),
        paragraph("Answer key", node_id="h"),
        paragraph("1. B is correct because four is four.", node_id="e"),
    ])
    start = draft.text.index("::: question")
    end = draft.text.index(":::", start + 3) + 3
    assert "Answer key" not in draft.text
    assert "four is four" in draft.text[start:end]


def test_one_row_table_after_equals_stays_a_table():
    draft, _ = draft_of([
        paragraph("X =", node_id="lhs"),
        table([[cell("1"), cell("2")]], "t"),
    ])
    assert "\\begin{bmatrix}" not in draft.text
    assert "X" in draft.text


def test_set_keeps_document_source_and_questions_refer_lines():
    draft, _ = set_draft([
        paragraph("Document A", node_id="d"),
        paragraph("Source 2", node_id="s"),
        paragraph("Questions 1-3 refer to the following passage", node_id="r"),
        paragraph("1.) Which value is largest?", node_id="q"),
        paragraph("A.) one", node_id="a"),
        paragraph("B.) two", node_id="b"),
        paragraph("Correct answer: B", node_id="k"),
    ], "mcq-set")
    assert "Document A" in draft.text
    assert "Source" in draft.text
    assert "refer to the following passage" in draft.text


def test_set_heading_passage_title_becomes_bold_not_dropped():
    draft, _ = set_draft([
        paragraph("The Market Revolution", "HEADING_1", node_id="h"),
        paragraph("Section One", "HEADING_2", node_id="sec"),
        paragraph("1.) Which value is largest?", node_id="q"),
        paragraph("A.) one", node_id="a"),
        paragraph("B.) two", node_id="b"),
        paragraph("Correct answer: B", node_id="k"),
    ], "mcq-set")
    assert "**The Market Revolution**" in draft.text
    assert "Section One" not in draft.text
    assert any("Kept heading as bold text" in note and "Market Revolution" in note for note in draft.notes)
