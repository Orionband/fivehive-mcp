"""Google Docs snapshot -> FHM pre-draft (rule-based, no model involved).

Each rule is named in ``RULES``; the pre-draft records how often each fired so
reports can list them. Rules only decide formatting syntax. Wording is copied
from the source unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .autofix import autofix_text
from .inline import SAFE_URL_RE, escape_text
from .mathconv import SUB_C, SUB_O, SUP_C, SUP_O, UNICODE_MATH, convert_prose, prose_pieces
from .parse import TOPIC_HEADING_RE, escape_line
from .source_layout import without_editor_controls, PRACTICE_HEADING_RE

RULES = {
    "title": "Document title moved to front matter",
    "byline": "Explicit byline moved to author metadata",
    "heading-prose": "Sentence-length text styled as a heading kept as a paragraph",
    "heading-math": "Heading-styled math kept as a paragraph",
    "subheading": "Bold-styled headings and bold one-line labels made ## subheadings",
    "topic-heading": "Topic-number headings (such as 2.6 - Title) removed",
    "empty": "Empty layout paragraphs dropped",
    "caption-url": "Image citation URL moved into caption as [Image Source](url)",
    "caption-figure": "Figure/Source text moved into image caption",
    "math": "Sub/superscripts, Unicode math, numbers and variables wrapped in $@...$",
    "chemistry": "Chemical formulas and ions converted to \\ce{}",
    "math-table": "Table with math converted to a KaTeX array",
    "matrix": "Math-only table after \"X =\" joined into one bmatrix formula",
    "list-merge": "Adjacent bullet paragraphs merged into one list",
    "practice": "Practice questions converted to ::: question blocks",
    "frq": "Free-response prompt converted to a ::: question frq block",
    "answer-section": "Explanations from a separate answers section attached to their questions",
    "set-layout": "Headings, bylines and section labels removed (sets cannot show them)",
    "frq-set": "Free-response questions converted to ::: frq blocks with parts and criteria",
}

BYLINE_RE = re.compile(r"^(?:written|authored|created|made|compiled)\s+by\s+(.+)$", re.I)
URL_ONLY_RE = re.compile(r"^https?://\S+$")
FIGURE_RE = re.compile(r"^(?:figure|fig\.)\s*\d+\s*[.:]", re.I)
SOURCE_RE = re.compile(r"^(?:image\s+)?source\s*:", re.I)
Q_START_RE = re.compile(r"^(?:Question\s+)?(\d+)(?:\.\)|[.):])\s+\S")
Q_LABEL_RE = re.compile(r"^(?:Question\s+)?\d+(?:\.\)|[.):])\s+(\S)")
CHOICE_RE = re.compile(r"^\(?([A-J])(?:\.\)|\)|\.|:)\s*(.*)$")
ANSWER_RE = re.compile(r"^(?:Answer|Correct answer|Key)s?\s*:\s*([A-J](?:\s*(?:,|and|&)\s*[A-J])*)\s*\.?$", re.I)
TOPIC_NUMBERS = r"\d+(?:\.\d+)*(?:\s*(?:,|and|&)\s*\d+(?:\.\d+)*)*"
TOPIC_RE = re.compile(rf"^(?:Topics?\s*:\s*(.*)|Units?\s*:\s*({TOPIC_NUMBERS})\s*\.?)$", re.I)
PART_RE = re.compile(r"^Part\s*\(?([A-Z])\)?\s*[.:]?$", re.I)
PART_LABEL_RE = re.compile(r'^Part\s*\(?[A-Z]\)?\s*:', re.I)
SHARED_PROMPT_RE = re.compile(r'^(?:Questions?\s+(\d+)\s*(?:[-–—]|to)\s*(\d+)(?=\s|[.:;]|$)|Use this prompt for questions\s+(\d+)\s*(?:[-–—]|to)\s*(\d+)\b)',re.I)
POINT_RE = re.compile(r"^P\d+\s*(?:\((\d+)\s*points?\))?\s*:", re.I)
EXPLANATION_LABEL_RE = re.compile(r"^(?:Explanations?|Rationale|Reasoning)\s*:\s*", re.I)
CHOICE_VERDICT_RE = re.compile(r"^(?:(?:Diagram|Choice|Option|Answer)\s+)?\(?([A-J])(?:\.\)|\)|\.)?\s+(?:is\s+)?(in)?correct\b", re.I)
ANSWERS_HEADER_RE = re.compile(r"^(?:answers?|solutions?|explanations|answer key(?: and explanations?)?|answers? and explanations?)(?: to practice (?:problems|questions))?\s*:?$", re.I)
ARTICLE_ANSWER_HEADER_RE = re.compile(r'^(?:answer key|answers and explanations|(?:solutions?|answers?|explanations) to practice (?:problems|questions))\s*:?$',re.I)
DIRECTIONS_RE = re.compile(r"^Directions\s*:\s*\S", re.I)
SET_KEEP_RE = re.compile(
    r"^(Questions?\s+\d+\s*[-–]\s*\d+.*refer|(Document|Source|Table|Figure|Passage|Excerpt|Graph|Chart|Image|Map)\b)",
    re.I,
)
SET_LAYOUT_HEADING_RE = re.compile(
    r"^(?:.*\bsection\b.*|.*\bunit\s+\d|part\s+\S.*|multiple\s+choice\b.*|free\s+response\b.*"
    r"|answers?(?:\s+and\s+explanations?)?\s*:?|answer\s+key\s*:?|questions?\s*:?)$",
    re.I,
)


@dataclass
class Group:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    link: str | None = None


@dataclass
class Record:
    kind: str                 # para | heading | table | image | blank
    node: dict | None = None
    groups: list = field(default_factory=list)
    plain: str = ""
    style: str = ""
    bullet: dict | None = None
    ordered: bool = False
    asset: str | None = None
    image_n: int = 0
    practice_key: bool = False


@dataclass
class Predraft:
    text: str
    images: list
    rules: dict
    notes: list
    coverage: dict = field(default_factory=dict)


# ---------------------------------------------------------------- runs

def _saturated(color: dict) -> bool:
    rgb = (color or {}).get("color", {}).get("rgbColor", {})
    if not rgb:
        return False
    values = [rgb.get(k, 0.0) for k in ("red", "green", "blue")]
    return max(values) - min(values) > 0.25


def _groups(runs: list, counts: dict) -> list:
    groups: list[Group] = []
    for run in runs:
        if "content" not in run:
            continue
        style = run.get("style", {}) or {}
        text = run["content"].replace("\u000b", "\n").replace("\r", "")
        if not text:
            continue
        offset = style.get("baselineOffset")
        if offset == "SUPERSCRIPT" and text.strip():
            text = text[:len(text)-len(text.lstrip())] + SUP_O + text.strip() + SUP_C + text[len(text.rstrip()):]
        elif offset == "SUBSCRIPT" and text.strip():
            text = text[:len(text)-len(text.lstrip())] + SUB_O + text.strip() + SUB_C + text[len(text.rstrip()):]
        link = (style.get("link") or {}).get("url")
        underline = bool(style.get("underline")) and not link
        if not underline and not link and _saturated(style.get("foregroundColor")) and text.strip():
            counts.setdefault("_colored", []).append(text.strip()[:60])
        key = (bool(style.get("bold")), bool(style.get("italic")), underline, link)
        if groups and (groups[-1].bold, groups[-1].italic, groups[-1].underline, groups[-1].link) == key:
            groups[-1].text += text
        elif groups and not text.strip() and not link:
            groups[-1].text += text
        else:
            groups.append(Group(text, *key))
    if groups:
        original = ''.join(g.text for g in groups)
        cleaned = without_editor_controls(original)
        if cleaned != original:
            remaining = len(cleaned)
            kept = []
            for g in groups:
                if remaining <= 0:
                    break
                kept.append(replace(g, text=g.text[:remaining]))
                remaining -= len(g.text)
            groups = kept
    if groups:
        groups[-1].text = groups[-1].text.rstrip("\n")
        groups[0].text = groups[0].text.lstrip()
    return [g for g in groups if g.text]


def _plain(groups) -> str:
    text = "".join(g.text for g in groups)
    return re.sub(f"[{SUP_O}{SUP_C}{SUB_O}{SUB_C}]", "", text).strip()


def _wrap(body: str, group: Group) -> str:
    stripped = body.strip()
    if not stripped or re.fullmatch(r"\$@[^$]+\$", stripped):
        return body
    lead = body[:len(body) - len(body.lstrip())]
    trail = body[len(body.rstrip()):]
    if group.underline:
        stripped = f"__{stripped}__"
    if group.italic:
        stripped = f"*{stripped}*"
    if group.bold:
        stripped = f"**{stripped}**"
    return lead + stripped + trail


def inline_fhm(groups, math: bool = True, counts: dict | None = None) -> str:
    out = []
    for index, group in enumerate(groups):
        raw = group.text.replace("\n", " ")
        if group.link and SAFE_URL_RE.fullmatch(group.link):
            label = escape_text(_plain([Group(raw)]))
            out.append(_wrap(f"[{label}]({group.link})", Group("", group.bold, group.italic, False)))
            continue
        # Formatting runs are not word boundaries. Protect only the portions
        # of a word split across runs; formulas elsewhere in the run still
        # go through the converter. Baseline markers are not alphabetic.
        start, end = 0, len(raw)
        if raw and index and groups[index - 1].text[-1:].isalpha() and raw[0].isalpha():
            while start < len(raw) and raw[start].isalpha():
                start += 1
        if raw and index + 1 < len(groups) and raw[-1].isalpha() and groups[index + 1].text[:1].isalpha():
            while end > start and raw[end - 1].isalpha():
                end -= 1
        body = (escape_text(raw[:start]) + convert_prose(raw[start:end], bold=group.bold)
                + escape_text(raw[end:])) if math else escape_text(_plain([Group(raw)]))
        if counts is not None and "$@" in body:
            counts["math"] = counts.get("math", 0) + body.count("$@")
            counts["chemistry"] = counts.get("chemistry", 0) + body.count("\\ce{")
        out.append(_wrap(body, group))
    text = "".join(out)
    if math:
        from .mathconv import join_measurements
        text=join_measurements(text)
    text = re.sub(r"(?<=\S)  +", " ", text)
    return text.strip()


# ---------------------------------------------------------------- records

def _records(snapshot: dict, counts: dict):
    assets_by_node: dict[str, list] = {}
    for asset in snapshot.get("assets", []):
        assets_by_node.setdefault(asset.get("nodeId"), []).append(asset)
    records: list[Record] = []
    image_n = 0
    title = ""
    for node in snapshot.get("normalized", []):
        if node.get("kind") == "table":
            records.append(Record("table", node))
            continue
        if node.get("kind") != "paragraph":
            continue
        style = (node.get("style") or {}).get("namedStyleType", "NORMAL_TEXT")
        runs = node.get("runs", [])
        segment: list = []
        pieces: list = []
        for run in runs:
            if run.get("kind") == "image":
                pieces.append(("runs", segment))
                pieces.append(("image", run.get("assetId")))
                segment = []
            else:
                segment.append(run)
        pieces.append(("runs", segment))
        for kind, value in pieces:
            if kind == "image":
                image_n += 1
                records.append(Record("image", node, asset=value, image_n=image_n))
                continue
            groups = _groups(value, counts)
            plain = _plain(groups)
            if not plain:
                if len(pieces) == 1:
                    records.append(Record("blank", node))
                continue
            if style == "TITLE" and not title:
                title = plain
                counts["title"] = 1
                continue
            definition = node.get("listDefinition") or {}
            records.append(Record("heading" if style.startswith("HEADING_") else "para", node, groups, plain, style,
                                  node.get("bullet"), ordered=bool(node.get("bullet")) and not definition.get("glyphSymbol")))
    return records, title


# ---------------------------------------------------------------- blocks

def _heading_level(record: Record, seen_plain_h1: bool) -> int:
    level = min(3, int(record.style.split("_")[-1] or 1))
    all_bold = all(g.bold for g in record.groups if g.text.strip())
    if level == 1 and all_bold and seen_plain_h1:
        return 2
    return level


def _is_prose_heading(plain: str) -> bool:
    return len(plain) > 120 and len(plain.split()) >= 20 and bool(re.search(r"[.!?:]$", plain))


def _is_math_heading(record: Record) -> bool:
    raw = "".join(g.text for g in record.groups)
    return (SUP_O in raw or SUB_O in raw or any(c in UNICODE_MATH for c in raw) or "=" in raw) and len(record.plain) <= 40


def _bold_label(record: Record) -> bool:
    text = record.plain
    return (all(g.bold for g in record.groups if g.text.strip()) and len(text) <= 80 and len(text.split()) <= 10
            and not re.search(r"[.:;,]$", text) and not BYLINE_RE.match(text) and not any(g.link for g in record.groups)
            and SUP_O not in "".join(g.text for g in record.groups) and SUB_O not in "".join(g.text for g in record.groups))


def _authors(text: str) -> list[str]:
    match = BYLINE_RE.match(text)
    if not match:
        return []
    names = re.split(r";|\bpeer[- ]reviewed\b|\breviewed by\b|\bedited by\b", match.group(1), flags=re.I)[0]
    result = []
    for name in re.split(r",|\band\b|&", names):
        name = name.strip().rstrip(".").strip()
        if name:
            result.append(name)
    return result


def _cell_paragraphs(cell: dict, counts: dict):
    paragraphs = []
    for runs in cell.get("paragraphs", []):
        groups = _groups([r for r in runs if "content" in r], counts)
        if _plain(groups):
            paragraphs.append(groups)
    return paragraphs


def _table_has_math(node: dict, counts: dict) -> bool:
    for row in node.get("rows", []):
        for cell in row:
            for groups in _cell_paragraphs(cell, counts):
                raw = "".join(g.text for g in groups)
                if re.search(r"\d", raw) or SUP_O in raw or SUB_O in raw or any(c in UNICODE_MATH for c in raw) or raw.strip() in {"+", "−", "±"}:
                    return True
                if any(kind == "math" for kind, _ in prose_pieces(raw)):
                    return True
    return False


def _latex_text(text: str) -> str:
    text = text.replace("\\", r"\textbackslash ")
    for ch in "#$%&_{}":
        text = text.replace(ch, "\\" + ch)
    return text.replace("~", r"\textasciitilde ").replace("^", r"\textasciicircum ")


def _cell_latex(groups) -> str:
    out = []
    for group in groups:
        raw = group.text.replace("\n", " ")
        if re.fullmatch(r"\s*[^()]*\(\s*[–=≡−-]\s*\)\s*", raw):
            pieces = [("text", re.sub(f"[{SUP_O}{SUP_C}{SUB_O}{SUB_C}]", "", raw))]
        elif raw.strip() in {"+", "−", "-", "±", "="}:
            pieces = [("math", raw.strip().replace("−", "-").replace("±", r"\pm"))]
        else:
            pieces = prose_pieces(raw, bold=group.bold)
        for kind, text in pieces:
            if kind == "math":
                out.append(r"\boldsymbol{" + text + "}" if group.bold and not text.startswith(r"\boldsymbol") else text)
            elif text:
                command = r"\textbf" if group.bold else r"\text"
                out.append(command + "{" + _latex_text(text) + "}")
    return "".join(out).strip()


def _array(node: dict, counts: dict) -> str:
    rows = []
    width = max((len(r) for r in node.get("rows", [])), default=0)
    for row in node.get("rows", []):
        cells = []
        for cell in row:
            paragraphs = [_cell_latex(groups) for groups in _cell_paragraphs(cell, counts)]
            if len(paragraphs) > 1:
                cells.append(r"\begin{array}{c}" + r"\\".join(paragraphs) + r"\end{array}")
            else:
                cells.append(paragraphs[0] if paragraphs else "")
        cells += [""] * (width - len(cells))
        line = " & ".join(cells) + r"\\"
        if r"\dfrac" in line:
            line = r"\rule{0pt}{4.2ex}\rule[-2.1ex]{0pt}{0pt}" + line
        rows.append(line)
    counts["math-table"] = counts.get("math-table", 0) + 1
    body = "\n\\hline\n".join(rows)
    return "$@\\begin{array}{|" + "c|" * width + "}\n\\hline\n" + body + "\n\\hline\n\\end{array}$"


def _matrix(node: dict, counts: dict) -> str | None:
    """bmatrix body when every cell is a single piece of math, else None."""
    rows = []
    for row in node.get("rows", []):
        cells = []
        for cell in row:
            paragraphs = _cell_paragraphs(cell, counts)
            if len(paragraphs) != 1 or any(g.bold for g in paragraphs[0] if g.text.strip()):
                return None
            latex = _cell_latex(paragraphs[0])
            if not latex or "\\text" in latex:
                return None
            cells.append(latex)
        rows.append(" & ".join(cells))
    if len(rows) < 2 or len(rows) > 6:
        return None
    return "\\begin{bmatrix}" + "\\\\".join(rows) + "\\end{bmatrix}"


def _native_table(node: dict, counts: dict, rich: bool = False) -> str:
    rows = node.get("rows", [])
    lines = []
    header = bool(rows) and all(all(g.bold for groups in _cell_paragraphs(c, counts) for g in groups if g.text.strip()) and _cell_paragraphs(c, counts) for c in rows[0])
    for index, row in enumerate(rows):
        cells = []
        for cell in row:
            texts=[]
            for groups in _cell_paragraphs(cell,counts):
                plain=_plain(groups)
                approximate=re.fullmatch(r'[~≈]\s*([+-]?\d+(?:\.\d+)?)',plain.strip()) if rich else None
                value='$@\\approx '+approximate[1]+'$' if approximate else (inline_fhm(groups,counts=counts) if rich else escape_text(plain))
                texts.append(value.replace('|','\\|'))
            cells.append("<br>".join(texts))
        lines.append("| " + " | ".join(cells) + " |")
        if index == 0 and header:
            lines.append("|" + "|".join("---" for _ in row) + "|")
    return "\n".join(lines)


def _escape_block(text: str) -> str:
    return "\n".join(escape_line(line) for line in text.split("\n"))


def _para_line(record: Record, counts: dict, math: bool = True) -> str:
    part = re.match(r'^(Part\s*\(?[A-Z]\)?\s*:)\s*(\S)',record.plain,re.I)
    if math and part:
        groups=_strip_label(record.groups,re.compile(r'^Part\s*\(?[A-Z]\)?\s*:\s*(\S)',re.I))
        return escape_line(part[1]+' '+inline_fhm(groups,counts=counts))
    return escape_line(inline_fhm(record.groups, math=math, counts=counts))


# ---------------------------------------------------------------- questions

def _question_ranges(records: list[Record], whole_set: bool = False, notes: list | None = None):
    """Find practice MCQ groups: (start, end, parsed) over record indexes.

    Outside MCQ sets, bullets count as unlettered choices only when the source
    also marks an answer; numbered steps with sub-bullets stay prose.
    """
    found = []
    i = 0
    while i < len(records):
        rec = records[i]
        if rec.kind == "para" and Q_START_RE.match(rec.plain) and not rec.bullet:
            parsed, j = _scan_question(records, i)
            if parsed and not parsed["answer"] and not whole_set:
                stem = parsed["stem"][0].plain if parsed["stem"] else rec.plain
                if (parsed["unlabeled"] or not stem.rstrip().endswith("?")) and not rec.practice_key:
                    parsed = None
                    if notes is not None:
                        notes.append(f"Kept as a list, not a question (no answer marked): {_excerpt(rec.plain)}. Convert it only if the source means a practice question.")
            if parsed:
                found.append((i, j, parsed))
                i = j
                continue
        i += 1
    return found


def _next_filled(records: list[Record], j: int) -> Record | None:
    while j < len(records) and records[j].kind == "blank":
        j += 1
    return records[j] if j < len(records) else None


def _bullet_run(records: list[Record], j: int) -> int:
    while j < len(records) and records[j].kind == "para" and records[j].bullet:
        j += 1
    return j


def _starts_explanation(r: Record) -> bool:
    return r.kind == "para" and bool(EXPLANATION_LABEL_RE.match(r.plain) or CHOICE_VERDICT_RE.match(r.plain))


def _scan_question(records: list[Record], i: int):
    """One practice MCQ starting at records[i]; returns (parsed or None, end index)."""
    j = i + 1
    choices, choice_images, answer, topic, explanation, stem_extra = [], {}, None, None, [], []
    unlabeled = False
    while j < len(records):
        r = records[j]
        if r.kind == "heading" or (r.kind == "para" and Q_START_RE.match(r.plain) and not r.bullet):
            break
        if r.kind == "para" and ANSWERS_HEADER_RE.match(r.plain.strip()):
            break
        if choices and r.kind == 'para' and SHARED_PROMPT_RE.match(r.plain.strip()):
            break
        if r.kind == "blank":
            if answer is not None or explanation:
                following = _next_filled(records, j)
                keep = following is not None and following.kind == "para" and (
                    (explanation and CHOICE_VERDICT_RE.match(following.plain))
                    or (not explanation and EXPLANATION_LABEL_RE.match(following.plain)))
                if not keep:
                    break
            j += 1
            continue
        match = CHOICE_RE.match(r.plain) if r.kind == "para" else None
        if r.kind == "para" and TOPIC_RE.match(r.plain) and topic is None and not explanation:
            m = TOPIC_RE.match(r.plain)
            topic = (m.group(1) or m.group(2) or "").strip()
        elif match and not r.bullet and not unlabeled and answer is None and not explanation \
                and match.group(1) == "ABCDEFGHIJ"[len(choices)]:
            choices.append(r)
        elif r.kind == "image" and choices and not unlabeled and answer is None and not explanation \
                and not CHOICE_RE.match(choices[-1].plain).group(2).strip():
            choice_images.setdefault(len(choices) - 1, []).append(r)
        elif r.kind == "para" and r.bullet and not choices and not stem_extra and _bullet_run(records, j) - j in range(2, 11):
            run = _bullet_run(records, j)
            choices.extend(records[j:run])
            unlabeled = True
            j = run
            continue
        elif r.kind == "para" and ANSWER_RE.match(r.plain) and choices:
            answer = [x.strip().upper() for x in re.split(r",|and|&", ANSWER_RE.match(r.plain).group(1)) if x.strip()]
        elif answer is not None or choices:
            if answer is None and not explanation and not _starts_explanation(r):
                break
            explanation.append(r)
        else:
            stem_extra.append(r)
        j += 1
    visual=not choices and any(r.kind=='image' for r in stem_extra)
    if len(choices) < 2 and not visual:
        return None, j
    if answer is None:
        answer = _answer_from_verdicts(explanation)
    return {"stem": [records[i]] + stem_extra, "topic": topic, "choices": choices, "choice_images": choice_images,
            "unlabeled": unlabeled, "answer": answer or [], "explanation": explanation,
            "number": int(Q_START_RE.match(records[i].plain).group(1))}, j


def _answer_from_verdicts(explanation: list[Record]) -> list[str]:
    letters = []
    for rec in explanation:
        if rec.kind != "para":
            continue
        text = Q_LABEL_RE.sub(r"\1", rec.plain.strip())
        m = CHOICE_VERDICT_RE.match(text)
        # "B is correct about ..." is not an answer-key assertion. Accept
        # only an explicit verdict, an answer/choice label, or "because".
        explicit = re.match(r'\s*(?:(?:answer|choice)\s*)?(?:[.:]|because\b|$)', text[m.end():], re.I) if m else None
        if m and explicit and not m.group(2) and m.group(1) not in letters:
            letters.append(m.group(1))
    return letters


def _has_answer_marker(rec: Record) -> bool:
    if rec.kind != "para":
        return False
    text = rec.plain.strip()
    return bool(ANSWER_RE.match(text) or CHOICE_VERDICT_RE.match(text) or CHOICE_VERDICT_RE.match(Q_LABEL_RE.sub(r"\1", text)))


def _answer_sections(records: list[Record], questions: list, content_type: str = "article", notes: list | None = None) -> tuple[set[int], int]:
    """Attach "Answers" sections (N.) explanation ...) to questions that lack explanations."""
    by_number = {parsed["number"]: parsed for _, _, parsed in questions}
    if len(by_number)!=len(questions):
        # Numbering restarts are safe to associate only within the same
        # explicit, repeated section heading in prompts and the key.
        groups={}
        for start,end,parsed in questions:
            label=next((r.plain.strip() for r in reversed(records[:start]) if r.kind=='heading' and not Q_START_RE.match(r.plain)),None)
            groups.setdefault(label,[]).append((start,end,parsed))
        consumed=set();attached=0
        for label,subset in groups.items():
            if not label or len({p['number'] for _,_,p in subset})!=len(subset):continue
            key_header=next((i for i,r in enumerate(records) if i>subset[-1][0] and ANSWERS_HEADER_RE.match(r.plain.strip())),None)
            if key_header is None:continue
            heading=next((i for i in range(key_header+1,len(records)) if records[i].kind=='heading' and records[i].plain.strip()==label),None)
            if heading is None:continue
            stop=next((i for i in range(heading+1,len(records)) if records[i].kind=='heading' and records[i].plain.strip() in groups),len(records))
            indexes=[i for a,b,_ in subset for i in range(a,b)]+[key_header]+list(range(heading+1,stop))
            lookup={old:new for new,old in enumerate(indexes)}
            selected=[(lookup[a],lookup[b-1]+1,p) for a,b,p in subset]
            done,count=_answer_sections([records[i] for i in indexes],selected,content_type,notes)
            consumed.update(indexes[i] for i in done);attached+=count
        if notes is not None and attached<len(questions):notes.append('Repeated question numbers could not all be paired with an explicit matching answer-key section. Unassigned key text remains for review.')
        return consumed,attached
    first_question = questions[0][0] if questions else len(records)
    consumed: set[int] = set()
    attached = 0
    for h,header in enumerate(records):
        if h<first_question or not ANSWERS_HEADER_RE.match(header.plain.strip()):continue
        end=h+1
        section_labels={r.plain.strip() for r in records[:h] if r.kind=='heading' and not Q_START_RE.match(r.plain)}
        section_labels.update(r.plain.strip() for r in records[h+1:] if r.kind=='heading' and r.plain.startswith('AP ') and len(r.plain.split())<=6)
        while end<len(records):
            r=records[end]
            if r.kind=='heading' and r.plain.strip() not in section_labels and not re.match(r'^(?:Question\s+)?\d+[.):]?$',r.plain,re.I):break
            end+=1
        region=[(k,records[k]) for k in range(h+1,end) if records[k].kind!='blank' and not (records[k].kind=='heading' and records[k].plain.strip() in section_labels)]
        # Explicit numbered key groups may contain topic metadata and subject
        # headings. Those layout boundaries do not end the key's ownership.
        explicit={};current=None;ambiguous=False
        for k,r in region:
            marker=re.match(r'^(?:Question\s+)?(\d+)[.):]\s*(.*)$',r.plain.strip(),re.I)
            if marker:
                current=int(marker[1])
                if current in explicit:ambiguous=True;break
                explicit[current]=[]
                rest=marker[2]
                info=re.match(r'(?:UNIT INFO|Topics?):\s*([\d., ]+)\s*(.*)$',rest,re.I)
                if info:
                    if current in by_number:by_number[current]['topic']=info[1].strip().rstrip('.')
                    rest=info[2]
                if rest:
                    groups=_strip_label(r.groups,re.compile(r'^(?:Question\s+)?\d+[.):]\s*(\S)',re.I))
                    if info:groups=_strip_label(groups,re.compile(r'^(?:UNIT INFO|Topics?):\s*[\d., ]+\s*(\S)',re.I))
                    explicit[current].append((k,replace(r,plain=rest,groups=groups)))
            elif current is not None:explicit[current].append((k,r))
        if explicit and not ambiguous and len(by_number)==len(questions):
            recovered_numbers=[]
            for number,entries in explicit.items():
                if number not in by_number:continue
                rows=[r for _,r in entries];parsed=by_number[number]
                correct=[]
                for row in rows:
                    for match in re.finditer(r'(?:^|[.!?]\s+)(?:(?:Choice|Option|Answer)\s+)?\(?([A-J])\)?[.)]?\s+(?:is\s+)?(?:the\s+)?correct(?:\s+(?:answer|choice))?\s*(?:[.:]|because\b)',row.plain.strip(),re.I):
                        if match[1].upper() not in correct:correct.append(match[1].upper())
                if not correct or parsed['explanation']:continue
                references=set(re.findall(r'\(([A-D])\)|Choice ([A-D])', ' '.join(r.plain for r in rows)))
                letters={a or b for a,b in references}
                if not parsed['choices'] and letters==set('ABCD'):
                    parsed['choices']=[replace(parsed['stem'][0],plain=letter,groups=[Group(letter)]) for letter in 'ABCD']
                    parsed['unlabeled']=True
                    notes.append(f'Question {number} has visual choices A–D. Keep its complete original figure in the question and preserve the source choice labels; do not crop or split it.')
                if any(ord(letter)-65>=len(parsed['choices']) for letter in correct):continue
                parsed['explanation']=rows;parsed['answer']=correct;attached+=1;recovered_numbers.append(number)
                consumed.update(k for k,_ in entries)
            if set(recovered_numbers)==set(by_number):
                consumed.update(range(h,end));continue
        # A numbered key may repeat each choice, then supply a separate verdict.
        # Consume only complete, explicitly numbered groups with matching choices.
        grouped = {}; number = None; valid = True
        for k, r in region:
            marker = re.fullmatch(r'(?:Question\s+)?(\d+)[.):]?', r.plain.strip(), re.I)
            if marker:
                number = int(marker[1])
                if number in grouped: valid = False; break
                grouped[number] = []
            elif number is not None:
                grouped[number].append((k, r))
            else:
                valid = False; break
        recovered = {}
        if valid and set(grouped) == set(by_number):
            for n, rows in grouped.items():
                parsed = by_number[n]; choices = parsed['choices']; out = []
                if len(rows) != 2 * len(choices) or parsed['explanation']: valid = False; break
                for c, ((_, option), (_, verdict)) in enumerate(zip(rows[::2], rows[1::2])):
                    label = CHOICE_RE.match(option.plain)
                    decision = re.match(r'^(in)?correct\.\s*', verdict.plain, re.I)
                    expected = CHOICE_RE.sub(lambda m: m[2], choices[c].plain) if not parsed.get('unlabeled') else choices[c].plain
                    if not label or label[1] != 'ABCDEFGHIJ'[c] or not decision:
                        valid = False; break
                    prefix = label[1] + ' is ' + ('in' if decision[1] else '') + 'correct. '
                    groups = _strip_label(verdict.groups, re.compile(r'^(?:In)?correct\.\s*(\S)', re.I))
                    if re.sub(r'\s+', ' ', label[2]).strip() != re.sub(r'\s+', ' ', expected).strip():
                        # Explicit question number/letter settle the association,
                        # but conflicting restatements must never be discarded.
                        restatement = _strip_label(option.groups, re.compile(r'^\(?[A-J](?:\.\)|[.):])\s*(\S)'))
                        groups = restatement + [Group(' ')] + groups
                        if notes is not None:
                            notes.append(f'Question {n}, choice {label[1]} is restated differently in the source key; preserved that restatement in its explanation for review.')
                    out.append(replace(verdict, plain=prefix+verdict.plain[decision.end():], groups=[Group(prefix)]+groups))
                if not valid: break
                recovered[n] = out
            if valid:
                for n, explanation in recovered.items():
                    by_number[n]['explanation'] = explanation
                    by_number[n]['answer'] = _answer_from_verdicts(explanation)
                    attached += 1
                consumed.update(range(h, end))
                continue
        summaries = [re.match(r'^Answer\s+([A-J])\b(?:,\s*[“\"][^”\"]+[”\"]\s*,?)?\s+is\s+(?:the\s+)?correct\b', r.plain, re.I) for _,r in region]
        if len(region) == len(questions) and all(summaries) and all(not parsed['explanation'] for _,_,parsed in questions):
            if all(ord(m[1].upper())-65 < len(parsed['choices']) for (_,_,parsed),m in zip(questions,summaries)):
                for (_,_,parsed),(_,r),m in zip(questions,region,summaries):
                    parsed['answer'] = [m[1].upper()]
                    # Keep the entire combined source rationale, without inventing
                    # individual verdicts or duplicating choices.
                    parsed['explanation'] = [r]
                    parsed['combined_explanation'] = True
                    attached += 1
                consumed.update(range(h,end))
                continue
        key=[re.fullmatch(r'\(?([A-J])\)?\.?',r.plain.strip()) for _,r in region]
        if region and len(key)==len(questions) and all(key):
            for (_,_,parsed),m in zip(questions,key):parsed['answer']=[m[1]]
            consumed.update(range(h,end));continue
        groups=[]; current=[]
        for k,r in region:
            marker=re.fullmatch(r'(?:Question\s+)?(\d+)[.):]?',r.plain.strip(),re.I)
            verdict=CHOICE_VERDICT_RE.match(r.plain.strip())
            if marker:
                if current:groups.append(current)
                current=[]
                if int(marker[1])!=len(groups)+1:current=[-1];break
                continue
            if verdict and verdict[1]=='A' and any(CHOICE_VERDICT_RE.match(records[x].plain.strip()) for x in current):
                groups.append(current);current=[]
            if current or verdict:current.append(k)
        if current:groups.append(current)
        if len(groups)!=len(questions) or any(-1 in g for g in groups):continue
        valid=True
        for (_,_,parsed),indexes in zip(questions,groups):
            letters=[CHOICE_VERDICT_RE.match(records[k].plain.strip())[1] for k in indexes if CHOICE_VERDICT_RE.match(records[k].plain.strip())]
            if letters!=list('ABCDEFGHIJ'[:len(parsed['choices'])]) or parsed['explanation']:valid=False;break
        if valid:
            for (_,_,parsed),indexes in zip(questions,groups):
                parsed['explanation']=[records[k] for k in indexes]
                if not parsed['answer']:parsed['answer']=_answer_from_verdicts(parsed['explanation'])
                attached+=1
            consumed.update(range(h,end))
    for h, rec in enumerate(records):
        if h in consumed:continue
        if h < first_question or rec.kind not in {"para", "heading"} or not ANSWERS_HEADER_RE.match(rec.plain.strip()):
            continue
        groups: dict[int, list[int]] = {}
        duplicate = False
        current = None
        end = h + 1
        while end < len(records) and records[end].kind != "heading":
            r = records[end]
            m = Q_START_RE.match(r.plain) if r.kind == "para" else None
            if m and not r.bullet:
                num = int(m.group(1))
                if num in groups:
                    duplicate = True
                current = num
                groups.setdefault(current, [])
            if current is not None and r.kind != "blank":
                groups[current].append(end)
            elif current is None and r.kind != "blank":
                break
            end += 1
        if not groups:
            continue
        if duplicate or set(groups)!=set(by_number) or any(n not in by_number or by_number[n]["explanation"] for n in groups):
            if notes is not None:
                notes.append(f'Answers section at {_excerpt(rec.plain)} did not map cleanly to the questions (duplicate, missing, or already-explained items); left in prose for review.')
            continue
        if content_type == "article":
            header = rec.plain.strip()
            marked = any(_has_answer_marker(records[k]) for indexes in groups.values() for k in indexes)
            if not ARTICLE_ANSWER_HEADER_RE.match(header) and not marked:
                continue
        for n, indexes in groups.items():
            parsed = by_number[n]
            parsed["explanation"] = [records[k] for k in indexes]
            parsed["explanation_numbered"] = True
            if not parsed["answer"]:
                parsed["answer"] = _answer_from_verdicts(parsed["explanation"])
            attached += 1
        consumed.update(range(h, end))
    for h, rec in enumerate(records):
        if h >= first_question and h not in consumed and rec.kind in {"para", "heading"} and ANSWERS_HEADER_RE.match(rec.plain.strip()):
            if notes is not None and any(not parsed["explanation"] for _, _, parsed in questions):
                notes.append(f'Answers section at {_excerpt(rec.plain)} could not be matched to all questions (count or choice mismatch); left in prose for review.')
            break
    return consumed, attached


FRQ_INTRO_LIMIT = 3


def _excerpt(text: str, size: int = 60) -> str:
    text = " ".join(text.split())
    return f'"{text if len(text) <= size else text[:size - 3] + "..."}"'


def _frq_ranges(records: list[Record], taken: set[int]):
    """FRQs start at a Part line with P1: criteria; up to FRQ_INTRO_LIMIT records before it become the setup."""
    found = []
    for i, rec in enumerate(records):
        if i in taken or rec.kind != "para" or not PART_RE.match(rec.plain):
            continue
        start = i
        while start > 0 and records[start - 1].kind in {"para", "image", "blank"} and not BYLINE_RE.match(records[start - 1].plain) and (start - 1) not in taken:
            start -= 1
        j = i + 1
        prompt, points = [], []
        while j < len(records) and records[j].kind in {"para", "image", "blank"} and j not in taken:
            r = records[j]
            if r.kind == "para" and POINT_RE.match(r.plain):
                points.append(r)
            elif points and r.kind != "blank":
                break
            elif r.kind != "blank":
                prompt.append(r)
            j += 1
        if points:
            intro = [r for r in records[start:i] if r.kind != "blank"]
            capped = len(intro) > FRQ_INTRO_LIMIT
            if capped:
                start, intro = i, []
            found.append((start, j, {"intro": intro, "part": rec, "prompt": prompt, "points": points, "capped": capped}))
    return found


def _strip_label(groups, pattern: re.Pattern):
    text = "".join(g.text for g in groups)
    match = pattern.match(re.sub(f"[{SUP_O}{SUP_C}{SUB_O}{SUB_C}]", "", text))
    if not match:
        return groups
    remove = match.start(match.lastindex) if match.lastindex else match.end()
    out, count = [], 0
    for g in groups:
        visible = re.sub(f"[{SUP_O}{SUP_C}{SUB_O}{SUB_C}]", "", g.text)
        if count >= remove:
            out.append(g)
        elif count + len(visible) > remove:
            cut = remove - count
            out.append(Group(g.text[cut:].lstrip(), g.bold, g.italic, g.underline, g.link))
        count += len(visible)
    return out


def _question_block(parsed, counts, render, content: list[str] | None = None) -> str:
    lines = ["::: question " + ("multi" if len(parsed["answer"]) > 1 else "mcq")]
    lines.append(f"topic: {escape_text(parsed['topic'] or '')}".rstrip())
    if content:
        lines += ["content:", *content, "stem:"]
    stem_first = parsed["stem"][0]
    groups = _strip_label(stem_first.groups, Q_LABEL_RE)
    lines.append(escape_line(inline_fhm(groups, counts=counts)))
    for extra in parsed["stem"][1:]:
        lines.append(render(extra))
    letters = "ABCDEFGHIJ"
    for index, choice in enumerate(parsed["choices"]):
        groups = choice.groups if parsed.get("unlabeled") else _strip_label(choice.groups, re.compile(r"^\(?[A-J](?:\.\)|\)|\.|:)\s*(\S)"))
        if not parsed.get("unlabeled") and not CHOICE_RE.match(choice.plain).group(2).strip():
            groups = []
        mark = "x" if letters[index] in parsed["answer"] else " "
        lines.append(f"- [{mark}] {inline_fhm(groups, counts=counts)}".rstrip())
        lines += ["  " + render(rec) for rec in parsed.get("choice_images", {}).get(index, [])]
    explanation = [rec for rec in parsed["explanation"]
                   if not (rec.kind == "para" and EXPLANATION_LABEL_RE.fullmatch(rec.plain.strip() + " "))]
    if explanation:
        lines.append("explanation:")
        for position, rec in enumerate(explanation):
            if rec.kind in {"image", "table"}:
                lines.append(render(rec))
                continue
            groups = rec.groups
            if position == 0 and parsed.get("explanation_numbered"):
                groups = _strip_label(groups, Q_LABEL_RE)
            groups = _strip_label(groups, re.compile(EXPLANATION_LABEL_RE.pattern + r"(\S)", re.I))
            verdict=CHOICE_VERDICT_RE.match(''.join(g.text for g in groups))
            if verdict and not parsed.get('combined_explanation'):
                groups=_strip_label(groups,re.compile(CHOICE_VERDICT_RE.pattern+r'\.?\s*(\S)',re.I))
                groups=[Group(verdict.group(1)+' is '+('in' if verdict.group(2) else '')+'correct. ')]+groups
            if position and lines[-1] != "explanation:" and CHOICE_VERDICT_RE.match(rec.plain.strip()):
                lines.append("")
            lines.append(escape_line(inline_fhm(groups, counts=counts)))
    lines.append(":::")
    counts["practice"] = counts.get("practice", 0) + 1
    return "\n".join(lines)


def _frq_block(parsed, counts, render, byline_text: str | None) -> str:
    lines = ["::: question frq", "topic: "+parsed.get('topic','')]
    for rec in parsed["intro"]:
        lines.append(render(rec))
    lines.append(_para_line(parsed["part"], counts))
    for rec in parsed["prompt"]:
        lines.append(render(rec))
    lines.append("explanation:")
    for index, rec in enumerate(parsed["points"]):
        if index:
            lines.append("")
        lines.append(render(rec))
    lines.append(":::")
    counts["frq"] = counts.get("frq", 0) + 1
    return "\n".join(lines)


def _section_label(rec: Record) -> bool:
    """Short standalone line such as "AP Biology Unit 1" that only names a section."""
    text = rec.plain.strip()
    return (bool(re.match(r'^(?:AP\s+|Section\s+|Unit\s+\d+\b)',text,re.I)) and rec.kind == "para" and not rec.bullet and 0 < len(text.split()) <= 8 and not re.search(r"[.?!:;]$", text)
            and not SET_KEEP_RE.match(text)
            and not any(p.match(text) for p in (Q_START_RE, CHOICE_RE, ANSWER_RE, TOPIC_RE, PART_RE, POINT_RE))
            and not re.search(f"[{SUP_O}{SUB_O}{re.escape(''.join(UNICODE_MATH))}=]", rec.plain))


def _frq_set_blocks(records: list[Record], render, counts: dict, notes: list) -> list[str]:
    """Free-response source records (layout already removed) -> ::: frq blocks."""
    from .set_source import frq_sections
    explicit=frq_sections(records,render,counts,notes)
    if explicit is not None:return explicit
    def is_part(r):
        return r.kind == "para" and bool(PART_RE.match(r.plain.strip()))

    starts = [k for k, r in enumerate(records) if r.kind == "para" and not r.bullet and Q_START_RE.match(r.plain)
              and any(is_part(x) for x in records[k + 1:next((m for m in range(k + 1, len(records))
                                                              if Q_START_RE.match(records[m].plain)), len(records))])]
    bounds = starts or [0]
    if bounds[0] != 0:
        bounds = [0] + bounds[1:]
    segments = [records[a:b] for a, b in zip(bounds, bounds[1:] + [len(records)])]
    blocks, defaulted = [], 0
    for segment in segments:
        lines = ["::: frq"]
        first_part = next((k for k, r in enumerate(segment) if is_part(r)), len(segment))
        stimulus = segment[:first_part]
        if stimulus:
            lines.append("stimulus:")
            for k, rec in enumerate(stimulus):
                if k == 0 and rec.kind == "para" and Q_START_RE.match(rec.plain):
                    rec = Record(**{**rec.__dict__, "groups": _strip_label(rec.groups, Q_LABEL_RE)})
                lines.append(render(rec))
        k = first_part
        while k < len(segment):
            label = PART_RE.match(segment[k].plain.strip()).group(1).upper()
            lines.append(f"part {label}:")
            k += 1
            while k < len(segment) and not is_part(segment[k]):
                rec = segment[k]
                point = POINT_RE.match(rec.plain.strip()) if rec.kind == "para" else None
                if point:
                    points = int(point.group(1)) if point.group(1) else 1
                    defaulted += not point.group(1)
                    text = re.sub(r"^P\d+\s*(?:\(\d+\s*points?\))?\s*:\s*", "", inline_fhm(rec.groups, counts=counts), flags=re.I)
                    plural = "s" if points != 1 else ""
                    lines.append(f"criterion ({points} point{plural}): {escape_line(text)}")
                else:
                    lines.append(render(rec))
                k += 1
        lines.append(":::")
        blocks.append("\n".join(lines))
        counts["frq-set"] = counts.get("frq-set", 0) + 1
    if defaulted:
        notes.append(f"{defaulted} rubric lines labeled P1:, P2: ... were given 1 point each. Check the source rubric.")
    return blocks


# ---------------------------------------------------------------- main

PRACTICE_RE = PRACTICE_HEADING_RE
PROMPT_RE = re.compile(r'^(?:Explain|Determine|Find|Identify|Calculate|Convert|Express|Decide|Give|Justify|Describe|Evaluate|Write|What|Which|How|Why|Suppose|Consider)\b',re.I)

PROMPT_ANYWHERE_RE = re.compile(r'(?:^|[.?!]\s+)(?:' + PROMPT_RE.pattern.lstrip('^') + r')', re.I)

def _prepare_practice(records, notes):
    """Recover ordered choices in explicit practice sections, with a source key."""
    active=False; number=0; i=0
    while i<len(records):
        r=records[i]
        if PRACTICE_RE.match(r.plain.strip()):active=True;i+=1;continue
        elif ANSWERS_HEADER_RE.match(r.plain.strip()):active=False
        plain=Q_LABEL_RE.sub(r'\1',r.plain).strip()
        if not active or r.kind!='para' or not (plain.endswith(('?',':')) or PROMPT_ANYWHERE_RE.search(plain)):
            i+=1;continue
        choices=[]; j=i+1; extra=[]
        while j<len(records) and (records[j].kind in {'blank','image','table'} or (records[j].kind=='para' and records[j].ordered)):
            if records[j].kind!='blank':
                if records[j].kind in {'image','table'}:
                    extra.append(records[j]);j+=1;continue
                value=Q_LABEL_RE.sub(r'\1',records[j].plain).strip()
                if re.match(r'^Part\s*\(?[A-Z]\)?\s*:',value,re.I):
                    break  # written-response parts are never answer choices
                if value.endswith(('?',':')) or ANSWER_RE.match(value) or PROMPT_RE.match(value) or (len(choices) >= 2 and PROMPT_ANYWHERE_RE.search(value)):
                    if not choices and not plain.endswith('?'):
                        extra.append(records[j]);j+=1;continue
                    break
                choices.append(records[j])
            j+=1
        if not (2 <= len(choices) <= 10):i+=1;continue
        if not any(ANSWER_RE.match(x.plain) or CHOICE_VERDICT_RE.match(x.plain) or ANSWERS_HEADER_RE.match(x.plain) for x in records[j:]):
            notes.append('Looks like practice with numbered choices but no supplied answer key: '+_excerpt(plain));i=j;continue
        number+=1
        for x in extra:
            x.bullet=None;x.ordered=False
        r.groups=[Group(f'{number}. ')]+_strip_label(r.groups,Q_LABEL_RE)
        r.plain=f'{number}. '+plain;r.bullet=None;r.ordered=False;r.practice_key=True
        for k,choice in enumerate(choices):
            choice.groups=[Group(chr(65+k)+'. ')]+_strip_label(choice.groups,Q_LABEL_RE)
            choice.plain=chr(65+k)+'. '+Q_LABEL_RE.sub(r'\1',choice.plain)
            choice.bullet=None;choice.ordered=False
        i=j

def _unanswered_practice(records, taken, notes):
    # Unnumbered stems are ambiguous in isolation. Split them only when the
    # supplied, explicitly numbered solution groups confirm the candidate
    # count; never guess a complete assessment from imperative verbs alone.
    boundaries = set()
    for h, header in enumerate(records):
        if not PRACTICE_RE.fullmatch(header.plain.strip()):
            continue
        end = next((k for k in range(h+1,len(records)) if ANSWERS_HEADER_RE.match(records[k].plain.strip())),len(records))
        if end == len(records):
            continue
        groups, _ = _solution_groups(records,end)
        candidates = []
        for k in range(h+1,end):
            r = records[k]
            if k in taken or r.kind != 'para' or re.match(r'^Part\s*\(?[A-Z]\)?\s*:',r.plain,re.I):
                continue
            following = _next_filled(records,k+1)
            has_parts = following is not None and re.match(r'^Part\s*\(?[A-Z]\)?\s*:',following.plain,re.I)
            if Q_START_RE.match(r.plain) or PROMPT_ANYWHERE_RE.search(r.plain) or r.plain.rstrip().endswith('?') or has_parts:
                candidates.append(k)
        if len(candidates)>1 and len(candidates)==len(groups) and set(groups)==set(range(1,len(groups)+1)):
            boundaries.update(candidates)
    active=False;frq_mode=False;found=[];i=0
    while i<len(records):
        r=records[i]
        if PRACTICE_RE.match(r.plain.strip()):
            active=True;frq_mode=bool(re.search(r'\bfree.response\b',r.plain,re.I))
        elif ANSWERS_HEADER_RE.match(r.plain.strip()):active=False
        plain=Q_LABEL_RE.sub(r'\1',r.plain).strip()
        part=bool(re.match(r'^Part\s*\(?[A-Z]\)?\s*:',plain,re.I))
        next_part=i+1<len(records) and re.match(r'^Part\b',records[i+1].plain,re.I)
        imperative=bool(re.search(r'\b(?:Determine|Write|Find|Convert|Give|Justify)\b',plain))
        if active and not part and i not in taken and r.kind=='para' and (i in boundaries or Q_START_RE.match(r.plain) or PROMPT_RE.match(plain) or plain.endswith('?') or (r.ordered and (frq_mode or next_part or imperative))):
            j=i+1
            while j<len(records) and j not in taken:
                nxt=records[j]
                if j in boundaries:break
                if nxt.kind=='heading' or ANSWERS_HEADER_RE.match(nxt.plain.strip()):break
                if nxt.kind=='para' and not re.match(r'^Part\s*\(?[A-Z]\)?\s*:',nxt.plain,re.I) and (nxt.ordered or Q_START_RE.match(nxt.plain)):break
                j+=1
            if not frq_mode and j<len(records) and records[j].kind=='para' and (CHOICE_RE.match(records[j].plain) or (records[j].ordered and not re.match(r'^Part\b',records[j].plain,re.I))):
                # A run of numbered parts belongs to a written question, not choices.
                if not any(re.match(r'^Part\b',x.plain,re.I) for x in records[i+1:j]) and not PROMPT_RE.match(records[j].plain) and not records[j].plain.endswith('?'):i+=1;continue
            prompt=Record(**{**r.__dict__,'groups':_strip_label(r.groups,Q_LABEL_RE),'plain':plain,'bullet':None})
            found.append((i,j,{'intro':[],'part':prompt,'prompt':[x for x in records[i+1:j] if x.kind!='blank'],'points':[],'capped':False}))
            notes.append('Practice question has no supplied solution; its card has an empty explanation: '+_excerpt(plain))
            i=j
        else:i+=1
    return found


def _solution_groups(records, header):
    groups = {}; indexes = []; current = None
    for j in range(header+1,len(records)):
        r=records[j]
        marker=re.fullmatch(r'(?:PROBLEM\s*#|Question\s+)?(\d+)\s*[.):]?\s*',r.plain,re.I)
        if marker:
            current=int(marker[1])
            if current in groups:return {},[]
            groups[current]=[];indexes.append(j)
        elif r.kind=='heading' and current is not None:
            break
        elif current is not None:
            if r.kind!='blank':groups[current].append(r)
            indexes.append(j)
    return groups,indexes

def _attach_frq_solutions(records, frqs, consumed, notes):
    """Attach explicit numbered solution groups only when the mapping is complete."""
    for h,header in enumerate(records):
        if not ANSWERS_HEADER_RE.match(header.plain.strip()):continue
        eligible=[f for f in frqs if f[0]<h and not f[2]['points'] and f[2].get('empty_solution',True)]
        if not eligible:continue
        numbered,indexes=_solution_groups(records,h)
        groups=[numbered[n] for n in sorted(numbered)]
        if len(groups)!=len(eligible) or set(numbered)!=set(range(1,len(eligible)+1)) or any(not g for g in groups):
            notes.append('The written practice solution groups do not map one-to-one to the prompts; kept them in the source text for review.')
            continue
        for (_,_,parsed),group in zip(eligible,groups):
            parsed['points']=group;parsed['empty_solution']=False
            description=_excerpt(parsed['part'].plain)
            notes[:]=[n for n in notes if not (n.startswith('Practice question has no supplied solution;') and n.endswith(description))]
        consumed.update(indexes)
        # Preserve an independent source subsection preceding numbered answers
        # (for example a Challenge), instead of duplicating or dropping it.
        first=min(indexes,default=h+1)
        if all(r.kind=='blank' for r in records[h+1:first]):consumed.add(h)

def build_predraft(snapshot: dict, content_type: str = "article", title: str | None = None) -> Predraft:
    counts: dict[str, int] = {}
    records, doc_title = _records(snapshot, counts)
    title = title or doc_title or snapshot.get("title") or (snapshot.get("tabs") or [{}])[0].get("title", "")
    authors: list[str] = []
    blocks: list[str] = []
    notes: list[str] = []
    # Inventory is source-derived, not conditional on what rendering happened
    # to consume. Missing conversion output must remain visible to validation.
    images = [{"n":r.image_n,"assetId":r.asset,"nodeId":r.node.get('nodeId')}
              for r in records if r.kind=='image']
    assets = {a.get("assetId"): a for a in snapshot.get("assets", [])}
    for item in images:
        item['description'] = assets.get(item['assetId'],{}).get('description','')
    topic_sources = [title] + [r.plain for r in records if (r.kind == "heading" or TOPIC_HEADING_RE.match(r.plain)) and not re.match(r"^(?:Previously|Refresher|Review|See)\b", r.plain.strip(), re.I)]
    supplied_topics = list(dict.fromkeys(re.findall(r'\bTopic\s+(\d+\.\d+)\b', ' '.join(topic_sources), re.I) + [m.group(1) for s in topic_sources for m in [re.match(r"^\s*(\d+\.\d+)\s*[-–—:]", s.strip())] if m]))
    if content_type == 'article':
        _prepare_practice(records,notes)
        levels=[int(r.style[-1]) for r in records if r.kind=='heading' and not TOPIC_HEADING_RE.match(r.plain)]
        if levels and min(levels)>1:
            shift=min(levels)-1
            for r in records:
                if r.kind=='heading' and not TOPIC_HEADING_RE.match(r.plain):r.style='HEADING_'+str(int(r.style[-1])-shift)

    questions = _question_ranges(records, whole_set=content_type == "mcq-set", notes=notes)
    taken = {k for start, end, _ in questions for k in range(start, end)}
    frqs = _frq_ranges(records, taken)
    if content_type=='article':
        frqs += _unanswered_practice(records,taken|{k for a,b,_ in frqs for k in range(a,b)},notes)
        frqs.sort(key=lambda x:x[0])
    for _, _, frq in frqs:
        if frq["capped"]:
            notes.append(f"FRQ at {_excerpt(frq['part'].plain)} has more than {FRQ_INTRO_LIMIT} paragraphs before it; they were left as prose. Move its setup into the question if needed.")
        elif frq["intro"]:
            notes.append(f"FRQ at {_excerpt(frq['part'].plain)} took {len(frq['intro'])} item(s) before it as its setup, starting {_excerpt(frq['intro'][0].plain or '[image]')}. Move any article prose back out.")
    starts = {start: ("mcq", end, parsed) for start, end, parsed in questions}
    starts.update({start: ("frq", end, parsed) for start, end, parsed in frqs})
    consumed, attached = _answer_sections(records, questions, content_type, notes)
    if content_type=='article':_attach_frq_solutions(records,frqs,consumed,notes)
    for _,_,parsed in [*questions,*frqs]:
        if not parsed.get('topic') and supplied_topics:parsed['topic']=', '.join(supplied_topics)
    if attached:
        counts["answer-section"] = attached
    mcq_set, frq_set = content_type == "mcq-set", content_type == "frq-set"
    if content_type in {"article","mcq-set"} and questions:
        by_num = {q["number"]: (s, q) for s, _, q in questions}
        for idx, rec in enumerate(records):
            if idx in consumed or idx in starts or rec.kind != "para":
                continue
            m = SHARED_PROMPT_RE.match(rec.plain.strip())
            if not m:
                continue
            lo, hi = int(m.group(1) or m.group(3)), int(m.group(2) or m.group(4))
            if hi >= lo and all(n in by_num for n in range(lo, hi + 1)):
                first_q_idx = by_num[lo][0]
                if idx < first_q_idx and not any(records[k].kind == "heading" for k in range(idx + 1, first_q_idx)):
                    beginning=idx
                    while beginning and records[beginning-1].kind in {'blank','image'} and beginning-1 not in consumed and beginning-1 not in taken:
                        beginning-=1
                    stim = [k for k in range(beginning, first_q_idx) if k not in consumed and k not in taken and records[k].kind != "blank"]
                    if stim:
                        for n in range(lo, hi + 1):
                            by_num[n][1]["shared_stimulus"] = [records[k] for k in stim]
                        consumed.update(stim)
    pending: list[str] = []

    def emit(block: str):
        (pending if mcq_set else blocks).append(block)

    def drop_for_set(rec: Record) -> bool:
        text = rec.plain.strip()
        if SET_KEEP_RE.match(text):
            if rec.kind == "heading":
                rec.kind = "para"
                rec.groups = [Group(text, bold=True)]
                rec.bullet = None
                notes.append(f"Kept heading as bold text (sets cannot show headings): {_excerpt(text)}")
            return False
        if rec.kind in {"para", "heading"} and BYLINE_RE.match(text):
            for name in _authors(text):
                if name not in authors:
                    authors.append(name)
            notes.append(f"Removed byline (names are in authors): {text}")
        elif rec.kind == "heading":
            if SET_LAYOUT_HEADING_RE.match(text):
                notes.append(f"Removed heading or section label: {text}")
            else:
                rec.kind = "para"
                rec.groups = [Group(text, bold=True)]
                rec.bullet = None
                notes.append(f"Kept heading as bold text (sets cannot show headings): {_excerpt(text)}")
                return False
        elif _section_label(rec):
            notes.append(f"Removed heading or section label: {text}")
        elif rec.kind == "para" and not re.search(r"\w", text):
            notes.append(f"Removed stray punctuation line: {text}")
        else:
            return False
        counts["set-layout"] = counts.get("set-layout", 0) + 1
        return True

    def directions_block(rec: Record) -> str:
        groups = _strip_label(rec.groups, re.compile(r"^Directions\s*:\s*(\S)", re.I))
        return "::: directions\n" + escape_line(inline_fhm(groups, counts=counts)) + "\n:::"

    def caption_for(index: int):
        j = index + 1
        while j < len(records) and records[j].kind == "blank":
            j += 1
        if j >= len(records) or records[j].kind != "para" or records[j].bullet:
            return None, index
        rec = records[j]
        text = rec.plain
        if URL_ONLY_RE.match(text):
            url = re.sub(r"\s+", "", text)
            if SAFE_URL_RE.fullmatch(url):
                counts["caption-url"] = counts.get("caption-url", 0) + 1
                return f"[Image Source]({url})", j
        if FIGURE_RE.match(text) or SOURCE_RE.match(text) or re.match(r'^(?:Image created by|Made (?:using|on)|Credit:)',text,re.I):
            counts["caption-figure"] = counts.get("caption-figure", 0) + 1
            return inline_fhm(rec.groups, counts=counts), j
        return None, index

    def image_line(rec: Record) -> str:
        return f"[image {rec.image_n}]"

    def render_record(rec: Record) -> str:
        if rec.kind == 'blank':
            return ''
        if rec.kind == "image":
            return image_line(rec)
        if rec.kind == "table":
            if content_type in {'mcq-set','frq-set'}:return _native_table(rec.node,counts,rich=True)
            return _array(rec.node, counts) if _table_has_math(rec.node, counts) else _native_table(rec.node, counts)
        if rec.kind == 'para' and PART_LABEL_RE.match(rec.plain):
            return _para_line(rec, counts)
        if rec.bullet:
            return ("1. " if rec.ordered else "- ") + inline_fhm(rec.groups, counts=counts)
        return _para_line(rec, counts)

    seen_plain_h1 = False
    i = 0
    if frq_set:
        kept = []
        for k, rec in enumerate(records):
            if rec.kind == "blank" or k in consumed or drop_for_set(rec):
                continue
            if rec.kind == "para" and DIRECTIONS_RE.match(rec.plain):
                blocks.append(directions_block(rec))
                continue
            kept.append(rec)
        blocks.extend(_frq_set_blocks(kept, render_record, counts, notes))
        i = len(records)
    while i < len(records):
        rec = records[i]
        if i in consumed:
            i += 1
            continue
        if i in starts:
            kind, end, parsed = starts[i]
            if kind == "mcq":
                group = []
                k = i
                while k in starts and starts[k][0] == "mcq":
                    content = None
                    if starts[k][2].get("shared_stimulus"):
                        content = [render_record(r) for r in starts[k][2]["shared_stimulus"]]
                    elif mcq_set and pending:
                        content = "\n\n".join(pending).split("\n")
                        pending.clear()
                        notes.append(f"The passage before question {starts[k][2]['number']} became that question's content. "
                                     "If it introduces several questions, move it into a ::: stimulus block.")
                    group.append(_question_block(starts[k][2], counts, render_record, content))
                    k = starts[k][1]
                    while k < len(records) and records[k].kind == "blank":
                        k += 1
                blocks.append("\n\n".join(group))
                i = k
            else:
                blocks.append(_frq_block(parsed, counts, render_record, None))
                i = end
            continue
        if rec.kind == "blank":
            counts["empty"] = counts.get("empty", 0) + 1
            i += 1
            continue
        if mcq_set and drop_for_set(rec):
            i += 1
            continue
        if mcq_set and rec.kind == "para" and DIRECTIONS_RE.match(rec.plain):
            blocks.append(directions_block(rec))
            i += 1
            continue
        if rec.kind == "image":
            line = image_line(rec)
            caption, used = caption_for(i)
            if caption:
                line += ("\n" if mcq_set else "\ncaption: ") + caption
            emit(line)
            i = used + 1
            continue
        if rec.kind == "table":
            node = rec.node
            target = pending if mcq_set else blocks
            lhs = re.fullmatch(r"\$@(.{1,40}?)\s*=\s*\$", target[-1]) if target else None
            matrix = _matrix(node, counts) if lhs else None
            if matrix:
                target[-1] = f"$@{lhs.group(1)}={matrix}$"
                counts["matrix"] = counts.get("matrix", 0) + 1
                i += 1
                continue
            emit(_array(node, counts) if content_type=='article' and _table_has_math(node, counts) else _native_table(node, counts,rich=content_type!='article'))
            i += 1
            continue
        if rec.kind == "heading":
            if TOPIC_HEADING_RE.match(rec.plain):
                counts["topic-heading"] = counts.get("topic-heading", 0) + 1
                notes.append(f"Removed topic-number heading: {rec.plain.strip()}")
                i += 1
                continue
            if _is_prose_heading(rec.plain):
                counts["heading-prose"] = counts.get("heading-prose", 0) + 1
                blocks.append(_para_line(rec, counts))
            elif _is_math_heading(rec):
                counts["heading-math"] = counts.get("heading-math", 0) + 1
                plain_groups = [Group(g.text, False, g.italic, False, g.link) for g in rec.groups]
                blocks.append(escape_line(inline_fhm(plain_groups, counts=counts)))
            else:
                level = _heading_level(rec, seen_plain_h1)
                if level != min(3, int(rec.style.split("_")[-1] or 1)):
                    counts["subheading"] = counts.get("subheading", 0) + 1
                if level == 1 and not all(g.bold for g in rec.groups if g.text.strip()):
                    seen_plain_h1 = True
                text = escape_text(_plain(rec.groups))
                blocks.append("#" * level + " " + text)
            i += 1
            continue
        # paragraph or list item
        if BYLINE_RE.match(rec.plain):
            names = _authors(rec.plain)
            for name in names:
                if name not in authors:
                    authors.append(name)
            counts["byline"] = counts.get("byline", 0) + 1
            i += 1
            continue
        if rec.bullet:
            j = i
            items = []
            while j < len(records) and records[j].kind == "para" and records[j].bullet and j not in starts:
                if items and records[j].ordered != items[0].ordered:
                    break
                items.append(records[j])
                j += 1
            if len({(r.bullet or {}).get("listId") for r in items}) > 1:
                counts["list-merge"] = counts.get("list-merge", 0) + 1
            ordered = items[0].ordered
            lines = []
            number = 1
            for item in items:
                level = (item.bullet or {}).get("nestingLevel", 0) or 0
                marker = f"{number}." if ordered and level == 0 else ("1." if ordered else "-")
                if level == 0:
                    number += 1
                lines.append("   " * level + marker + " " + inline_fhm(item.groups, counts=counts))
            emit("\n".join(lines))
            i = j
            continue
        if _bold_label(rec) and not mcq_set:
            counts["subheading"] = counts.get("subheading", 0) + 1
            emit("## " + escape_text(rec.plain))
            i += 1
            continue
        emit(_para_line(rec, counts))
        i += 1

    colored = counts.pop("_colored", [])
    if colored:
        shown = ", ".join(f'"{t}"' for t in dict.fromkeys(colored).keys())
        notes.append(f"Colored text kept plain: {shown}. If the color carries meaning, keep the emphasis "
                     "with bold or underline (guidelines); if it is a removed link, leave it plain.")
    if pending:
        blocks.extend(pending)
        notes.append("Text after the last question is not attached to any question. Move it or ask the user.")
    front = ["---", f"type: {content_type}", f"title: {title.strip()}"]
    front.append(f"authors: {', '.join(authors)}")
    if supplied_topics:front.append('topics: '+', '.join(supplied_topics))
    if mcq_set or frq_set:
        front.append("time:")
    front.append("---")
    text = "\n".join(front) + "\n\n" + "\n\n".join(b for b in blocks if b.strip()) + "\n"
    text, _ = autofix_text(text)
    # image line numbers
    line_of = {}
    for number, line in enumerate(text.split("\n"), start=1):
        m = re.match(r"^\[image (\d+)\]$", line.strip())
        if m:
            line_of.setdefault(int(m.group(1)), number)
    for image in images:
        image["line"] = line_of.get(image["n"])
    images.sort(key=lambda x: x["n"])
    return Predraft(text, images, {RULES[k]: v for k, v in counts.items() if k in RULES and v}, notes,{'rubricRows':counts.get('_rubric_rows',{})})
