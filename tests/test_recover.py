"""The parser must cope with damage it has never been told about."""
import re

import pytest

from fivehive_mcp.fhm.recover import canonical, clean_math, nearest_command, recover, split_formula

CLEAN = [
    ("The slope is ", r"m=\dfrac{y_2-y_1}{x_2-x_1}", " between the two points."),
    ("Water, ", r"\ce{H2O}", ", dissolves many salts because it is polar."),
    ("Since ", r"\lim_{x\to 2}f\left(x\right)=5", " the function has a limit there."),
    ("We find ", r"F=\sqrt{a^{2}+b^{2}}", " and conclude that the force grows."),
    ("The rate constant is ", r"k=3.2\times10^{-4}", ", which is small."),
]


def joined(parts):
    return "".join("$@" + v + "$" if k == "math" else v for k, v in parts)


def damage(tex, how):
    return {
        "single dollar": f"${tex}$", "double dollar": f"$${tex}$$", "space": f"$ @{tex}$", "escaped": rf"\$@{tex}$",
        "parentheses": rf"\({tex}\)", "missing opener": f"{tex}$", "missing closer": f"$@{tex}", "no dollar": f"@{tex}$",
        "bare": tex, "zero width": "$@" + "\u200b".join(re.findall(r"\\?.", tex)) + "$", "entity": f"&#36;@{tex}&#36;",
        "code marks": f"`$@{tex}$`", "twice": f"$@$@{tex}$", "full width": "$\uff20" + tex.replace("{", "\uff5b") + "$",
        "cyrillic": "$@" + tex.replace("c", "\u0441").replace("a", "\u0430") + "$",
    }[how]


@pytest.mark.parametrize("before,tex,after", CLEAN)
@pytest.mark.parametrize("how", ["single dollar", "double dollar", "space", "escaped", "parentheses", "missing opener", "missing closer",
                                 "no dollar", "bare", "zero width", "entity", "code marks", "twice", "full width", "cyrillic"])
def test_damaged_delimiters_and_characters_recover_the_original(before, tex, after, how):
    assert joined(recover(canonical(before + damage(tex, how) + after))) == before + "$@" + tex + "$" + after


@pytest.mark.parametrize("wrong,right", [("tiems", "times"), ("dfarc", "dfrac"), ("thetaa", "theta"), ("FRAC", "frac"), ("zzzz", None)])
def test_commands_are_matched_by_a_single_slip_only(wrong, right):
    assert nearest_command(wrong) == right


def test_an_ambiguous_missing_brace_is_left_for_the_author():
    tex = r"K=\dfrac{a+b}{\left(c\right)^2 = 7"
    assert clean_math(tex) == tex


def test_formula_cut_by_a_paragraph_break():
    assert split_formula(r"so $@K = \fr", r"ac{a}{b}$ holds")
    assert split_formula(r"so $@K = \dfrac{a", r"}{b}$ holds")
    assert not split_formula(r"so $@K$ is small.", r"Then $@Q$ rises.")


def test_plain_prose_and_money_are_never_math():
    for text in ["It costs $5 and then $10 more.", "Write to a@b.com about f and g.", "Ping @reader about step 2."]:
        assert joined(recover(canonical(text), [(m.start(), m.end()) for m in re.finditer(r"\$\d+", text)])) == text


@pytest.mark.parametrize("damaged,repaired", [
    (r"298\,\textK}", r"298\,\text{K}"), (r"\mathbbZ}", r"\mathbb{Z}"), (r"a\cdotx", r"a\cdot x"), (r"2\pirh", r"2\pi rh"), (r"\thetar=1", r"\theta r=1"), (r"\dfracc{1}{2}", r"\dfrac{1}{2}"),
])
def test_letters_that_belong_to_the_formula_are_never_dropped_as_typos(damaged, repaired):
    assert clean_math(damaged) == repaired


def test_a_dollar_before_a_number_is_weighed_not_assumed_to_be_money():
    assert joined(recover(r"It gives $0.34 \text{V} - (-0.76 \text{V}) = 1.10 \text{V}$. Next.")) == r"It gives $@0.34 \text{V} - (-0.76 \text{V}) = 1.10 \text{V}$. Next."
    for text in ["Tickets cost $12 each and the fee is $5.", "It costs $20 or $1,250.00."]:
        assert joined(recover(text)) == text
