"""The recheck shows how a page is arranged, and a port is not done without it."""
import json

import pytest

from fivehive_mcp import batch, recheck, repairs

HEAD = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n"
CARD = "::: question mcq\ntopic:\nWhich one floats?\n- [ ] Lead\n- [x] Cork\n- [ ] Iron\nexplanation:\n{}\n:::\n"


def shown(text, source="Which one floats?\nLead\nCork\nIron\n"):
    return "\n".join(recheck.sheet("1", HEAD + text, source))


def asked(text):
    """The questions a page raises, and the page after a yes to each."""
    found = [i for i in repairs.collect(HEAD + text, [], False, []) if i.kind == "ask"]
    fixed = [(item, repairs.judge(item, {"answer": "yes"})[0]) for item in found]
    return [i.problem for i in found], repairs.apply(HEAD + text, fixed)[len(HEAD):]


def test_a_question_swallowed_by_an_explanation_gets_its_card_back():
    whole = CARD.format("Cork is light.") + "\n" + CARD.format("Lead is dense.").replace("Which one floats?", "Which one sinks every time?").replace("[x]", "[ ]")
    lost = CARD.format("Cork is light.\n\nWhich one sinks every time?\nLead\nCork\nIron\nExplanation:\nLead is dense.")
    questions, page = asked(lost)
    assert len(questions) == 1 and "separate question" in questions[0] and page.split() == whole.split()


def test_a_label_inside_a_question_is_removed_on_yes():
    questions, page = asked(CARD.format("Cork is light.").replace("Which one", "content:\n**AP Physics**\nstem:\nWhich one"))
    assert "section label" in questions[0] and page.split() == CARD.format("Cork is light.").split()


def test_a_reason_for_one_choice_inside_another_gets_its_own_paragraph():
    questions, page = asked(CARD.format("A is incorrect. Lead sinks. (C) sinks as well.\n\nB is correct."))
    assert "goes on to C" in questions[0] and "Lead sinks.\n\nC sinks as well.\n\nB is" in page
    assert asked(CARD.format("A is incorrect. Lead sinks.\n\nThe metal shown by (C) sinks. That rules out (C)."))[0] == []
    assert asked(CARD.format("A is incorrect. Lead sinks.\n\nB is correct, unlike (A). It floats."))[0] == []


def test_words_set_as_math_among_choices_become_words():
    questions, page = asked(CARD.format("x").replace("Lead", "$@Heavy\\ lead$"))
    assert "just words" in questions[0] and "- [ ] Heavy lead" in page


def test_a_lost_choice_and_a_lost_heading_return_on_yes():
    card = CARD.format("Cork is light.")
    good = "# Metals\n\n# Heavy Metals\n\n" + card + "\n" + card + "\n" + card
    bad = "# Metals\n\nHeavy Metals\n\n" + card + "\n" + card + "\n" + card.replace("- [ ] Iron\nexplanation:\n", "explanation:\nIron\n\n")
    questions, page = asked(bad)
    assert len(questions) == 2 and page.split() == good.split()


def test_no_settles_a_question_and_other_answers_do_not():
    item = [i for i in repairs.collect(HEAD + "# Metals\n\nHeavy Metals\n\nText.\n", [], False, []) if i.kind == "ask"][0]
    assert repairs.judge(item, {"answer": "maybe"}) == (None, "answer yes or no")
    assert not [i for i in repairs.collect(HEAD + "# Metals\n\nHeavy Metals\n\nText.\n", [], False, [repairs.signature(item)]) if i.kind == "ask"]


def test_a_picture_used_twice_is_cached_whole(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fivehive_mcp import port
    data = b"\x89PNG\r\n\x1a\n" + b"x" * 2_000_000
    (tmp_path / "in").mkdir(); (tmp_path / "in" / "a.png").write_bytes(data)
    monkeypatch.setattr(port, "_mime", lambda found, hint: found == data or (_ for _ in ()).throw(port.PortError("half a file")))
    monkeypatch.setattr(port, "_source_images", lambda _: [{"assetId": "a", "n": 1}])
    for run in range(8):
        snapshot = {"documentId": "d", "revisionId": str(run), "imageDir": str(tmp_path / "in"), "assets": [{"assetId": "a", "localPath": str(tmp_path / "in" / "a.png")} for _ in range(6)]}
        assert port.cache_source_images(SimpleNamespace(data_dir=tmp_path), snapshot)["problems"] == []


def test_short_source_lines_left_out_are_listed_but_not_editor_labels():
    text = shown("Water is wet and it flows down.\n", "Density of Metals\nWater is wet and it flows down.\nWritten by Someone\nExplanation:\n")
    assert '"Density of Metals"' in text and "Written by" not in text and '"Explanation:"' not in text


@pytest.fixture
def one(tmp_path, monkeypatch):
    from types import SimpleNamespace
    config = SimpleNamespace(data_dir=tmp_path)
    (tmp_path / "draft.md").write_text(HEAD + CARD.format("Cork is light."))
    (tmp_path / "source.txt").write_text("Which one floats?\n")
    monkeypatch.setattr(batch.port, "resolve_job", lambda *_: (tmp_path, {"editorUrl": "/x"}))
    numbers = batch.load(config)
    numbers.jobs["1"] = {"job": "j", "unnamed": False, "next": 1, "open": {}, "settled": [], "disclose": [], "saved": True}
    numbers.save()
    return config


def test_a_port_is_not_done_until_the_check_was_opened_and_signed_off(one):
    assert "NOT YET CHECKED" in batch.instructions(one)
    assert "not recorded" in batch.flag(one, [], ["1"]) and "NOT YET CHECKED" in batch.instructions(one)
    batch.read(one, 1)
    assert batch.flag(one, [], ["1"]) == "" and "Done" in batch.instructions(one)


def test_the_check_waits_for_documents_that_are_not_saved(one, monkeypatch):
    from dataclasses import asdict
    numbers = batch.load(one)
    item = asdict(repairs.Item(3, "answer", "the source marks no answer", "Which one sinks?", choices=["Lead", "Cork"]))
    numbers.jobs["2"] = {**numbers.jobs["1"], "saved": False, "open": {"2.1": item}}
    numbers.jobs["3"] = {**numbers.jobs["1"], "saved": False, "layout": True}
    numbers.save()
    monkeypatch.setattr(batch, "layouts", lambda _: ["one page"])
    held = batch.read(one, 1)
    assert "NOT FINISHED: 2 of 3" in held and "NOT FINISHED" not in batch.instructions(one).split("\n")[0]
    assert "Which one sinks?" in held and "document 3 lost" in held and "2.1" in held.split("FIRST")[1] and "Page 1" not in held
    # Something that cannot be saved must not block the check for good.
    assert batch.read(one, 1).startswith("Page 1")


def test_a_range_can_be_rearranged_but_not_reworded(one):
    reply = batch.flag(one, [{"line": "1:7-15", "problem": "reason belongs elsewhere"}], [])
    assert "[1.1] lines 7-15" in reply and "::: question mcq" in reply
    item = repairs.Item(**batch.load(one).jobs["1"]["open"]["1.1"])
    moved = item.current.replace("- [ ] Iron\nexplanation:\nCork is light.", "- [ ] Iron\nexplanation:\nIron\n\nCork is light.").replace("- [ ] Iron\n", "")
    assert repairs.judge(item, {"text": moved})[0]
    assert "content changed" in repairs.judge(item, {"text": item.current.replace("light", "heavy")})[1]
    assert "‹" in repairs.judge(item, {"text": item.current.replace("Lead", "‹Lead›")})[1]


def test_only_a_short_label_can_be_removed_and_its_empty_field_goes_too(one):
    path = one.data_dir / "draft.md"
    path.write_text(HEAD + CARD.format("Cork is light.").replace("Which one", "content:\n**Section II**\nstem:\nWhich one"))
    line = path.read_text().split("\n").index("**Section II**") + 1
    batch.flag(one, [{"line": f"1:{line}", "problem": "stray label"}], [])
    item = repairs.Item(**batch.load(one).jobs["1"]["open"]["1.1"])
    value, problem = repairs.judge(item, {"remove": "names a section"})
    assert (value, problem) == ("", "")
    assert repairs.apply(path.read_text(), [(item, value)]) == HEAD + CARD.format("Cork is light.")
    item.current = "This sentence is longer than any label would ever need to be."
    assert repairs.judge(item, {"remove": "no"})[0] is None


def test_a_recheck_cannot_correct_the_author():
    source = "Thus the answer is (29, 5) because r=√(29) here. A broken word: ATP using light."
    assert batch._rewrites_author(source, "Thus the answer is $@(29, 5)$", r"Thus the answer is $@(\sqrt{29}, 5)$")
    assert not batch._rewrites_author(source, "Thus the answer is (29, 5)", "Thus the answer is $@(29, 5)$")
    assert not batch._rewrites_author(source, "Thus the answer is $@(2, 5)$", "Thus the answer is $@(29, 5)$")


def test_a_question_of_ordinary_shape_is_not_shown():
    text = shown(CARD.format("Cork is light."))
    assert text == ""


def test_a_possible_author_name_is_kept(one):
    path = one.data_dir / "draft.md"
    path.write_text("---\ntype: article\ntitle: T\nauthors: \n---\n\n# somehandle\n\nBody text.\n\n# Stray\n")
    batch.flag(one, [{"line": "1:7", "problem": "handle"}, {"line": "1:11", "problem": "stray"}], [])
    first, last = (repairs.Item(**batch.load(one).jobs["1"]["open"][k]) for k in ("1.1", "1.2"))
    assert batch._maybe_author(path.read_text(), first) and not batch._maybe_author(path.read_text(), last)
    assert "#" not in repairs.apply(path.read_text(), [(last, "")]).split("Body text.")[1]
