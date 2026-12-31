"""The final read shows what the harness decided, and what the source said that the draft does not."""
from fivehive_mcp.reading import pages, view
from fivehive_mcp.recheck import sheet
from fivehive_mcp.survival import glued, missing

HEAD = "---\ntype: article\ntitle: T\n---\n\n"
SOURCE = "The rate of the reaction doubles when x<sup>2</sup> is large and the sample is warm.\n"


def shown(body, source=""):
    return [text for _, text in view(HEAD + body, source)]


def layout(body, source=""):
    return sheet("1", HEAD + body, source)


def test_only_converter_decisions_are_shown():
    assert shown("A long sentence that the converter had no reason to touch, so nobody needs to read it again.\n") == []
    assert shown(r"The slope is $@m=\dfrac{a}{b}$ here." + "\n") == ["The slope is ‹m=a/b› here."]
    # The same formula, already well formed in the source, needs no second look.
    assert shown("Some words come first in this line and " + r"the slope is $@m=\dfrac{a}{b}$ here." + "\n", r"$@m=\frac{a}{b}$") == []


def test_a_symbol_set_two_ways_is_marked():
    body = "Let $@t$ be time.\n\nThen $@t$ grows.\n\nSo t is large.\n"
    assert "So ⟨?t⟩ is large." in shown(body)


def test_survival_ignores_typesetting_and_sees_losses():
    assert not missing(SOURCE, r"The rate of the reaction doubles when $@x^{2}$ is large and the sample is warm.")
    assert missing(SOURCE, r"The rate of the reaction doubles when $@x2$ is large and the sample is warm.")
    assert missing(SOURCE, r"The rate of the reaction doubles when $@x^{2}$ is large and the is warm.")
    assert missing(SOURCE, r"The rate of the reaction doubles when $@x^{3}$ is large and the sample is warm.")


def test_joined_words_are_found():
    assert glued("made using the site", "made usingthe site") == ["usingthe"]
    assert not glued("made using the site", "**made** using the site")


def test_pages_stay_within_one_tool_result_and_keep_line_labels():
    body = "\n\n".join(rf"Item {n} has value $@x_{{{n}}}=\dfrac{{{n}}}{{7}}$ in the list." for n in range(2000))
    out = pages([("3", "Long", HEAD + body, "")])
    assert len(out) > 1 and all(len(p) <= 24_000 for p in out)
    assert "3:6 Item" in out[0] and out[1].startswith("== 3 Long (continued)")


def test_emphasis_marks_are_not_shown_as_text():
    assert shown("**Explain** why $@K=\\dfrac{a}{b}$ holds.\n") == ["Explain why ‹K=a/b› holds."]


def test_shortened_lines_never_show_markup():
    formula = r"$@K=\dfrac{a}{b}$"
    body = f"::: question mcq\nWhich one?\n- [x] {formula} and a good many more words so that this choice has to be cut\n- [ ] {formula}\n:::\n"
    assert all("$@" not in text and "\\" not in text for text in shown(body) + layout(body))