"""Positive and negative cases for guideline math fixes inside $@...$."""

import pytest

from fivehive_mcp.fhm.autofix import autofix_text, fix_math


def test_plain_spaced_multi_letter_unit_is_formatted_without_editing_text_arguments():
    assert fix_math('x=0.0273 mol')[0]==r'x=0.0273\unit{mol}'
    assert fix_math(r'\text{5 mol are supplied}')[0]==r'\text{5 mol are supplied}'
    assert fix_math('2 x')[0]=='2 x'


def test_equilibrium_style_normalization_respects_tex_argument_boundaries():
    source = r'\ce{A \rightleftarrows B} \rightleftarrows \text{\rightleftarrows} \to'
    fixed, counts = fix_math(source)
    assert fixed == r'\ce{A \rightleftarrows B} \rightleftharpoons \text{\rightleftarrows} \to'
    assert counts['relations'] == 1
    assert fix_math(fixed)[0] == fixed

POSITIVE = [
    ("x²", "x^{2}", "unicode"),
    ("x₂", "x_{2}", "unicode"),
    ("θ", r"\theta", "unicode"),
    ("θx", r"\theta x", "unicode"),
    ("√x", r"\sqrt{x}", "unicode"),
    ("√25", r"\sqrt{25}", "unicode"),
    ("√(x+1)", r"\sqrt{x+1}", "unicode"),
    ("√{2}", r"\sqrt{2}", "unicode"),
    ("≤", r"\leq", "unicode"),
    ("≥", r"\geq", "unicode"),
    (r"\mathrm{H_2O}", r"\ce{H2O}", "mathrm-ce"),
    (r"\mathrm{kg}", r"\unit{kg}", "mathrm-text"),
    (r"\mathrm{hello}", r"\text{hello}", "mathrm-text"),
    (r"\frac{1}{2}", r"\dfrac{1}{2}", "dfrac"),
    (r"\lim_{x \to 0}", r"\displaystyle\lim_{x \to 0}", "displaystyle"),
    (r"\int_0^1", r"\displaystyle\int_0^1", "displaystyle"),
    (r"\sum_{n=1}^{10}", r"\displaystyle\sum_{n=1}^{10}", "displaystyle"),
    ("(a+b)", r"\left(a+b\right)", "left-right"),
    ("|x|", r"\left|x\right|", "left-right"),
    ("12345", "12{,}345", "thousands"),
    ("12345.67", "12{,}345.67", "thousands"),
    ("12345.67890", "12{,}345.67890", "thousands"),
    (r"\le", r"\leq", "relations"),
    (r"\ge", r"\geq", "relations"),
    (r"\ne", r"\neq", "relations"),
]

UNCHANGED = [
    r"x^{\frac{1}{2}}",
    r"x^\frac{1}{2}",
    r"\sqrt[3]{x}",
    r"\sqrt[\frac{1}{2}]{x}",
    r"\left(a+b\right)",
    r"\left(x\right)",
    "[1x2)",
    r"\text{(a+b)}",
    r"\text{[1,2)}",
    r"\begin{array}{|c|c|} a & b \\ c & d \end{array}",
    r"\text{θ² ≤}",
    "0.12345",
    "1234",
    "12.34567",
    r"\leq",
    r"\displaystyle\lim_{x \to 0}",
    r"x_{\int_0^1}",
    "(a & b)",
    r"(a \\ b)",
    r"\text{12345}",
    "10{,}000",
    r"x^{2}",
    r"\ce{H2O(aq)}",
]


@pytest.mark.parametrize(("src", "expected", "key"), POSITIVE)
def test_fix_math_positive(src, expected, key):
    fixed, counts = fix_math(src)
    assert fixed == expected
    assert counts[key] >= 1


@pytest.mark.parametrize("src", UNCHANGED)
def test_fix_math_leaves_negative_cases_unchanged(src):
    fixed, counts = fix_math(src)
    assert fixed == src
    assert counts == {}


def test_sqrt_index_stays_when_radicand_fraction_grows():
    fixed, counts = fix_math(r"\sqrt[3]{\frac{1}{8}}")
    assert fixed == r"\sqrt[3]{\dfrac{1}{8}}"
    assert r"\left" not in fixed
    assert counts == {"dfrac": 1}


def test_paired_delimiters_do_not_cross_alignment_or_row_breaks():
    assert fix_math("(a & b)")[0] == "(a & b)"
    assert fix_math(r"(a \\ b)")[0] == r"(a \\ b)"


def test_array_column_spec_with_newlines_is_untouched():
    tex = "\\begin{array}{|c|c|}\n\\hline\na & b \\\\\n\\hline\n\\end{array}"
    assert fix_math(tex) == (tex, {})


def test_one_span_records_several_categories():
    fixed, counts = fix_math(r"\frac{1}{2} \le (10000)")
    assert fixed == r"\dfrac{1}{2} \leq \left(10{,}000\right)"
    assert counts["dfrac"] == 1
    assert counts["relations"] == 1
    assert counts["left-right"] == 1
    assert counts["thousands"] == 1


def test_autofix_text_applies_each_category_without_adding_lines():
    text = "\n".join([
        r"$@x²$",
        r"$@\mathrm{H_2O}$",
        r"$@\mathrm{kg}$",
        r"$@\frac{1}{2}$",
        r"$@\lim_{x \to 0}$",
        r"$@(a+b)$",
        r"$@12345.67$",
        r"$@\le$",
        "",
    ])
    fixed, counts = autofix_text(text)
    assert fixed.count("\n") == text.count("\n")
    assert r"$@x^{2}$" in fixed
    assert r"$@\ce{H2O}$" in fixed
    assert r"$@\unit{kg}$" in fixed
    assert r"$@\dfrac{1}{2}$" in fixed
    assert r"$@\displaystyle\lim_{x \to 0}$" in fixed
    assert r"$@\left(a+b\right)$" in fixed
    assert r"$@12{,}345.67$" in fixed
    assert r"$@\leq$" in fixed
    assert set(counts) >= {
        "unicode", "mathrm-ce", "mathrm-text", "dfrac", "displaystyle", "left-right", "thousands", "relations",
    }


def test_autofix_text_keeps_exponent_fractions_and_root_indexes():
    text = r"$@x^{\frac{1}{2}}$ and $@\sqrt[3]{x}$"
    fixed, counts = autofix_text(text)
    assert fixed == text
    assert counts == {}


def test_code_fences_are_not_rewritten():
    text = "Keep $@\\frac{1}{2}$ and $@\\le$.\n```\n$@\\frac{1}{2}$\n$@\\le$\n```\nAfter $@\\le$.\n"
    fixed, counts = autofix_text(text)
    assert fixed.count("\n") == text.count("\n")
    assert "```\n$@\\frac{1}{2}$\n$@\\le$\n```" in fixed
    assert r"Keep $@\dfrac{1}{2}$ and $@\leq$." in fixed
    assert fixed.rstrip().endswith(r"After $@\leq$.")
    assert counts == {"dfrac": 1, "relations": 2}


def test_units_dollar_space_and_leading_sign_are_fixed():
    text = "not just +$@x$ and $ @K_p=1$ then $@0.250\\,\\text{atm}$ and $@10.0\\,\\text{L}$.\n"
    fixed, counts = autofix_text(text)
    assert r"$@+x$" in fixed
    assert r"$@K_p=1$" in fixed
    assert r"$@0.250\unit{atm}$" in fixed
    assert r"$@10.0\unit{L}$" in fixed
    assert counts["sign-into-math"] == 1
    assert counts["dollar-space"] == 1
    assert counts["units"] == 2


def test_prose_is_unchanged_and_bare_latex_gets_its_delimiters():
    fixed, counts = autofix_text("x² and 12345 stay\n")
    assert fixed == "x² and 12345 stay\n"
    assert counts == {}
    fixed, _ = autofix_text("one \\frac{1}{2} stays inline\n")
    assert fixed == "one $@\\dfrac{1}{2}$ stays inline\n"


def test_half_open_intervals_are_sized_like_closed_ones():
    assert fix_math("[1,2)")[0] == r"\left[1,2\right)"
    assert fix_math("(1,2]")[0] == r"\left(1,2\right]"
