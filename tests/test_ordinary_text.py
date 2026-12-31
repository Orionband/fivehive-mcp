"""Ordinary sentences stay on the page, whatever word they start with. Only lines that surely name people are taken off."""
import pytest

from fivehive_mcp import repairs
from fivehive_mcp.fhm import arrange
from fivehive_mcp.fhm.arrange import Line
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.people import BYLINE, CREDIT
from fivehive_mcp.fhm.predraft import Record, build_predraft
from fivehive_mcp.fhm.source_layout import without_editor_controls
from fivehive_mcp.recheck import doubts


def para(text, style="NORMAL_TEXT"):
    return {"kind": "paragraph", "style": {"namedStyleType": style}, "runs": [{"content": text, "style": {}}]}


def build(*texts, kind="article"):
    return build_predraft({"title": "Lesson", "normalized": [para(t[2:], "HEADING_1") if t.startswith("# ") else para(t) for t in texts]}, content_type=kind)


@pytest.mark.parametrize("sentence", [
    "Check your answer by substituting it back into the equation.",
    "Review: limits and continuity",
    "Edited genes are inherited by offspring",
    "Check the energy level of each electron",
    "Check Your Learning Name the following molecule:",
    "Review the anatomy of the eye by matching each part.",
    "Checked by hand, the sum is seven.",
    "Reviewers disagree about the level of detail",
    "Created by erosion, valleys widen over time.",
    "Made by yeast, bread rises.",
    "Compiled by the machine, the program runs.",
    "Authors: a dying trade in the age of print and wire",
])
def test_a_sentence_about_the_subject_stays(sentence):
    built = build("# Introduction", "Some words come first.", sentence, "More words follow.")
    assert sentence in built.text.replace("\\", "")
    assert not parse_document(built.text).meta.get("authors")


@pytest.mark.parametrize("line", ["Edited by Marc Mao; Peer Reviewed/Checked by Ansh Desai and", "Peer-review lvl 1 by kookins", "Peer review 2 by karrysparov", "Editor: Jane Doe", "Proofread by J. Smith and user2027"])
def test_a_credit_goes_and_is_noted(line):
    built = build("# Introduction", "Some words come first.", line)
    assert line not in built.text
    assert any(line in note for note in built.notes)


@pytest.mark.parametrize("line,authors", [("Written by hub34.", "hub34"), ("Written by catsby!", "catsby"), ("Authored by Redflame", "Redflame"), ("Author: redflame", "redflame"), ("Written by Ludwig van Beethoven and Clara Schumann", "Ludwig van Beethoven, Clara Schumann")])
def test_a_byline_gives_the_authors(line, authors):
    assert f"authors: {authors}\n" in build("# Introduction", line, "Some words.").text


def test_what_may_be_either_is_asked():
    for line in ("Reviewed by karrysparov", "Checked by substitution"):
        assert CREDIT.perhaps(line) and not CREDIT.match(line)
    for line in ("Created by erosion", "Created by Erika"):
        assert BYLINE.perhaps(line) and not BYLINE.match(line)


@pytest.mark.parametrize("word", ["photosynthesis", "enzymes", "mapleleaf", "user2027"])
def test_a_word_above_the_first_heading_stays_until_someone_says_it_is_a_name(word):
    text = build(word, "# Introduction", "Trees grow.").text
    assert word in text.split("---", 2)[2] and "authors: \n" in text
    items = [i for i in repairs.collect(text, []) if i.kind == "ask" and word in i.problem]
    assert len(items) == 1
    value, _ = repairs.judge(items[0], {"answer": "yes"})
    after = repairs.apply(text, [(items[0], value)])
    assert f"authors: {word}\n" in after and word not in after.split("---", 2)[2]
    assert not [d for d in doubts(after) if "name of the author" in d.question]


def test_a_page_with_an_author_is_not_asked_about_its_first_word():
    text = "---\ntype: article\ntitle: T\nauthors: Ann\n---\n\nenzymes\n\n# Introduction\n\nTrees grow.\n"
    assert not [d for d in doubts(text) if "name of the author" in d.question]


def test_the_button_under_a_picture_is_no_part_of_a_sentence():
    assert without_editor_controls("Made by Ann in Desmos Select an Image") == "Made by Ann in Desmos"
    assert without_editor_controls("Then click the button to Select an Image") == "Then click the button to Select an Image"


@pytest.mark.parametrize("key", ["Answer: B", "Ans: B", "The correct answer is B", "Correct choice: (B)", "Key = B"])
@pytest.mark.parametrize("why", ["Explanation:", "Reasoning:", "Justification:", ""])
def test_ways_to_give_an_answer(key, why):
    card = next(b for b in parse_document(build("# Practice Questions", "1. What is water?", "A. Dry", "B. Wet", "C. Hot", "D. Red", key, f"{why} It is wet.".strip()).text).blocks if b["t"] == "question")
    assert [c["correct"] for c in card["choices"]] == [False, True, False, False]
    assert [v for _, v in card["explanation"]] == ["It is wet."]


@pytest.mark.parametrize("award,points", [("P1 (1 point):", "1 point"), ("1 point:", "1 point"), ("+1", "1 point"), ("[2 marks]", "2 points"), ("(3 pts)", "3 points")])
def test_ways_to_give_points(award, points):
    text = build("1. Water flows.", "Part A", "Why is it wet?", f"{award} Says that it is wet", kind="frq-set").text
    assert f"criterion ({points}): Says that it is wet" in text


def test_points_in_front_of_the_question_are_not_an_award():
    text = build("1. Water flows.", "Part A", "(2 points) Why is it wet?", "+2 Says why", kind="frq-set").text
    assert "Why is it wet?" in text.split("criterion")[0] and text.count("criterion") == 1


def _lines(*texts):
    return [Line(Record("para", {}, plain=t), t) for t in texts]


def test_choices_that_lost_their_letters_are_found_beside_lettered_ones():
    unlettered = ["Practice Questions", "What is bread?", "Food", "Metal", "Water", "Light", "Explanation: You eat it.",
                  "What is iron?", "A soft food", "A hard metal", "A cold drink", "A warm light", "Explanation: It is hard."]
    lettered = ["What is a tree?", "A. Plant", "B. Stone", "C. Cloud", "D. River", "Explanation: It grows."]
    assert arrange._suggest_questions(_lines(*unlettered), "article").count("| ") >= 2
    both = arrange._suggest_questions(_lines(*unlettered, *lettered), "article")
    assert both.startswith("q 1:") and "q 3:" in both


def test_a_brace_that_slipped_in_front_of_an_argument_goes_back():
    from fivehive_mcp.fhm.recover import clean_math
    assert clean_math(r"\dfrac}{\pi}{\left|b\right|} = \dfrac{\pi}{3") == r"\dfrac{\pi}{\left|b\right|} = \dfrac{\pi}{3}"
    assert clean_math(r"\sqrt}{x+1") == r"\sqrt{x+1}"
    assert clean_math(r"\dfrac{a}{b}{c}") == r"\dfrac{a}{b}{c}"


def test_a_formula_beyond_repair_does_not_cost_the_page(tmp_path):
    from types import SimpleNamespace
    from fivehive_mcp import batch, port
    config = SimpleNamespace(data_dir=tmp_path)
    source = {"title": "T", "normalized": [para("Introduction", "HEADING_1"), para(r"So we get $@\frac{a}{b\right)+\left[c$ here.")]}
    started = port.start(config, snapshot=source, content_type="article", destination={"subjectSlug": "s", "unitId": "u", "mode": "create"})
    numbers = batch.open_batch(config)
    name = numbers.add(started["job"], False)
    saved = []
    finish = lambda job: saved.append(job) or {"contentId": "c", "editorUrl": "/x", "status": "staged", "report": ""}
    assert "formula" in batch.advance(config, name, started["job"], finish) and not saved
    for _ in range(2):
        number = next(iter(batch.load(config).jobs[name]["open"]))
        out = batch.repair(config, [{"id": number, "keep": "cannot be told"}], finish)
    assert saved and "shown as typed" in out
