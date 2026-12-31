"""FHM text -> document model -> FiveHive JSON.

``parse_document`` turns draft text into blocks that remember their draft line
numbers. ``compile_document`` turns those blocks into website JSON plus the
bookkeeping the MCP needs (block line map, image placements). Agents never
see that bookkeeping.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from . import inline
from .syntax import unicode_math

QUESTION_KINDS = {"mcq": "mcq", "multi": "multi-answer", "frq": "frq"}
ALERT_KINDS = {"primary", "secondary", "info", "success", "warning", "danger", "light", "dark"}
IMAGE_LINE_RE = re.compile(r"^\[image\s+(\d+)\]\s*$")
# "2.6 - Resonance" style headings repeat the CED topic; the guidelines say to remove them.
TOPIC_HEADING_RE = re.compile(r"^\s*(?:unit\s+|topic\s+)?\d+(?:\.\d+)+\s*[-–—:]", re.I)
CHOICE_RE = re.compile(r"^- \[( |x|X)\](?: (.*))?$")
LABEL_RE = re.compile(r"^([A-Z]) is (?:in)?correct\.")
BLOCK_START_RES = [
    re.compile(r"^#{1,6}\s"),
    re.compile(r"^\s*- "),
    re.compile(r"^\s*-$"),
    re.compile(r"^\s*\d+[.)]\s"),
    re.compile(r"^\|"),
    re.compile(r"^>(\s|$)"),
    re.compile(r"^:::"),
    re.compile(r"^```"),
    re.compile(r"^\[image\s+\d+\]\s*$"),
    re.compile(r"^(caption|alt|youtube|topic|explanation|content|stem|stimulus|directions|model answer):", re.I),
    re.compile(r"^part [A-Z]\b.*:", re.I),
    re.compile(r"^criterion\b", re.I),
    re.compile(r"^---\s*$"),
]


def is_block_start(line: str) -> bool:
    return any(p.match(line) for p in BLOCK_START_RES)


def escape_line(line: str) -> str:
    """Escape a literal text line so it can't be read as FHM structure."""
    if is_block_start(line):
        return "\\" + line
    # Inline escaping already wrote "\[" for a literal bracket. A second
    # backslash would survive as text, so "[image N]" would not round-trip.
    if line.startswith("\\") and not line.startswith("\\[") and is_block_start(line[1:]):
        return "\\" + line
    return line


def unescape_line(line: str) -> str:
    prefix=line[:len(line)-len(line.lstrip())]
    value=line[len(prefix):]
    if value.startswith("\\") and is_block_start(value[1:]):
        return prefix+value[1:]
    return line


@dataclass
class Problem:
    line: int
    message: str
    kind: str = "must_fix"


@dataclass
class Document:
    meta: dict = field(default_factory=dict)
    blocks: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    meta_lines: dict = field(default_factory=dict)


# ---------------------------------------------------------------- parsing

def _math_open(text: str) -> bool:
    """True when text has a $@ that is not yet closed by $."""
    i = 0
    open_ = False
    while i < len(text):
        if text.startswith("\\$", i):
            i += 2
            continue
        if not open_ and text.startswith("$@", i):
            open_ = True
            i += 2
            continue
        if open_ and text[i] == "$":
            open_ = False
        i += 1
    return open_


def parse_document(text: str) -> Document:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    doc = Document()
    i = 0
    if lines and lines[0].strip() == "---":
        j = 1
        while j < len(lines) and lines[j].strip() != "---":
            raw = lines[j]
            if raw.strip():
                key, sep, value = raw.partition(":")
                if not sep:
                    doc.problems.append(Problem(j + 1, f'Front matter line "{raw.strip()}" needs the form "key: value".'))
                else:
                    doc.meta[key.strip().lower()] = value.strip()
                    doc.meta_lines[key.strip().lower()] = j + 1
            j += 1
        if j >= len(lines):
            doc.problems.append(Problem(1, "Front matter starts with --- but never closes with another --- line."))
            return doc
        i = j + 1
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        start = i + 1
        escaped = line.startswith("\\") and is_block_start(line[1:])
        if escaped:
            i = _parse_paragraph(lines, i, doc)
            continue
        if re.match(r"^#{1,6}\s", line):
            level = len(line) - len(line.lstrip("#"))
            content = line[level:].strip()
            if level > 3:
                doc.problems.append(Problem(start, "Headings go down to ### only."))
                level = 3
            doc.blocks.append({"t": "heading", "level": level, "text": content, "line": start, "end": start})
            i += 1
            continue
        if line.startswith(":::"):
            i = _parse_fenced(lines, i, doc)
            continue
        if line.startswith("```"):
            lang = line[3:].strip()
            j = i + 1
            body = []
            while j < n and not lines[j].startswith("```"):
                body.append(lines[j])
                j += 1
            if j >= n:
                doc.problems.append(Problem(start, "Code block opened with ``` is never closed."))
            doc.blocks.append({"t": "code", "lang": lang, "code": "\n".join(body), "line": start, "end": min(j + 1, n)})
            i = j + 1
            continue
        m = IMAGE_LINE_RE.match(line)
        if m:
            block = {"t": "image", "n": int(m.group(1)), "caption": "", "alt": "", "line": start, "end": start}
            j = i + 1
            while j < n and re.match(r"^(caption|alt):", lines[j], re.I):
                key, _, value = lines[j].partition(":")
                block[key.strip().lower()] = value.strip()
                block[key.strip().lower() + "_line"] = j + 1
                j += 1
            block["end"] = j
            doc.blocks.append(block)
            i = j
            continue
        if re.match(r"^(caption|alt):", line, re.I):
            doc.problems.append(Problem(start, f'"{line.split(":")[0]}:" must come directly after an [image N] line.'))
            i = _parse_paragraph(lines, i, doc)
            continue
        if re.match(r"^youtube:\s*\S", line, re.I):
            doc.blocks.append({"t": "embed", "url": line.split(":", 1)[1].strip(), "line": start, "end": start})
            i += 1
            continue
        if re.match(r"^---\s*$", line):
            doc.blocks.append({"t": "delimiter", "line": start, "end": start})
            i += 1
            continue
        if line.startswith("|"):
            i = _parse_table(lines, i, doc)
            continue
        if re.match(r"^>(\s|$)", line):
            j = i
            quote, attribution = [], ""
            while j < n and re.match(r"^>(\s|$)", lines[j]):
                body = lines[j][1:].lstrip(" ") if len(lines[j]) > 1 else ""
                if re.match(r"^(--|—)\s*", body):
                    attribution = re.sub(r"^(--|—)\s*", "", body)
                else:
                    quote.append(body)
                j += 1
            doc.blocks.append({"t": "quote", "text": "\n".join(quote).strip("\n"), "attribution": attribution, "line": start, "end": j})
            i = j
            continue
        if re.match(r"^\s*(- |-$|\d+[.)]\s)", line):
            i = _parse_list(lines, i, doc)
            continue
        if re.match(r"^(topic|explanation|content|stem|stimulus|directions|model answer):", line, re.I) or re.match(r"^part [A-Z]\b.*:", line, re.I) or re.match(r"^criterion\b", line, re.I):
            doc.problems.append(Problem(start, f'"{line.split(":")[0]}:" is only meaningful inside a ::: block.'))
        i = _parse_paragraph(lines, i, doc)
    return doc


def _parse_paragraph(lines, i, doc):
    start = i + 1
    collected = [unescape_line(lines[i])]
    j = i + 1
    while j < len(lines):
        current = "\n".join(collected)
        if _math_open(current):
            if not lines[j].strip():
                doc.problems.append(Problem(start, "A $@ math span is not closed with $ before the blank line."))
                break
            collected.append(lines[j])
            j += 1
            continue
        nxt = lines[j]
        if not nxt.strip():
            break
        if nxt.startswith("\\") and is_block_start(nxt[1:]):
            collected.append(nxt[1:])
            j += 1
            continue
        if is_block_start(nxt):
            break
        collected.append(nxt)
        j += 1
    text = "\n".join(collected)
    if _math_open(text):
        doc.problems.append(Problem(start, "A $@ math span is never closed with $."))
    doc.blocks.append({"t": "para", "text": text, "line": start, "end": j})
    return j


def _split_cells(row: str) -> list[str]:
    body = row.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells, current, i, in_math = [], [], 0, False
    while i < len(body):
        if not in_math and body.startswith("\\|", i):
            current.append("|")
            i += 2
            continue
        if not in_math and body.startswith("$@", i):
            in_math = True
            current.append("$@")
            i += 2
            continue
        ch = body[i]
        if in_math and ch == "$":
            in_math = False
        elif not in_math and ch == "|":
            cells.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    cells.append("".join(current).strip())
    return cells


def _parse_table(lines, i, doc):
    start = i + 1
    rows, header, j = [], False, i
    while j < len(lines) and lines[j].startswith("|"):
        cells = _split_cells(lines[j])
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c) and any(cells):
            if len(rows) == 1:
                header = True
            else:
                doc.problems.append(Problem(j + 1, "A |---| separator row may only follow the first table row."))
        else:
            rows.append(cells)
        j += 1
    widths = {len(r) for r in rows}
    if len(widths) > 1:
        doc.problems.append(Problem(start, f"Table rows have different numbers of cells ({', '.join(str(w) for w in sorted(widths))})."))
    doc.blocks.append({"t": "table", "header": header, "rows": rows, "line": start, "end": j})
    return j


def _parse_list(lines, i, doc):
    start = i + 1
    first = re.match(r"^(\s*)(-|\d+)[.)]?\s?", lines[i])
    style = "ordered" if first.group(2).isdigit() else "unordered"
    start_number = int(first.group(2)) if style == "ordered" else 1
    root: list = []
    stack: list[tuple[int, list]] = [(0, root)]
    last_item = None
    j = i
    while j < len(lines):
        line = lines[j]
        m = re.match(r"^(\s*)(?:(-)|(\d+)[.)])(?:\s(.*)|$)", line)
        if m:
            indent = len(m.group(1).replace("\t", "   "))
            level = (indent + 1) // 3
            item = {"text": (m.group(4) or "").strip(), "items": [], "line": j + 1}
            while len(stack) > 1 and stack[-1][0] > level:
                stack.pop()
            if level > stack[-1][0]:
                if last_item is None:
                    doc.problems.append(Problem(j + 1, "A nested list item has no parent item above it."))
                    stack[-1][1].append(item)
                else:
                    stack.append((level, last_item["items"]))
                    stack[-1][1].append(item)
            else:
                stack[-1][1].append(item)
            last_item = item
            j += 1
            continue
        if line.strip() and line.startswith(("  ", "\t")) and last_item is not None and not is_block_start(line.strip()):
            last_item["text"] += "\n" + line.strip()
            j += 1
            continue
        break
    doc.blocks.append({"t": "list", "style": style, "start": start_number, "items": root, "line": start, "end": j})
    return j


def _parse_fenced(lines, i, doc):
    start = i + 1
    header = lines[i][3:].strip()
    parts = header.split()
    kind = parts[0].lower() if parts else ""
    sub = parts[1].lower() if len(parts) > 1 else ""
    j = i + 1
    body: list[tuple[int, str]] = []
    while j < len(lines) and lines[j].strip() != ":::":
        if lines[j].startswith(":::") and lines[j].strip() != ":::":
            doc.problems.append(Problem(start, f"The ::: block that starts here is not closed before line {j + 1}. Close it with a line containing only :::."))
            break
        body.append((j + 1, lines[j]))
        j += 1
    closed = j < len(lines) and lines[j].strip() == ":::"
    if not closed and not any(p.line == start for p in doc.problems):
        doc.problems.append(Problem(start, "This ::: block is never closed. Add a line containing only :::."))
    end = j + 1 if closed else j
    if kind == "question":
        if sub not in QUESTION_KINDS:
            doc.problems.append(Problem(start, f'Question type must be mcq, multi or frq (found "{sub or "nothing"}").'))
            sub = "mcq"
        doc.blocks.append(_parse_question(sub, body, start, end, doc))
    elif kind == "alert":
        doc.blocks.append({"t": "alert", "kind": sub if sub in ALERT_KINDS else "info", "text": "\n".join(unescape_line(l) for _, l in body).strip(), "line": start, "end": end})
    elif kind == "math":
        doc.blocks.append({"t": "math", "tex": "\n".join(l for _, l in body).strip(), "line": start, "end": end})
    elif kind == "stimulus":
        doc.blocks.append({"t": "stimulus", "text": _section_text(body), "line": start, "end": end, "body": body})
    elif kind == "directions":
        doc.blocks.append({"t": "directions", "text": _section_text(body), "line": start, "end": end})
    elif kind == "frq":
        doc.blocks.append(_parse_frq(body, start, end, doc))
    else:
        doc.problems.append(Problem(start, f'Unknown block "::: {header}". Use question, stimulus, frq, directions, alert or math.'))
    return end


def _section_text(body) -> str:
    lines = [unescape_line(l) for _, l in body]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _parse_question(kind, body, start, end, doc):
    q = {"t": "question", "kind": kind, "topic": None, "topic_line": None, "stem": [], "content": [], "choices": [], "explanation": [], "line": start, "end": end}
    current = "stem"
    for number, raw in body:
        if current == "choice" and raw.startswith(("  ", "\t")) and raw.strip():
            q["choices"][-1]["text"] += "\n" + unescape_line(raw.strip())
            continue
        if raw.startswith("\\") and is_block_start(raw[1:]):
            q[current if current != "choice" else "stem"].append((number, raw[1:]))
            continue
        lower = raw.strip().lower()
        if lower.startswith("topic:") and current in {"stem", "content"} and q["topic"] is None:
            q["topic"] = raw.split(":", 1)[1].strip()
            q["topic_line"] = number
            continue
        if lower in {"content:", "stimulus:"}:
            current = "content"
            continue
        if lower in {"stem:", "question:"}:
            current = "stem"
            continue
        if re.match(r"^(explanation|model answer):", raw.strip(), re.I):
            current = "explanation"
            rest = raw.split(":", 1)[1].strip()
            if rest:
                q["explanation"].append((number, rest))
            continue
        m = CHOICE_RE.match(raw)
        if m and current != "explanation":
            q["choices"].append({"correct": m.group(1).lower() == "x", "text": (m.group(2) or "").strip(), "line": number})
            current = "choice"
            continue
        if current == "choice":
            if raw.startswith(("  ", "\t")) and raw.strip():
                q["choices"][-1]["text"] += "\n" + raw.strip()
                continue
            if not raw.strip():
                continue
            doc.problems.append(Problem(number, 'Text after the answer choices must go under an "explanation:" line.'))
            current = "explanation"
        q[current].append((number, raw))
    for key in ("stem", "content", "explanation"):
        items = q[key]
        while items and not items[0][1].strip():
            items.pop(0)
        while items and not items[-1][1].strip():
            items.pop()
    return q


def _parse_frq(body, start, end, doc):
    """::: frq  ->  stimulus: / part X: / criterion (N points): lines."""
    q = {"t": "frq", "stimulus": [], "parts": [], "line": start, "end": end}
    current = None
    for number, raw in body:
        stripped = raw.strip()
        m_part = re.match(r"^part\s+([A-Za-z0-9]+)\s*:\s*(.*)$", raw, re.I)
        m_crit = re.match(r"^criterion\s*\((\d+(?:\.\d+)?)\s*points?\)\s*:\s*(.*)$", raw, re.I)
        if raw.lower() == "stimulus:":
            current = ("stimulus", None)
            continue
        if m_part:
            q["parts"].append({"label": m_part.group(1).upper(), "prompt": [(number, m_part.group(2))] if m_part.group(2) else [], "criteria": [], "line": number})
            current = ("prompt", q["parts"][-1])
            continue
        if m_crit:
            if not q["parts"]:
                doc.problems.append(Problem(number, "A criterion must come after a part line."))
                continue
            crit = {"points": float(m_crit.group(1)), "text": [(number, m_crit.group(2))], "line": number}
            q["parts"][-1]["criteria"].append(crit)
            current = ("criterion", crit)
            continue
        if re.match(r"^criterion\b", raw, re.I):
            doc.problems.append(Problem(number, 'Criterion lines need points from the source, as "criterion (2 points): text".'))
            continue
        if current is None:
            current = ("stimulus", None)
        kind, target = current
        line = unescape_line(raw)
        if kind == "stimulus":
            q["stimulus"].append((number, line))
        elif kind == "prompt":
            target["prompt"].append((number, line))
        else:
            target["text"].append((number, line))
    return q


# ---------------------------------------------------------------- compiling

@dataclass
class CompileResult:
    content: dict
    metadata: dict
    block_lines: list
    images: list
    autofixes: dict
    problems: list


ITEM_RE = re.compile(r"\W*(?:\d{1,2}|[A-Za-z]|[ivx]{1,4})\W*[.)]\W*(?:\s|$)|[-•]\s")


def _cell_lines(cell: str) -> list[str]:
    """The lines of a cell that have to stay apart. The page shows a break in a cell as a space, which does no harm after a
    finished sentence or inside one, but runs the items of a list into each other."""
    out: list[str] = []
    for line in filter(None, (part.strip() for part in cell.split("<br>"))):
        ended = out and re.search(r"[.!?:;,/&+]\W*$", out[-1])
        whole = out and all(out[-1].count(mark) % 2 == 0 for mark in ("**", "__", "=="))
        if out and not (whole and (ITEM_RE.match(line) or not ended and not re.match(r"[a-z(]", line))):
            out[-1] += "<br>" + line
        else:
            out.append(line)
    return out


def _displayed(rows: list[list[str]], header: bool) -> list[list[str]]:
    """Rows as the page can show them: each line that must stay apart gets a row of its own."""
    out = []
    for number, row in enumerate(rows):
        cells = [_cell_lines(cell) for cell in row]
        if number == 0 and header:
            cells = [["<br>".join(lines)] for lines in cells]
        out += [[lines[n] if n < len(lines) else "" for lines in cells] for n in range(max((len(c) for c in cells), default=1) or 1)]
    return out


def _stable_id(prefix: str, *parts) -> str:
    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:10]
    return f"{prefix}-{digest}"


class _Ctx:
    def __init__(self, image_url, problems):
        self.image_url = image_url
        self.images: list[dict] = []
        self.problems = problems
        self.autofixes: dict[str, int] = {}

    def fix(self, name, count=1):
        if count:
            self.autofixes[name] = self.autofixes.get(name, 0) + count

    def image(self, number, pointer, line, caption=""):
        self.images.append({"n": number, "pointer": pointer, "line": line, "caption": caption})
        return self.image_url(number) if self.image_url else ""


def _question_text(lines, ctx, pointer, files_pointer):
    """Question rich text: real newlines, [image N] lines become placeholders."""
    out, files = [], []
    table=[]
    def flush_table():
        if not table:return
        rows=[_split_cells(value) for _,value in table]
        header=len(rows)>1 and all(re.fullmatch(r':?-{3,}:?',v.strip()) for v in rows[1])
        if header:rows.pop(1)
        body=[]
        for i,row in enumerate(rows):
            tag='th' if header and i==0 else 'td'
            body.append('<tr>'+''.join(f'<{tag}>'+inline.to_html(cell.replace('<br>','\n'),'question')+f'</{tag}>' for cell in row)+'</tr>')
        head='<thead>'+body.pop(0)+'</thead>' if header else ''
        out.append('<table>'+head+'<tbody>'+''.join(body)+'</tbody></table>')
        table.clear()
    for number, raw in lines:
        if raw.strip().startswith('|') and raw.strip().endswith('|'):
            table.append((number,raw));continue
        flush_table()
        m = IMAGE_LINE_RE.match(raw.strip())
        if m:
            key = f"image-{int(m.group(1))}"
            order = len(files)
            url = ctx.image(int(m.group(1)), f"{files_pointer}/{order}/url", number)
            files.append({"key": key, "url": url, "name": f"image-{int(m.group(1))}", "alt": "", "order": order})
            out.append(f"[image:{key}]")
            continue
        out.append(inline.to_html(raw, "question"))
    flush_table()
    return "\n".join(out), files


def _explanation_lines(lines, ctx):
    spaced = []
    inserted = 0
    for number, raw in lines:
        if LABEL_RE.match(raw.strip()) and spaced and spaced[-1][1].strip():
            spaced.append((number, ""))
            inserted += 1
        spaced.append((number, raw))
    ctx.fix("blank line between answer explanations", inserted)
    return spaced


def _strip_choice_prefixes(choices, ctx):
    letters = "ABCDEFGHIJ"
    pattern = re.compile(r"^\(?([A-Ja-j])(?:\.\)|\)|\.|:)\s+")
    matches = [pattern.match(c["text"]) for c in choices]
    # Some choices may have lost theirs already; two that name their own place are labels, not content.
    named = [m for i, m in enumerate(matches) if m and m.group(1).upper() == letters[i]]
    if len(named) == sum(map(bool, matches)) and (len(named) > 1 or len(named) == len(choices)):
        for choice, m in zip(choices, matches):
            choice["text"] = choice["text"][m.end() if m else 0:]
        ctx.fix("answer letter prefixes removed", len(named))


def compile_question(q, ctx, pointer):
    stem = list(q["stem"])
    if stem:
        first_number, first = stem[0]
        stripped = re.sub(r"^(?:Question\s+)?\d+[.):]\s+", "", first)
        if stripped != first:
            stem[0] = (first_number, stripped)
            ctx.fix("question number prefixes removed")
    choices = [dict(c) for c in q["choices"]]
    _strip_choice_prefixes(choices, ctx)
    question_value, question_files = _question_text(stem, ctx, pointer + "/question", pointer + "/question/files")
    content_value, content_files = _question_text(q["content"], ctx, pointer + "/content", pointer + "/content/files")
    explanation_value, explanation_files = _question_text(_explanation_lines(q["explanation"], ctx), ctx, pointer + "/explanation", pointer + "/explanation/files")
    options = []
    for index, choice in enumerate(choices):
        value, files = _question_text([(choice["line"], line) for line in choice["text"].split("\n")], ctx, f"{pointer}/options/{index}/value", f"{pointer}/options/{index}/value/files")
        options.append({"id": str(index + 1), "value": {"value": value, "files": files}})
    kind = QUESTION_KINDS[q["kind"]]
    return {
        "type": kind,
        "topic": q["topic"] or "",
        "question": {"value": question_value, "files": question_files},
        "content": {"value": content_value, "files": content_files},
        "options": options if kind != "frq" else [],
        "answers": [str(i + 1) for i, c in enumerate(choices) if c["correct"]] if kind != "frq" else [],
        "explanation": {"value": explanation_value, "files": explanation_files},
    }


def _list_items(items, ctx):
    return [{"content": inline.to_html(item["text"]), "meta": {}, "items": _list_items(item["items"], ctx)} for item in items]


def _list_lines(items):
    return [{"line": item['line'], "items": _list_lines(item['items'])} for item in items]


def _strip_heading_marks(text, ctx):
    stripped = re.sub(r"(?<!\\)(\*\*|__)", "", text)
    if stripped != text:
        ctx.fix("bold/underline removed from headings")
    return stripped


def compile_article(doc: Document, image_url=None) -> CompileResult:
    problems = list(doc.problems)
    ctx = _Ctx(image_url, problems)
    blocks, block_lines = [], []
    card = None
    for block in doc.blocks:
        t = block["t"]
        index = len(blocks)
        if t != "question":
            card = None
        data = None
        btype = None
        if t == "heading":
            btype, data = "header", {"text": inline.to_html(_strip_heading_marks(block["text"], ctx)), "level": block["level"]}
        elif t == "para":
            btype, data = "paragraph", {"text": inline.to_html(block["text"])}
        elif t == "list":
            # Without a counter type the website shows an ordered list with no numbers.
            data = {"style": block["style"], "meta": {"counterType": "numeric"} if block["style"] == "ordered" else {}, "items": _list_items(block["items"], ctx)}
            if block["style"] == "ordered" and block["start"] != 1:
                data["meta"]["start"] = block["start"]
            btype = "list"
        elif t == "table":
            rows = [[inline.to_html(cell.replace("<br>", "\n"), "plain") for cell in row] for row in _displayed(block["rows"], bool(block["header"]))]
            btype, data = "table", {"withHeadings": bool(block["header"]), "content": rows}
        elif t == "image":
            caption = block.get("caption", "")
            segments = inline.caption_segments(caption) if caption else []
            caption_plain = "".join(s["text"] for s in segments)
            alt = block.get("alt") or inline.plain_text(re.sub(r"\$@([^$]*)\$", lambda m: unicode_math(m[1]), caption), keep_math=False).strip()
            url = ctx.image(block["n"], f"/blocks/{index}/data/file/url", block["line"], caption)
            data = {"file": {"url": url}, "caption": caption_plain, "withBorder": False, "withBackground": False, "stretched": False, "centerImage": True}
            if segments:
                data["richCaption"] = segments
            if alt:
                data["altText"] = alt
            btype = "image"
        elif t == "quote":
            btype, data = "quote", {"text": inline.to_html(block["text"]), "caption": inline.to_html(block["attribution"]), "alignment": "left"}
        elif t == "code":
            btype, data = "code", {"code": block["code"]}
        elif t == "embed":
            vid = _youtube_id(block["url"])
            if not vid:
                problems.append(Problem(block["line"], "youtube: needs a YouTube video URL."))
                continue
            btype, data = "embed", {"service": "youtube", "source": block["url"], "embed": f"https://www.youtube.com/embed/{vid}", "width": 580, "height": 320, "caption": ""}
        elif t == "delimiter":
            btype, data = "delimiter", {}
        elif t == "alert":
            btype, data = "alert", {"type": block["kind"], "align": "left", "message": inline.to_html(block["text"])}
        elif t == "math":
            btype, data = "math", {"text": block["tex"]}
        elif t == "question":
            if card is None:
                card = {"id": _stable_id("questions", index, block["line"]), "type": "questionsAddCard",
                        "data": {"instanceId": _stable_id("practice", index, block["line"]), "questions": []}}
                blocks.append(card)
                block_lines.append({"line": block["line"], "end": block["end"], "questions": []})
            card_index = len(blocks) - 1
            q_index = len(card["data"]["questions"])
            if any(v.strip() for _, v in block["content"]):
                # A card inside an article shows only the question itself, so what several questions share is said in each.
                stem = [(n, re.sub(r"^(?:Question\s+)?\d+[.):]\s+", "", v) if not k else v) for k, (n, v) in enumerate(block["stem"])]
                block = {**block, "content": [], "stem": [*block["content"], (block["line"], ""), *stem]}
            card["data"]["questions"].append(compile_question(block, ctx, f"/blocks/{card_index}/data/questions/{q_index}"))
            block_lines[-1]["end"] = block["end"]
            block_lines[-1]["questions"].append({"line": block["line"], "end": block["end"]})
            continue
        else:
            problems.append(Problem(block["line"], f"This block type ({t}) only works in test or FRQ sets."))
            continue
        blocks.append({"id": _stable_id(btype, index, block["line"]), "type": btype, "data": data})
        entry = {"line": block["line"], "end": block["end"]}
        if t == 'list':
            entry['items'] = _list_lines(block['items'])
        block_lines.append(entry)
    content = {"time": 0, "version": "2.30.2", "blocks": blocks}
    return CompileResult(content, metadata_from(doc), block_lines, ctx.images, ctx.autofixes, problems)


def metadata_from(doc: Document) -> dict:
    authors = [a.strip() for a in re.split(r",|;", doc.meta.get("authors", "")) if a.strip()]
    metadata = {"title": doc.meta.get("title", "").strip(), "author": ", ".join(authors)}
    topics = [t.strip() for t in doc.meta.get("topics", "").split(",") if t.strip()]
    if topics:
        metadata["topics"] = topics
    return metadata


def _youtube_id(url: str) -> str | None:
    m = re.match(r"^https://(?:www\.)?(?:youtube\.com/watch\?(?:.*&)?v=|youtu\.be/|youtube\.com/embed/)([A-Za-z0-9_-]{6,20})", url.strip())
    return m.group(1) if m else None


def compile_document(text: str, image_url=None) -> tuple[Document, CompileResult]:
    doc = parse_document(text)
    kind = doc.meta.get("type", "article").strip().lower()
    if kind == "article":
        return doc, compile_article(doc, image_url)
    if kind == "mcq-set":
        from .assessments import compile_mcq_set
        return doc, compile_mcq_set(doc, image_url)
    if kind == "frq-set":
        from .assessments import compile_frq_set
        return doc, compile_frq_set(doc, image_url)
    doc.problems.append(Problem(doc.meta_lines.get("type", 1), 'Front matter "type" must be article, mcq-set or frq-set.'))
    return doc, compile_article(doc, image_url)


def content_type_for(doc: Document) -> str:
    return {"article": "chapter", "mcq-set": "test", "frq-set": "frq"}.get(doc.meta.get("type", "article").strip().lower(), "chapter")
