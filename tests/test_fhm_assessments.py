from fivehive_mcp.fhm.parse import compile_document, content_type_for
from fivehive_mcp.fhm.render import render_content
from fivehive_mcp.validation import validate

MCQ_SET = """---
type: mcq-set
title: Synthetic Quiz
authors: A
time: 20
calculator: graphing
---

::: directions
Choose the best answer for each question.
:::

::: stimulus
A plant grew $@3$ cm per day for $@4$ days.
[image 1]
:::

::: question mcq
topic: Growth
How much did the plant grow?
- [ ] $@7$ cm
- [x] $@12$ cm
explanation:
A is incorrect. That adds the numbers.

B is correct. $@3\\times 4=12$.
:::

::: question multi
topic: Growth
Which are plants?
- [x] Fern
- [ ] Rock
- [x] Moss
explanation:
A is correct. Ferns are plants.

B is incorrect. Rocks are not alive.

C is correct. Moss is a plant.
:::
"""

FRQ_SET = """---
type: frq-set
title: Synthetic FRQ
authors: A
time: 25
calculator: not-allowed
---

::: directions
Show your work.
:::

::: frq
stimulus:
A table of plant heights is shown.
[image 1]
part A: Find the mean height.
criterion (1 point): Correct mean of $@12$ cm.
part B: Explain the trend.
criterion (2 points): Describes steady growth.
:::
"""


def url(n):
    return f"/api/mcp/v1/assets/a{n}?revisionId=r"


def numbers(u):
    return int(u.split("/a")[-1].split("?")[0])


def test_mcq_set_compiles_to_valid_test():
    doc, result = compile_document(MCQ_SET, url)
    assert content_type_for(doc) == "test" and result.problems == []
    content = result.content
    assert content["time"] == 1200 and content["calculatorDefault"] == "allowed" and content["calculatorType"] == "graphing"
    assert content["directions"].startswith("Choose the best")
    first, second = content["questions"]
    assert "[image:image-1]" in first["content"]["value"] and second["content"]["value"] == first["content"]["value"]
    assert first["answers"] == ["2"] and second["answers"] == ["1", "3"]
    assert len({q["id"] for q in content["questions"]}) == 2
    assert [d for d in validate("test", content) if d.get("severity") == "blocking"] == []
    assert result.images[0]["pointer"] == "/questions/0/content/files/0/url"


def test_frq_set_compiles_to_website_template():
    doc, result = compile_document(FRQ_SET, url)
    assert content_type_for(doc) == "frq" and result.problems == []
    content = result.content
    assert content["timeLimitMinutes"] == 25 and content["calculatorDefault"] == "not-allowed"
    question = content["questions"][0]
    assert question["stimulusFiles"][0]["key"] == "image-1"
    a, b = question["parts"]
    assert a["title"] == "Part A" and a["criteria"][0]["points"] == 1 and a["criteria"][0]["descriptionFormat"] == "html"
    assert b["criteria"][0]["points"] == 2 and a["id"] != b["id"]
    assert [d for d in validate("frq", content) if d.get("severity") == "blocking"] == []


def test_sets_round_trip():
    for text, kind in ((MCQ_SET, "test"), (FRQ_SET, "frq")):
        _, first = compile_document(text, url)
        rendered = render_content(kind, first.content, first.metadata, numbers)
        _, second = compile_document(rendered, url)
        assert second.problems == []
        assert second.content == first.content, rendered


def test_checker_sees_images_inside_set_blocks():
    from fivehive_mcp.fhm.lint import lint
    for text in (MCQ_SET, FRQ_SET):
        assert [f for f in lint(text, text, [1]) if f.kind == "must_fix"] == []
        assert any("image 2" in f.message for f in lint(text, text, [1, 2]))


def test_missing_time_and_fractional_points_are_reported():
    _, result = compile_document(MCQ_SET.replace("time: 20\n", ""), url)
    assert any("time: N" in p.message for p in result.problems)
    _, result = compile_document(FRQ_SET.replace("(1 point)", "(1.5 points)"), url)
    assert any("whole numbers" in p.message for p in result.problems)
    _, result = compile_document(FRQ_SET.replace("criterion (2 points): Describes steady growth.\n", ""), url)
    assert any("no scoring criteria" in p.message for p in result.problems)
