"""Compile -> render -> compile stability for FiveHive Markdown."""

import re

from fivehive_mcp.fhm.parse import compile_document, content_type_for, parse_document
from fivehive_mcp.fhm.render import render_content

FRONT = """---
type: article
title: T
authors: Ada Lovelace, Alan Turing
topics: rates, energy
---"""


def image_url(number: int) -> str:
    return f"https://example.test/img{number}.png"


def image_number(url: str):
    match = re.search(r"img(\d+)\.png$", url or "")
    return int(match.group(1)) if match else None


def article(body: str) -> str:
    return FRONT + "\n\n" + body.strip("\n") + "\n"


def without_ids(content: dict) -> dict:
    blocks = []
    for block in content.get("blocks", []):
        data = block.get("data")
        if isinstance(data, dict) and "instanceId" in data:
            data = {key: value for key, value in data.items() if key != "instanceId"}
        blocks.append({key: value for key, value in {**block, "data": data}.items() if key != "id"})
    return {"time": content.get("time"), "version": content.get("version"), "blocks": blocks}


def roundtrip(text: str, clean: bool = True):
    document, first = compile_document(text, image_url)
    rendered = render_content(content_type_for(document), first.content, first.metadata, image_number)
    document_again, second = compile_document(rendered, image_url)
    rendered_again = render_content(content_type_for(document_again), second.content, second.metadata, image_number)
    assert without_ids(first.content) == without_ids(second.content)
    assert first.metadata == second.metadata
    assert rendered_again == rendered
    if clean:
        assert first.problems == []
    return document, first, rendered


def block_data(result, block_type):
    return [block["data"] for block in result.content["blocks"] if block["type"] == block_type]


def test_inline_marks_roundtrip():
    text = article(
        "A **bold** word, an *italic* word, __underline__ and ==highlight== plus [a link](https://example.test/a)."
    )
    _, result, _ = roundtrip(text)
    html = result.content["blocks"][0]["data"]["text"]
    assert html == (
        'A <b>bold</b> word, an <i>italic</i> word, <u>underline</u> and <mark>highlight</mark> '
        'plus <a href="https://example.test/a">a link</a>.'
    )
    assert result.metadata == {
        "title": "T",
        "author": "Ada Lovelace, Alan Turing",
        "topics": ["rates", "energy"],
    }


def test_nested_marks_roundtrip():
    text = article(
        "See **bold *italic* and __under__ and ==hi==** plus ***both*** "
        "and [**x**](https://example.test/a) and **[y](https://example.test/b)** and __u **b** u__."
    )
    _, result, _ = roundtrip(text)
    html = result.content["blocks"][0]["data"]["text"]
    assert "<b>bold <i>italic</i> and <u>under</u> and <mark>hi</mark></b>" in html
    assert "<b><i>both</i></b>" in html
    assert '<a href="https://example.test/a"><b>x</b></a>' in html
    assert '<b><a href="https://example.test/b">y</a></b>' in html
    assert "<u>u <b>b</b> u</u>" in html


def test_escapes_stay_paragraphs_and_roundtrip():
    body = "\n\n".join([
        r"\- not a list",
        r"\# not a heading",
        r"\1. not ordered",
        r"\| not a table",
        r"\::: not a fence",
        r"\[image 2]",
        r"Stars \* \_ \= \[ \] \$ \< \\",
        "Math $@a * b_c = [d] | e < f$.",
    ])
    _, result, _ = roundtrip(article(body))
    texts = [block["data"]["text"] for block in result.content["blocks"]]
    assert [block["type"] for block in result.content["blocks"]] == ["paragraph"] * 8
    assert texts == [
        "- not a list",
        "# not a heading",
        "1. not ordered",
        "| not a table",
        "::: not a fence",
        "[image 2]",
        "Stars * _ = [ ] $ &lt; \\",
        "Math $@a * b_c = [d] | e &lt; f$.",
    ]


def test_sup_sub_and_escaped_closer_roundtrip():
    _, result, _ = roundtrip(article("Water H<sub>2</sub>O and x<sup>2</sup> and literal \\<sup>no</sup>."))
    assert result.content["blocks"][0]["data"]["text"] == (
        "Water H<sub>2</sub>O and x<sup>2</sup> and literal &lt;sup&gt;no</sup>."
    )


def test_multiline_math_roundtrip():
    _, result, rendered = roundtrip(article("Value $@\nx + y\n$ is ready."))
    assert result.content["blocks"][0]["data"]["text"] == "Value $@\nx + y\n$ is ready."
    assert "$@\nx + y\n$" in rendered


def test_nested_and_ordered_lists_roundtrip():
    body = "- alpha **b**\n   - nested $@x$\n      - deeper\n- plain\n\n3. third\n4. fourth\n   1. child"
    _, result, rendered = roundtrip(article(body))
    unordered, ordered = block_data(result, "list")
    assert unordered["style"] == "unordered"
    assert unordered["items"][0]["content"] == "alpha <b>b</b>"
    assert unordered["items"][0]["items"][0]["content"] == "nested $@x$"
    assert unordered["items"][0]["items"][0]["items"][0]["content"] == "deeper"
    assert unordered["items"][1]["content"] == "plain"
    assert ordered["style"] == "ordered"
    assert ordered["meta"]["start"] == 3
    assert [item["content"] for item in ordered["items"]] == ["third", "fourth"]
    assert ordered["items"][1]["items"][0]["content"] == "child"
    assert "3. third" in rendered and "4. fourth" in rendered and "   1. child" in rendered


def test_tables_roundtrip():
    body = "\n\n".join([
        "| h1 | h2 |\n|---|---|\n| a | b |\n| c | d |",
        "| a | b |\n| c | d |",
        "| a \\| b | c |\n| d | e<br>f |",
        "| $@a_{1}$ | $@|x|$ |\n| --- | --- |\n| $@y$ | z |",
    ])
    _, result, _ = roundtrip(article(body))
    tables = block_data(result, "table")
    assert tables[0] == {"withHeadings": True, "content": [["h1", "h2"], ["a", "b"], ["c", "d"]]}
    assert tables[1] == {"withHeadings": False, "content": [["a", "b"], ["c", "d"]]}
    assert tables[2] == {"withHeadings": False, "content": [["a | b", "c"], ["d", "e\nf"]]}
    assert tables[3]["withHeadings"] is True
    assert tables[3]["content"] == [["$@a_{1}$", "$@|x|$"], ["$@y$", "z"]]


def test_images_roundtrip():
    body = "\n\n".join([
        "[image 1]\ncaption: See [src](https://example.test/a) and $@v_0$\nalt: custom alt",
        "[image 2]\ncaption: Plain caption",
    ])
    _, result, rendered = roundtrip(article(body))
    rich, plain = block_data(result, "image")
    assert rich["file"]["url"] == "https://example.test/img1.png"
    assert rich["altText"] == "custom alt"
    assert {"text": "src", "marks": [{"type": "link", "href": "https://example.test/a"}]} in rich["richCaption"]
    assert any(segment["marks"] == [] and "$@v_0$" in segment["text"] for segment in rich["richCaption"])
    assert plain["file"]["url"] == "https://example.test/img2.png"
    assert plain["altText"] == "Plain caption"
    assert "alt:" not in rendered.split("[image 2]", 1)[1]
    assert "[image 1]" in rendered and "[image 2]" in rendered


def test_quote_code_youtube_and_delimiter_roundtrip():
    body = "\n\n".join([
        "> Line one with **bold**\n> Line two $@x$\n> -- Ada [site](https://example.test/a)",
        "```\nx = 1\nkeep\n```",
        "youtube: https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "---",
    ])
    _, result, _ = roundtrip(article(body))
    quote = block_data(result, "quote")[0]
    assert quote["text"] == "Line one with <b>bold</b><br>Line two $@x$"
    assert quote["caption"] == 'Ada <a href="https://example.test/a">site</a>'
    assert block_data(result, "code") == [{"code": "x = 1\nkeep"}]
    embed = block_data(result, "embed")[0]
    assert embed["service"] == "youtube"
    assert embed["source"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert embed["embed"] == "https://www.youtube.com/embed/dQw4w9WgXcQ"
    assert block_data(result, "delimiter") == [{}]


def test_alert_and_math_block_roundtrip():
    body = "\n\n".join([
        "::: alert warning\nWatch **this** and $@x$\n- looks like a list\n:::",
        "::: math\nx^2 + y^2 = 1\n:::",
    ])
    _, result, rendered = roundtrip(article(body))
    alert = block_data(result, "alert")[0]
    assert alert["type"] == "warning"
    assert "Watch <b>this</b> and $@x$" in alert["message"]
    assert block_data(result, "math") == [{"text": "x^2 + y^2 = 1"}]
    assert "\\- looks like a list" in rendered


def test_headings_roundtrip():
    _, result, rendered = roundtrip(article("# One\n\n## Two\n\n### Three"))
    assert [(block["data"]["level"], block["data"]["text"]) for block in result.content["blocks"]] == [
        (1, "One"),
        (2, "Two"),
        (3, "Three"),
    ]
    assert "# One" in rendered and "## Two" in rendered and "### Three" in rendered


def test_mcq_answers_links_images_and_multiline_choices():
    body = """::: question mcq
topic: Rates
What is [the](https://example.test/a) value of $@x$?
[image 3]
Then more **bold**
- [ ] one
  extra line
- [x] two $@2$
- [ ] three
explanation:
A is incorrect. No.

B is correct. Yes. See [more](https://example.test/b).
:::
"""
    _, result, rendered = roundtrip(article(body))
    question = result.content["blocks"][0]["data"]["questions"][0]
    assert [option["id"] for option in question["options"]] == ["1", "2", "3"]
    assert question["answers"] == ["2"]
    assert question["topic"] == "Rates"
    stem = question["question"]["value"]
    assert "<a" not in stem and "https://example.test" not in stem
    assert "What is the value of $@x$?" in stem
    assert "[image:image-3]" in stem
    assert "<b>bold</b>" in stem
    assert question["question"]["files"] == [{
        "key": "image-3",
        "url": "https://example.test/img3.png",
        "name": "image-3",
        "alt": "",
        "order": 0,
    }]
    assert question["options"][0]["value"]["value"] == "one\nextra line"
    explanation = question["explanation"]["value"]
    assert "<a" not in explanation and "more" in explanation
    assert "[image 3]" in rendered
    assert "- [x] two $@2$" in rendered
    assert "  extra line" in rendered


def test_multi_and_frq_questions_roundtrip():
    body = """::: question multi
topic: T
Pick **two**.
- [x] a
- [ ] b
- [x] c
explanation:
A is correct.
:::

::: question frq
topic: T
Explain $@x$.
model answer:
Because **so**.
:::
"""
    _, result, rendered = roundtrip(article(body))
    multi, frq = result.content["blocks"][0]["data"]["questions"]
    assert multi["type"] == "multi-answer"
    assert [option["id"] for option in multi["options"]] == ["1", "2", "3"]
    assert multi["answers"] == ["1", "3"]
    assert "<b>two</b>" in multi["question"]["value"]
    assert frq["type"] == "frq"
    assert frq["options"] == [] and frq["answers"] == []
    assert frq["explanation"]["value"] == "Because <b>so</b>."
    assert "::: question multi" in rendered and "::: question frq" in rendered
    assert "explanation:" in rendered and "model answer:" not in rendered


def test_question_content_and_stem_roundtrip():
    body = """::: question mcq
topic: T
content:
Stimulus [link](https://example.test/z) $@a$
stem:
Ask?
- [x] yes
- [ ] no
:::
"""
    _, result, _ = roundtrip(article(body))
    question = result.content["blocks"][0]["data"]["questions"][0]
    assert question["answers"] == ["1"]
    # A card inside an article shows only its question, so the shared text is part of it.
    assert question["content"]["value"] == ""
    assert question["question"]["value"] == "Stimulus link $@a$\n\nAsk?"


def test_whole_document_roundtrips():
    parts = [
        "# One\n\n## Two\n\n### Three",
        "A **bold** word, an *italic* word, __underline__ and ==highlight== plus [a link](https://example.test/a).",
        "See **bold *italic* and __under__ and ==hi==** plus ***both***.",
        "\n\n".join([
            r"\- not a list",
            r"\# not a heading",
            r"\1. not ordered",
            r"\| not a table",
            r"\::: not a fence",
            r"\[image 9]",
            "Math $@a * b_c = [d] | e < f$.",
            "Value $@\nx + y\n$ is ready.",
            "Water H<sub>2</sub>O and x<sup>2</sup>.",
        ]),
        "- alpha **b**\n   - nested $@x$\n- plain\n\n3. third\n4. fourth",
        "| h1 | h2 |\n|---|---|\n| a | b |",
        "| a \\| b | c<br>d |",
        "| $@a_{1}$ | $@|x|$ |\n|---|---|\n| $@y$ | z |",
        "[image 1]\ncaption: See [src](https://example.test/a) and $@v_0$\nalt: custom alt",
        "[image 2]\ncaption: Plain caption",
        "> Line one with **bold**\n> -- Ada",
        "```\nx = 1\n```",
        "youtube: https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "---",
        "::: alert warning\nWatch **this**\n:::",
        "::: math\nx^2 + y^2 = 1\n:::",
        """::: question mcq
topic: Rates
Look at [the](https://example.test/a) figure.
[image 3]
- [ ] one
  extra line
- [x] two
explanation:
B is correct. Yes.
:::""",
        """::: question multi
topic: T
Pick both.
- [x] a
- [x] b
:::""",
        """::: question frq
topic: T
Explain.
model answer:
Because.
:::""",
    ]
    _, result, rendered = roundtrip(article("\n\n".join(parts)))
    kinds = [block["type"] for block in result.content["blocks"]]
    assert kinds.count("questionsAddCard") == 1
    questions = result.content["blocks"][-1]["data"]["questions"]
    assert [question["type"] for question in questions] == ["mcq", "multi-answer", "frq"]
    assert questions[0]["answers"] == ["2"]
    assert questions[1]["answers"] == ["1", "2"]
    assert "[image 1]" in rendered and "[image 3]" in rendered
    assert "https://example.test/img3.png" in questions[0]["question"]["files"][0]["url"]


def _problem(result, line, snippet):
    matches = [problem for problem in result.problems if problem.line == line and snippet in problem.message]
    assert matches, [(problem.line, problem.message) for problem in result.problems]
    return matches[0]


def test_unclosed_fence_reports_its_opening_line():
    text = "---\ntype: article\ntitle: T\n---\n\n::: alert info\nWatch\n"
    _, result = compile_document(text, image_url)
    _problem(result, 6, "This ::: block is never closed")


def test_unclosed_math_before_blank_line_and_at_eof():
    blank = "---\ntype: article\ntitle: T\n---\n\nValue $@x + y\n\nNext\n"
    _, blank_result = compile_document(blank, image_url)
    _problem(blank_result, 6, "not closed with $ before the blank line")
    _problem(blank_result, 6, "never closed with $")
    eof = "---\ntype: article\ntitle: T\n---\n\nValue $@x + y"
    _, eof_result = compile_document(eof, image_url)
    assert [problem.message for problem in eof_result.problems if problem.line == 6] == [
        "A $@ math span is never closed with $."
    ]


def test_choice_text_after_choices_requires_explanation():
    text = """---
type: article
title: T
---

::: question mcq
topic: T
Stem
- [ ] a
- [x] b
stray words
:::
"""
    _, result = compile_document(text, image_url)
    line = text.splitlines().index("stray words") + 1
    _problem(result, line, 'must go under an "explanation:" line')
    question = result.content["blocks"][0]["data"]["questions"][0]
    assert "stray words" in question["explanation"]["value"]


def test_ragged_table_reports_cell_counts():
    text = "---\ntype: article\ntitle: T\n---\n\n| a | b |\n| c |\n"
    _, result = compile_document(text, image_url)
    _problem(result, 6, "Table rows have different numbers of cells (1, 2).")
    assert result.content["blocks"][0]["type"] == "table"


def test_caption_without_image_reports_its_line():
    text = "---\ntype: article\ntitle: T\n---\n\ncaption: orphan\n"
    _, result = compile_document(text, image_url)
    _problem(result, 6, '"caption:" must come directly after an [image N] line.')


def test_unknown_block_type_reports_its_opening_line():
    text = "---\ntype: article\ntitle: T\n---\n\n::: banana\ntext\n:::\n"
    _, result = compile_document(text, image_url)
    _problem(result, 6, 'Unknown block "::: banana"')
    assert result.content["blocks"] == []


def test_invalid_front_matter_type_is_reported_and_article_still_roundtrips():
    text = "---\ntype: essay\ntitle: T\n---\n\nHello\n"
    _, result, _ = roundtrip(text, clean=False)
    _problem(result, 2, "Front matter \"type\" must be article, mcq-set or frq-set.")
    assert result.content["blocks"][0]["data"]["text"] == "Hello"


def test_stimulus_directions_and_frq_parse_but_are_not_article_blocks():
    text = article(
        "Keep me.\n\n::: stimulus\nA passage.\n:::\n\n::: directions\nDo this.\n:::\n\n"
        "::: frq\nstimulus:\nRead.\npart A: Solve.\ncriterion (2 points): Method.\n:::"
    )
    document = parse_document(text)
    assert [block["t"] for block in document.blocks] == ["para", "stimulus", "directions", "frq"]
    part = document.blocks[-1]["parts"][0]
    assert part["label"] == "A"
    assert part["criteria"][0]["points"] == 2
    assert "Solve." in part["prompt"][0][1]
    _, result, rendered = roundtrip(text, clean=False)
    assert [block["type"] for block in result.content["blocks"]] == ["paragraph"]
    for line in (text.splitlines().index(marker) + 1 for marker in ("::: stimulus", "::: directions", "::: frq")):
        _problem(result, line, "only works in test or FRQ sets")
    assert "Keep me." in rendered
    assert "A passage." not in rendered and "Do this." not in rendered and "Solve." not in rendered


def test_code_language_is_not_stored():
    _, result, rendered = roundtrip(article("```python\nprint(1)\n```"))
    assert result.content["blocks"][0]["data"] == {"code": "print(1)"}
    assert "python" not in rendered


def test_heading_bold_and_underline_are_removed():
    _, result, rendered = roundtrip(article("## **Bold** and __under__"))
    assert result.content["blocks"][0]["data"] == {"text": "Bold and under", "level": 2}
    assert "## Bold and under" in rendered


def test_unknown_alert_type_becomes_info():
    _, result, rendered = roundtrip(article("::: alert banana\nHi\n:::"))
    assert result.content["blocks"][0]["data"]["type"] == "info"
    assert "::: alert info" in rendered
