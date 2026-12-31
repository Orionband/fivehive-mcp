"""The layout of a document whose own layout marks are gone.

Headings, lists, choices and answer keys are normally recognised from their styles,
bullets and labels. When a source has lost those, which line plays which part is a
matter of reading, so the author model is shown every line once, numbered and
shortened, and names the parts by line number. The page is then assembled here from
the author's own lines. A layout that contradicts the text (choices out of order, a
key that says otherwise, lines left over) is sent back with the reason.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

LABEL = re.compile(r"^\(?([A-Ja-j])(?:\.\)|[.):])(?:\s+|(?=\S)|$)")
NUMBER = re.compile(r"^(?:(?:Question|Problem|FRQ|Q)\s*#?\s*)?(\d{1,3})\s*[.):]*$", re.I)
OWNER = re.compile(r"^(?:(?:Answer|Choice|Option)\s+)?\(?([A-J])\)?\s*[.:)]?(?:\s+(?:is\s+)?(in)?correct)?\s*[.:]?$", re.I)
VERDICT = re.compile(r"^(?:(?:Answer|Choice|Option|Diagram)\s+)?\(?([A-J])\)?[.:)]?\s+is\s+(?:the\s+)?(in)?correct\b", re.I)
KEYED = re.compile(r"^(?:the\s+)?(?:correct\s+(?:answer|choice|option)|answer|ans\b\.?)\s*(?:is\b)?\s*[:=]?\s*\(?([A-J])\)?(?=[\s:.)]|$)", re.I)
TOPIC = re.compile(r"^(?:UNIT INFO|Topics?|Units?)\s*:?\s*(\d+\.\d+(?:\s*(?:,|&|and)\s*\d+\.\d+)*)", re.I)
HEADERS = re.compile(r"^(?:(?=.*\b(?:answers?|key|explanations?|solutions?)\b)(?:(?:answers?|key|explanations?|solutions?|accuracy|units?|and|[&+/])\s*)+|[-–—_=* ]+)\s*:?$", re.I)
SHARED = re.compile(r"^Questions?\s+(\d+)\s*(?:[-–—]|to|through|and)\s*(\d+)\b", re.I)
NUMBERED = re.compile(r"^(?:Question\s*)?(\d{1,2})(?:\.\)|[.):])\s+(?=\S)", re.I)
JUDGED = re.compile(r"^(in)?correct\s*[.:!,-]\s*(?=\S)", re.I)
TOTAL = re.compile(r"Total for (?:part\s+([A-Z])|(?:the\s+)?question\s*\d*)\W+(\d+)\s*points?", re.I)
CREDIT = re.compile(r"^\W{0,2}(?:credits?|sources?|image|photo|figure|adapted|created|made|drawn|courtesy|from|by)\b|^[-–—]\s*\w", re.I)
SHOWN = 9       # words of a longer line that are shown


@dataclass
class Line:
    record: object              # predraft.Record; kind "row" for one row of a table
    text: str
    row: int = -1
    cells: list = field(default_factory=list)       # groups per cell, for a row
    mark: str = ""              # what the source's own numbering prints before it: a letter, or "1" for any number


class LayoutError(ValueError):
    pass


# ------------------------------------------------------------------ numbering

def _split(groups, mark: str) -> list[list]:
    parts = [[]]
    for g in groups:
        pieces = g.text.split(mark)
        parts[-1].append(replace(g, text=pieces[0]))
        parts += [[replace(g, text=p)] for p in pieces[1:]]
    return parts


def _pieces(groups) -> list[list]:
    """The lines of one paragraph: at its own line breaks, and at tabs between labelled choices."""
    out = []
    for part in _split(groups, "\n"):
        cells = _split(part, "\t")
        labels = [LABEL.match("".join(g.text for g in c).strip()) for c in cells]
        named = [m[1].upper() if m else "" for m in labels if m or len(cells) > 1]
        named = [n for n in named if n]
        out += cells if len(named) > 1 and named == list("ABCDEFGHIJ"[:len(named)]) and len(named) >= len([c for c in cells if "".join(g.text for g in c).strip()]) else [part]
    return out


def flattened_tables(nodes: list) -> list:
    """A table pasted as paragraphs keeps a tab before every cell but the first of a row. Regular runs are tables again."""
    said = lambda n: "".join(r.get("content", "") for r in n.get("runs", [])) if n.get("kind") == "paragraph" else ""
    out, i = [], 0
    while i < len(nodes):
        rows, j = [], i
        while j < len(nodes) and nodes[j].get("kind") == "paragraph":
            text = said(nodes[j])
            if text.startswith("\t") and rows:
                rows[-1].append(nodes[j])
            elif text.strip() and any(said(n).startswith("\t") for n in nodes[j + 1:j + 2]):
                rows.append([nodes[j]])
            elif text.strip() or not rows or not any(said(n).strip() for n in nodes[j + 1:j + 2]):
                break
            j += 1
        widths = {len(r) for r in rows}
        # "ANSWER A is incorrect <tab> because ..." is a key, whose lines are read one by one.
        key = any(OWNER.match(said(r[0]).strip()) and len(said(r[1]).split()) > 2 or re.fullmatch(r"\d{1,2}\.", said(r[0]).strip()) for r in rows if len(r) > 1)
        # Another cell close by means the run was cut out of something less regular.
        key = key or any(said(n).startswith("\t") for n in [n for n in nodes[j:j + 8] if said(n).strip()][:3])
        # Data cells are short. Longer text beside a label is an author's column layout, and reads better as text.
        key = key or any(len(said(c).split()) > 8 or any("assetId" in run for run in c.get("runs", [])) for r in rows for c in r)
        if not key and len(rows) > 1 and len(widths) == 1 and min(widths) > 1:
            out.append({"nodeId": nodes[i].get("nodeId"), "kind": "table",
                        "rows": [[{"paragraphs": [[{**r, "content": r.get("content", "").strip("\t\n")} for r in cell.get("runs", [])]]} for cell in row] for row in rows]})
            i = j
        else:
            out.append(nodes[i])
            i += 1
    return out


def _is_key(node: dict) -> bool:
    """Whether a table is an answer key rather than data: its first cells name choices."""
    first = [" ".join("".join(r.get("content", "") for r in p) for p in row[0].get("paragraphs", [])).strip() for row in node.get("rows", []) if row]
    return sum(bool(OWNER.match(t)) for t in first) >= 2


def lines(records: list, counts: dict, content_type: str) -> list[Line]:
    """Every line of the source, in order. Its position + 1 is the number the author model uses."""
    from .predraft import Record, _cell_paragraphs, _groups, _plain
    out = []
    for rec in records:
        if rec.kind == "blank" or rec.kind == "para" and re.fullmatch(r"[-–—_=*\s]{4,}", rec.plain):      # a drawn divider says nothing
            continue
        if rec.kind == "table" and (content_type == "frq-set" or _is_key(rec.node)):
            for n, row in enumerate(rec.node.get("rows", [])):
                cells = [[g for k, p in enumerate(c.get("paragraphs", [])) for g in ([] if not k else [_newline()]) + _groups(p, counts)] for c in row]
                text = " | ".join(" ".join(_plain(c).split()) for c in cells)
                if text.strip(" |"):
                    out.append(Line(Record("row", rec.node, plain=text), text, n, cells))
        elif rec.kind in {"table", "image"}:
            text = f"[image {rec.image_n}]" if rec.kind == "image" else "[table] " + " / ".join(
                " | ".join(" ".join("".join(r.get("content", "") for r in p).strip() for p in c.get("paragraphs", [])) for c in row) for row in rec.node.get("rows", []))
            out.append(Line(rec, text))
        else:
            for part in _pieces(rec.groups):
                groups = [g for g in part if g.text]
                plain = _plain(groups)
                if plain:
                    out.append(Line(replace(rec, groups=groups, plain=plain), plain))
    _number(out)
    return out


def _number(found: list[Line]) -> None:
    """Letters and numbers that Word prints from its list settings are not in the text; note them beside it."""
    def series(line):
        bullet = line.record.bullet
        glyph = ((line.record.node or {}).get("listDefinition") or {}).get("glyphType") if bullet and line.row < 0 else None
        return (bullet.get("listId"), bullet.get("nestingLevel"), glyph) if glyph else None
    k = 0
    while k < len(found):
        own, end = series(found[k]), k + 1
        while own and end < len(found) and series(found[end]) == own:
            end += 1
        # Choices come three to five at a time; a longer or shorter run of letters or numerals is some other list.
        for n in range(k, end) if own else ():
            found[n].mark = "1" if "ecimal" in own[2] else "ABCDE"[n - k] if 3 <= end - k <= 5 else ""
            if n and found[n].record.node is found[n - 1].record.node:
                found[n].mark = ""      # a line break inside one item
        k = end
    # Lettered statements with a second lettered list right under them ("I. Hydrogen ... A. I > II") are part of the question.
    for n in range(len(found) - 1, 0, -1):
        if found[n].mark == "A" and found[n - 1].mark in {"C", "D", "E"}:
            k = n - 1
            while k >= 0 and found[k].mark not in {"", "1"}:
                found[k].mark, opened = "", found[k].mark == "A"
                k = -1 if opened else k - 1


def _newline():
    from .predraft import Group
    return Group("\n")


def _bare(text: str) -> str:
    """An explanation without the question number and topic it may open with."""
    text = NUMBERED.sub("", text)
    topic = TOPIC.match(text)
    return text[topic.end():].lstrip(" .:;") if topic and len(text) > topic.end() + 3 else text


def keyed(found: list[Line]) -> dict[int, list[int]]:
    """Explanations that stand under their question's number in the source: {question number: lines}."""
    def number(line):
        cells = [c.strip() for c in line.text.split(" | ")] if line.row >= 0 else [line.text]
        m = NUMBER.match(cells[0]) or NUMBERED.match(cells[0]) or len(cells) == 2 and NUMBER.match(" ".join(cells))      # "Q# | 7"
        return int(m[1]) if m else None
    best: dict[int, list[int]] = {}
    numbers = [number(l) for l in found]
    # A key counts up from 1, each number followed by verdicts on the choices. Try every 1.
    for start in [n for n, value in enumerate(numbers) if value == 1]:
        whole, current = {}, 0
        for n in range(start, len(found)):
            if numbers[n] == current + 1:
                current += 1
                whole[current] = []
            whole[current].append(n + 1)
        while whole and not _owners(found, whole[max(whole)]):
            whole.pop(max(whole))       # what follows the key
        speaking = sum(bool(_owners(found, lines_)) for lines_ in whole.values())
        letters = [[o for _, o, _ in _owners(found, lines_)] for lines_ in whole.values()]
        mixed = any(len(x) > 2 * len(set(x)) - 1 and len(set(x)) > 1 for x in letters)      # one section covers several questions
        mixed = mixed or sum(found[n - 1].text.rstrip().endswith("?") and not _owners(found, [n]) for lines_ in whole.values() for n in lines_) > len(whole) / 8
        if len(whole) > 1 and speaking >= 0.8 * len(whole) and not mixed:
            if best:
                return {}       # numbering that starts again belongs to different groups; only a reader can tell which
            best = whole
    asked = [n for n, value in enumerate(numbers, 1) if value == 1 and best and n < best[1][0]]
    return {} if len(asked) > 1 else {k: [n for n in v if not (spare(found[n - 1]) and number(found[n - 1]) == k)] for k, v in best.items()}


def key_tags(found: list[Line], key: dict[int, list[int]]) -> set[str]:
    """Row labels that file a question instead of explaining it: the same in most entries of a key, with a word or two beside them."""
    beside: dict[str, list[int]] = {}
    for numbers in key.values():
        for n in numbers:
            cells = [c.strip() for c in found[n - 1].text.split(" | ")]
            if found[n - 1].row >= 0 and len(cells) == 2 and not OWNER.match(cells[0]):
                beside.setdefault(cells[0], []).append(len(cells[1].split()))
    return {label for label, sizes in beside.items() if len(sizes) > max(2, len(key) / 2) and sorted(sizes)[len(sizes) // 2] <= 3}


def _in_step(found: list[Line], key: dict[int, list[int]], questions: list[dict], notes: list) -> dict[int, int]:
    """Which entry of the key answers each question, by its place on the page. Where printed numbers run out of order,
    the key may follow them or the page; the entry that speaks of the question's own words is the right one."""
    words = lambda text: set(re.findall(r"[a-z]{4,}", text.lower()))
    entries = {k: words(" ".join(found[n - 1].text for n in numbers)) for k, numbers in key.items()}
    common = Counter(w for e in entries.values() for w in e)
    out = {}
    for place, parsed in enumerate(questions, 1):
        number = parsed["number"]
        out[place] = number
        if number != place and number in entries and place in entries and len(questions) == len(key):
            own = words(" ".join(r.plain for r in [*parsed["stem"], *parsed["choices"]]))
            score = {k: sum(1 / common[w] for w in own & entries[k]) for k in (number, place)}
            if score[place] > score[number]:
                out[place] = place
                notes.append(f'Out of order: the question printed as {number} stands in place {place}, and entry {place} of the key speaks of it')
    return out


def attach_key(found: list[Line], questions: list[dict], counts: dict, notes: list) -> int:
    """Give numbered questions the answers and explanations of a key that came as a document of its own."""
    key = keyed(found)
    entry = _in_step(found, key, questions, notes)
    tags = key_tags(found, key)
    builder, given = Builder(found, Layout(), counts), 0
    for place, parsed in enumerate(questions, 1):
        numbers = key.get(entry[place], [])
        if not numbers or parsed["answer"]:
            continue
        filed = [n for n in numbers if found[n - 1].row >= 0 and found[n - 1].text.split(" | ")[0].strip() in tags]
        said = {o for _, o, right in _owners(found, numbers) if right}
        if len(said) != 1:
            continue
        parsed["answer"] = sorted(said)
        parsed["explanation"] = parsed["explanation"] or builder.why([n for n in numbers if n not in filed], parsed["answer"][0])
        topics = [t for n in filed if not re.match(r"skill|practice", found[n - 1].text, re.I) for t in re.findall(r"\b\d+\.\d+\b", found[n - 1].text)]
        parsed["topic"] = parsed.get("topic") or ", ".join(dict.fromkeys(topics))
        given += 1
    return given


def is_key_only(found: list[Line]) -> bool:
    """Whether a document holds nothing but the answers to questions asked elsewhere."""
    key = keyed(found)
    return len(key) > 2 and sum(map(len, key.values())) >= 0.8 * (len(found) - len(key))


def _opens_practice(text: str) -> bool:
    from .source_layout import PRACTICE_HEADING_RE
    return bool(PRACTICE_HEADING_RE.match(text.strip()) or re.match(r"(?:practice|exercises?|quiz|try it)\b", text, re.I) and len(text.split()) <= 4)


def outline(found: list[Line], content_type: str) -> str:
    """The numbered lines, as short as they can be while each still shows what it is."""
    out, k = [], 0
    key = keyed(found)
    hidden = {n for numbers in key.values() for n in numbers}
    items = set(read(suggest(found, content_type), found).bullets) if content_type == "article" else set()
    clean = lambda t: " ".join(re.sub(r"\$@|\$\$|(?<!\\)\$", "", t).split())
    plain = [clean(l.text) for l in found]
    equation = lambda t: bool(re.search(r"[=<>&]|\\[a-z]", t)) and len(re.findall(r"(?<![\\A-Za-z])[A-Za-z]{3,}", re.sub(r"\\(?:text|ce|unit|begin|end)\{[^{}]*\}", " ", t))) < (3 if "=" in t else 1)

    practice = next((n for n, l in enumerate(found) if _opens_practice(l.text)), len(found))

    # What follows "...:" may be a list, however long its items: a clipped line shows enough to tell.
    listed: set[int] = set()
    run = 0
    for n in range(1, len(found)):
        sentence = plain[n - 1].endswith((".", "!", "?"))
        label = len(plain[n].split()) <= 6 and not plain[n].endswith((".", "!", "?")) and sentence
        run = run + 1 if n - 1 in listed else 0
        if found[n].record.kind == "para" and not label and run < 12 and (plain[n - 1].endswith(":") or n - 1 in listed):
            listed.add(n)
    listed |= {n - 1 for n in items}
    listed -= {n for n in listed if n - 1 not in listed and n + 1 not in listed and equation(plain[n])}      # one displayed formula

    def prose(n):
        """A line of an article that can only be running text or a formula."""
        line, text = found[n], plain[n]
        if n > practice or n in listed or line.record.kind != "para" or line.record.bullet or VERDICT.match(text) or KEYED.match(text) or LABEL.match(text) or text.endswith((":", "?")):
            return False
        if n and plain[n - 1].endswith(":") and not equation(text):
            return False
        return len(text.split()) > 14 and text.endswith((".", "!", ")")) or len(text.split()) > 25 or equation(text)
    while k < len(found):
        line = found[k]
        end = k
        if k + 1 in hidden or key and k + 2 in hidden and spare(line):
            while end < len(found) and (end + 1 in hidden or spare(found[end])):
                end += 1
            out.append(f"{k + 1}-{end} (explanations for q {_ranges([q for q, v in key.items() if v[0] <= end and v[-1] > k])}, already matched)")
            k = end
            continue
        if content_type == "article":
            while end < len(found) and prose(end) and not (end + 1 in hidden):
                end += 1
        if end > k:
            out.append(f"{k + 1}-{end} (text)" if end - k > 1 else f"{end} (text)")
            k = end
            continue
        words = plain[k].split()
        few = 5 if k in listed and len(words) > 14 and content_type == "article" else SHOWN
        text = "[formula] " + " ".join(re.findall(r"[a-z]{4,}", re.sub(r"\\[A-Za-z]+", " ", line.text))[:6]) if r"\begin" in line.text else " ".join(words) if len(words) <= few + 5 else " ".join(words[:few]) + " … " + " ".join(words[-3:])
        mark = "h? " if line.record.kind == "heading" else "- " if line.record.bullet else ""
        mark = "-? " if k + 1 in items else mark
        out.append(f"{k + 1} {mark}{text[:120]}")
        k += 1
    return "\n".join(out)


def numbered_questions(found: list[Line]) -> int:
    """How many questions the source itself counts: the longest 1, 2, 3 ... among lines that ask rather than explain."""
    asked = {int(m[1]) for l in found if l.row < 0 for m in [NUMBERED.match(l.text)]
             if m and not VERDICT.match(_bare(l.text)) and not spare(l) and not TOPIC.match(NUMBERED.sub("", l.text))}
    count = 0
    while count + 1 in asked:
        count += 1
    keyed_lines = sum(bool(re.match(r"(?:correct\s+)?answer\s*:\s*\(?[A-J]\b", l.text, re.I)) for l in found)
    return max(count if count > 3 else 0, keyed_lines)


def _sentence(text: str) -> bool:
    words = text.split()
    return len(words) > 25 or len(words) > 7 and bool(re.search(r"[.?!]$", text.rstrip())) and not CREDIT.match(text)


def sound(found: list[Line]) -> bool:
    """Whether the source still has its own heading styles and bullets, so that nobody has to name them again."""
    styled = [l for l in found if l.record.kind == "heading"]
    kept = sum(bool(l.record.bullet) and not (k and found[k - 1].record.bullet) for k, l in enumerate(found))
    bare = _suggest_lists(found, set())
    missing = sum(n - 1 not in bare for n in bare)
    return sum(not _sentence(l.text) for l in styled) > 1 and kept > missing


def own_layout(found: list[Line], text: str) -> Layout | None:
    """The questions the source's lettering shows, between the source's own headings and lists. None if a part of the page would be lost."""
    from .parse import parse_document
    asked = _suggest_questions(found, "article")
    if not asked or not sound(found):
        return None
    plan = read(asked, found)
    inside = {n for q in plan.questions for n in q.stem + q.choices + q.why}
    said = lambda value: re.sub(r"\\(?:left|right|displaystyle|[dt]?frac)|\W", "", NUMBERED.sub("", value))[:40]
    used = {said(found[n - 1].text) for n in inside}
    # A question answered in writing was recognised by other means; the plan does not know it.
    if any(not c["choices"] and c["stem"] and said(c["stem"][0][1]) not in used for c in parse_document(text).blocks if c["t"] == "question"):
        return None
    levels = {n: int(re.sub(r"\D", "", l.record.style) or 1) for n, l in enumerate(found, 1)
              if l.record.kind == "heading" and n not in inside and not _sentence(l.text)}
    top = min(levels.values(), default=1) - 1
    plan.headings = {n: min(3, level - top) for n, level in levels.items()}
    from .predraft import _bold_label
    plan.headings.update({n: 2 for n, l in enumerate(found, 1) if n not in inside and l.record.kind == "para" and not l.record.bullet and _bold_label(l.record)
                          and not (n > 1 and found[n - 2].record.kind == "image")})
    opening = min(inside) - 1
    if opening and _opens_practice(found[opening - 1].text) and not _sentence(found[opening - 1].text):
        plan.headings[opening] = 1
    return None if check(plan, found, "article") else plan


def lost(text: str, found: list[Line], content_type: str) -> bool:
    """Whether the converted page shows that the source no longer says which line plays which part."""
    from .parse import parse_document
    from ..recheck import doubts
    doc = parse_document(text)
    cards = [b for b in doc.blocks if b["t"] == "question"]
    asked = [d.question for d in doubts(text)]
    # Questions run together, short of a choice, or without a key: their boundaries were misread.
    broken = any("lost its own card" in q or "missing choice" in q for q in asked) or any(
        c["choices"] and not any(x["correct"] for x in c["choices"]) or not c["choices"] and len([v for _, v in c["stem"] if v.strip()]) > 4 and not any(v.strip() for _, v in c["explanation"]) for c in cards)
    if content_type == "mcq-set":
        return (not cards or any(b["t"] not in {"question", "directions", "stimulus"} for b in doc.blocks)
                or any(len(c["choices"]) < 2 for c in cards) or broken or numbered_questions(found) > len(cards))
    if content_type == "frq-set":
        written = [b for b in doc.blocks if b["t"] == "frq"]
        # Parts are lettered from A. One that is missing ran into its neighbour, solution and all.
        letters = [[str(p.get("label", "")).upper() for p in q["parts"]] for q in written]
        return not written or any(not q["parts"] for q in written) or any(x != list("ABCDEFGHIJ"[:len(x)]) for x in letters)
    # Article: several headings or list items left as bare lines, or an answer key nobody could attach.
    loose = [b for b in doc.blocks if b["t"] == "para" and (VERDICT.match(b["text"]) or KEYED.match(b["text"]))]
    # "Explanation:" on a line of its own explains a question that was not recognised.
    titles = [b for b in doc.blocks if b["t"] == "para" and re.match(r"\\?(?:explanation|rationale)s?\s*:\s*$", b["text"], re.I)]
    merged = [c for c in cards if not c["choices"] and (any(VERDICT.match(v) or KEYED.match(v) for _, v in c["stem"])
                                                        or len({m[1] for _, v in c["explanation"] for m in [VERDICT.match(v)] if m}) > 1)]
    return bool(merged) or broken or len(loose) > 1 or len(titles) > 1 or sum("Is it a heading?" in q for q in asked) > 2 and not sound(found)


def suggest(found: list[Line], content_type: str) -> str:
    """What the lines show by themselves: questions, and in an article the lists."""
    asked = _suggest_questions(found, content_type)
    if content_type != "article":
        return asked
    taken = {n for q in read(asked, found).questions for n in q.stem + q.choices + q.why} if asked else set()
    taken |= {n for numbers in keyed(found).values() for n in numbers}
    listed = _suggest_lists(found, taken)
    return "\n".join(([f"list: {_ranges(listed)}"] if listed else []) + ([asked] if asked else []))


def _suggest_lists(found: list[Line], taken: set[int]) -> list[int]:
    """Lines after a colon that read as the items of one list."""
    from .listing import LIMIT, items_after
    out: list[int] = []
    for n, line in enumerate(found, 1):
        if not line.text.rstrip().endswith(":") or line.record.kind not in {"para", "heading"} or n in taken or n in out or _opens_practice(line.text):
            continue
        run = []
        for m in range(n + 1, min(len(found), n + LIMIT + 1) + 1):
            if found[m - 1].record.kind not in {"para", "heading"} or found[m - 1].record.bullet or m in taken:
                break
            run.append(found[m - 1].text)
        # Lettered or numbered lines, and verdicts on choices, already show what they are.
        if run and not any(LABEL.match(t) or NUMBERED.match(t) or VERDICT.match(t) or JUDGED.match(t) or KEYED.match(t) for t in run[:2]):
            out += range(n + 1, n + 1 + items_after(run))
    return out


def _first_quiz(letters: list[str], speaks: list[bool], found: list[Line]) -> int:
    """Lines before the first question of an article that has no practice heading: lettered choices with an explanation right after them."""
    for n in range(1, len(letters)):
        if letters[n:n + 3] != ["A", "B", "C"]:
            continue
        end = n + 3 + (letters[n + 3:n + 4] == ["D"])
        if end >= len(speaks) or not speaks[end]:
            continue
        above = [k for k in range(max(0, n - 4), n) if found[k].mark == "1" or NUMBERED.match(found[k].text)]
        return above[0] if above else n - 1
    return 0


def _suggest_questions(found: list[Line], content_type: str) -> str:
    """The most plausible multiple-choice questions. Where the source letters its choices, lines without a letter are
    taken for choices only when the lettered ones alone lead to nothing or leave lines over: some documents lost a part of their letters."""
    strict, loose = (_cut_questions(found, content_type, own) for own in (True, False))
    if not strict or not loose:
        return strict or loose
    return loose if _left_between(loose, found) < _left_between(strict, found) else strict


def _left_between(offer: str, found: list[Line]) -> int:
    """Lines between the first and the last question that belong to none."""
    plan = read(offer, found)
    placed = {n for q in plan.questions for n in q.stem + q.choices + q.why} | {n for lines_, _, _ in plan.shared for n in lines_}
    return sum(n not in placed and not spare(found[n - 1]) for n in range(min(placed), max(placed)))


def _cut_questions(found: list[Line], content_type: str, strict: bool) -> str:
    """The cheapest way to cut the lines into stems, choices and explanations."""
    if content_type == "frq-set":
        return ""
    key = keyed(found)
    headers = [n for n, l in enumerate(found, 1) if n > 4 and HEADERS.match(l.text) and re.search(r"\w", l.text)]
    size = len(found)
    if key:
        end = min(n for numbers in key.values() for n in numbers) - 1
    else:
        more = headers and any(l.mark == "A" or l.text.startswith(("A.", "A)", "(A)")) and not VERDICT.match(l.text) for l in found[headers[0]:])
        end = headers[0] - 1 if len(headers) == 1 and not more else size
    if key and headers and headers[0] <= end:
        end = headers[0] - 1
    # What stands last, before the key, may be the key's own title. No answer choice ends in a colon.
    while end and (spare(found[end - 1]) or key and found[end - 1].text.rstrip().endswith(":")):
        end -= 1
    speaks = [bool(VERDICT.match(l.text) or KEYED.match(l.text) or TITLED.match(l.text) or re.match(r"(?:explanation|rationale|solution)s?\b", l.text, re.I)) for l in found[:end]]
    labels = [LABEL.match(l.text) for l in found[:end]]
    letters = [m[1].upper() if m and l.record.kind in {"para", "heading"} and not v else "" if v else l.mark.strip("1") for m, l, v in zip(labels, found, speaks)]
    first = 0
    if content_type == "article":
        first = max([n for n, l in enumerate(found[:end], 1) if _opens_practice(l.text)], default=0) or _first_quiz(letters, speaks, found)
        if not first:
            return ""
    lettered = any(letters[n:n + 3] == ["A", "B", "C"] for n in range(first, end))
    if end - first < 5 or not key and not any(speaks[first:]) and not lettered:
        return ""
    numbered = [bool(re.match(r"(?:Question\s*)?\d{1,3}\s*[.):]", l.text)) or lettered and l.mark == "1" and not x for l, x in zip(found[:end], letters)]
    asks = [l.text.rstrip().endswith(("?", ":")) for l in found[:end]]
    solid = [l.record.kind in {"image", "table"} or l.row >= 0 for l in found[:end]]
    aside = [spare(l) for l in found[:end]]
    titled = [_title_of(l.text) for l in found[:end]]
    owner = ["".join(o for _, o, _ in _owners(found, [n + 1]))[:1] if speaks[n] else "" for n in range(end)]

    def choice(i, k):
        if solid[i] or speaks[i] or aside[i] or SHARED.match(found[i].text):
            return 5.0
        return (0.0 if letters[i] == "ABCDEFGHIJ"[k] else 5.0 if letters[i] else 2.5 if lettered and strict else 1.0) + 3.0 * numbered[i] + 2.0 * asks[i]

    def stem(a, b):
        cost = 0.3 * (b - a - 1) - (1.0 if numbered[a] else 0.0)
        cost += 3.0 * sum(bool(letters[i]) or speaks[i] for i in range(a, b)) + 2.0 * sum(numbered[i] and not letters[i] for i in range(a + 1, b))
        cost += 1.0 * sum(asks[i] for i in range(a, b - 1)) + (0.0 if any(asks[i] for i in range(max(a, b - 2), b)) else 0.8)
        return cost

    def cut(reward):
        best: list = [(1e9, None)] * first + [(0.0, None)] + [(1e9, None)] * (end - first)

        def reach(j, cost, back):
            if cost < best[j][0]:
                best[j] = (cost, back)
        for i in range(first, end):
            base = best[i][0]
            reach(i + 1, base + (0.0 if i == 0 else 0.4 if aside[i] else 2.5), (i, None, None, None))
            for above in range(1, 9):
                for count, odd in ((4, 0.0), (5, 1.0), (3, 1.5)):
                    j = i + above + count
                    if j > end:
                        continue
                    cost = base + stem(i, i + above) + sum(choice(i + above + k, k) for k in range(count)) + odd - reward
                    reach(j, cost + (0.0 if key else 1.5), (i, i + above, j, j))
                    # Without a key at the end, the explanation follows its question.
                    n, seen, titles = j, set(), set()
                    while not key and n < end and n < j + 30 and (n > j or speaks[n] or aside[n]):
                        cost += 0.1 + 2.0 * (numbered[n] and not speaks[n]) + 1.2 * asks[n] * (not speaks[n]) + 1.5 * bool(letters[n]) + 4.0 * (owner[n] in seen) + 4.0 * (titled[n] in titles)
                        titles |= {titled[n]} - {""}
                        seen |= {owner[n]} - {""}
                        n += 1
                        reach(n, cost, (i, i + above, j, n))
        cuts, i = [], end
        while i > first:
            back = best[i][1]
            if back[1] is not None:
                cuts.append((*back, ))
            i = back[0]
        return cuts[::-1]

    # The key says how many questions there are; count on more of them until that many are found.
    cuts = cut(0.0 if key else 3.0)
    for reward in (0.7, 1.4, 2.1, 2.8, 3.5, 4.2) if key else ():
        if len(cuts) >= len(key):
            break
        cuts = cut(reward)
    if key and len(cuts) != len(key) or not cuts or content_type == "mcq-set" and len(cuts) < 2:
        return ""
    out, shared = [], []
    for number, (a, b, c, d) in enumerate(cuts, 1):
        m = SHARED.match(found[a].text)
        lines_ = [n for n in range(a + 1, b + 1) if not spare(found[n - 1])]
        if m and int(m[1]) == number and len(lines_) > 1:
            shared.append(f"shared: {_ranges(lines_[:-1])} for {m[1]}-{m[2]}")
            lines_ = lines_[-1:]
        why = list(range(c + 1, d + 1))
        answers = [o for _, o, said in _owners(found, key.get(number, why)) if said]
        out.append(f"q {number}: {_ranges(lines_)} | {b + 1}-{c} | {answers[0] if len(answers) == 1 else '?'}" + (f" | {_ranges(why)}" if why else ""))
    offer = "\n".join(shared + out)
    # An offer that contradicts the text would only mislead.
    problems = [p for p in check(read(offer, found), found, content_type) if "have no place" not in p]
    return "" if problems else offer


# ------------------------------------------------------------------ reading a reply

def _numbers(text: str, size: int) -> list[int]:
    out = []
    for part in re.split(r"[,\s]+(?=\d)|,|;", text.strip()):
        part = part.strip()
        m = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d+))?", part)
        if part and not m:
            raise LayoutError(f'"{part}" is not a line number or range')
        if part:
            a, b = int(m[1]), int(m[2] or m[1])
            if not 1 <= a <= b <= size:
                raise LayoutError(f"there are no lines {part}; the last is {size}")
            out += range(a, b + 1)
    return out


@dataclass
class Question:
    number: int
    stem: list[int]
    choices: list[int]
    letters: int = 0            # choices that exist only in a picture
    answer: str = ""
    why: list[int] = field(default_factory=list)


@dataclass
class Layout:
    title: str = ""
    authors: str = ""
    headings: dict = field(default_factory=dict)
    bullets: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    drop: list = field(default_factory=list)
    directions: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    shared: list = field(default_factory=list)      # (lines, first question, last question)
    frqs: list = field(default_factory=list)        # [(part or points, lines), ...]
    written: list = field(default_factory=list)     # (question lines, solution lines) without choices, in an article
    front: list = field(default_factory=list)       # lines that gave the title and the authors
    tables: int = 0             # tables whose rows went into questions


def read(reply: str, found: list[Line], suggested: str = "") -> Layout:
    """The reply as a layout, on top of what was suggested. Raises LayoutError with every line that cannot be read."""
    size, plan, wrong = len(found), read(suggested, found) if suggested else Layout(), []
    offered = list(plan.questions)
    listed, plan.bullets, plain = plan.bullets, [], set()
    if re.search(r"^shared:", reply, re.M | re.I):
        plan.shared = []
    for raw in reply.strip().split("\n"):
        raw = raw.strip().strip("`").strip()
        if not raw or raw.lower().strip(" .") == "ok":
            continue
        name, _, value = raw.partition(":")
        name = " ".join(name.lower().split())
        value = value.strip()
        try:
            if name in {"title", "authors", "author"}:
                named = _numbers(value, size) if re.fullmatch(r"[\d,\s–-]+", value) else []
                if named:
                    value = ", ".join(found[n - 1].text for n in named)
                    plan.front += named
                if name == "title":
                    from .predraft import _unnumbered
                    plan.title = " ".join(_unnumbered(re.sub(r"\$@?", "", value)).split()) or value
                else:
                    plan.authors = ", ".join(_names(value))
            elif re.fullmatch(r"h[1-3]", name):
                plan.headings.update({n: int(name[1]) for n in _numbers(value, size)})
            elif name in {"list", "bullets"}:
                plan.bullets += _numbers(value, size)
            elif name in {"steps", "numbered"}:
                plan.steps += _numbers(value, size)
            elif name == "text":
                plain |= set(_numbers(value, size))
            elif name == "drop":
                plan.drop += _numbers(value, size)
            elif name == "directions":
                plan.directions += _numbers(value, size)
            elif name == "shared":
                m = re.fullmatch(r"(.+?)\s+for\s+(?:q\s*)?(\d+)(?:\s*[-–,]\s*(\d+))?", value)
                if not m:
                    raise LayoutError("write it as: shared: 20-22 for 4-8")
                plan.shared.append((_numbers(m[1], size), int(m[2]), int(m[3] or m[2])))
            elif re.fullmatch(r"q ?\d*", name):
                parts = [p.strip() for p in value.split("|")]
                number = int(re.sub(r"\D", "", name) or max((q.number for q in plan.questions), default=0) + 1)
                plan.questions = [q for q in plan.questions if q.number != number]
                if value.lower() == "none":
                    continue
                if len(parts) < 3:
                    raise LayoutError("a question needs stem | choices | answer | explanation")
                letters = re.fullmatch(r"A\s*[-–]\s*([B-J])", parts[1])
                answer = parts[2].upper().strip(" .()")
                if answer not in {"", "?", "-"} and not re.fullmatch(r"[A-J]", answer):
                    raise LayoutError(f'the answer must be one letter, or ? when nothing supports one, not "{parts[2]}"')
                pictured = letters and all(found[n - 1].record.kind == "image" for n in _numbers(parts[0], size))
                if pictured and not (len(parts) > 3 and re.search(r"\w{2}", parts[-1])):
                    raise LayoutError("open the picture sheet, use the number printed in the picture as the question number, and end the entry with the first words printed in it")
                if letters and len(parts) > 3 and re.search(r"[A-Za-z]{2}", parts[-1]):
                    parts.pop()
                plan.questions.append(Question(number, _numbers(parts[0], size),
                                               [] if letters else _numbers(parts[1], size), ord(letters[1]) - 64 if letters else 0,
                                               answer.strip("?-"), _numbers(parts[3], size) if len(parts) > 3 else []))
            elif re.fullmatch(r"written ?\d*", name):
                asked, _, solved = value.partition("|")
                plan.written.append((_numbers(asked, size), _numbers(solved, size)))
            elif re.fullmatch(r"frq ?\d*", name):
                pieces = []
                for part in [p.strip() for p in value.split("|") if p.strip()]:
                    m = re.fullmatch(r"(?:(stimulus)|part\s+([A-Z])|(\d+(?:\.\d+)?)\s*(?:points?|pts?))\s*:?\s*(.*)", part, re.I)
                    if not m:
                        raise LayoutError(f'"{part}" should begin with stimulus, part A, or a number of points')
                    pieces.append(("stimulus" if m[1] else m[2].upper() if m[2] else float(m[3]), _numbers(m[4], size)))
                # "stimulus" again before a later part is what that part opens with.
                for n in range(len(pieces) - 1, 0, -1):
                    if pieces[n][0] != "stimulus" and isinstance(pieces[n][0], str) and pieces[n - 1][0] == "stimulus" and any(isinstance(k, str) and k != "stimulus" for k, _ in pieces[:n - 1]):
                        pieces[n - 1:n + 1] = [(pieces[n][0], pieces[n - 1][1] + pieces[n][1])]
                if not any(isinstance(k, str) and k != "stimulus" for k, _ in pieces):
                    raise LayoutError("name at least one part, such as part A 5-7")
                plan.frqs.append(pieces)
            else:
                raise LayoutError("this line does not begin with title, authors, h1, h2, h3, list, steps, text, drop, directions, shared, q, written or frq")
        except LayoutError as error:
            wrong.append(f"{raw[:60]}: {error}")
    if wrong:
        raise LayoutError("; ".join(wrong))
    # A single line named for dropping is meant, also where a range runs over it.
    out = {n for n in plan.drop if found[n - 1].record.kind != "image" and not _sentence(found[n - 1].text)}
    inside = lambda numbers: [n for n in numbers if n not in out] if len(numbers) > 1 else numbers
    plan.frqs = [[(kind, inside(numbers)) for kind, numbers in pieces] for pieces in plan.frqs]
    for q in plan.questions:
        if not any(q is o for o in offered):
            q.stem, q.why = inside(q.stem), inside(q.why)
    # Whatever the reply says about a line replaces what was suggested for it.
    said = {n for q in plan.questions if not any(q is o for o in offered) for n in q.stem + q.choices + q.why} | set(plan.drop) | set(plan.headings) | set(plan.bullets) | set(plan.steps)
    kept = [q for q in plan.questions if not any(q is o for o in offered) or not said & {*q.stem, *q.choices, *q.why}]
    if len(kept) < len(plan.questions) or len({q.number for q in kept}) < len(kept):
        kept.sort(key=lambda q: min(q.stem, default=0))
        if not any(q.letters for q in kept):
            for number, q in enumerate(kept, 1):
                q.number = number
    for q in kept:
        # A question sent again without its explanation keeps the one that was suggested for it.
        old = next((o for o in offered if o.stem == q.stem or o.choices and o.choices == q.choices), None)
        if old and not q.why:
            q.why = old.why
    plan.questions = kept
    # A suggested list stays unless one of its lines belongs to a question; single lines may be something else.
    asked = {n for q in kept for n in q.stem + q.choices + q.why} | {n for a, b in plan.written for n in a + b}
    other = plain | set(plan.drop) | set(plan.headings) | set(plan.steps) | set(plan.front)
    runs: list[list[int]] = []
    for n in listed:
        if runs and runs[-1][-1] == n - 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    plan.bullets = sorted({n for n in plan.bullets if n not in plain} | {n for run in runs if not asked & set(run) for n in run if n not in other})
    _complete_series(plan, found, asked | other | set(plan.bullets))
    _raise_sections(plan)
    return plan


def _complete_series(plan: Layout, found: list[Line], placed: set[int]) -> None:
    """Where "Point A" and "Point C" are headings, so is a line that says "Point B"."""
    def series(n: int) -> str:
        words = re.sub(r"\$@?", "", found[n - 1].text).strip(" :.").split()
        return " ".join(words[:-1]).lower() if 1 < len(words) <= 4 and re.fullmatch(r"[A-Z]|\d{1,2}", words[-1]) else ""
    levels: dict[str, list[int]] = {}
    for n, level in plan.headings.items():
        levels.setdefault(series(n), []).append(level)
    for n in range(1, len(found) + 1):
        if n not in placed and found[n - 1].record.kind in {"para", "heading"} and series(n) and len(levels.get(series(n), [])) > 1:
            plan.headings[n] = levels[series(n)][0]


def _raise_sections(plan: Layout) -> None:
    """An introduction, or a title counted as a heading, holds no sections: those named inside it are main sections."""
    order = sorted(plan.headings)
    if not order:
        return
    # Sections with no main section above them are main sections.
    orphans = order[:next((k for k, n in enumerate(order) if plan.headings[n] == 1), len(order))]
    if orphans:
        above = min(plan.headings[n] for n in orphans) - 1
        plan.headings.update({n: plan.headings[n] - above for n in orphans})
        return
    until = next((n for n in order[1:] if plan.headings[n] == 1), None)
    inside = [n for n in order[1:] if until is None or n < until]
    sections = [n for n in order if plan.headings[n] == 2]
    if len(set(sections) & set(inside)) > 2 and len(set(sections) & set(inside)) > len(sections) * 2 / 3:
        plan.headings.update({n: max(1, plan.headings[n] - 1) for n in inside})


def _names(text: str) -> list[str]:
    """The authors of a byline, without the people who reviewed or edited."""
    text = re.split(r";|\bpeer[- ]?review|\breviewed\b|\bedited\b", text, flags=re.I)[0]
    text = re.sub(r"^\s*(?:(?:written|authored|created|made|compiled)\s+)?by\b:?\s*", "", text.strip(), flags=re.I)
    return [n for n in (p.strip(" .!") for p in re.split(r",|\band\b|&", text)) if n]


def _choices(found: list[Line], numbers: list[int]) -> list[list[int]]:
    """The lines of each choice. A label alone on its line belongs to what follows it, and a credit to its picture."""
    out: list[list[int]] = []
    for n in numbers:
        text = found[n - 1].text
        bare = out and re.fullmatch(r"\(?[A-Ja-j](?:\.\)|[.):])", found[out[-1][0] - 1].text.strip())
        if bare and (len(out[-1]) == 1 or found[n - 1].record.kind == "image" and not LABEL.match(text)) or out and found[n - 2].record.kind == "image" and out[-1][-1] == n - 1 and found[n - 1].record.kind == "para" and CREDIT.match(text) and not LABEL.match(text):
            out[-1].append(n)
        else:
            out.append([n])
    return out


def _owners(found: list[Line], numbers: list[int]) -> list[tuple[int, str, bool | None]]:
    """(line, choice it speaks about, whether it calls that choice correct) for explanation lines."""
    out = []
    for n in numbers:
        line = found[n - 1]
        heard = [_bare(line.text)] if line.row < 0 else line.text.split(" | ")
        if len(heard) > 1 and OWNER.match(heard[0]) and JUDGED.match(heard[1]):
            heard = [f"{OWNER.match(heard[0])[1]} is {heard[1]}"]
        for text in heard:
            m = VERDICT.match(text) or OWNER.match(text)
            if m:
                said = None if not re.search(r"correct", m[0], re.I) else not m[2]
                if not out or out[-1][1] != m[1].upper():
                    out.append((n, m[1].upper(), said))
                elif said is not None:
                    out[-1] = (out[-1][0], m[1].upper(), said)
            elif out and out[-1][2] is None and JUDGED.match(text):
                out[-1] = (*out[-1][:2], not JUDGED.match(text)[1])
            elif KEYED.match(text) and not out:
                out.append((n, KEYED.match(text)[1].upper(), True))
    return out


def is_title(line: Line) -> bool:
    words = line.text.split()
    return line.record.kind != "image" and line.row < 0 and 1 < len(words) <= 14 and not re.search(r"[.?:;,]$", line.text) and not re.match(r"\d+\s*[.)]", line.text)


def spare(line: Line) -> bool:
    """A line that only numbers or titles its surroundings; a set has no place for it."""
    cells = [c for c in line.text.split(" | ") if c.strip()] if line.row >= 0 else [line.text]
    if len(cells) == 2 and line.row >= 0 and NUMBER.match(" ".join(cells)):
        return True
    return line.record.kind != "image" and bool(cells) and all(NUMBER.match(c) or TOPIC.match(NUMBERED.sub("", c)) and len(c.split()) < 16 or HEADERS.match(c) for c in cells)


def _keep_credits(plan: Layout, found: list[Line]) -> None:
    """A credit goes wherever its picture went."""
    fields = [f for q in plan.questions for f in (q.stem, q.choices, q.why)] + [f for f, _, _ in plan.shared] + [f for p in plan.frqs for _, f in p]
    placed = {n for f in fields for n in f} | set(plan.directions) | set(plan.headings)
    for n in range(2, len(found) + 1):
        if n not in placed and found[n - 2].record.kind == "image" and found[n - 1].record.kind == "para" and len(found[n - 1].text.split()) < 25 and CREDIT.match(found[n - 1].text):
            plan.drop = [d for d in plan.drop if d != n]
            for f in fields:
                if n - 1 in f:
                    f.insert(f.index(n - 1) + 1, n)
                    placed.add(n)
                    break


def _discussed(found: list[Line], numbers: list[int]) -> set[str]:
    """Every choice an explanation speaks of, also in the middle of a paragraph."""
    return {o for _, o, _ in _owners(found, numbers)} | {m for n in numbers for m in re.findall(r"\(([A-J])\) (?=is\b|[a-z])", found[n - 1].text)}


def _bounded(found: list[Line], q: Question) -> bool:
    """Whether printed numbers stand on both sides of a question, so that its choices cannot be more or fewer."""
    after = max(q.choices, default=0)
    return bool(q.stem and q.choices and NUMBERED.match(found[min(q.stem) - 1].text) and list(range(min(q.stem), after + 1)) == sorted(q.stem + q.choices)
                and (after == len(found) or NUMBERED.match(found[after].text) or SHARED.match(found[after].text)))


# "Explanation:", "Answer Key:", "Answer and Explanation:". A plain "Answer:" gives the letter and may stand beside one of these.
TITLED = re.compile(r"(?:answers?\s*(?:and|&|/)?\s*)?(?:explanations?|rationales?|reasoning|justifications?|solutions?|key)\s*:", re.I)


def _title_of(text: str) -> str:
    m = TITLED.match(text)
    return re.sub(r"\W+", " ", m[0]).strip().lower() if m else ""


SUBPART = re.compile(r"\(?(i{1,3}|iv|v)[.)](?=\s|$)", re.I)
AWARD = re.compile(r"^\W*\d+\s*(?:points?|pts?|marks?)\b", re.I)


PRINTED = re.compile(r"^\W*(\d+)\s*(?:points?|pts?|marks?)\W*$", re.I)


def _points(pieces: list, label: str) -> float:
    total, part = 0.0, ""
    for kind, _ in pieces:
        part = kind if isinstance(kind, str) else part
        total += kind if isinstance(kind, float) and part == label else 0
    return total


def _frq_order(count: int, pieces: list, found: list[Line]) -> list[str]:
    """Parts in order, one question per entry, and no worked solution among the lines students are asked."""
    out = []
    parts = [k for k, _ in pieces if isinstance(k, str) and k != "stimulus"]
    if parts != sorted(set(parts)) or [k for k, _ in pieces].count("stimulus") > 1:
        out.append(f"frq {count} holds more than one question (parts {', '.join(parts)}); give each question its own frq line")
    if parts and parts[0] != "A":
        out.append(f"frq {count} begins with part {parts[0]}; it continues the question before it, so put its parts into that frq entry")
    prompt: set[int] = set()
    bare: list[int] = []
    for kind, numbers in pieces:
        if isinstance(kind, str):
            prompt = set(numbers) if kind != "stimulus" else set()
        elif numbers and all(AWARD.match(found[n - 1].text) for n in numbers) and min(numbers) - 1 in prompt:
            bare.append(min(numbers))
    asked: dict[str, int] = {}
    given: Counter = Counter()
    part = ""
    for kind, numbers in pieces:
        if isinstance(kind, str):
            part = kind
            asked[part] = len({m[1].lower() for n in numbers for m in [SUBPART.match(re.sub(r"^\(?[A-Z][.)]\s*", "", found[n - 1].text))] if m})
        else:
            given[part] += 1
    # The letters printed in the source say which part this is.
    for kind, numbers in pieces:
        if isinstance(kind, str) and kind != "stimulus" and numbers:
            label = re.match(r"\(?(?:Part\s*\(?)?([A-H])\)?[.):]*(?=\s|$)", found[min(numbers) - 1].text) if found[min(numbers) - 1].record.kind != "image" else None
            before = found[min(numbers) - 2].text if min(numbers) > 1 else ""
            label = label or re.fullmatch(r"\(?(?:Part\s*\(?)?([A-H])\)?[.):]*", before.strip())
            if label and label[1] != kind and not re.match(r"A [a-z]", found[min(numbers) - 1].text):
                out.append(f"frq {count}: line {min(numbers)} is called part {kind}, but the source prints {label[1]} there; parts A, B, C of one question belong in one frq entry")
    # Where the source prints "1 point" on a line of its own for each solution, their number is known.
    starts = [(kind, min(numbers)) for kind, numbers in pieces if isinstance(kind, str) and kind != "stimulus" and numbers]
    last = max((max(numbers) for _, numbers in pieces if numbers), default=0)
    for (label, begin), stop in zip(starts, [n for _, n in starts[1:]] + [last + 1]):
        printed = [n for n in range(begin, stop) if PRINTED.match(found[n - 1].text) and not (n > 1 and re.match(r"\W*total\b", found[n - 2].text, re.I))]
        points = sum(int(PRINTED.match(found[n - 1].text)[1]) for n in printed)
        entered = _points(pieces, label)
        if printed and entered != points:
            out.append(f"frq {count}: part {label} has {entered:g} points, but the source awards {points} there (lines {_ranges(printed)}); each award is an entry of its own")
    short = [p for p, k in asked.items() if p != "stimulus" and k > 1 and 0 < given[p] < k]
    if short:
        out.append(f"frq {count}: part {', '.join(short)} asks more than one thing (i, ii) but has one solution entry; give the solution of each its own points entry")
    if bare:
        out.append(f"frq {count}: lines {_ranges(bare)} only award points; the solution above each one belongs in the same entry, not in the part students read")
    return out


def unplaced(plan: Layout, found: list[Line]) -> list[int]:
    """Lines of a set that the layout says nothing about."""
    used = {n for q in plan.questions for n in q.stem + q.choices + q.why} | {n for lines_, _, _ in plan.shared for n in lines_}
    used |= {n for pieces in plan.frqs for _, numbers in pieces for n in numbers} | set(plan.drop + plan.directions + list(plan.headings))
    return [n for n in range(1, len(found) + 1) if n not in used and not spare(found[n - 1]) and not re.fullmatch(r"\(?[A-J][.)]?", found[n - 1].text)]


def check(plan: Layout, found: list[Line], content_type: str) -> list[str]:
    """What in the layout contradicts the text."""
    key = keyed(found)
    for q in plan.questions:
        if not q.why and q.number in key and len({x.number for x in plan.questions}) == len(plan.questions):
            q.why = key[q.number]
    _keep_credits(plan, found)
    totals: list = []
    out, used = [], Counter()
    for q in plan.questions:
        used.update(set(q.stem + q.choices + q.why))
    for lines_, _, _ in plan.shared:
        used.update(set(lines_))
    for pieces in plan.frqs:
        used.update(n for _, numbers in pieces for n in numbers)
    # The title heads the page anyway, and a picture's credit is its caption.
    plan.front = [n for n in plan.front if not used[n] and n not in plan.headings]
    plan.drop = sorted(set(plan.drop) | set(plan.front))
    used.update(set(plan.drop + plan.directions + list(plan.headings)))
    twice = [n for n, c in used.items() if c > 1]
    if twice:
        out.append(f"lines {_ranges(twice)} are used more than once")
    placed = {n for q in plan.questions for n in q.stem + q.choices + q.why} | set(plan.drop)
    plan.tables = len({id(found[n - 1].record.node) for n in placed if found[n - 1].row >= 0 or found[n - 1].record.kind == "table"})
    for asked, solved in plan.written:
        used.update(set(asked + solved))
        if not asked:
            out.append("a written question has no lines")
    twice = [n for n, c in used.items() if c > 1]
    if plan.written and twice and not any("more than once" in o for o in out):
        out.append(f"lines {_ranges(twice)} are used more than once")
    if plan.written and content_type != "article":
        out.append("written is only for articles")
    if content_type == "article" and plan.frqs:
        out.append("an article has no frq entries; use q, or leave written questions as text")
    if content_type == "mcq-set" and not plan.questions or content_type == "frq-set" and not plan.frqs:
        out.append("no question was named")
    sizes = Counter(len(_choices(found, q.choices)) or q.letters for q in plan.questions)
    usual = sizes.most_common(1)[0][0] if sizes else 0
    for q in plan.questions:
        options = _choices(found, q.choices)
        count = len(options) or q.letters
        if not q.stem:
            out.append(f"q {q.number} has no stem")
        labels = [LABEL.match(found[o[0] - 1].text) for o in options]
        named = "".join(m[1].upper() for m in labels if m)
        if count < 2:
            out.append(f"q {q.number} needs two or more choices")
        elif len(named) == count and named != "ABCDEFGHIJ"[:count]:
            out.append(f"the choices of q {q.number} are labelled {named}")
        elif count != usual and len(named) != count and not _bounded(found, q) and "".join(sorted(_discussed(found, q.why))) != "ABCDEFGHIJ"[:count]:
            out.append(f"q {q.number} has {count} choices while others have {usual}")
        # A labelled choice in the stem, or in no question, was missed.
        owners = _owners(found, q.why)
        order = "".join(o for _, o, _ in owners)
        if len(set(order)) < len(order) and len(order) >= 2 * len(set(order)) - 1 and len(set(order)) > 1:
            out.append(f"the explanation of q {q.number} goes through {order}, so it covers more than one question")
        right = [o for _, o, said in owners if said]
        if len(right) == 1 and right[0] != q.answer:
            if q.answer:
                out.append(f"q {q.number}: the source says {right[0]} is correct, not {q.answer}")
            else:
                q.answer = right[0]
        elif q.answer and [n for n, o, said in owners if o == q.answer and said is False]:
            out.append(f"q {q.number}: the source says {q.answer} is incorrect")
        elif q.answer and ord(q.answer) - 64 > count:
            out.append(f"q {q.number} has no choice {q.answer}")
        marker = _marker(found, q.why)
        if marker and marker != q.number and len({x.number for x in plan.questions}) == len(plan.questions) and content_type != "article":
            out.append(f"q {q.number}: its explanation is under number {marker} in the source")
    for count, pieces in enumerate(plan.frqs, 1):
        out += _frq_order(count, pieces, found)
        part, sums = "", Counter()
        for kind, numbers in pieces:
            if isinstance(kind, str):
                part = kind
            sums[part] += kind if isinstance(kind, float) else 0
            for n in numbers:
                # A total may run over two lines, and then it begins in the first of them.
                printed = TOTAL.search(" ".join(found[m - 1].text for m in (n, n + 1) if m <= len(found)))
                if printed and printed.start() < len(found[n - 1].text):
                    totals.append((count, printed[1].upper() if printed[1] else "", int(printed[2]), part))
        mine = [t for t in totals if t[0] == count]
        for number, label, points, _ in dict.fromkeys(mine):
            given = sums[label] if label else sum(sums.values())
            if given != points:
                out.append(f"frq {count}: {f'part {label}' if label else 'the whole question'} adds up to {given:g} points, but the source says {points}")
    for q in plan.questions:
        titled = [(n, _title_of(found[n - 1].text)) for n in q.why if TITLED.match(found[n - 1].text)]
        titles = [n for n, title in titled if title == titled[0][1]]
        if len(titles) > 1:
            out.append(f"the explanation of q {q.number} has a second title in line {titles[1]}; another question lies between, give it its own q entry")
    if content_type == "article":
        answered = {n for q in plan.questions for n in q.why}
        loose = [n for n, l in enumerate(found, 1) if n not in answered and (VERDICT.match(_bare(l.text)) or KEYED.match(l.text))]
        judged = [n for n, l in enumerate(found, 1) if n not in answered and JUDGED.match(l.text)]      # "Incorrect. This is ..."
        loose += judged if len(judged) > 2 else []
        if len({(_owners(found, [n]) or [(0, "")])[0][1] for n in loose}) > 2 or len(judged) > 2:
            out.append(f"lines {_ranges(loose)} explain answer choices but belong to no question; add the q entries they answer")
    sizes = [sum(isinstance(k, str) and k != "stimulus" for k, _ in pieces) for pieces in plan.frqs]
    if sizes.count(1) > 1 and max(sizes) > 1:
        out.append(f"{sizes.count(1)} frq entries have a single part while another has {max(sizes)}; parts that follow each other belong to one question")
    if any("adds up to" in o for o in out):
        out.append("totals and notes carry no points of their own; put them with the entry above")
    if content_type == "mcq-set" and plan.questions and numbered_questions(found) > len(plan.questions):
        out.append(f"the source counts {numbered_questions(found)} questions, but the layout has {len(plan.questions)}")
    if content_type != "article":
        left = unplaced(plan, found)
        choices = [n for n in plan.drop if LABEL.match(found[n - 1].text) and not spare(found[n - 1]) and len(found[n - 1].text.split()) > 1]
        if len(choices) > 1:
            out.append(f"lines {_ranges(choices)} are labelled like answer choices and cannot be dropped")
        if left:
            out.append(f"lines {_ranges(left)} have no place; give each to a question, or put it in drop if it is only a label")
        pictures = [n for n in plan.drop if found[n - 1].record.kind == "image"]
        if pictures:
            out.append(f"lines {_ranges(pictures)} are pictures; pictures cannot be dropped")
    longer = [n for n in plan.drop if found[n - 1].record.kind in {"para", "heading"} and _sentence(found[n - 1].text)]
    if longer:
        out.append(f"lines {_ranges(longer)} are content, not labels, and cannot be dropped")
    return out


def _marker(found: list[Line], numbers: list[int]) -> int | None:
    """The question number printed just above an explanation."""
    for n in range(min(numbers, default=1) - 1, max(0, min(numbers, default=1) - 4), -1):
        for cell in found[n - 1].text.split(" | "):
            m = NUMBER.match(cell.strip()) or NUMBERED.match(cell.strip()) if spare(found[n - 1]) else None
            if m:
                return int(m[1])
        if not spare(found[n - 1]):
            return None
    return None


def _ranges(numbers) -> str:
    out = []
    for n in sorted(set(numbers)):
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


# ------------------------------------------------------------------ building

class Builder:
    """Turns a checked layout into the pieces build_predraft works with."""

    def __init__(self, found: list[Line], plan: Layout, counts: dict):
        self.found, self.plan, self.counts = found, plan, counts

    def hide(self, opening: list[str]) -> None:
        """Leave out opening lines that the page shows elsewhere, such as its title."""
        for text in opening:
            n = next((n for n, l in enumerate(self.found[:8], 1) if l.text == text and n not in self.plan.drop), None)
            if n:
                self.plan = replace(self.plan, drop=[*self.plan.drop, n], headings={k: v for k, v in self.plan.headings.items() if k != n})

    def take(self, numbers: list[int]) -> list:
        """Records for these lines; rows of one table that stand together are a table again."""
        from .predraft import Record
        out = []
        for n in numbers:
            line = self.found[n - 1]
            if line.row >= 0 and out and out[-1].kind == "table" and out[-1].node.get("part") is line.record.node:
                out[-1].node["rows"].append(line.record.node["rows"][line.row])
            elif line.row >= 0:
                out.append(Record("table", {**line.record.node, "rows": [line.record.node["rows"][line.row]], "part": line.record.node}))
            else:
                rec = replace(line.record, bullet=None, ordered=False)
                if rec.kind == "heading":       # its bold came with the heading style
                    rec = replace(rec, kind="para", groups=[replace(g, bold=False) for g in rec.groups])
                out.append(rec)
        return out

    def _joined(self, cells: list) -> list:
        from .predraft import Group
        out = []
        for cell in cells:
            if any(g.text.strip() for g in cell):
                out += ([Group(" ")] if out else []) + cell
        return out

    def why(self, numbers: list[int], answer: str) -> list:
        """Explanation paragraphs. A choice's letter in a cell or on a line of its own joins the text it belongs to."""
        from .predraft import Q_LABEL_RE, Group, Record, _plain, _strip_label
        out, owner = [], None
        for n in numbers:
            line = self.found[n - 1]
            if spare(line):
                continue
            if line.row >= 0:
                cells = [c for c in line.cells if _plain(c)]
                head = OWNER.match(_plain(cells[0])) if cells else None
                owner = head or owner
                groups = self._joined(cells[1:] if head else cells)
                if not groups:
                    continue
            elif line.record.kind in {"image", "table"}:
                out.append(line.record)
                continue
            else:
                head = OWNER.match(line.text)
                if head:
                    owner = head
                    continue
                groups = line.record.groups
                if n == numbers[0] and TITLED.match(line.text):
                    groups = _strip_label(groups, re.compile(TITLED.pattern + r"\s*(\S)", re.I)) if TITLED.sub("", line.text).strip() else []
                    if not groups:
                        continue
                if n == numbers[0] and _bare(line.text) != line.text and VERDICT.match(_bare(line.text)):
                    groups = _strip_label(_strip_label(groups, Q_LABEL_RE), re.compile(r"^(?:UNIT INFO|Topics?|Units?)\s*:?\s*[\d., &]+\s*(\S)", re.I))
            text = _plain(groups)
            if owner and not VERDICT.match(text):
                judged = JUDGED.match(text)
                if judged:
                    groups = _strip_label(groups, re.compile(r"^(?:in)?correct\s*[.:!,-]\s*(\S)", re.I))
                said = re.search(r"(in)?correct", owner[0], re.I) or judged
                wrong = bool(said[1]) if said else owner[1].upper() != answer
                groups = [Group(f"{owner[1].upper()} is {'in' if wrong else ''}correct. " if said or answer else f"({owner[1].upper()}) ")] + groups
            owner = None
            groups = [replace(g, text=re.sub(r"\n", " ", g.text)) for g in groups]
            out.append(Record("para", line.record.node, groups, _plain(groups)))
        return out

    def question(self, q: Question) -> dict:
        from .predraft import Group, _plain, _strip_label
        choices, extra = [], {}
        for k, numbers in enumerate(_choices(self.found, q.choices)):
            records = self.take(numbers)
            if len(records) > 1 and records[1].kind == "para" and len(LABEL.sub("", records[0].plain)) == 0:
                label = records.pop(0)
                records[0].groups = label.groups + [Group(" ")] + records[0].groups
                records[0].plain = _plain(records[0].groups)
            if records[0].kind != "para":       # the choice is the picture itself
                records.insert(0, replace(records[0], kind="para", plain="", groups=[]))
            choices.append(records[0])
            if records[1:]:
                extra[k] = records[1:]
        labels = [LABEL.match(c.plain) for c in choices]
        # A lone "A." may be content. Two or more that name their own place are labels, also where the others have lost theirs.
        own = [bool(m) and m[1].upper() == "ABCDEFGHIJ"[k] for k, m in enumerate(labels)]
        if choices and (all(labels) or sum(own) > 1 and sum(own) == sum(map(bool, labels))):
            for c in [c for c, m in zip(choices, labels) if m]:
                c.groups = _strip_label(c.groups, re.compile(r"^\(?[A-Ja-j](?:\.\)|[.):])\s*(\S)")) if LABEL.sub("", c.plain) else []
                c.plain = _plain(c.groups)
        if q.letters:
            blank = self.found[q.stem[0] - 1].record
            choices = [replace(blank, kind="para", plain=x, groups=[Group(x)]) for x in "ABCDEFGHIJ"[:q.letters]]
        topic = ""
        for n in range(max(1, min(q.why, default=1) - 3), min(q.why, default=1) + 2):
            if n > len(self.found) or not (spare(self.found[n - 1]) or n in q.why[:1]):
                continue
            for cell in self.found[n - 1].text.split(" | "):
                m = TOPIC.match(NUMBERED.sub("", cell.strip()))
                topic = m[1] if m else topic
        return {"stem": self.take(q.stem), "topic": topic, "choices": choices, "choice_images": extra, "unlabeled": True,
                "answer": [q.answer] if q.answer else [], "explanation": self.why(q.why, q.answer), "number": q.number}

    def article(self) -> tuple[list, list, set]:
        """(records in order, [(start, end, question)], indexes shown elsewhere)"""
        plan = self.plan
        questions, inside = {}, set()
        for q in plan.questions:
            questions[min(q.stem)] = self.question(q)
            inside |= {*q.stem, *q.choices, *q.why}
        for asked, solved in plan.written:
            questions[min(asked)] = {"written": True, "intro": [], "part": None, "prompt": self.take(asked), "points": self.why(solved, ""), "capped": False, "number": 0, "topic": ""}
            inside |= {*asked, *solved}
        for number, (lines_, a, b) in enumerate(plan.shared):
            inside |= set(lines_)
            for q in plan.questions:
                if a <= q.number <= b:
                    questions[min(q.stem)]["shared_stimulus"] = self.take(lines_)
        records, starts, gone = [], [], set(plan.drop) | {n for n, l in enumerate(self.found, 1) if l.record.kind == "para" and re.fullmatch(r"[-–—_=* ]{4,}", l.text)} | {n for n in range(1, len(self.found) + 1) if plan.questions and inside and n > min(inside) and n not in plan.headings and spare(self.found[n - 1])}
        n = 1
        while n <= len(self.found):
            if n in questions:
                starts.append((len(records), len(records) + 1, questions[n]))
                records.append(self.found[n - 1].record)
            elif n not in inside and n not in gone:
                line = self.found[n - 1]
                if line.row >= 0:
                    first = n
                    while n < len(self.found) and self.found[n].row >= 0 and self.found[n].record.node is line.record.node and n + 1 not in inside | gone:
                        n += 1
                    records += self.take(list(range(first, n + 1)))
                    n += 1
                    continue
                rec = line.record
                if rec.kind in {"para", "heading"}:
                    level = plan.headings.get(n)
                    if level:
                        rec = replace(rec, kind="heading", style=f"HEADING_{level}", bullet=None, ordered=False)
                    elif n in plan.bullets or n in plan.steps:
                        plain = [replace(g, bold=False, italic=False) for g in rec.groups] if rec.kind == "heading" else rec.groups
                        rec = replace(rec, kind="para", bullet={"listId": "layout"}, ordered=n in plan.steps, groups=plain)
                    elif rec.kind == "heading":
                        rec = replace(rec, kind="para", style="NORMAL_TEXT", groups=[replace(g, bold=False) for g in rec.groups])
                above = self.found[n - 2] if n > 1 else None
                if rec.kind == "para" and rec.bullet and records and records[-1].kind == "para" and above and above.record.node is rec.node and n - 1 not in inside | gone \
                        and not any(m in plan.bullets or m in plan.steps or m in plan.headings for m in (n - 1, n)):
                    # A line break inside one list item does not start another.
                    records[-1] = replace(records[-1], groups=[*records[-1].groups, _newline(), *rec.groups], plain=f"{records[-1].plain} {rec.plain}")
                    n += 1
                    continue
                records.append(rec)
            n += 1
        return records, starts, set()

    def mcq_blocks(self, render) -> list[str]:
        from .predraft import _question_block, inline_fhm
        from .parse import escape_line
        blocks = ["::: directions\n" + escape_line(inline_fhm(r.groups, counts=self.counts)) + "\n:::" for r in self.take(self.plan.directions)]
        for q in sorted(self.plan.questions, key=lambda q: q.number):
            content = [render(r) for lines_, a, b in self.plan.shared if a <= q.number <= b for r in self.take(lines_)]
            blocks.append(_question_block(self.question(q), self.counts, render, content or None))
        return blocks

    def frq_blocks(self, render) -> list[str]:
        from .predraft import Q_LABEL_RE, Record, _plain, _strip_label, inline_fhm
        from .parse import escape_line
        blocks = []
        part_label = re.compile(r"^(?:Part\s*)?\(?[A-Z](?:\.\)|[.):])\s*(\S)", re.I)
        for pieces in self.plan.frqs:
            out = ["::: frq", "stimulus:"]
            for kind, numbers in pieces:
                if kind == "stimulus":
                    for k, rec in enumerate(self.take(numbers)):
                        if not k and rec.kind == "para":
                            rec.groups = _strip_label(rec.groups, Q_LABEL_RE)
                        out.append(render(rec))
                elif isinstance(kind, str):
                    said = [r for r in self.take(numbers) if not re.fullmatch(rf"(?:Part\s*)?\(?{kind}\)?[.):]*", r.plain.strip(), re.I)]
                    if said and said[0].kind == "para" and re.match(rf"(?:Part\s*)?\(?{kind}(?:\.\)|[.):])", said[0].plain, re.I):
                        said[0].groups = _strip_label(said[0].groups, part_label)
                    out.append(f"part {kind}: " + (render(said[0]) if said and said[0].kind == "para" else ""))
                    out += [render(r) for r in (said[1:] if said and said[0].kind == "para" else said)]
                else:
                    text = []
                    for n in numbers:
                        line = self.found[n - 1]
                        if line.row >= 0:
                            groups = self._joined(line.cells)
                            text += [Record("para", line.record.node, p, _plain(p)) for p in _split(groups, "\n") if _plain(p)]
                        else:
                            text += self.take([n])
                    shown = [render(r) for r in text]
                    out.append(f"criterion ({kind:g} point{'' if kind == 1 else 's'}): " + (shown[0] if shown else ""))
                    out += shown[1:]
            blocks.append("\n".join(out + [":::"]))
            self.counts["frq-set"] = self.counts.get("frq-set", 0) + 1
        return blocks
