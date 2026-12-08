from fivehive_mcp.fhm.lint import lint, report

HEAD = "---\ntype: article\ntitle: Synthetic\nauthors: A\n---\n\n"
QUESTION = """::: question mcq
topic: Growth
Which helps plants grow?
- [ ] Salt
- [x] Water
explanation:
A is incorrect. Salt harms roots.

B is correct. Water is needed.
:::
"""


def kinds(findings):
    return [(f.kind, f.line) for f in findings]


def test_prose_insertion_before_repaired_source_math_is_not_waivable():
    reference = HEAD + r'We use the general relation \(P = \frac{nRT}{V}\) to convert the values.'
    draft = HEAD + r'We use the general relation law $@P = \dfrac{nRT}{V}$ to convert the values.'
    assert any(f.code == 'SOURCE_PROSE_CHANGE' and f.kind == 'must_fix'
               for f in lint(draft, reference))


def test_equilibrium_style_repair_does_not_create_source_difference():
    source = HEAD + r'The reaction is $@A \rightleftarrows B$.'
    draft = source.replace(r'\rightleftarrows', r'\rightleftharpoons')
    assert not [f for f in lint(draft, source) if f.code and f.code.startswith('SOURCE_')]


def test_math_repair_alone_does_not_trigger_prose_change():
    reference = HEAD + r'We use the general relation \(P = \frac{nRT}{V}\) to convert the values.'
    draft = HEAD + r'We use the general relation $@P = \dfrac{nRT}{V}$ to convert the values.'
    assert not [f for f in lint(draft, reference) if f.code == 'SOURCE_PROSE_CHANGE']


def test_prose_deletion_beside_damaged_math_remains_confirmed():
    reference = HEAD + r'We use the general gas relation \(P = \frac{nRT}{V}\) to convert the values.'
    draft = HEAD + r'We use the general relation $@P = \dfrac{nRT}{V}$ to convert the values.'
    assert any(f.kind == 'must_fix' and f.code == 'SOURCE_PROSE_CHANGE'
               for f in lint(draft, reference))


def test_clean_draft_matches_reference():
    text = HEAD + "# Plants\n\nPlants need water.\n\n" + QUESTION
    assert [f for f in lint(text, text) if f.kind == "must_fix"] == []


def test_word_changes_against_source_are_must_fix():
    reference = HEAD + "# Plants\n\nPlants need water to grow.\n"
    added = lint(reference.replace("need water", "need clean water"), reference)
    missing = lint(reference.replace(" to grow", ""), reference)
    changed = lint(reference.replace("water", "sunlight"), reference)
    assert any(f.kind == "must_fix" and "not in the source" in f.message for f in added)
    assert any(f.kind == "must_fix" and "missing" in f.message for f in missing)
    assert any(f.kind == "must_fix" and f.line == 9 for f in changed)


def test_style_rules():
    text = HEAD + "# Section $@x$\n\n# 2.6 Topic Title\n\nThe angle is 30° and x ≤ 5.\n"
    findings = lint(text)
    messages = " ".join(f.message for f in findings if f.kind == "must_fix")
    assert "heading" in messages.lower()
    assert "≤" in messages or "outside math" in messages


def test_question_structure():
    no_key = QUESTION.replace("[x]", "[ ]")
    findings = lint(HEAD + no_key)
    assert any(f.kind == "must_fix" for f in findings)
    no_topic = QUESTION.replace("topic: Growth\n", "")
    assert not any("topic" in f.message.lower() for f in lint(HEAD + no_topic))
    wrong_label = QUESTION.replace("B is correct.", "B is incorrect.")
    assert any(f.kind == "must_fix" for f in lint(HEAD + wrong_label))


def test_images_must_match_source_order():
    text = HEAD + "[image 2]\n\n[image 1]\n"
    assert any(f.kind == "must_fix" for f in lint(text, expected_images=[1, 2]))
    assert any(f.kind == "must_fix" for f in lint(HEAD + "[image 1]\n", expected_images=[1, 2]))
    assert not [f for f in lint(HEAD + "[image 1]\n\n[image 2]\n", expected_images=[1, 2]) if f.kind == "must_fix"]


def test_many_changed_lines_check_quickly():
    import time
    reference = HEAD + "\n\n".join(f"Sentence number {i} about plants." for i in range(2000)) + "\n"
    draft = reference.replace("about", "regarding")
    started = time.perf_counter()
    findings = lint(draft, reference)
    assert time.perf_counter() - started < 3
    assert sum(f.kind == "must_fix" for f in findings) == 2000


def test_report_is_plain_and_bounded():
    reference = HEAD + "\n\n".join(f"Sentence number {i} about plants." for i in range(400)) + "\n"
    draft = reference.replace("about", "regarding")
    text = report(lint(draft, reference), ["thousands separators: 2"])
    assert len(text) <= 3000
    assert text.startswith("Draft check:") and "Fix these" in text and "{" not in text

def test_latex_typos_and_single_dollars_are_reported():
    text = HEAD + "\n".join([
        "Compare $Q$ with $@K$ in [Topic 7.3](https://docs.google.com/document/d/abc).",
        "",
        "If Q = 0 the reaction proceeds.",
        "",
        "Solve for x next.",
        "",
        r"$@P_\text{A} = left[\text{A}\right]RT$",
        "",
        r"$@\left(P_\ ce{H2}\right)$",
        "",
        r"$@\ce {HI}$",
        "",
        r"$@\ce{NH3}]_i=0.0100\,M$",
        "",
        r"$@K_c = \dfrac{1}{2$",
        "",
        r"$@\ce{2HI(g)}\rightarrow\ce{H2(g)}$",
        "",
        "Image created by Ada",
        "",
        "$@K_c.",
        "",
    ])
    findings = lint(text)
    messages = [(f.kind, f.message) for f in findings]
    assert any(k == "must_fix" and "$Q$" in m and "single $" in m for k, m in messages)
    assert any(k == "must_fix" and "Q =" in m for k, m in messages)
    assert any(k == "must_fix" and "missing its backslash" in m for k, m in messages)
    assert any(k == "must_fix" and r"\ ce" in m for k, m in messages)
    assert any(k == "must_fix" and "space before its opening brace" in m for k, m in messages)
    assert any(k == "must_fix" and "never closed" in m for k, m in messages)
    assert any(k == "optional" and "missing bracket" in m for k, m in messages)
    assert any(k == "optional" and "one \\ce{" in m for k, m in messages)
    assert any(k == "optional" and "variable" in m for k, m in messages)
    assert any(k == "ask_user" and "Google Doc" in m for k, m in messages)
    assert any(k == "ask_user" and "missing image" in m for k, m in messages)


def test_unclosed_formula_does_not_hide_the_next_one():
    from fivehive_mcp.fhm.autofix import iter_math_spans
    text = r"start $@K_c. later $@\frac{1}{2}$ and $@\foo x$."
    spans = list(iter_math_spans(text))
    assert spans[0][1] is None
    assert [tex for _, end, tex in spans if end] == [r"\frac{1}{2}", r"\foo x"]


def test_array_formulas_that_span_lines_are_not_called_unclosed():
    text = HEAD + "$@\\begin{array}{cc}\n1 & 2 \\\\\n3 & 4\n\\end{array}$\n"
    assert not any("never closed" in f.message for f in lint(text))


def test_space_is_added_between_a_word_and_math():
    from fivehive_mcp.fhm.autofix import autofix_text
    fixed, totals = autofix_text("the magnitude$@\\left|p\\right|$ and $@x$th")
    assert fixed.startswith("the magnitude $@") and "$@x$th" in fixed and totals["space-before-math"] == 1
