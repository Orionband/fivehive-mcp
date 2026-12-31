"""Carry several ports from import to saved draft with as few model turns as possible."""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict

from . import clients, port, reading, repairs, session
from .recheck import AUTHOR, asides
from .fhm import arrange
from .fhm.predraft import COVER_NOTE, LOST_TWINS, layout_lines
from .fhm.parse import parse_document
from .survival import _said

SPAN = 6000     # characters of a passage that may be rearranged in one reply
LIMIT = 40      # repairs shown per document in one reply
RESUMABLE = 24 * 3600   # seconds after which a closed chat's unfinished documents are no longer picked up


SAVERS = 3      # documents saved at once; each save opens its page in a browser of its own

_state = threading.RLock()      # those documents keep their entries in one file


class Batch:
    def __init__(self, path):
        self.path = path
        self.jobs = port._read_json(path, {})

    def add(self, job: str, unnamed: bool) -> str:
        if self.jobs:
            self.jobs = port._read_json(self.path, {})
        name = str(max(map(int, self.jobs), default=0) + 1)
        self.jobs[name] = {"job": job, "unnamed": unnamed, "next": 1, "open": {}, "settled": [], "disclose": [], "saved": False}
        self.save()
        return name

    def save(self):
        port._write_json(self.path, self.jobs)


def _own(config):
    root = config.data_dir / "batches"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{session.current(config)}.json"


def _take_over(config, job: str | None = None) -> None:
    """After a restart of the server the chat goes on with its numbered documents. They are taken over only when there is no doubt
    whose they are: the chat that had them is closed, and no other unfinished ones were left behind."""
    own, left = _own(config), []
    for path in own.parent.glob("*.json"):
        if time.time() - path.stat().st_mtime > RESUMABLE or session.elsewhere(config, path.stem):
            continue
        jobs = port._read_json(path, {})
        if any(entry["job"] == job for entry in jobs.values()) if job else not all(entry.get("checked") for entry in jobs.values()):
            left.append(path)
    if len(left) > 1:
        raise port.PortError("Several earlier chats left documents unfinished, so the numbers could mean any of them. Import the documents of this chat again with port_documents.")
    if left:
        left[0].replace(own)


def load(config, job: str | None = None) -> Batch:
    """The numbered documents of this chat. Other chats have their own, with the same numbers."""
    own = _own(config)
    if not own.exists():
        _take_over(config, job)
    return Batch(own)


def open_batch(config) -> Batch:
    """Continue the numbering while something is unfinished; otherwise start again at 1."""
    batch = Batch(_own(config))
    if not batch.path.exists():
        batch.save()        # a chat that starts with an import has nothing to take over
    stale = batch.path.exists() and time.time() - batch.path.stat().st_mtime > RESUMABLE
    if batch.jobs and (stale or all(entry["saved"] for entry in batch.jobs.values())):
        batch.jobs = {}
    return batch


@contextmanager
def _entry(config, name: str):
    """One document's entry, read, changed and written while nobody else does."""
    with _state:
        batch = load(config)
        yield batch.jobs[name]
        batch.save()


def job_named(config, number: str) -> str | None:
    """The job behind a document number, which is what the replies call it."""
    return load(config).jobs.get(number, {}).get("job")


def standing(config) -> list[str]:
    """One line for each document of this chat."""
    out = []
    for name, entry in load(config).jobs.items():
        state = port.resolve_job(config, entry["job"])[1]
        out.append(f"{name}: " + ("layout lost" if entry.get("layout") else f"{len(entry['open'])} repair(s) open" if entry["open"] else "not saved" if not entry["saved"]
                                 else f"saved, {'checked' if entry.get('checked') else 'not checked'}, {state.get('editorUrl')}"))
    return out


def working(config) -> str:
    """What to say when the work takes longer than a client waits for a reply."""
    jobs = load(config).jobs
    done = f"{sum(entry['saved'] for entry in jobs.values())} of {len(jobs)} documents are saved so far. " if jobs else ""
    return f"STILL WORKING, nothing is lost. {done}Call port_status now: it waits for the rest and gives the reply this call would have given. Do not start anything again."


PAGE = 23_000       # characters of outlines in one tool result

LAYOUT_HELP = """The layout marks of these documents (heading levels, bullets, choice letters, answer keys) are lost or shuffled. Each line of the source is numbered; long ones are cut with "…". Say which lines are what, one entry per line, only with these words. Line numbers may be lists and ranges (3, 7-9).
title: / authors: the line that has it. (Take the title line out of the headings.)
h1: / h2: every heading of an article: h1 for the main sections, the introduction and the practice among them; h2 for sections inside a main section (h3 only where there is clearly a third level). "h?" marks what the source styles as a heading, which may be wrong
list: / steps: items of a bulleted / numbered list (the line that introduces a list is not an item). "-?" marks lines that read like a list; they become one without being named. Check that the last one still belongs to it. Lists that follow no colon, such as key points under a heading, are not marked: name those
text: "-?" lines that are ordinary text after all
drop: labels that do not belong on the page: the repeated title, topic numbers, bylines, names of reviewers, "Answers", dividers. Credits of pictures stay
q: stem lines | choice lines | correct letter or ? | explanation lines    (once per multiple-choice question, in order; a figure or table it needs is part of the stem)
   Example: q: 12-13 | 14-17 | B | 40-44. Leave out the explanation where the outline says it is already matched, and write ? when nothing there says which choice is correct.
   A question that exists only as a picture: q 7: 21 | A-D | ? | Let g be the    where 7 is the number printed in the picture (they may be out of order) and the last part its first printed words. Open the sheet first.
written: question lines | solution lines    (a practice question of an article that has no choices; without a solution leave that empty)
shared: 20-22 for 4-8    (a passage, table or figure used by q 4 to q 8)
frq: stimulus 2-4 | part A 5, 7 | 1 point 6 | 1 point 8 | part B 9 | 2 points 10    (one line per free-response question of an FRQ set)
   A part holds only what students are asked, sub-parts i, ii included. Every worked solution goes into a points entry, together with the line that awards its points. So where 5 asks, 6-7 solve, 8 says "1 point for ...", 9 asks, 10 solves and awards: part A 5, 9 | 1 point 6-8 | 1 point 10. Without points in the source use 1. Totals and notes are not entries: add their lines to the entry above.
directions: lines
Every other line of an article stays a paragraph. In a set, every line needs a place.
Where a layout is suggested, it is used as it stands: send only what is missing (an article's title, headings and further lists) and the entries that change (same q number replaces, "q 5: none" removes). For a set, reply ok if it is right.
Go through each document once from top to bottom and write the entries as you go. There is no need to weigh them twice: whatever contradicts the text is reported back."""


def layouts(config) -> list[str]:
    """The outlines of documents waiting for a layout, packed into pages."""
    out, page, limit = [], LAYOUT_HELP + "\n", reading.TIGHT if clients.tight else PAGE
    for name, entry in load(config).jobs.items():
        if not entry.get("layout"):
            continue
        root, state = port.resolve_job(config, entry["job"])
        found = layout_lines(port._read_json(root / "source.json", {}), state["contentType"])
        lines = arrange.outline(found, state["contentType"]).split("\n")
        pictures = _pictures(root, found) if state["contentType"] == "mcq-set" else ""
        head = f"\n== {name} ({state['contentType']}){pictures}"
        if len(page) + sum(map(len, lines)) > limit and len(page) > limit / 2:
            out.append(page)
            page = ""
        page += head + "\n"
        suggested = "\n".join(s for s in arrange.suggest(found, state["contentType"]).split("\n") if s and not s.startswith("list:"))
        if suggested:
            page += "Suggested:\n" + suggested + "\n"
        for line in lines:
            if len(page) + len(line) > limit:
                out.append(page)
                page = f"== {name} (continued)\n"
            page += line + "\n"
    return out + [page] if page.strip() and page.strip() != LAYOUT_HELP else out


def sheets(page: str) -> list[str]:
    """Picture sheets a page of outlines refers to."""
    return re.findall(r"each is labelled with its line number: (\S+\.png)", page)


def _pictures(root, found) -> str:
    """Pictures standing in a row with no text between them may each be a question: one sheet shows them all."""
    alone = [n for n in range(1, len(found) + 1) if found[n - 1].record.kind == "image"
             and any(0 < m <= len(found) and found[m - 1].record.kind == "image" for m in (n - 1, n + 1))]
    if len(alone) < 3:
        return ""
    path = contact_sheet(root, [(n, found[n - 1].record.asset) for n in alone])
    return f". Lines {arrange._ranges(alone)} are pictures. Look at them first, each is labelled with its line number: {path}" if path else ""


def contact_sheet(root, wanted: list[tuple[int, str]], word: str = "line") -> str:
    from PIL import Image, ImageDraw, ImageFont
    files = {a["assetId"]: a.get("localPath") for a in port._read_json(root / "source.json", {}).get("assets", [])}
    width, gap, tiles = 700, 12, []
    for number, asset in wanted:
        try:
            with Image.open(files.get(asset) or "") as picture:
                picture = picture.convert("RGBA")
                base = Image.new("RGBA", picture.size, "white")
                base.alpha_composite(picture)
                picture = base.convert("RGB")
        except (OSError, ValueError):
            return ""
        picture.thumbnail((width, 520))
        tile = Image.new("RGB", (width, picture.height + 34), "white")
        tile.paste(picture, (0, 34))
        ImageDraw.Draw(tile).text((4, 2), f"{word} {number}", fill="red", font=ImageFont.load_default(26))
        tiles.append(tile)
    heights, spots = [0, 0], []
    for tile in tiles:
        column = heights.index(min(heights))
        spots.append((column * (width + gap), heights[column]))
        heights[column] += tile.height + gap
    sheet = Image.new("RGB", (2 * width + gap, max(heights)), "#cccccc")
    for tile, spot in zip(tiles, spots):
        sheet.paste(tile, spot)
    path = root / "pictures.png"
    sheet.save(path)
    return str(path)


def join_keys(config, imported: list[tuple[str | None, str | None, str]]) -> tuple[set[str], list[str]]:
    """Give each multiple-choice set without answers the key that stands in a document or tab of its own: (jobs used up, what to say)."""
    used, said = set(), []
    for at, (path, tab, job) in enumerate(imported):
        root, state = port.resolve_job(config, job)
        if state["contentType"] != "mcq-set":
            continue
        cards = [b for b in parse_document((root / "draft.md").read_text(encoding="utf-8")).blocks if b["t"] == "question"]
        if len(cards) < 3 or sum(any(c["correct"] for c in b["choices"]) for b in cards) > len(cards) / 2:
            continue
        for other_path, _, other in imported[at + 1:] + imported[:at]:
            source = port._read_json(port.resolve_job(config, other)[0] / "source.json", {})
            if other not in used and arrange.is_key_only(layout_lines(source, "mcq-set")) and port.attach_key(config, job, source):
                used.add(other)
                break
        else:
            key = _key_among_tabs(path, {t for p, t, _ in imported if p == path})
            if not key or not port.attach_key(config, job, key[1]):
                continue
        said.append(f"The answer key of {len(cards)} questions was matched to its set ({tab or 'the set'}) and is not a page of its own.")
        mixed = [n[len("Out of order: "):] for n in port.resolve_job(config, job)[1].get("notes", []) if n.startswith("Out of order: ")]
        if mixed:
            said.append("tell the user: " + "; ".join(mixed) + ". The answers were matched by what they say")
    return used, said


def _key_among_tabs(path: str | None, listed: set) -> tuple[str, dict] | None:
    """The tab of a file, not asked for, that holds only answers."""
    from pathlib import Path
    from .docx_source import list_tabs, snapshot_from_docx
    if not path or None in listed or not Path(path).expanduser().is_file():
        return None
    source = Path(path).expanduser()
    for number, opening in enumerate(list_tabs(source), 1):
        if not {f"Tab {number}", opening} & listed:
            key = snapshot_from_docx(str(source), f"Tab {number}")
            if arrange.is_key_only(layout_lines(key, "mcq-set")):
                return f"Tab {number}", key
    return None


def needs_layout(config, name: str) -> bool:
    batch = load(config)
    root, state = port.resolve_job(config, batch.jobs[name]["job"])
    found = layout_lines(port._read_json(root / "source.json", {}), state["contentType"])
    kind = state["contentType"]
    draft = (root / "draft.md").read_text(encoding="utf-8")
    lost = arrange.lost(draft, found, kind)
    if lost and kind == "article":
        plan = arrange.own_layout(found, draft)
        if plan:
            port.rearrange(config, batch.jobs[name]["job"], plan)
            lost = False        # an answer the source does not mark is asked for on its own
    suggested = arrange.suggest(found, kind) if lost else ""
    if suggested and kind != "article":       # an article also has headings and lists, which only a reader can place
        # A suggestion that uses every line and agrees with the key needs nobody's judgement.
        plan = arrange.read("title: 1" if arrange.is_title(found[0]) else "", found, suggested)
        # Short lines no question needs are titles and credits. They are left off, and the user is told which.
        left = arrange.unplaced(plan, found)
        labels = [n for n in left if len(found[n - 1].text.split()) <= 14 and not found[n - 1].text.rstrip().endswith(("?", ":")) and found[n - 1].record.kind != "image"]
        if len(labels) <= 6:
            plan.drop += labels
        if not arrange.check(plan, found, kind):
            if labels:
                batch.jobs[name]["disclose"].append("left off the page as labels: " + "; ".join(f'"{found[n - 1].text}"' for n in labels))
            port.rearrange(config, batch.jobs[name]["job"], plan)
            batch.jobs[name]["unnamed"] = batch.jobs[name]["unnamed"] and not plan.title
            lost = False
    batch.jobs[name]["layout"] = lost
    batch.save()
    return lost


def arrange_all(config, replies: list[dict], finish) -> str:
    """Build each page from its layout, or say what in the layout contradicts the text."""
    out = []
    for reply in replies:
        batch = load(config)
        name = str(reply["document"]).strip()
        entry = batch.jobs.get(name)
        if not entry or not entry.get("layout") and not entry.get("arranged"):
            out.append(f"{name}: no layout is needed")
            continue
        root, state = port.resolve_job(config, entry["job"])
        kind = state["contentType"]
        found = layout_lines(port._read_json(root / "source.json", {}), kind)
        entry["tries"] = entry.get("tries", 0) + 1
        batch.save()
        try:
            plan = arrange.read(reply["layout"], found, arrange.suggest(found, kind))
            wrong = arrange.check(plan, found, kind)
            if kind == "article" and not plan.headings and sum(l.record.kind == "heading" for l in found) > 1:
                wrong.append("no headings are named; suggestions never include them")
            source = _said((root / "source.txt").read_text(encoding="utf-8"))
            if plan.title and _said(plan.title) not in source:
                wrong.append("the title is not in the source's words")
            unknown = [a for a in arrange._names(plan.authors) if _said(a) not in source]
            if unknown:
                wrong.append(f"the source does not name {', '.join(unknown)}")
        except arrange.LayoutError as error:
            wrong = [str(error)]
        if wrong:
            out.append(f"== {name}: layout not used. " + "; ".join(wrong) + ". Send the whole layout of this document again.")
            continue
        port.rearrange(config, entry["job"], plan)
        batch = load(config)
        entry = batch.jobs[name]
        # A second look may find the layout wrong, so it can be sent again; repairs then start over.
        entry["layout"], entry["arranged"], entry["open"], entry["saved"], entry["checked"] = False, True, {}, False, False
        entry["unnamed"] = entry["unnamed"] and not plan.title
        invented = sum(len([1 for k, _ in f if isinstance(k, float)]) for f in plan.frqs)
        if invented and not re.search(r"\d\s*points?\b", (root / "source.txt").read_text(encoding="utf-8"), re.I):
            entry["disclose"].append("the source gives no points; every solution entry was given 1 point")
        batch.save()
        out.append(f"== {name}\n" + advance(config, name, entry["job"], finish))
    return "\n\n".join(out)


def outline(text: str) -> str:
    doc = parse_document(text)
    questions = [b for b in doc.blocks if b["t"] == "question"]
    keys = "".join(next((chr(65 + i) for i, c in enumerate(q["choices"]) if c["correct"]), "?") if q["choices"] else "-" for q in questions)
    written = [b for b in doc.blocks if b["t"] == "frq"]
    parts = [f'"{doc.meta.get("title", "")}"', f'author: {doc.meta.get("authors") or "none given"}']
    heads = sum(b["t"] == "heading" for b in doc.blocks)
    if heads:
        parts.append(f"{heads} headings")
    if questions:
        parts.append(f"{len(questions)} questions, key {keys}" + (" (- is a written response)" if "-" in keys else ""))
    if written:
        parts.append(f"{len(written)} FRQs, points " + "/".join(f'{sum(c["points"] for p in q["parts"] for c in p["criteria"]):g}' for q in written))
    return "; ".join(parts)


def _paced(config, job: str) -> str:
    """A set without a time gets the pace of the AP exams, and the user is told; nothing has to wait for it."""
    path = port.resolve_job(config, job)[0] / "draft.md"
    text = path.read_text(encoding="utf-8")
    blocks = parse_document(text).blocks
    asked, written = sum(b["t"] == "question" for b in blocks), sum(b["t"] == "frq" for b in blocks)
    if not re.search(r"^time:[ \t]*$", text.split("\n---", 1)[0], re.M) or not asked + written:
        return ""
    minutes = max(5, 5 * round((1.5 * asked + 15 * written) / 5))
    path.write_text(re.sub(r"^time:[ \t]*$", f"time: {minutes}", text, count=1, flags=re.M), encoding="utf-8", newline="\n")
    return f"no time limit was given, so it is set to {minutes} minutes, the pace of the AP exams; change it if you want another"


def unsolved(text: str) -> list[str]:
    """Cards that show nothing after a student answers, and solutions that found no card."""
    from .fhm.pairing import SOLVED
    blocks = parse_document(text).blocks
    empty = [k for k, b in enumerate(blocks) if b["t"] == "question" and not any(v.strip() for _, v in b["explanation"])]
    if not empty:
        return []
    apart = next((b["text"] for b in blocks if b["t"] in {"heading", "para"} and SOLVED.match(b["text"].strip(" *_"))), None)
    count = sum(b["t"] == "question" for b in blocks)
    return [f"{len(empty)} of {count} questions have no explanation in their card" + (f'; the section "{apart}" could not be matched to them one by one and stayed article text' if apart else "; the source gives none")]


def unfinished(text: str) -> list[str]:
    """Sentences that end on a word nothing can end on, unless an equation, list or figure completes them."""
    blocks = parse_document(text).blocks
    passages = []
    for block, following in zip(blocks, blocks[1:] + [{"t": "end"}]):
        if block["t"] == "para":
            passages.append((block["text"], following["t"] in {"list", "image", "code", "math"} or following.get("text", "").startswith("$@")
                             and "\\begin" not in following["text"]))
        elif block["t"] == "question":
            stem = [v for _, v in block["stem"]]
            passages += [(v, w.startswith(("$@", "[image", "-")) and "\\begin" not in w) for v, w in zip(stem, stem[1:] + ["- choices" if block["choices"] else ""])]
    return [v.strip()[-60:] for v, completed in passages if not completed and len(v.split()) > 5
            and re.search(r"\b(?:a|an|the|of|with|to|and|or|by|for|in|is|at)$", v.strip())]


def _source_prose(root) -> str:
    path = root / "source.txt"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def advance_all(config, documents: list[tuple[str, str, dict | None]], finish) -> list:
    """Advance several (name, job, rejected) at once, in their order. An error takes the place of the reply it prevented."""
    def one(document):
        name, job, rejected = document
        try:
            return advance(config, name, job, finish, rejected)
        except Exception as error:
            return error
    if len(documents) < 2:
        return [one(d) for d in documents]
    with ThreadPoolExecutor(max_workers=SAVERS) as pool:
        return list(pool.map(one, documents))


def advance(config, name: str, job: str, finish, rejected: dict | None = None) -> str:
    """Check one document; list what needs judgement, or save it."""
    paced = _paced(config, job)
    if paced:
        with _entry(config, name) as entry:
            entry["disclose"].append(paced)
    checked = port.check(config, job)
    text = checked["_text"]
    root, state = port.resolve_job(config, job)
    with _state:
        entry = load(config).jobs[name]
    items = repairs.collect(text, checked["_findings"], entry["unnamed"], entry["settled"], state.get("notes", []))
    evident = [(i, i.evident) for i in items if i.kind == "answer" and i.evident]
    if evident:
        (root / "draft.md").write_text(repairs.apply(text, evident), encoding="utf-8", newline="\n")
        with _entry(config, name) as entry:
            entry["disclose"] += [f"answer {letter} was taken from the last line of the explanation, not marked in the source: {i.current[-90:]}" for i, letter in evident]
        return advance(config, name, job, finish, rejected)
    if items:
        shown = []
        with _entry(config, name) as entry:
            entry["open"] = {}
            for item in items[:LIMIT]:
                if item.kind == "pictures":
                    assets = {i["n"]: i["assetId"] for i in state.get("images", [])}
                    item.hint = contact_sheet(root, [(int(n), assets.get(int(n), "")) for n in re.findall(r"\d+", item.current)], "image")
                    if not item.hint:
                        continue
                number = f'{name}.{entry["next"]}'
                entry["next"] += 1
                entry["open"][number] = asdict(item)
                reason = (rejected or {}).get(repairs.signature(item))
                shown.append(repairs.show(item, number) + (f"\n  your last reply was not used: {reason}" if reason else ""))
            entry["text"] = text
        more = f"\n({len(items) - LIMIT} more after these)" if len(items) > LIMIT else ""
        return "\n".join(shown) + more
    result = finish(job)
    with _entry(config, name) as entry:
        entry["open"], entry["text"] = {}, text
        entry["saved"] = bool(result.get("contentId"))
    if not entry["saved"]:
        return "NOT SAVED: " + result["report"]
    lines = [f'SAVED {outline(text)}', f'  {result.get("editorUrl")}']
    if result["status"] != "staged":
        problems = re.findall(r"^- (.*\[field: .*)$", result["report"], re.M)
        for p in problems[:8]:
            # Nothing on a phone-width page is repaired by changing its text.
            lines.append(f"  tell the user, nothing to repair: {p.split(' [field:')[0]}" if "(phone width)" in p else f"  rendering problem: {p}")
        if "WARNING: the saved copy" in result["report"]:
            lines.append("  the saved copy does not match the draft; call finish_port again")
    left = sum("Practice content" in f.message for f in checked["_findings"])
    if left:
        lines.append(f"  tell the user: {left} line(s) under a practice heading read as a worked example and stayed article text")
    lines += [f"  tell the user: {t}" for t in unsolved(text)]
    taken = [n.split(": ", 1)[1] for n in state.get("notes", []) if n.startswith(("Removed editorial credit line: ", "Removed heading or section label: "))]
    if taken:
        lines.append("  tell the user: left off the page as credits or labels: " + "; ".join(f'"{n[:90]}"' for n in dict.fromkeys(taken)))
    lines += [f"  tell the user: the text before the directions was left off as a cover page: {n[len(COVER_NOTE):]}" for n in state.get("notes", []) if n.startswith(COVER_NOTE)]
    twins = next((n.rsplit(" ", 1)[1] for n in state.get("notes", []) if n.startswith(LOST_TWINS)), None)
    if twins:
        lines.append(f'  tell the user: removed {twins} "[equation]" marks that stood directly after the same formula in typed form')
    marked, silent = text.count("[equation]"), len(re.findall(r"(?<=[a-z,]) [.,](?=\s|$)|\(\s*\)", _source_prose(root)))
    if marked or silent > 2:
        lines.append("  tell the user: formulas are missing in the source itself and cannot be restored: "
                     + " and ".join(p for p in (f'{marked} places say "[equation]"' if marked else "", f"about {silent} sentences have a gap" if silent > 2 else "") if p))
    proposed = port._read_json(root / "source.json", {}).get("proposed", [])
    if proposed:
        shown = "; ".join(f'"{p[:90]}"' for p in proposed[:4]) + (f" and {len(proposed) - 4} more" if len(proposed) > 4 else "")
        lines.append(f"  tell the user: suggested edits the author has not accepted were left off the page: {shown}")
    lines += [f'  tell the user: the source stops mid-sentence: "...{cut}"' for cut in unfinished(text)]
    tell = [re.sub(r"^Line \d+: ", "", a).split(". ")[0] for a in checked["askUser"]] + entry["disclose"]
    lines += [f"  tell the user: {t}" for t in dict.fromkeys(tell)]
    return "\n".join(lines)


def _finished(config) -> list[tuple[str, str, str, str]]:
    out = []
    for name, entry in load(config).jobs.items():
        if entry["saved"]:
            root, _ = port.resolve_job(config, entry["job"])
            text = (root / "draft.md").read_text(encoding="utf-8")
            out.append((name, parse_document(text).meta.get("title", ""), text, (root / "source.txt").read_text(encoding="utf-8"), entry.get("inferred", [])))
    return out


def _pages(config) -> list[str]:
    return reading.pages(_finished(config), reading.TIGHT if clients.tight else reading.PAGE)


def _marked(batch: Batch, number: int, page: str) -> str:
    """The page with a word after each part, kept with the documents the part is about."""
    out, last = [], None
    for n, part in enumerate(clients.parts(page), 1):
        about = [name for name in re.findall(r"^(?:== )?(\d+)[ :]", part, re.M) if name in batch.jobs]
        key, taken = f"{number}.{n}", {w for e in batch.jobs.values() for k, w in e.get("parts", {}).items() if k != f"{number}.{n}"}
        word = clients.word(part, taken)
        for name in {*about, *([last] if last else [])}:
            batch.jobs[name].setdefault("parts", {})[key] = word
        last = about[-1] if about else last
        out.append(f"{part.rstrip()}\n[part {key}: {word}]")
    return "\n".join(out)


def read(config, page: int) -> str:
    pages = _pages(config)
    if not 1 <= page <= len(pages):
        raise port.PortError(f"There are {len(pages)} pages to read.")
    batch = load(config)
    # Checking before everything is saved leaves the rest forgotten. A second request is let through: some may not be possible to save.
    unsaved = [entry for entry in batch.jobs.values() if not entry["saved"] and (entry["open"] or entry.get("layout"))]
    if any(page not in entry.get("held", []) for entry in unsaved):
        for entry in unsaved:
            entry["held"] = [*entry.get("held", []), page]
        batch.save()
        return "Not yet: this check comes last, and some documents are not saved." + _open_repairs(batch.jobs) + instructions(config)
    for entry in batch.jobs.values():
        entry["read"], entry["pages"] = sorted({*(entry.get("read") or []), page}), len(pages)
    shown = _marked(batch, page, pages[page - 1]) if clients.tight else pages[page - 1]
    batch.save()
    head = f"Page {page} of {len(pages)}\n"
    return head + ("Each part ends in a word; give flag_lines every word you saw in seen. If your client cut something out, go on: flag_lines shows it again. Do not reread pages or open drafts for it.\n" if clients.tight else "") + shown


def _span(name: str, entry: dict, lines: list[str], first: int, last: int, problem: str) -> tuple[str, str]:
    """Several lines whose arrangement is wrong, as one repair."""
    current = "\n".join(lines[first - 1:last])
    if len(current) > SPAN:
        return "", f"{name}:{first}-{last}: too long to rewrite in one reply; flag only the lines around the fault"
    item = repairs.Item(first, "lines", problem, current, last_line=last, flagged=True)
    ident = f'{name}.{entry["next"]}'
    entry["next"] += 1
    entry["open"][ident] = asdict(item)
    entry["saved"] = False
    return ident, repairs.show(item, ident)


def _maybe_author(text: str, item: repairs.Item) -> bool:
    lines = text.split("\n")
    body = lines.index("---", 1) + 1
    first = next((n for n, line in enumerate(lines[body:], body + 1) if line.strip()), 0)
    return item.line == first and not parse_document(text).meta.get("authors")


def _rewrites_author(source: str, current: str, value: str) -> bool:
    """A flagged passage that already says what the source says lost nothing, so a reply may not say something else."""
    before, after = _said(repairs._unmarked(current)), _said(repairs._unmarked(value))
    if sorted(before) == sorted(after):
        return False
    whole = _said(source)
    return all(_said(part) in whole for part in repairs._unmarked(current).split("\n"))


def _unseen(config, batch: Batch, checked: list[str], seen: list[str]) -> str:
    """Parts of the check that did not reach the reader, shown again, for the documents said to be checked."""
    words = {w for s in seen for w in re.findall(r"[a-z]{3,}", s.lower())}
    lost: dict[str, str] = {}
    for name in checked:
        entry = batch.jobs.get(str(name).strip())
        if not entry or len(entry.get("read") or []) < entry.get("pages", 1):
            continue
        entry["seen"] = sorted({*entry.get("seen", []), *words})
        missing = {k: w for k, w in entry.get("parts", {}).items() if w not in entry["seen"]}
        if missing and missing == entry.get("missing"):
            entry["stuck"] = entry.get("stuck", 0) + 1
        entry["missing"] = missing
        if missing and entry.get("stuck", 0) < 2:
            lost |= missing
        elif missing:
            entry["disclose"].append("parts of its last check did not reach the AI, so look over this page yourself")
    if not lost:
        return ""
    if not any(e.get("seen") for e in batch.jobs.values()):
        return "Nothing is recorded as checked yet: give in seen the word at the end of every part you read, such as maple from [part 1.2: maple]."
    pages, again, size = _pages(config), [], 0
    for key in sorted(lost, key=lambda k: [int(n) for n in k.split(".")]):
        page, part = (int(n) for n in key.split("."))
        found = clients.parts(pages[page - 1])[part - 1:part] if page <= len(pages) else []
        if found and (not again or size + len(found[0]) < 2 * clients.PART):
            again.append(f"{found[0].rstrip()}\n[part {key}: {lost[key]}]")
            size += len(found[0])
    return ("Not recorded as checked: your client cut these parts out before you saw them. Read them, then call flag_lines once more with the same documents "
            "and these words in seen.\n" + "\n".join(again))


def _drop_comments(config, batch: Batch, comments: list[str]) -> tuple[dict[str, list[int]], list[str]]:
    """Take the lines a reader calls comments off their pages: (document -> line numbers), and what could not be done."""
    gone: dict[str, list[int]] = {}
    out = []
    for label in comments:
        name, _, number = label.strip().partition(":")
        entry = batch.jobs.get(name)
        path = port.resolve_job(config, entry["job"])[0] / "draft.md" if entry else None
        offered = dict(asides(path.read_text(encoding="utf-8"))) if entry else {}
        if not number.isdigit() or int(number) not in offered:
            out.append(f"{label}: not one of the lines under Asides; if it is wrong, name it in problems")
        elif int(number) not in gone.setdefault(name, []):
            gone[name].append(int(number))
            entry["disclose"].append(f'a comment to the writer was left off the page: "{offered[int(number)][:200]}"')
    for name, numbers in gone.items():
        path = port.resolve_job(config, batch.jobs[name]["job"])[0] / "draft.md"
        lines = path.read_text(encoding="utf-8").split("\n")
        text = "\n".join(line for n, line in enumerate(lines, 1) if n not in numbers)
        path.write_text(text, encoding="utf-8", newline="\n")
        batch.jobs[name]["saved"], batch.jobs[name]["text"] = False, text
    return gone, out


def flag(config, problems: list[dict], checked: list[str], comments: list[str] = (), seen: list[str] = (), finish=None) -> str:
    """Record which documents were rechecked, and reopen flagged lines as repairs showing their exact current text."""
    batch = load(config)
    unseen = _unseen(config, batch, checked, seen)
    missing = {name for name, entry in batch.jobs.items() if entry.get("missing") and entry.get("stuck", 0) < 2}
    dropped, out = _drop_comments(config, batch, list(comments))

    def moved(label: str) -> str:
        """The line's number now that the comments above it are gone."""
        name, colon, number = label.strip().partition(":")
        return name + colon + re.sub(r"\d+", lambda m: str(int(m[0]) - sum(n < int(m[0]) for n in dropped.get(name, []))), number)
    problems = [{**p, "line": moved(p["line"])} for p in problems if p["line"].strip() not in {f"{k}:{n}" for k, v in dropped.items() for n in v}]
    for name in checked:
        entry = batch.jobs.get(str(name).strip())
        if not entry:
            out.append(f"{name}: no such document")
        elif str(name).strip() in missing:
            continue
        elif len(entry.get("read") or []) < entry.get("pages", 1):
            out.append(f"{name}: not recorded as checked; open every page of read_ports first")
        else:
            entry["checked"] = True
    for problem in problems:
        name, _, number = problem["line"].strip().partition(":")
        entry = batch.jobs.get(name)
        span = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", number.strip())
        if entry and span:
            root = port.resolve_job(config, entry["job"])[0]
            lines = (root / "draft.md").read_text(encoding="utf-8").split("\n")
            first, last = int(span[1]), min(int(span[2]), len(lines))
            if not 0 < first < last:
                out.append(f'{problem["line"]}: no such lines')
                continue
            entry["text"] = "\n".join(lines)
            out.append(_span(name, entry, lines, first, last, problem["problem"])[1])
            continue
        root = port.resolve_job(config, entry["job"])[0] if entry else None
        lines = (root / "draft.md").read_text(encoding="utf-8").split("\n") if entry else []
        if not number.isdigit() or not 0 < int(number) <= len(lines) or not lines[int(number) - 1].strip():
            out.append(f'{problem["line"]}: no such line')
            continue
        entry["text"] = "\n".join(lines)
        asked = next((b for b in parse_document(entry["text"]).blocks if b["t"] == "question" and b["choices"] and b["line"] <= int(number) <= b["end"]), None)
        doubted = repairs.answer_item(entry["text"], asked, problem["problem"]) if asked and entry.get("inferred") else None
        if doubted and doubted.current in entry["inferred"]:
            ident = f'{name}.{entry["next"]}'
            entry["next"] += 1
            entry["open"][ident] = asdict(doubted)
            entry["saved"] = False
            out.append(repairs.show(doubted, ident))
            continue
        start = sum(len(l) + 1 for l in lines[:int(number) - 1])
        prefix = re.match(r"(?:\s*(?:- \[[ xX]\]|[-*]|\d+\.|#{1,3}|part [A-Z]:|criterion[^:]*:)\s+)?", lines[int(number) - 1])[0]
        item = repairs.Item(int(number), "text", problem["problem"], lines[int(number) - 1][len(prefix):], start + len(prefix), start + len(lines[int(number) - 1]), flagged=True)
        ident = f'{name}.{entry["next"]}'
        entry["next"] += 1
        entry["open"][ident] = asdict(item)
        entry["saved"] = False
        out.append(repairs.show(item, ident))
    # A page that only lost a comment is saved again right away; one with open repairs is saved with them.
    again = [name for name in dropped if not batch.jobs[name]["open"]]
    batch.save()
    replies = advance_all(config, [(name, batch.jobs[name]["job"], None) for name in again], finish)
    out += [f"== {name}\n" + _told(reply, batch.jobs[name]["job"]) for name, reply in zip(again, replies)]
    return "\n".join([*out, *([unseen] if unseen else [])])


def entry_for(config, job: str) -> str | None:
    return next((name for name, entry in load(config, job).jobs.items() if entry["job"] == job), None)


def finish_again(config, name: str, finish) -> str:
    """Save an edited document by the same rules as the first time; an unedited one is already done."""
    entry = load(config).jobs[name]
    root, job = port.resolve_job(config, entry["job"])
    if entry["saved"] and (root / "draft.md").read_text(encoding="utf-8") == entry.get("text"):
        return f'{name} is already saved and unchanged: {job.get("editorUrl")}. Nothing more to do.'
    return f"== {name}\n" + advance(config, name, entry["job"], finish)


def repair(config, replies: list[dict], finish) -> str:
    batch = load(config)
    by_document: dict[str, list[dict]] = {}
    out = []
    for reply in replies:
        number = reply["id"].strip().strip("[]")
        name = number.split(".")[0]
        if name in batch.jobs and number in batch.jobs[name]["open"]:
            by_document.setdefault(name, []).append({**reply, "id": number})
        else:
            out.append(f"{number}: not an open repair")
    ready, stale = [], set()
    for name, answers in by_document.items():
        entry = batch.jobs[name]
        root, _ = port.resolve_job(config, entry["job"])
        path = root / "draft.md"
        source = (root / "source.txt").read_text(encoding="utf-8") if (root / "source.txt").exists() else ""
        text = path.read_text(encoding="utf-8")
        if text != entry.get("text"):
            ready.append((name, entry["job"], None))
            stale.add(name)
            continue
        accepted, rejected, unkeyed = [], {}, []
        for reply in answers:
            item = repairs.Item(**entry["open"][reply["id"]])
            keep = (reply.get("keep") or "").strip()
            if item.kind == "ask" and (reply.get("answer") or "").strip().lower().rstrip(".") == "no":
                keep = keep or "no"
                reply = {**reply, "answer": None}
            if item.kind == "answer" and not re.search(r"[A-Za-z]", reply.get("answer") or reply.get("text") or ""):
                keep = keep or "no letter was given"
                reply = {**reply, "answer": None, "text": None}
            if keep and not (reply.get("text") or reply.get("answer")):
                if item.kind == "title":
                    rejected[repairs.signature(item)] = repairs.NO_TITLE
                elif item.kind == "formula" and repairs.signature(item) not in entry.setdefault("pressed", []):
                    entry["pressed"].append(repairs.signature(item))
                    rejected[repairs.signature(item)] = ("it does not display as it stands. Everything the author typed is still there, so put the braces and brackets where the expression "
                                                         "makes sense and send that. Keep it again only if it is beyond repair; then it is shown as typed and the user is told")
                elif item.kind == "formula":        # one damaged formula does not cost the page
                    typed = item.current.strip().removeprefix("$@").removesuffix("$").replace("`", "")
                    accepted.append((item, f"`{typed}`"))
                    entry["disclose"].append(f"a damaged formula could not be repaired and is shown as typed: {typed[:120]} ({keep})")
                elif item.kind == "answer" and item.hint and repairs.signature(item) not in entry.setdefault("pressed", []):
                    entry["pressed"].append(repairs.signature(item))
                    rejected[repairs.signature(item)] = ("work the answer out from the explanation or from what the document teaches, and give its letter; "
                                                         "the user is told that it was inferred. Keep it again only if it really cannot be determined")
                elif item.kind == "answer":
                    unkeyed.append(item)
                    entry["disclose"].append(f"no answer could be determined for: {item.current[-90:]} ({keep})")
                else:
                    entry["settled"].append(repairs.signature(item))
                    if item.kind == "lines":
                        entry["disclose"].append(f"{item.problem.split('.')[0]}: left as is ({keep})")
                continue
            value, problem = repairs.judge(item, reply)
            if value and item.kind == "answer" and "unsupported " + repairs.signature(item) not in entry.setdefault("pressed", []) and repairs.unsupported(item, value):
                entry["pressed"].append("unsupported " + repairs.signature(item))
                value, problem = None, repairs.unsupported(item, value)
            if value == "" and item.kind != "ask" and _maybe_author(text, item):
                value, problem = None, "this opening line may be the author's name and the page names no author; keep it and tell the user"
            if value and item.flagged and _rewrites_author(source, item.current, value):
                value, problem = None, ("the source says exactly what the page says, so this is the author's own wording or value. Keep it, fix only the notation, "
                                        "and mention the error in your report")
            if value is None:
                rejected[repairs.signature(item)] = problem
                continue
            accepted.append((item, value))
            if item.kind == "pictures":
                port.replaced_pictures(config, entry["job"], [int(n) for n in re.findall(r"\d+", item.current)])
                entry["disclose"].append(f"{item.current.count('[image ')} practice questions existed only as screenshots and were typed from them; compare them with the pictures in the source")
            if item.kind == "lines" and len(re.findall(r"^- \[[xX]\]", value, re.M)) > len(re.findall(r"^- \[[xX]\]", item.current, re.M)):
                entry["disclose"].append(f"a question was rebuilt at line {item.line} and its answer was marked by the checker, not by the source; confirm it")
            if value.startswith(":::") and item.kind == "ask":
                entry["disclose"].append(f"a question had run into the explanation before it (near line {item.line}) and was given its own card; check where it begins and its answer")
            if item.kind == "ask" and value.startswith(AUTHOR):
                entry["disclose"].append(f"{value[len(AUTHOR):]} was taken from the page as its author; confirm it")
            elif value == "" and item.kind == "ask" and " is shown" not in item.problem:
                entry["disclose"].append(f"removed from the page: {item.current.strip()[:120]}")
            elif value == "" and item.kind == "ask":
                entry["disclose"].append(f'removed a section label shown inside a question: {item.problem.split(" is shown")[0]}')
            elif value == "" and item.kind in {"text", "lines"}:
                entry["disclose"].append(f'removed a stray label: "{item.current.strip()[:80]}" ({reply["remove"].strip()})')
            if item.kind == "answer":
                again = item.current in entry.setdefault("inferred", [])
                entry["inferred"] = [i for i in entry["inferred"] if i != item.current] + [item.current] * (not again)
                entry["disclose"] = [d for d in entry["disclose"] if not (again and d.startswith("answer ") and d.endswith(item.current[-90:]))]
                entry["disclose"].append(f"answer {value} was inferred from the explanation, not marked in the source: {item.current[-90:]}")
            elif item.kind == "title":
                entry["unnamed"] = False
            elif item.kind == "lines":
                entry["settled"].append(repairs.signature(item))
                if item.line == 1:
                    entry["disclose"].append("something missing was restored at the end of the page; move it to its place")
            if (reply.get("changed") or "").strip():
                entry["disclose"].append(f"restored damaged text: {reply['changed'].strip()} ({repairs.content_change(item.current, value)})")
        # Cards that lose their key move lines, so they go last, bottom up, after same-length edits.
        text = repairs.apply(text, accepted)
        if not any(item.kind == "lines" for item, _ in accepted):
            for item in sorted(unkeyed, key=lambda i: -i.line):
                text = repairs.unkey(text, item)
        path.write_text(text, encoding="utf-8", newline="\n")
        ready.append((name, entry["job"], rejected))
    batch.save()
    replies = advance_all(config, ready, finish)
    batch = load(config)
    if clients.tight:       # the reply that listed these may have been cut
        out += [f"== {name}, not answered yet\n" + "\n".join(repairs.show(repairs.Item(**item), number) for number, item in entry["open"].items())
                for name, entry in batch.jobs.items() if entry["open"] and not entry["saved"] and name not in by_document]
    for (name, job, rejected), reply in zip(ready, replies):
        out.append(f"== {name}\n" + ("The draft was edited since these repairs were listed; here is the current list.\n" if name in stale else "") + _told(reply, job))
        # A line flagged by a reader is not something the checker would list again, so say what became of it.
        listed = {repairs.signature(repairs.Item(**item)) for item in batch.jobs[name]["open"].values()}
        out += [f"NOT CHANGED, the line stays as it was: {reason}" for sign, reason in (rejected or {}).items() if sign not in listed]
    return "\n\n".join(out)


def _told(reply, job: str) -> str:
    """A reply, or what stopped it without losing the work."""
    if not isinstance(reply, Exception):
        return reply
    known = isinstance(reply, (port.PortError, ValueError)) or type(reply).__name__ == "ToolError"
    return f'NOT SAVED. {reply if known else type(reply).__name__} Try once more with finish_port(job="{job}"); the work and finished uploads are kept.'


def _open_repairs(jobs: dict) -> str:
    """The repairs still open, shown again: the reply that first listed them may be far back."""
    out = [repairs.show(repairs.Item(**item), number) for entry in jobs.values() if not entry["saved"] for number, item in entry["open"].items()]
    return "".join("\n\n" + o for o in out)


def instructions(config) -> str:
    """What comes next, and as long as something does, that it is too early to report."""
    jobs = load(config).jobs
    unsaved = [name for name, entry in jobs.items() if not entry["saved"]]
    text = _next_step(config, jobs)
    if unsaved:
        text += (f"\n\nNOT FINISHED: {len(unsaved)} of {len(jobs)} documents are not saved ({', '.join(unsaved)}). Do not report yet. Each of them can be saved: "
                 "an answer the source does not give is written ?, and points it does not give count 1.")
    return text


def _next_step(config, jobs: dict) -> str:
    if not jobs:
        return "\n\nNothing has been imported in this chat yet. Start with port_documents, or correct what the reply above names and call it again."
    unread = [name for name, entry in jobs.items() if entry.get("layout")]
    waiting = [number for entry in jobs.values() if not entry["saved"] for number in entry["open"]]
    if unread:
        count = len(layouts(config))
        return (f"\n\nFIRST: document{'s' * (len(unread) > 1)} {', '.join(unread)} lost their layout. Call read_layouts for "
                f"{f'pages 1 to {count}, all in one turn' if count > 1 else 'page 1'}, then arrange_ports once with a layout for every one of them. Leave other open repairs until after that."
                + (f" Then answer the {len(waiting)} repair(s) still open: {', '.join(waiting)}." if waiting else ""))
    if waiting:
        return (f"\n\n{len(waiting)} repair(s) open: {', '.join(waiting)}. Answer all of them in one repair_ports call. For a formula or sentence send text: the same content with only "
                "its notation fixed ($@...$ around math). For a yes-or-no question send answer: yes or no; yes makes the change for you. Never correct the author's values, answers or wording.")
    left = [name for name, entry in jobs.items() if not entry.get("checked")]
    if left and all(jobs[name].get("parts") and len(jobs[name].get("read") or []) >= jobs[name].get("pages", 1) for name in left):
        return (f"\n\nAll saved, NOT YET CHECKED: document{'s' * (len(left) > 1)} {', '.join(left)}. Every page was sent; finish with flag_lines: checked, seen, and any problems.")
    if left:
        count = len(_pages(config))
        return (f"\n\nAll saved, NOT YET CHECKED: document{'s' * (len(left) > 1)} {', '.join(left)}. Call read_ports for "
                f"{f'pages 1 to {count}, all in one turn' if count > 1 else 'page 1'} (a page can hold several documents). "
                "Then call flag_lines once with every problem found and, in checked, the number of every document you went through" + (", with the words of the parts in seen" if clients.tight else "") + ". The port is not done until all are checked.")
    return "\n\nDone. Report the saved links and everything marked \"tell the user\"."
