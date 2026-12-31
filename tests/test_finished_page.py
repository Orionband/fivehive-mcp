"""What a visitor sees: questions with their solutions, lists that count, credits without addresses."""
import json

from fivehive_mcp import repairs
from fivehive_mcp.fhm.autofix import fix_math
from fivehive_mcp.fhm.lint import lint
from fivehive_mcp.fhm.mathconv import convert_prose
from fivehive_mcp.fhm.parse import compile_article, parse_document
from fivehive_mcp.fhm.predraft import build_predraft


def para(text, style="NORMAL_TEXT", list_id=None, level=0, glyph="decimal", **marks):
    node = {"kind": "paragraph", "style": {"namedStyleType": style}, "runs": [{"content": text, "style": marks}] if text else []}
    if list_id:
        node["bullet"] = {"listId": list_id, "nestingLevel": level}
        node["listDefinition"] = {"startNumber": 1, **({"glyphType": glyph} if glyph else {"glyphSymbol": "•"})}
    return node


def picture(name):
    return {"kind": "paragraph", "nodeId": name, "style": {"namedStyleType": "NORMAL_TEXT"}, "runs": [{"kind": "image", "assetId": name}]}


def build(*nodes, **more):
    return build_predraft({"title": "Lesson", "normalized": list(nodes), **more}, content_type="article")


def questions(text):
    return [b for b in parse_document(text).blocks if b["t"] == "question"]


def said(lines):
    return [v for _, v in lines if v.strip()]


H = "HEADING_1"


def test_typed_numbers_join_questions_to_solutions():
    text = build(para("Practice Problems", H), para("Simplify:", "HEADING_2"), para("1) Baking bread"), para("2) Slicing bread"),
                 para("Compare:", "HEADING_2"), para("3) Toast and crumbs"), para("Solutions", H),
                 para("Question 1: Baking bread"), para("Heat the oven."), para("Question 2: Slicing bread"), para("Use a knife."), para("Question 3:"), para("They differ.")).text
    cards = questions(text)
    assert [said(c["stem"]) for c in cards] == [["Baking bread"], ["Slicing bread"], ["Toast and crumbs"]]
    assert [said(c["explanation"]) for c in cards] == [["Heat the oven."], ["Use a knife."], ["They differ."]]
    assert "# Solutions" not in text and "## Simplify" in text and "## Compare" in text


def test_list_numbers_join_and_a_shared_instruction_goes_with_each_question():
    text = build(para("Practice", H), para("Name a fruit.", list_id="a"), para("For Questions 2-3, name the color of each."), para("Lemon", list_id="b"), para("Plum", list_id="b"),
                 para("Solutions to Practice Problems", H), para("Apple", list_id="s"), para("because it grows on trees", list_id="s", level=1), para("Yellow", list_id="s"), para("Purple", list_id="s")).text
    cards = questions(text)
    assert [said(c["stem"])[-1] for c in cards] == ["Name a fruit.", "Lemon", "Plum"]
    assert ["For Questions" in " ".join(said(c["stem"])) for c in cards] == [False, True, True]
    assert said(cards[0]["explanation"]) == ["Apple", "1. because it grows on trees"]


def test_blank_lines_separate_questions_when_the_solutions_count_as_many():
    text = build(para("Practice", H), para("A hen lays an egg."), para("(a) Weigh it."), para("(b) Boil it."), para(""), para("A cow gives milk. Drink it."),
                 para("Solutions", H), para("1) Sixty grams, ten minutes."), para("2) Cheers.")).text
    cards = questions(text)
    assert [len(said(c["stem"])) for c in cards] == [3, 1]
    assert said(cards[1]["explanation"]) == ["Cheers."]


def test_short_practice_inside_a_lesson_is_joined_too():
    text = build(para("Basics", H), para("Try these before moving on."), para("Is ice cold?", list_id="q"), para("Is fire cold?", list_id="q"),
                 para("Solutions for Basics:"), para("Yes, it is frozen.", list_id="s"), para("No, it burns.", list_id="s"), para("Now we go on to steam.")).text
    assert [said(c["explanation"]) for c in questions(text)] == [["Yes, it is frozen."], ["No, it burns."]]
    assert "Now we go on to steam." in text and "Solutions for Basics" not in text


def test_counts_that_differ_join_nothing():
    text = build(para("Practice", H), para("1) Bake bread"), para("2) Slice bread"), para("3) Eat bread"), para("Solutions", H), para("1) Oven."), para("2) Knife.")).text
    assert "Oven." in text and "Knife." in text and "# Solutions" in text


def test_pictures_of_a_solution_travel_with_it():
    built = build(para("Practice", H), para("Name it.", list_id="q"), para("Draw it.", list_id="q"), picture("two"), para("Solutions", H),
                  para("A cube.", list_id="s"), picture("one"), para("As shown.", list_id="s"),
                  assets=[{"assetId": "two", "nodeId": "two"}, {"assetId": "one", "nodeId": "one"}])
    assert [b for b in parse_document(built.text).blocks if b["t"] == "image"] == []
    assert not [f for f in lint(built.text, expected_images=[1, 2]) if "order" in f.message or "Source image" in f.message]


def test_an_article_card_says_what_several_questions_share():
    text = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n::: question mcq\ntopic:\ncontent:\nA solution has a pH of 6.\nstem:\nWhat is it?\n- [x] Acid\n- [ ] Base\n:::\n"
    question = compile_article(parse_document(text)).content["blocks"][0]["data"]["questions"][0]
    assert question["question"]["value"].startswith("A solution has a pH of 6.") and question["question"]["value"].endswith("What is it?")
    assert question["content"]["value"] == ""


def test_a_list_goes_on_after_a_paragraph():
    text = build(para("Steps", H), para("Boil water", list_id="s"), para("This takes a while."), para("Add tea", list_id="s"), para("Wait again."), para("Pour", list_id="s")).text
    assert [line for line in text.split("\n") if line[:1].isdigit()] == ["1. Boil water", "2. Add tea", "3. Pour"]


def test_items_of_one_level_stay_on_one_level():
    text = build(para("Things", H), para("Animals", list_id="s"), para("Cat", list_id="s", level=3), para("Dog", list_id="s", level=3), para("Plants", list_id="s")).text
    assert "1. Animals\n   1. Cat\n   1. Dog\n2. Plants" in text


def test_a_heading_keeps_only_its_name():
    text = build(para("Moves", H), para("Shift up:\x0bThe graph moves up when a number is added to it.", H, "l"), para("It is easy to see."),
                 para("Shift left:\x0bThe graph moves left when a number is added inside.", list_id="l")).text
    heads = [b["text"] for b in parse_document(text).blocks if b["t"] == "heading"]
    assert heads == ["Moves", "Shift up", "Shift left"]
    assert "The graph moves left when a number is added inside." in text
    prose = build(para("Start", H), para("Welcome to the lesson!\x0bIn this lesson we will learn how bread is made and why it rises in the oven at all.", H)).text
    assert [b["text"] for b in parse_document(prose).blocks if b["t"] == "heading"] == ["Start"]


def test_credits_hide_their_address():
    for credit in ("(https://example.test/a_b)", "Credit to: https://example.test/a_b", "https://example.test/a_b"):
        text = build(para("Intro", H), picture("p"), para(credit + ("\x0bThen the text goes on." if credit[0] == "(" else "")), assets=[{"assetId": "p", "nodeId": "p"}]).text
        assert "caption: [Image Source](https://example.test/a_b)" in text
        assert ("Then the text goes on." in text) == (credit[0] == "(")


def test_a_question_about_the_figure_above_shows_it():
    text = build(para("Practice", H), picture("p"), para("Made in Desmos"), para("1. The figure above shows a cat. What is it?"), para("A. Cat"), para("B. Dog"), para("C. Cow"),
                 para("Answer: A"), assets=[{"assetId": "p", "nodeId": "p"}]).text
    assert said(questions(text)[0]["stem"])[:2] == ["[image 1]", "Made in Desmos"]


def test_letters_that_count_are_not_variables():
    assert convert_prose("Find (a) the root, (b) the slope, and (c) the area.").count("$@") == 0
    assert convert_prose("We skip it because A) it is long and B) you know it.").count("$@") == 0
    assert "a.k.a. the radius" in convert_prose("a distance r, a.k.a. the radius")
    assert "Questions 4 and 5" in convert_prose("Questions 4 and 5 refer to this.")
    assert "$@b$" in convert_prose("Solve for b (the base) first.")


def test_commands_that_lost_their_backslash():
    assert fix_math("a lt 0")[0] == r"a \lt 0"
    assert fix_math("/theta")[0] == r"\theta"
    assert fix_math("0 lt x leq 5")[0] == r"0 \lt x \leq 5"
    assert fix_math(r"\text{theta lt 5} + lt")[0] == r"\text{theta lt 5} + lt"
    assert fix_math(r"\pi/\theta")[0] == r"\pi/\theta"
    assert fix_math("x^2=4 to x=2")[0] == r"x^2=4 \to x=2"


def test_long_cells_break_their_lines_and_keep_their_words():
    cell = lambda t: {"paragraphs": [[{"content": t, "style": {}}]]}
    long = "Polar because the electrons of the bond are pulled toward the oxygen side of the whole molecule"
    text = build(para("Table", H), {"kind": "table", "rows": [[cell("x = 5"), cell("Kind")], [cell(long), cell(long)]]}).text
    row = next(l for l in text.split("\n") if r"\begin{array}" in l)
    pieces = [p for p in row.replace("\\\\", "\n").split("\n")]
    assert max(len(p) for p in pieces if "text" in p) < 110
    import re
    assert " ".join("".join(re.findall(r"\\text\{([^}]*)\}", row)).split()).count(long) >= 1


def test_choices_that_kept_some_of_their_letters():
    text = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n::: question mcq\ntopic:\nPick.\n- [x] one\n- [ ] B) two\n- [ ] C) three\n:::\n"
    options = compile_article(parse_document(text)).content["blocks"][0]["data"]["questions"][0]["options"]
    assert [o["value"]["value"] for o in options] == ["one", "two", "three"]


SHOTS = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n# Practice Section\n\n[image 1]\n\n[image 2]\n"
CARD = "::: question mcq\ntopic:\nWhat is $@x$?\n- [ ] one\n- [x] two\nexplanation:\nIt is two.\n:::"


def test_questions_that_are_only_pictures_are_typed():
    item = repairs.pictured(SHOTS)
    assert item and item.current == "[image 1]\n[image 2]"
    assert repairs.pictured(SHOTS.replace("[image 2]", "[image 2]\n\nSome words.")) is None
    assert repairs.judge(item, {"text": CARD})[0] is None                                   # one question for two pictures
    assert repairs.judge(item, {"text": CARD + "\n\n" + CARD.replace("[x]", "[ ]")})[0] is None      # no key
    value, problem = repairs.judge(item, {"text": CARD + "\n\n" + CARD})
    assert not problem
    assert len(questions(repairs.apply(SHOTS, [(item, value)]))) == 2


def test_a_question_nobody_can_answer_keeps_its_card():
    text = SHOTS.split("# Practice")[0] + CARD.replace("[x]", "[ ]").replace("explanation:\nIt is two.\n", "") + "\n"
    block = questions(text)[0]
    out = repairs.unkey(text, repairs.answer_item(text, block))
    card = questions(out)[0]
    assert card["kind"] == "frq" and said(card["stem"]) == ["What is $@x$?", "A. one", "B. two"]
    assert json.dumps(card)


def test_the_user_hears_about_questions_without_a_solution():
    from fivehive_mcp.batch import unsolved
    empty = SHOTS.split("# Practice")[0] + "::: question frq\ntopic:\nName it.\nexplanation:\n:::\n"
    assert "the source gives none" in unsolved(empty)[0]
    assert '"Solutions"' in unsolved(empty + "\n# Solutions\n\nA cube and more.\n")[0]
    assert unsolved(SHOTS.split("# Practice")[0] + CARD + "\n") == []


def test_a_row_break_before_the_letter_n_keeps_the_letter():
    assert "n=" in convert_prose(r"$@\begin{array}{c}\text{gives}\\n=5\end{array}$")


def test_a_set_without_a_time_gets_the_exam_pace(tmp_path, monkeypatch):
    from fivehive_mcp import batch, port
    draft = "---\ntype: mcq-set\ntitle: T\nauthors: A\ntime:\n---\n\n" + "\n\n".join([CARD] * 10) + "\n"
    (tmp_path / "draft.md").write_text(draft)
    monkeypatch.setattr(port, "resolve_job", lambda config, job: (tmp_path, {}))
    assert "15 minutes" in batch._paced(None, "x")
    assert "\ntime: 15\n" in (tmp_path / "draft.md").read_text()
    assert batch._paced(None, "x") == ""


def test_an_inferred_answer_the_explanation_speaks_against_is_asked_again():
    choices = ["Yes; metal expands when it is heated over a flame", "No; metal shrinks when it is cooled in the snow", "No; wood never changes its length"]
    item = repairs.Item(1, "answer", "", "Does it grow?", choices=choices, hint="Because metal expands when it is heated over a flame, the rod grows.")
    assert repairs.unsupported(item, "A") == ""
    assert "as A does and B does not" in repairs.unsupported(item, "B")
    item.hint = "The rod grows with heat."
    assert repairs.unsupported(item, "B") == ""


def test_a_unit_may_be_called_unit():
    from fivehive_mcp.server import _resolve_destination

    class Site:
        def get(self, path):
            return {"destinations": [{"id": "s", "title": "S", "units": [{"id": "waves", "title": "Waves"}, {"id": "u1", "title": "Unit 1"}]}]}
    assert _resolve_destination(Site(), "s", "unit waves")["unitId"] == "waves"
    assert _resolve_destination(Site(), "s", "Unit 1")["unitId"] == "u1"
