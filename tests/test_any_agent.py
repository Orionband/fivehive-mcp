"""Whatever program the AI runs in: real page names, no reviewers' comments, nothing lost when replies are cut or cut off."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from fivehive_mcp import batch, clients, port, recheck, server
from fivehive_mcp.fhm.parse import compile_article, parse_document
from fivehive_mcp.fhm.predraft import build_predraft
from fivehive_mcp.source_documents import snapshot_from_document


def par(text, style="NORMAL_TEXT", **run):
    return {"paragraph": {"elements": [{"textRun": {"content": text + "\n", "textStyle": {}, **run}}], "paragraphStyle": {"namedStyleType": style}}}


def google(*tabs, title="Shared folder of lessons"):
    return {"documentId": "abc", "title": title, "tabs": [{"tabProperties": {"tabId": f"t{n}", "title": name}, "documentTab": {"body": {"content": content}}}
                                                         for n, (name, content) in enumerate(tabs)]}


def title(document, tab):
    return parse_document(build_predraft(snapshot_from_document(document, None, [tab])).text).meta["title"]


BODY = [par("Introduction", "HEADING_1"), par("Water flows down the hill."), par("It ends in the sea."), par("Then it rains again.")]


# ---- names

@pytest.mark.parametrize("name, content, wanted", [
    ("07 — Rivers and Lakes", BODY, "Rivers and Lakes"),
    ("3) Rivers", BODY, "Rivers"),
    ("Rivers", BODY, "Rivers"),
    ("4.2 - Rivers", BODY, "Rivers"),
    ("Tab 2", [par("4.2: Rivers of Europe", "HEADING_1"), *BODY], "Rivers of Europe"),
    ("Draft", [par("4.2: Rivers of Europe", "HEADING_1"), *BODY], "Rivers of Europe"),
    ("Draft", [par("Rivers of Asia", "TITLE"), *BODY], "Rivers of Asia"),
])
def test_a_tab_is_named_after_itself_not_after_its_file(name, content, wanted):
    assert title(google(("First", BODY), (name, content)), "t1") == wanted


def test_a_document_of_one_tab_keeps_its_own_name():
    assert title(google(("Tab 1", BODY), title="Rivers and Lakes"), "t0") == "Rivers and Lakes"


def test_a_tab_without_any_name_is_asked_about():
    assert title(google(("Tab 1", BODY), ("Tab 2", BODY)), "t1") == "Tab 2"       # port_documents asks for a title of this form


# ---- breaks in table cells

def table(text):
    return compile_article(parse_document(f"---\ntype: article\ntitle: T\nauthors: A\n---\n\n{text}\n"), lambda n: "").content["blocks"][0]["data"]["content"]


def test_items_in_a_cell_get_rows_of_their_own():
    assert table("| Theorem | Other |\n| --- | --- |\n| Needs: 1. a hill<br>2. some rain | 1. a sea<br>2. a boat<br>3. a sail |") == [
        ["Theorem", "Other"], ["Needs: 1. a hill", "1. a sea"], ["2. some rain", "2. a boat"], ["", "3. a sail"]]


def test_sentences_and_wrapped_lines_stay_in_their_cell():
    assert table("| Name<br>(short) | Why |\n| --- | --- |\n| Birds | Birds sing.<br>They learn it early. |\n| Slope of the graph and<br>behavior of the rate | **a<br>B** |\n| Golgi Apparatus/<br>Complex | x |") == [
        ["Name\n(short)", "Why"], ["Birds", "Birds sing.\nThey learn it early."], ["Slope of the graph and\nbehavior of the rate", "a\nB"], ["Golgi Apparatus/\nComplex", "x"]]


# ---- comments

def suggested(text):
    return {**par(text), "paragraph": {**par(text)["paragraph"], "elements": [{"textRun": {"content": text + "\n", "suggestedInsertionIds": ["s1"], "textStyle": {}}}]}}


LONG = [par("Rivers carry water from the hills down to the sea all year round. " * 4)]


def test_an_edit_the_author_has_not_accepted_is_left_off_and_named():
    snapshot = snapshot_from_document(google(("A", BODY), ("B", [*BODY, *LONG, suggested("Add a map here")])), None, ["t1"])
    assert "map" not in build_predraft(snapshot).text and snapshot["proposed"] == ["Add a map here"]


def test_a_page_written_as_suggestions_is_still_a_page():
    snapshot = snapshot_from_document(google(("A", BODY), ("B", [suggested(t) for t in ("Rivers flow.", "Lakes do not.")])), None, ["t1"])
    assert "Lakes do not." in build_predraft(snapshot).text and not snapshot["proposed"]


PAGE = """---
type: article
title: Rivers
authors: A
---

# Rivers

Rivers carry water from the hills to the sea.

The water in rivers comes from rain in the hills.

{line}

Rivers and rain shape the hills.

Rain falls on the sea and on the hills, and rivers bring the water back.
"""


@pytest.mark.parametrize("line", ["I think you forgot to mention lakes.", "I’d move this, or did you mean rivers?", "Nice, but I don't see your source."])
def test_one_person_speaking_to_another_is_asked_about(line):
    doubt, = [d for d in recheck.doubts(PAGE.format(line=line)) if "comment left for the writer" in d.question]
    assert doubt.fixed == ""


def test_only_the_comment_leaves_its_paragraph():
    doubt, = recheck.doubts(PAGE.format(line="Rivers are long. I think you should say how long. They are also wide."))
    assert doubt.fixed == "Rivers are long. They are also wide."


@pytest.mark.parametrize("line", ["Rivers in Quadrant I and IV are shown to you.", "You should know that rivers bend.", "All Group I rivers bend, as you know.", "Elizabeth I is known for her rivers."])
def test_ordinary_lines_are_not_asked_about(line):
    assert not recheck.doubts(PAGE.format(line=line)) and not recheck.asides(PAGE.format(line=line))


@pytest.mark.parametrize("line", ["Needs a diagram, pls", "Marc can we double-check this", "I would cut this part."])
def test_a_line_apart_from_the_subject_is_shown_for_judgement(line):
    text = PAGE.format(line=line)
    assert recheck.asides(text) == [(13, line)]
    assert f"1:13 {line}" in recheck.sheet("1", text, "")


# ---- one batch, as the tools see it

@pytest.fixture
def lessons(tmp_path, monkeypatch):
    """Two saved documents of one chat, the first with a comment in it."""
    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(clients, "tight", False)
    numbers, jobs = batch.open_batch(config), []
    for n, text in enumerate([PAGE.format(line="Needs a diagram, pls"), PAGE.format(line="Rivers are old.") + "\n".join(f"\nRiver number {k} is $@{k} + x$ hills long." for k in range(400))], 1):
        name = f"0000000{n}-0000-4000-8000-000000000000"
        root = port.ports_root(config) / name
        root.mkdir()
        port._write_json(root / "job.json", {"jobId": name, "createdAt": str(n), "contentType": "article", "notes": [], "editorUrl": f"/edit/{n}"})
        port._write_json(root / "source.json", {})
        (root / "source.txt").write_text(text.replace("$@", "").replace("$", ""), encoding="utf-8")
        (root / "draft.md").write_text(text, encoding="utf-8")
        numbers.add(name, False)
        jobs.append(name)
    for entry in numbers.jobs.values():
        entry["saved"] = True
    numbers.save()
    monkeypatch.setattr(port, "check", lambda c, job: {"_text": (port.resolve_job(c, job)[0] / "draft.md").read_text(encoding="utf-8"), "_findings": [], "askUser": []})
    return SimpleNamespace(config=config, jobs=jobs, saved=[], finish=None)


def finisher(lessons, wait=0.0):
    def finish(job):
        time.sleep(wait)
        lessons.saved.append(job)
        return {"contentId": "c", "editorUrl": "/e", "status": "staged", "report": ""}
    return finish


def read_all(config):
    first = batch.read(config, 1)
    count = int(first.split("of ")[1].split("\n")[0])
    return [first, *(batch.read(config, n) for n in range(2, count + 1))]


def test_a_comment_is_dropped_saved_and_reported_in_one_call(lessons):
    pages = read_all(lessons.config)
    assert "Asides:\n1:13 Needs a diagram, pls" in pages[0]
    reply = batch.flag(lessons.config, [], ["1", "2"], ["1:13"], [], finisher(lessons))
    assert 'left off the page: "Needs a diagram, pls"' in reply and lessons.saved == [lessons.jobs[0]]
    assert "diagram" not in (port.resolve_job(lessons.config, "1")[0] / "draft.md").read_text(encoding="utf-8")
    assert batch.instructions(lessons.config).strip().startswith("Done.")


def test_only_a_line_that_was_offered_can_be_dropped(lessons):
    read_all(lessons.config)
    assert "not one of the lines under Asides" in batch.flag(lessons.config, [], ["1"], ["1:9"], [], finisher(lessons)) and not lessons.saved


def test_a_problem_below_a_dropped_comment_keeps_its_line(lessons):
    read_all(lessons.config)
    reply = batch.flag(lessons.config, [{"line": "1:15", "problem": "odd"}], ["1", "2"], ["1:13"], [], finisher(lessons))
    assert "Rivers and rain shape the hills." in reply and not lessons.saved       # saved together with the repair


def words(page):
    return [line.split(": ")[1].rstrip("]") for line in page.split("\n") if line.startswith("[part ")]


def test_what_a_client_cut_out_is_shown_again_before_the_check_counts(lessons, monkeypatch):
    monkeypatch.setattr(clients, "tight", True)
    seen = [w for page in read_all(lessons.config) for w in words(page)]
    assert len(set(seen)) == len(seen) > 4
    lost = seen.pop(2)
    reply = batch.flag(lessons.config, [], ["1", "2"], [], seen, None)
    assert f": {lost}]" in reply and "River number" in reply and len(reply) < 2 * clients.PART
    assert not batch.load(lessons.config).jobs["2"].get("checked")
    assert batch.flag(lessons.config, [], ["1", "2"], [], [lost], None) == ""
    assert batch.instructions(lessons.config).strip().startswith("Done.")


def test_forgotten_words_are_asked_for_and_never_block_for_good(lessons, monkeypatch):
    monkeypatch.setattr(clients, "tight", True)
    read_all(lessons.config)
    assert "give in seen the word" in batch.flag(lessons.config, [], ["1", "2"])
    for _ in range(3):
        batch.flag(lessons.config, [], ["1", "2"])
    jobs = batch.load(lessons.config).jobs
    assert jobs["2"]["checked"] and "look over this page yourself" in jobs["2"]["disclose"][-1]


def test_a_client_known_to_show_everything_is_asked_for_nothing(lessons):
    page = read_all(lessons.config)[0]
    assert "[part " not in page and "in seen" not in batch.instructions(lessons.config)
    assert batch.flag(lessons.config, [], ["1", "2"]) == ""


def test_documents_are_saved_side_by_side_without_losing_an_entry(lessons):
    began = time.monotonic()
    replies = batch.advance_all(lessons.config, [(str(n), job, None) for n, job in enumerate(lessons.jobs, 1)], finisher(lessons, 0.5))
    assert time.monotonic() - began < 0.95 and all(r.startswith("SAVED") for r in replies)
    assert all(e["saved"] for e in batch.load(lessons.config).jobs.values())


def test_an_error_on_one_document_leaves_the_others_alone(lessons):
    def finish(job):
        if job == lessons.jobs[0]:
            raise port.PortError("The website is away.")
        return finisher(lessons)(job)
    bad, good = batch.advance_all(lessons.config, [(str(n), job, None) for n, job in enumerate(lessons.jobs, 1)], finish)
    assert good.startswith("SAVED") and "The website is away." in batch._told(bad, lessons.jobs[0])


# ---- clients that stop waiting

CODEX = SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(client_info=SimpleNamespace(name="codex-mcp-client"))))
CLAUDE = SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(client_info=SimpleNamespace(name="claude-code"))))


@pytest.fixture
def slow(monkeypatch):
    monkeypatch.setenv("FIVEHIVE_MCP_REPLY_SECONDS", "0.1")
    monkeypatch.setattr(clients, "tight", False)
    calls, gate = [], threading.Event()

    def work():
        calls.append(1)
        gate.wait(5)
        return "the reply"
    yield SimpleNamespace(calls=calls, gate=gate, ask=lambda ctx=CODEX, args=1: clients.run(ctx, "tool", args, work, lambda: "WORKING"))
    gate.set()


def test_asking_again_joins_the_work_instead_of_repeating_it(slow):
    assert slow.ask() == slow.ask() == "WORKING"
    assert clients.pending(lambda: "WORKING") == "WORKING"
    slow.gate.set()
    assert slow.ask() == "the reply" and slow.calls == [1]
    assert clients.pending(lambda: "WORKING") is None


def test_the_waiting_reply_comes_with_port_status(slow, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "config", SimpleNamespace(data_dir=tmp_path))
    assert slow.ask() == "WORKING"
    slow.gate.set()
    assert server.port_status(ctx=CODEX) == "the reply"


def test_an_error_reaches_whoever_waits_and_is_not_kept(monkeypatch):
    def fails():
        raise ValueError("no such unit")
    for _ in range(2):
        with pytest.raises(ValueError, match="no such unit"):
            clients.run(CODEX, "tool", 2, fails, lambda: "WORKING")


def test_a_patient_client_simply_waits(slow):
    threading.Timer(0.4, slow.gate.set).start()
    assert slow.ask(CLAUDE) == "the reply" and clients.tight is False


def test_a_client_without_a_name_is_treated_with_care(monkeypatch):
    monkeypatch.setattr(clients, "tight", False)
    clients.meet(SimpleNamespace(session=None))
    assert clients.tight


# ---- sources

def test_documents_without_a_source_share_the_one_before_and_fetch_it_once(monkeypatch, tmp_path):
    from fivehive_mcp import source_download
    fetched = []
    monkeypatch.setattr(source_download, "download_docx", lambda ref, folder: fetched.append(ref) or tmp_path / "file.docx")
    monkeypatch.setattr(server, "config", SimpleNamespace(data_dir=tmp_path))
    ask = lambda **k: server.DocumentRequest(**k)
    found = server._with_sources([ask(source_file={"download_url": "u"}, tab="Tab 1"), ask(tab="Tab 2"), ask(source_file={"download_url": "u"}, tab="Tab 3"), ask(docx_path="/other.docx"), ask(tab="Tab 2")])
    assert [r.docx_path for r, _ in found] == [str(tmp_path / "file.docx")] * 3 + ["/other.docx"] * 2
    assert len(fetched) == 1 and [r.tab for r, _ in found][:3] == ["Tab 1", "Tab 2", "Tab 3"] and not any(r.source_file for r, _ in found)


def test_a_saved_docs_response_is_read_from_its_file(tmp_path):
    path = tmp_path / "doc.json"
    path.write_text("\ufeff" + json.dumps({"structuredContent": google(("A", BODY))}), encoding="utf-8")
    assert server._google_doc(str(path))["documentId"] == "abc"
    with pytest.raises(server.ToolError, match="path of a JSON file"):
        server._google_doc(str(tmp_path / "missing.json"))


def test_no_layout_to_read_says_what_to_do_instead(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "config", SimpleNamespace(data_dir=tmp_path))
    reply, = server.read_layouts()
    assert "nothing to read here" in reply


def test_a_page_fits_the_tightest_client(lessons, monkeypatch):
    monkeypatch.setattr(clients, "tight", True)
    assert all(len(page.encode()) < 10_240 for page in read_all(lessons.config))


def test_the_shell_shows_how_arguments_look():
    import asyncio
    from fivehive_mcp.cli import shape
    known = {t.name: t.input_schema for t in asyncio.run(server.mcp.list_tools())}
    assert shape(known["flag_lines"], known["flag_lines"]).startswith('{"checked": [text or number, ...], "problems"?: [{"line": text, "problem": text}, ...]')


def test_calls_that_share_a_name_are_one_chat(monkeypatch, tmp_path):
    from fivehive_mcp import session
    monkeypatch.setenv("FIVEHIVE_MCP_CHAT", "my chat")
    assert session.current(SimpleNamespace(data_dir=tmp_path)) == "named-my-chat"


def test_a_symbol_in_a_heading_is_not_called_a_missed_formula():
    from fivehive_mcp.reading import view
    text = PAGE.format(line="## Where f(x) is large\n\nHere $@f$ is large and $@f$ grows, so f is large.")
    assert [n for n, shown in view(text, "")] == [15]


def test_destinations_are_listed_without_everything_in_them(monkeypatch):
    unit = {"id": "u", "title": "Unit", "chapters": [{"id": "c", "title": "C"}], "tests": []}
    monkeypatch.setattr(server, "WebsiteClient", lambda config: SimpleNamespace(get=lambda path: {"destinations": [{"id": "s", "units": [dict(unit)]}]}))
    assert server.list_destinations()["destinations"][0]["units"] == [{**unit, "chapters": "1 (pass unit_id to list them)"}]
    assert server.list_destinations("s", "u")["destinations"][0]["units"] == [unit]


def test_a_new_chat_is_told_why_there_is_no_status(tmp_path, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    def unclear(*_):
        raise server.port.PortError("Several earlier chats left documents unfinished.")
    monkeypatch.setattr(server.port, "status", lambda *_: {})
    monkeypatch.setattr(server.batch, "load", unclear)
    with pytest.raises(ToolError, match="Several earlier chats"):
        server.port_status()
