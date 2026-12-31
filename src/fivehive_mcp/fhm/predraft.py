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
from .mathconv import SUB_C, SUB_O, SUP_C, SUP_O, UNICODE_MATH, convert_prose, formula, prose_pieces
from .recover import ENVIRONMENT, canonical, split_formula, suspicious
from .people import BYLINE as BYLINE_RE, CREDIT as CREDIT_RE, HANDLE as HANDLE_RE
from .syntax import heading_text, recovered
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

QUESTION_SPAN_RE = re.compile(r"\bQuestions?\s+(\d+)\s*[-–—]\s*\d+")
COVER_NOTE = "Cover page left off: "
LOST_TWINS = "Leftover [equation] marks removed: "
PASTED_TABLE = "Flattened table starts at: "
IMAGE_CREDIT_RE = re.compile(r"^\(?(?:(?:Image|Photo|Picture|Diagram|Graph) (?:created|made|taken|drawn|from|by)\b|Made (?:using|on|with|in|by)\b|(?:(?:Image|Photo|Picture) )?Credits?(?::| to\b| ?-)|(?:\w+ )?courtesy of\b)", re.I)
URL_ONLY_RE = re.compile(r"^https?://\S+$")
FIGURE_RE = re.compile(r"^(?:figure|fig\.)\s*\d+\s*[.:]", re.I)
SOURCE_RE = re.compile(r"^(?:image\s+)?source(?:\s+(?:img|image))?\s*:", re.I)
Q_START_RE = re.compile(r"^(?:Question\s+)?(\d+)(?:\.\)|[.):])\s+\S")
Q_LABEL_RE = re.compile(r"^(?:Question\s+)?\d+(?:\.\)|[.):])\s+(\S)")
CHOICE_RE = re.compile(r"^\(?([A-J])(?:\.\)|\)|\.|:)\s*(.*)$")
ANSWER_RE = re.compile(r"^(?:the\s+)?(?:correct\s+(?:answer|choice|option)s?|answers?|ans|keys?)\s*(?:(?:is|are)\b\s*:?|[:=.])\s*\(?([A-J](?:\s*(?:,|and|&)\s*[A-J])*)\)?\s*\.?$", re.I)
TOPIC_NUMBERS = r"\d+(?:\.\d+)*(?:\s*(?:,|and|&)\s*\d+(?:\.\d+)*)*"
TOPIC_RE = re.compile(rf"^(?:Topics?\s*:\s*(.*)|Units?\s*:\s*({TOPIC_NUMBERS})\s*\.?)$", re.I)
PART_RE = re.compile(r"^Part\s*\(?([A-Z])\)?\s*[.:]?$", re.I)
PART_LABEL_RE = re.compile(r'^Part\s*\(?[A-Z]\)?\s*:', re.I)
SHARED_PROMPT_RE = re.compile(r'^(?:Questions?\s+(\d+)\s*(?:[-–—]|to)\s*(\d+)(?=\s|[.:;]|$)|Use this prompt for questions\s+(\d+)\s*(?:[-–—]|to)\s*(\d+)\b)',re.I)
POINT_RE = re.compile(r"^P\d+\s*(?:\((\d+)\s*points?\))?\s*:", re.I)
EXPLANATION_LABEL_RE = re.compile(r"^(?:Explanations?|Rationale|Reasoning|Justifications?)\s*:\s*", re.I)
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
    key_choice: str | None = None
    glyph: str = ""           # how its list counts: decimal, lowerLetter, upperRoman ...
    order: int = 0            # its number in that list, as Word counts
    mark: str = ""            # what the list prints before it
    parsed: dict | None = None      # a finished question, for kind "written"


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
        if offset and text.strip() in {"+", "-", "−", "=", "→"} and (not groups or groups[-1].text[-1:].isspace()):
            offset = None       # a raised operator with nothing to sit on is just an operator
        if offset == "SUPERSCRIPT" and text.strip():
            text = text[:len(text)-len(text.lstrip())] + SUP_O + text.strip() + SUP_C + text[len(text.rstrip()):]
        elif offset == "SUBSCRIPT" and text.strip():
            text = text[:len(text)-len(text.lstrip())] + SUB_O + text.strip() + SUB_C + text[len(text.rstrip()):]
        link = (style.get("link") or {}).get("url")
        if link and re.fullmatch(r"\s*@[A-Za-z]\s*", text):
            link = None         # Google Docs took "@n" for the mention of a file; it is a formula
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
            if "Add row" in original:
                counts["_pasted_table"] = True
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


def _merge_math_runs(groups) -> list:
    """Formatting that starts or ends inside a formula must not cut the formula."""
    text = "".join(g.text for g in groups)
    if len(groups) > 1 and ENVIRONMENT.search(text):
        return [Group(text)]        # a table typed as a formula is one thing, whatever formatting runs through it
    if len(groups) < 2 or any(g.link for g in groups) or not suspicious(canonical(text)):
        return groups
    out = [replace(groups[0])]
    for group in groups[1:]:
        left = out[-1].text
        # An odd number of delimiters so far means this boundary lies inside math.
        if len(re.findall(r"\$", left)) % 2 or left.count("{") > left.count("}"):
            out[-1] = Group(left + group.text)
        else:
            out.append(replace(group))
    return out


def inline_fhm(groups, math: bool = True, counts: dict | None = None) -> str:
    out = []
    if math:
        groups = _merge_math_runs(groups)
    for index, group in enumerate(groups):
        raw = group.text.replace("\n", " ")
        if group.link and SAFE_URL_RE.fullmatch(group.link):
            label = escape_text(_plain([Group(raw)]))
            link = _wrap(f"[{label}]({group.link})", Group("", group.bold, group.italic, False))
            # Links often begin or end with the space that separates them from the sentence.
            out.append((" " if raw[:1].isspace() else "") + link + (" " if raw[-1:].isspace() else ""))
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
    # Two spans with nothing between them are one expression split by formatting.
    text = re.sub(r"\$@([^$]+)\$\$@([^$]+)\$", r"$@\1 \2$", text)
    text = re.sub(r"(?<=\S)  +", " ", text)
    return text.strip()


# ---------------------------------------------------------------- records

_DANGLING = re.compile(r"\b(?:a|an|the|of|with|to|and|or|by|for|in|on|as|is|are|from|that|than|into|at)\s*$")


def _broken_sentence(first: dict, second: dict) -> bool:
    """A stray paragraph break: the text stops on a word nothing can end on and resumes in lower case."""
    if any(n.get("bullet") or (n.get("style") or {}).get("namedStyleType", "NORMAL_TEXT") != "NORMAL_TEXT" for n in (first, second)):
        return False
    before, after = ("".join(r.get("content", "") for r in n["runs"]) for n in (first, second))
    # A long line without a full stop, continued by a lower-case line that has one, is one sentence too.
    halves = len(before.split()) >= 10 and re.search(r"[a-z]\s*$", before) and re.search(r"\w[.!?]\s*$", after) and len(after.split()) >= 4
    return bool((_DANGLING.search(before) or halves) and re.match(r"[a-z]{2,}", after))


def _rejoin(nodes: list) -> list:
    """Merge a paragraph with the next one when the break falls inside a formula or a sentence."""
    out = []
    for node in nodes:
        if out and node.get("kind") == out[-1].get("kind") == "paragraph" and out[-1].get("runs") and node.get("runs"):
            first = "".join(r.get("content", "") for r in out[-1]["runs"]).rstrip("\n")
            if _broken_sentence(out[-1], node):
                runs = [dict(r) for r in out[-1]["runs"]]
                runs[-1]["content"] = runs[-1].get("content", "").rstrip() + " "
                out[-1] = {**out[-1], "runs": runs + node["runs"]}
                continue
            if "$" in first and split_formula(canonical(first), canonical("".join(r.get("content", "") for r in node["runs"]).rstrip("\n"))):
                runs = [dict(r) for r in out[-1]["runs"]]
                if "content" in runs[-1]:
                    runs[-1]["content"] = runs[-1]["content"].rstrip("\n")
                out[-1] = {**out[-1], "runs": runs + node["runs"]}
                continue
        out.append(node)
    return out


def _emphasis_cut(groups: list, damaged: bool) -> bool:
    """Bold or italics over the opening words of a paragraph that stop in the middle of a word, or, where the
    document has such cuts, in the middle of a sentence. Nobody emphasises that on purpose."""
    if len(groups) < 2 or not (groups[0].bold or groups[0].italic) or groups[0].link or len(groups[0].text.split()) < 3:
        return False
    end, following = groups[0].text[-1:], groups[1].text[:1]
    if (groups[1].bold, groups[1].italic) == (groups[0].bold, groups[0].italic):
        return False
    return end.isalnum() and following.isalnum() or len(groups[0].text.split()) >= (6 if damaged else 9) and (end.isspace() or following.isspace()) \
        and not re.search(r"[.:;?!]\s*$", groups[0].text)


def _without_cut_emphasis(records: list) -> None:
    paragraphs = [r for r in records if r.kind == "para"]
    damaged = any(_emphasis_cut(r.groups, False) for r in paragraphs)
    for r in paragraphs:
        if _emphasis_cut(r.groups, damaged):
            r.groups[0] = replace(r.groups[0], bold=False, italic=False)


def _records(snapshot: dict, counts: dict):
    assets_by_node: dict[str, list] = {}
    for asset in snapshot.get("assets", []):
        assets_by_node.setdefault(asset.get("nodeId"), []).append(asset)
    records: list[Record] = []
    image_n = 0
    title = ""
    from .arrange import flattened_tables
    for node in _rejoin(flattened_tables(snapshot.get("normalized", []))):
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
        pieces = [(kind, part) for kind, value in pieces for part in (_label_apart(value) if kind == "runs" and not node.get("bullet") else [value])]
        for kind, value in pieces:
            if kind == "image":
                image_n += 1
                records.append(Record("image", node, asset=value, image_n=image_n))
                continue
            groups = _groups(value, counts)
            plain = _plain(groups)
            if plain and counts.get("_pasted_table") is True:
                counts["_pasted_table"] = plain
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
    _without_cut_emphasis(records)
    from .settle import settle
    return settle(records), title


def _label_apart(runs: list[dict]) -> list[list[dict]]:
    """A bold label and the text under it, typed in one paragraph with a line break between them, as two."""
    said = [k for k, r in enumerate(runs) if r.get("content", "").strip()]
    if not said or not (runs[said[0]].get("style") or {}).get("bold"):
        return [runs]
    first = runs[said[0]]
    label, broken, rest = first["content"].lstrip("\x0b\n ").partition("\x0b")
    if not broken or not 0 < len(label.split()) <= 8 or re.search(r"[.:;,?]\s*$", label) \
            or not rest.strip() and not any(not (runs[k].get("style") or {}).get("bold") for k in said[1:]):
        return [runs]
    return [[{**first, "content": label}], [{**first, "content": rest}] * bool(rest.strip()) + runs[said[0] + 1:]]


# ---------------------------------------------------------------- blocks

def _heading_level(record: Record, seen_plain_h1: bool) -> int:
    level = min(3, int(record.style.split("_")[-1] or 1))
    all_bold = all(g.bold for g in record.groups if g.text.strip())
    if level == 1 and all_bold and seen_plain_h1:
        return 2
    return level


def _is_prose_heading(plain: str) -> bool:
    return len(plain) > 120 and len(plain.split()) >= 20


def _is_math_heading(record: Record) -> bool:
    raw = "".join(g.text for g in record.groups)
    return (SUP_O in raw or SUB_O in raw or any(c in UNICODE_MATH for c in raw) or "=" in raw) and len(record.plain) <= 40


def _bold_label(record: Record) -> bool:
    text = record.plain
    return (all(g.bold for g in record.groups if g.text.strip()) and len(text) <= 80 and len(text.split()) <= 10
            and not re.search(r"[.;,]$", text) and (not text.endswith(":") or len(text.split()) <= 5 and not re.match(r"(?:explanation|answer|note|hint|solution|part|question|problem|step|stimulus|directions)s?\b", text, re.I))
            and not BYLINE_RE.match(text) and not any(g.link for g in record.groups)
            and SUP_O not in "".join(g.text for g in record.groups) and SUB_O not in "".join(g.text for g in record.groups))


def _authors(text: str) -> list[str]:
    match = BYLINE_RE.match(text)
    if not match:
        return []
    names = re.split(r";|\bpeer[- ]reviewed\b|\breviewed by\b|\bedited by\b", match["names"], flags=re.I)[0]
    result = []
    for name in re.split(r",|\band\b|&", names):
        name = name.strip(" .!")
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
    groups = [replace(g) for g in groups if g.text]
    if groups:
        groups[0].text, groups[-1].text = groups[0].text.lstrip(), groups[-1].text.rstrip()
    for group in groups:
        raw = group.text.replace("\n", " ")
        if re.fullmatch(r"\s*[^()]*\(\s*[–=≡−-]\s*\)\s*", raw):
            pieces = [("text", re.sub(f"[{SUP_O}{SUP_C}{SUB_O}{SUB_C}]", "", raw))]
        elif raw.strip() in {"+", "−", "-", "±", "="}:
            pieces = [("math", raw.strip().replace("−", "-").replace("±", r"\pm"))]
        elif suspicious(raw):
            pieces = [p for kind, text in recovered(raw) for p in ([(kind, text)] if kind == "math" else prose_pieces(text, bold=group.bold))]
        elif re.search(r"[\d(∞]", raw) and not re.search(r"[A-Za-z]{2,}", raw):
            pieces = [("math", formula(raw))]
        else:
            pieces = prose_pieces(raw, bold=group.bold)
        for kind, text in pieces:
            if kind == "math":
                out.append(r"\boldsymbol{" + text + "}" if group.bold and not text.startswith(r"\boldsymbol") else text)
            elif text:
                command = r"\textbf" if group.bold else r"\text"
                out.append(command + "{" + _latex_text(text) + "}")
    return "".join(out).strip()


TABLE_ROOM = 66      # characters that fit side by side in the text column, which a formula, unlike text, does not wrap to; each column's borders take two
_CELL_PIECE = re.compile(r"\\text(?:bf)?\{(?:[^{}\\]|\\.)*\}")


def _cell_size(latex: str) -> int:
    return len(re.sub(r"\\text(?:bf)?|\\[a-zA-Z]+|[{}^_$]", "", latex))


def _column_room(rows: list, width: int) -> int:
    """How long a line of a cell may be so that the whole table fits; 0 when it fits as it is."""
    natural = [max((_cell_size(p) for row in rows if len(row) > k for p in row[k]), default=0) for k in range(width)]
    fits = TABLE_ROOM - 2 * width
    if sum(natural) <= fits:
        return 0
    return next((room for room in range(TABLE_ROOM, 11, -1) if sum(min(n, room) for n in natural) <= fits), 12)


def _wrapped(latex: str, room: int) -> list[str]:
    """The words of a long cell on several lines. Formulas stay whole."""
    if not room or _cell_size(latex) <= room or "\\text" not in latex:
        return [latex]
    pieces, at = [], 0
    for m in _CELL_PIECE.finditer(latex):
        pieces += [latex[at:m.start()]] if latex[at:m.start()] else []
        head, body = m[0].split("{", 1)
        pieces += [f"{head}{{{word}}}" for word in re.findall(r"\s*\S+\s*", body[:-1])] or [m[0]]
        at = m.end()
    pieces += [latex[at:]] if latex[at:] else []
    lines = [""]
    for n, piece in enumerate(pieces):
        apart = n and (pieces[n - 1].endswith(" }") or piece.startswith(("\\text{ ", "\\textbf{ ")))
        if lines[-1] and apart and _cell_size(lines[-1] + piece) > room:
            lines.append("")
        lines[-1] += piece
    joined = lambda line: re.sub(r"(\\text(?:bf)?)\{((?:[^{}\\]|\\.)*)\}(?:\1\{((?:[^{}\\]|\\.)*)\})", r"\1{\2\3}", line)
    out = []
    for line in lines:
        while joined(line) != line:
            line = joined(line)
        out.append(line)
    return out


def _array(node: dict, counts: dict) -> str:
    rows = []
    width = max((len(r) for r in node.get("rows", [])), default=0)
    said = [[[_cell_latex(groups) for groups in _cell_paragraphs(cell, counts)] for cell in row] for row in node.get("rows", [])]
    room = _column_room(said, width)
    for row in said:
        cells = []
        for paragraphs in row:
            paragraphs = [line for p in paragraphs for line in _wrapped(p, room)]
            if len(paragraphs) > 1:
                cells.append(r"\begin{array}{c}" + r"\\".join(paragraphs) + r"\end{array}")
            else:
                cells.append(paragraphs[0] if paragraphs else "")
        cells += [""] * (width - len(cells))
        line = " & ".join(cells) + r"\\"
        if "frac" in line:
            line = r"\rule{0pt}{4.2ex}\rule[-2.1ex]{0pt}{0pt}" + line
        rows.append(line)
    counts["math-table"] = counts.get("math-table", 0) + 1
    body = " \\hline ".join(rows)
    return "$@\\begin{array}{|" + "c|" * width + "} \\hline " + body + " \\hline \\end{array}$"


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
    in_key = False
    i = 0
    while i < len(records):
        rec = records[i]
        if rec.kind == "heading" or rec.kind == "para" and ANSWERS_HEADER_RE.match(rec.plain.strip()):
            in_key = bool(ANSWERS_HEADER_RE.match(rec.plain.strip()))
        if in_key and rec.kind == "para" and CHOICE_VERDICT_RE.match(Q_LABEL_RE.sub(r"\1", rec.plain.strip())):
            i += 1      # "2. A is incorrect because" inside an answer key explains question 2
            continue
        if rec.kind == "para" and Q_START_RE.match(rec.plain) and not rec.bullet:
            parsed, j = _scan_question(records, i)
            if parsed and not parsed["answer"] and not whole_set:
                stem = parsed["stem"][0].plain if parsed["stem"] else rec.plain
                # Items the source counts 1, 2, 3 are separate problems, not choices.
                counted = parsed["unlabeled"] and any("ecimal" in str(((r.node or {}).get("listDefinition") or {}).get("glyphType")) for r in parsed["choices"])
                if counted or (parsed["unlabeled"] or not stem.rstrip().endswith("?")) and not rec.practice_key:
                    parsed = None
                    if notes is not None:
                        notes.append(f"Kept as a list, not a question (no answer marked): {_excerpt(rec.plain)}. Convert it only if the source means a practice question.")
            if parsed:
                found.append((i, j, parsed))
                i = j
                continue
        i += 1
    return found


def _list_start(records: list[Record], i: int, gone: set[int]) -> int:
    """The number a list begins with. A picture between two items does not end the list, and "Questions 18-20" says where one begins."""
    top = lambda r: r.kind == "para" and r.bullet and r.ordered and not (r.bullet.get("nestingLevel") or 0)
    if not top(records[i]):
        return 1
    if records[i].order > 1 and any(top(records[k]) and records[k].bullet.get("listId") == records[i].bullet.get("listId") for k in range(i) if k not in gone):
        return records[i].order         # the same list goes on after a paragraph
    count, k, pictures = 0, i - 1, False
    while k >= 0 and k not in gone:
        r = records[k]
        if r.kind == "image":
            pictures = True
        elif r.kind == "para" and r.bullet and r.ordered:
            if not pictures and count == 0:
                return 1
            count += bool(top(r))
        elif r.kind != "blank":
            break
        k -= 1
    asked = QUESTION_SPAN_RE.search(records[k].plain) if k >= 0 and records[k].kind == "para" else None
    return count + (int(asked[1]) if asked else 1)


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
        answer = _answer_from_verdicts(explanation) or ([records[i].key_choice] if records[i].key_choice else None)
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
                    said = lambda value: re.sub(r'\s+', ' ', value).strip().rstrip(').,;: ')       # a closing mark may be missing in one of them
                    if said(label[2]) != said(expected):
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
        # A key placed between two parts of a set covers the questions above it.
        waiting = {parsed["number"] for start, _, parsed in questions if start < h and not parsed["explanation"]}
        if duplicate or set(groups) != waiting or len(by_number) != len(questions):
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


_AWARD = re.compile(r"^(?:\+\s*(\d+)(?:\s*(?:points?|pts?|marks?)\b)?|[\[(]\s*\+?(\d+)\s*(?:points?|pts?|marks?)\s*[\])]|(\d+)\s*(?:points?|pts?|marks?)\b(?=\s*(?:[:–-]|for\b)))\s*[:–-]?\s*(?=\S)", re.I)


def _award(text: str):
    """(points, length of the label) of a rubric line such as "P1:", "+1", "[2 marks]" or "1 point:"."""
    own = POINT_RE.match(text)
    if own:
        return int(own[1]) if own[1] else None, own.end()
    m = _AWARD.match(text)
    return (int(m[1] or m[2] or m[3]), m.end()) if m else None


def _frq_ranges(records: list[Record], taken: set[int]):
    """FRQs start at a Part line with P1: criteria; up to FRQ_INTRO_LIMIT records before it become the setup."""
    found = []
    for i, rec in enumerate(records):
        if i in taken or rec.kind not in {"para", "heading"} or not PART_RE.match(rec.plain):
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


# A sentence whose subject is a choice: "(C) is wrong because", "Choice (B) confuses", "A is incorrect".
_ABOUT_CHOICE = re.compile(r"(?:(?<=[.!?$)] )|^)(?:(?:Choice|Option|Answer) \(?([A-J])\)?,?|\(([A-J])\)|([A-J])(?= is (?:the )?(?:in)?correct\b)) (?=[a-z])")


def _choice_names(text: str, choices: int) -> str:
    """In an explanation, a choice's letter alone in brackets names that choice."""
    return re.sub(r"\(\$@([A-J])\$\)", lambda m: f"({m[1]})" if ord(m[1]) - 65 < choices else m[0], text)


def _verdict_lines(text: str, choices: int) -> list[str]:
    """One paragraph per choice when the author ran the rationales together, all labelled alike."""
    turns = []
    for m in _ABOUT_CHOICE.finditer(text):
        letter = m[1] or m[2] or m[3]
        if ord(letter) - 65 < choices and (not turns or turns[-1][0] != letter):
            turns.append((letter, m.start(), m.end()))
    if len({letter for letter, _, _ in turns}) < 2:
        return [text]
    # "... as shown by (D), ..." opens D's turn when no sentence starts with D.
    names = lambda sentence: set(re.findall(r"\(([A-J])\)", sentence))
    own = {letter for letter, _, _ in turns}
    for m in re.finditer(r"(?:(?<=[.!?] )|^)[^.!?]+(?:[.!?](?! )[^.!?]*)*", text):
        named = names(m[0])
        if len(named) == 1 and not named & own and ord(min(named)) - 65 < choices and m.start() > turns[0][1]:
            own |= named
            turns.append((min(named), m.start(), None))
    turns.sort(key=lambda turn: turn[1])
    lines = [text[:turns[0][1]].strip()] if text[:turns[0][1]].strip() else []
    for (letter, begin, start), end in zip(turns, [t[1] for t in turns[1:]] + [len(text)]):
        lines += ([""] if lines else []) + [text[begin:end].strip() if start is None else f"{letter} {text[start:end].strip()}"]
    return lines


def _question_block(parsed, counts, render, content: list[str] | None = None) -> str:
    from .settle import statements
    statements(parsed["stem"], parsed["choices"])
    lines = ["::: question " + ("multi" if len(parsed["answer"]) > 1 else "mcq")]
    lines.append(f"topic: {escape_text(parsed['topic'] or '')}".rstrip())
    if content:
        lines += ["content:", *content, "stem:"]
    stem_first = parsed["stem"][0]
    lines += [render(rec) for rec in parsed.get("figures", [])]
    groups = _strip_label(stem_first.groups, Q_LABEL_RE)
    lines.append(render(stem_first) if stem_first.kind in {"image", "table"} else escape_line(inline_fhm(groups, counts=counts)))
    for extra in parsed["stem"][1:]:
        lines.append(render(extra))
    letters = "ABCDEFGHIJ"
    # A choice set wholly in bold is how authors mark the key; showing it would give the answer away.
    bold = [k for k, c in enumerate(parsed["choices"]) if c.groups and all(g.bold or not re.search(r"\w", g.text) for g in c.groups)]
    if len(bold) == 1 and [letters[bold[0]]] == parsed["answer"]:
        for g in parsed["choices"][bold[0]].groups:
            g.bold = False
    for index, choice in enumerate(parsed["choices"]):
        groups = choice.groups if parsed.get("unlabeled") else _strip_label(choice.groups, re.compile(r"^\(?[A-J](?:\.\)|\)|\.|:)\s*(\S)"))
        if not parsed.get("unlabeled") and not CHOICE_RE.match(choice.plain).group(2).strip():
            groups = []
        mark = "x" if letters[index] in parsed["answer"] else " "
        # Letters standing in for a figure's labels are names, not variables.
        shown = letters[index] if parsed.get("unlabeled") and choice.plain == letters[index] else inline_fhm(groups, counts=counts)
        lines.append(f"- [{mark}] {shown}".rstrip())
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
            source_text=''.join(g.text for g in groups)
            if verdict and re.match(r'\s+[a-z]',source_text[verdict.end():]):
                # "Diagram B is correct because ..." continues the sentence.
                groups=_strip_label(groups,re.compile(r'^(?:Diagram|Choice|Option|Answer)\s+(\(?[A-J])',re.I))
            elif verdict and not parsed.get('combined_explanation'):
                groups=_strip_label(groups,re.compile(CHOICE_VERDICT_RE.pattern+r'\.?\s*(\S)',re.I))
                if not re.search(r'\w',''.join(g.text for g in groups)):groups=[]
                groups=[Group(verdict.group(1)+' is '+('in' if verdict.group(2) else '')+'correct. ')]+groups
            if position and lines[-1] != "explanation:" and (CHOICE_VERDICT_RE.match(rec.plain.strip()) or re.match(r"\([A-J]\) ", rec.plain)):
                lines.append("")
            lines += [escape_line(line) for line in _verdict_lines(_choice_names(inline_fhm(groups, counts=counts), len(parsed["choices"])), len(parsed["choices"]))]
    lines.append(":::")
    counts["practice"] = counts.get("practice", 0) + 1
    return "\n".join(lines)


def _frq_block(parsed, counts, render, byline_text: str | None) -> str:
    lines = ["::: question frq", "topic: "+parsed.get('topic','')]
    for rec in [*parsed.get("figures", []), *parsed["intro"]]:
        lines.append(render(rec))
    if parsed["part"]:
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
        return r.kind in {"para", "heading"} and bool(PART_RE.match(r.plain.strip()))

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
            asked = False
            while k < len(segment) and not is_part(segment[k]):
                rec = segment[k]
                said = rec.plain.strip()
                # "(2 points) Find x" right under the part's letter is the question itself.
                point = _award(said) if rec.kind == "para" and (asked or POINT_RE.match(said)) else None
                asked = asked or rec.kind == "para"
                if point:
                    points = point[0] or 1
                    defaulted += point[0] is None
                    text = inline_fhm(_strip_label(rec.groups, re.compile(re.escape(said[:point[1]].rstrip()) + r"\s*(\S)")), counts=counts)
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

def _choices_follow(records, i) -> bool:
    """A plain paragraph, three to six list items, then an explanation: a question, however its text ends."""
    j = i + 1
    while j < len(records) and (records[j].kind == 'blank' or records[j].kind == 'para' and records[j].ordered):
        j += 1
    items = sum(r.kind == 'para' for r in records[i+1:j])
    return not records[i].ordered and 3 <= items <= 6 and j < len(records) and bool(EXPLANATION_LABEL_RE.match(records[j].plain + ' '))


def _credits_after_images(records: list) -> list:
    """Some authors credit an image above it, some below. Follow each document's own habit, and put the credit where captions go."""
    filled = [k for k, r in enumerate(records) if r.kind != 'blank']
    credit = lambda r: r.kind == 'para' and not r.bullet and bool(IMAGE_CREDIT_RE.match(r.plain))
    pairs = list(zip(filled, filled[1:]))
    above = [(a, b) for a, b in pairs if credit(records[a]) and records[b].kind == 'image']
    below = [(a, b) for a, b in pairs if records[a].kind == 'image' and credit(records[b])]
    if len(above) > len(below):
        records = list(records)
        for a, b in above:
            records[a], records[b] = records[b], records[a]
    # "Figure 7: an ellipse" says which picture it means, on whichever side it stands.
    filled = [k for k, r in enumerate(records) if r.kind != 'blank']
    figure = lambda k: k is not None and records[k].kind == 'para' and bool(FIGURE_RE.match(records[k].plain))
    for before, a, b, after in zip([None, *filled], filled, filled[1:], [*filled[2:], None]):
        if figure(a) and records[b].kind == 'image' and not (before is not None and records[before].kind == 'image') and not (figure(after) or after is not None and credit(records[after])):
            records = list(records)
            records[a], records[b] = records[b], replace(records[a], bullet=None, ordered=False)
    # A "Source: ..." line above a picture that has none below it can only be that picture's.
    named = lambda k: credit(records[k]) or records[k].kind == 'para' and bool(SOURCE_RE.match(records[k].plain))
    filled = [k for k, r in enumerate(records) if r.kind != 'blank']
    for before, a, b, after in zip([None, *filled], filled, filled[1:], [*filled[2:], None]):
        if records[b].kind == 'image' and named(a) and SOURCE_RE.match(records[a].plain) and (before is None or records[before].kind != 'image') and (after is None or not named(after)):
            records = list(records)
            records[a], records[b] = records[b], records[a]
    return records


def _prepare_practice(records, notes):
    """Recover ordered choices in explicit practice sections, with a source key."""
    active=False; number=0; i=0; free=0; after_question=False
    def setup_line(x):
        """A line that prepares the next question and asks nothing itself."""
        text=Q_LABEL_RE.sub(r'\1',x.plain).strip()
        return x.kind=='image' or x.kind=='para' and x.ordered and not text.endswith('?') and (
            re.match(r'(?:Consider|Suppose|Let)\b',text) or not PROMPT_ANYWHERE_RE.search(text))
    while i<len(records):
        r=records[i]
        if records[i].kind=='heading':free=i+1;after_question=False
        if PRACTICE_RE.match(r.plain.strip()):active=True;i+=1;continue
        elif ANSWERS_HEADER_RE.match(r.plain.strip()):active=False
        plain=Q_LABEL_RE.sub(r'\1',r.plain).strip()
        if not active or r.kind!='para' or not (plain.endswith(('?',':')) or PROMPT_ANYWHERE_RE.search(plain) or _choices_follow(records,i)):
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
        if QUESTION_SPAN_RE.search(plain):i=j;continue     # "For Questions 18-20, name ...": what follows are those questions
        supplied=any(ANSWER_RE.match(x.plain) or CHOICE_VERDICT_RE.match(x.plain) or ANSWERS_HEADER_RE.match(x.plain) for x in records[j:])
        emphasized=[k for k,c in enumerate(choices) if c.groups and all(g.bold or not g.text.strip() for g in c.groups)]
        if not supplied and not plain.endswith('?') and not EXPLANATION_LABEL_RE.match((_next_filled(records,j) or r).plain+' '):
            notes.append('Looks like practice with numbered choices but no supplied answer key: '+_excerpt(plain));i=j;continue
        if not supplied and len(emphasized)==1:
            # Authors often mark the key by making that one choice bold.
            r.key_choice=chr(65+emphasized[0])
            notes.append(f'Answer {r.key_choice} was marked in bold in the source: '+_excerpt(plain))
            for g in choices[emphasized[0]].groups:g.bold=False
        number+=1
        for x in extra:
            x.bullet=None;x.ordered=False
        setup=[x for x in records[free:i] if x.kind!='blank']
        # Text or a table between two questions introduces the second one.
        between=number>1 and len(setup)<=4 and all(x.kind in {'para','table','image'} and not x.plain.rstrip().endswith('?')
            and not _starts_explanation(x) and not EXPLANATION_LABEL_RE.match(x.plain+' ') for x in setup) and after_question
        if setup and setup[0].kind=='para' and (between or r.ordered and all(setup_line(x) for x in setup)):
            for x in [*setup,r]:x.bullet=None;x.ordered=False
            setup[0].key_choice=r.key_choice
            r=setup[0];plain=Q_LABEL_RE.sub(r'\1',r.plain).strip()
        free=j;after_question=True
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
            run=j
            while run<len(records) and (records[run].kind=='blank' or records[run].ordered):run+=1
            several=sum(x.kind!='blank' for x in records[j:run])>1
            if not frq_mode and j<len(records) and records[j].kind=='para' and (CHOICE_RE.match(records[j].plain) or (records[j].ordered and several and not re.match(r'^Part\b',records[j].plain,re.I))):
                # A run of numbered parts belongs to a written question, not choices.
                if not any(re.match(r'^Part\b',x.plain,re.I) for x in records[i+1:j]) and not PROMPT_RE.match(records[j].plain) and not records[j].plain.endswith('?'):i+=1;continue
            prompt=Record(**{**r.__dict__,'groups':_strip_label(r.groups,Q_LABEL_RE),'plain':plain,'bullet':None})
            found.append((i,j,{'intro':[],'part':prompt,'prompt':[x for x in records[i+1:j] if x.kind!='blank'],'points':[],'capped':False}))
            notes.append('Practice question has no supplied solution; its card has an empty explanation: '+_excerpt(plain))
            i=j
        else:i+=1
    return found


def _listed_solutions(records, header, count):
    """Solutions written as `count` top-level list items, each followed by its working."""
    starts=[]
    end=header+1
    while end<len(records) and records[end].kind!='heading':
        r=records[end]
        if r.kind=='para' and r.ordered and not (r.bullet or {}).get('nestingLevel'):starts.append(end)
        end+=1
    first=_next_filled(records,header+1)
    if len(starts)!=count or first is not records[starts[0]]:return {},[]
    bounds=starts+[end];groups={}
    for n,(a,b) in enumerate(zip(bounds,bounds[1:]),1):
        for r in records[a:b]:
            if r.ordered and r is records[a]:r.bullet=None;r.ordered=False
        groups[n]=[r for r in records[a:b] if r.kind!='blank']
    return groups,list(range(header+1,end))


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
        if not numbered:numbered,indexes=_listed_solutions(records,h,len(eligible))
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

_POINTS_UP = re.compile(r"\b(?:figure|diagram|graph|image|picture|table|chart|circle|triangle)s? (?:shown |pictured )?above\b|\babove (?:figure|diagram|graph|image|picture|table|chart)", re.I)


def _with_their_figures(records: list[Record], spans: list, taken: set[int]) -> None:
    """A question about "the figure above" shows that figure inside its card."""
    for start, _, parsed in spans:
        own = parsed.get("stem") or [*parsed.get("intro", []), *([parsed["part"]] if parsed.get("part") else []), *parsed.get("prompt", [])]
        if not any(_POINTS_UP.search(r.plain) for r in own) or any(r.kind in {"image", "table"} for r in own) or parsed.get("shared_stimulus"):
            continue
        above, k = [], start - 1
        while k >= 0 and k not in taken and (records[k].kind in {"blank", "image", "table"} or records[k].kind == "para" and not above and IMAGE_CREDIT_RE.match(records[k].plain)):
            if records[k].kind != "blank":
                above.insert(0, k)
            if records[k].kind in {"image", "table"}:
                break
            k -= 1
        if not any(records[k].kind in {"image", "table"} for k in above):
            continue
        parsed["figures"] = [replace(records[k], bullet=None, ordered=False) for k in above]
        for k in above:
            records[k] = Record("blank", records[k].node)


def _consistent(text: str, title: str) -> str:
    """Choices only the whole document can settle."""
    # The main sections use the top heading level, whatever level the author happened to start from.
    levels = [len(m) for m in re.findall(r"^(#{1,3}) ", text, re.M)]
    if levels and min(levels) > 1:
        text = re.sub(r"^#{%d}(#*) " % min(levels), r"#\1 ", text, flags=re.M)
    # "related to 3.1" names the topic when the document speaks of Topic 3.1.
    for number in set(re.findall(r"\b(?:Topic|Unit|Section|Lesson)s?\s+(\d+\.\d+)\b", text, re.I)):
        text = text.replace(f"$@{number}$", number)
    text = re.sub(r"(?<=\$)[ \t]+,(?=[^\s,])", ", ", text)
    return without_repeated_title(text, title)


def without_repeated_title(text: str, title: str) -> str:
    """The page shows the title itself, so an opening line that only repeats it is dropped."""
    said = lambda value: re.sub(r"\W+", "", re.sub(r"^\W*(?:Topic\s+)?\d+\.\d+", "", value)).casefold()
    opening = re.search(r"\A(---\n.*?\n---\n\s*)([^\n]+)\n+", text, re.S)
    if opening and not opening[2].startswith((":::", "[", "|", "-", "```")) and said(title) and said(opening[2]) == said(title):
        return opening[1] + text[opening.end():]
    return text


def _without_opening(records: list[Record], named: list[str]) -> list[Record]:
    """The page shows its title itself, so the opening lines that gave it go."""
    gone = [next((r for r in records[:8] if r.kind in {"para", "heading"} and r.plain == text), None) for text in named]
    return [r for r in records if not any(r is g for g in gone)]


def _names_the_page(first: Record, filled: list[Record]) -> bool:
    """Whether the opening line is the article's title: short, set apart, and not the name of a section."""
    words = first.plain.split()
    apart = first.kind == "heading" or first.kind == "para" and all(g.bold or g.link or g.italic for g in first.groups if g.text.strip())
    apart = apart or first is filled[0] and filled[1:] and filled[1].kind == "heading"
    return apart and 1 < len(words) <= 14 and not re.search(r"[?!:;,]$", first.plain) and not SHARED_PROMPT_RE.match(first.plain) \
        and not re.match(r"(?:introduction|overview|practice|summary|part|section|question)\b", first.plain, re.I) and len(filled) > 3


def _unnumbered(title: str) -> str:
    """A title without its topic number, unless the number is what it says: "3.13 and 3.14"."""
    rest = re.sub(r"^\s*(?:Topic\s*:?\s*)?\d+\.\d+\s*[-–—:.]*\s*", "", title).strip()
    return title.strip() if re.match(r"(?:and|&|,|to)\s*\d", rest) else rest


def _tab_name(name: str) -> str:
    """The name a tab was given, without its place in the row ("07 - Mean Value Theorem"). "Tab 7" is no name."""
    name = re.sub(r"^\d+\s*[-–—.:)]\s+", "", name).strip()
    return "" if re.fullmatch(r"(?:Tab\s*)?\d*", name, re.I) else _unnumbered(name)


def layout_lines(snapshot: dict, content_type: str) -> list:
    """The numbered lines a layout reply refers to (see arrange.py)."""
    from .arrange import lines
    counts: dict[str, int] = {}
    return lines(_records(snapshot, counts)[0], counts, content_type)


def build_predraft(snapshot: dict, content_type: str = "article", title: str | None = None, layout=None) -> Predraft:
    """layout is an arrange.Layout that already passed arrange.check; without one, styles and labels decide the structure."""
    counts: dict[str, int] = {}
    records, doc_title = _records(snapshot, counts)
    named = []
    # An answer key that came as a document of its own follows the questions; it is matched by number.
    given = [r for r in records if r.node and str(r.node.get("nodeId", "")).startswith("key-")] if snapshot.get("answerKey") else []
    images = [{"n":r.image_n,"assetId":r.asset,"nodeId":r.node.get('nodeId')}
              for r in records if r.kind=='image']
    builder = None
    if layout:
        from .arrange import Builder, lines
        builder = Builder(lines(records, counts, content_type), layout, counts)
        title = layout.title or title
    lead = next((r for r in records if r.kind != "blank"), None)
    if not title and doc_title and content_type == "article" and re.fullmatch(r"AP( [A-Z]\w*)+", doc_title.strip()) and lead and lead.kind in {"heading", "para"} \
            and TOPIC_HEADING_RE.match(lead.plain) and len(lead.plain.split()) <= 14:
        doc_title, named = _unnumbered(lead.plain), [lead.plain]        # "AP Biology" names the course, the line below it the page
    one_of_many = snapshot.get("tabCount", 1) > 1       # the file's name then names the collection, not this page
    if one_of_many and not (title or doc_title):
        filled = [r for r in records if r.kind != "blank"]
        first = next((r for r in filled[:2] if r.kind in {"heading", "para"} and TOPIC_HEADING_RE.match(r.plain) and len(r.plain.split()) <= 14), None)
        tab = (snapshot.get("tabs") or [{}])[0].get("title", "").strip()
        title = first and _unnumbered(first.plain) or _tab_name(tab)
    if not (title or doc_title) and (one_of_many or str(snapshot.get("documentId", "")).startswith("docx:")):
        # A file name is not a title; the numbered topic heading that opens the document is.
        filled = [r for r in records if r.kind != "blank"]
        first = next((r for r in filled if not (r.kind in {"heading", "para"} and (BYLINE_RE.match(r.plain) or HANDLE_RE.fullmatch(r.plain.strip())))), None)
        if first and first.kind == "heading" and TOPIC_HEADING_RE.match(first.plain):
            title = _unnumbered(first.plain) or None
        elif first and first.kind == "heading" and content_type != "article" and not Q_START_RE.match(first.plain) \
                and not re.match(r"(?:Questions?\b|Part\b|Section\b|Directions\b)", first.plain, re.I):
            title = first.plain.strip()     # a set opens with its own name
            records.remove(first)
        elif first and content_type == "article" and _names_the_page(first, filled):
            below = next((r for r in filled[filled.index(first) + 1:][:1] if r.kind in {"heading", "para"} and len(r.plain.split()) <= 14 and TOPIC_HEADING_RE.match(r.plain)), None)
            title = _unnumbered((below or first).plain).rstrip(". ")
            named = [first.plain] + ([below.plain] if below else [])
    if given:
        records = [r for r in records if not any(r is g for g in given)]
    ahead = [r for r in records if r.kind != "blank"][:2]
    for r in ahead:
        if r.kind == "heading" and BYLINE_RE.match(r.plain):
            r.kind = "para"
    if content_type == "article" and (title or doc_title):
        # Among the opening lines, the course's name and the title itself are shown by the page already.
        same = lambda a, b: re.sub(r"\W", "", a).lower() == re.sub(r"\W", "", b).lower()
        named += [r.plain for r in [r for r in records if r.kind != "blank"][:3] if r.kind in {"heading", "para"}
                  and (same(_unnumbered(r.plain), title or doc_title) or re.fullmatch(r"AP( [A-Z]\w*)+", r.plain.strip()))]
    tab_title = (snapshot.get("tabs") or [{}])[0].get("title", "")
    title = title or doc_title or (tab_title if one_of_many else snapshot.get("title") or tab_title)
    authors: list[str] = _authors("written by " + layout.authors) if layout and layout.authors else []
    blocks: list[str] = []
    notes: list[str] = []
    # Inventory is source-derived, not conditional on what rendering happened
    # to consume. Missing conversion output must remain visible to validation.
    assets = {a.get("assetId"): a for a in snapshot.get("assets", [])}
    for item in images:
        item['description'] = assets.get(item['assetId'],{}).get('description','')
    topic_sources = [title] + [r.plain for r in records if (r.kind == "heading" or TOPIC_HEADING_RE.match(r.plain)) and not re.match(r"^(?:Previously|Refresher|Review|See)\b", r.plain.strip(), re.I)]
    supplied_topics = list(dict.fromkeys(re.findall(r'\bTopic\s+(\d+\.\d+)\b', ' '.join(topic_sources), re.I) + [m.group(1) for s in topic_sources for m in [re.match(r"^\s*(\d+\.\d+)\s*[-–—:]", s.strip())] if m]))
    arranged = []
    if builder:
        builder.hide(named)
        records, arranged, _ = builder.article() if content_type == 'article' else ([], [], set())
        placed = [(records[a], b - a, q) for a, b, q in arranged]
        records = _credits_after_images(records)
        from .pairing import join
        at = lambda rec: next(k for k, r in enumerate(records) if r is rec)
        records, solved = join(records, {at(rec) for rec, _, _ in placed})
        if solved:
            counts["answer-section"] = counts.get("answer-section", 0) + solved
        arranged = [(at(rec), at(rec) + size, q) for rec, size, q in placed] + [(k, k + 1, r.parsed) for k, r in enumerate(records) if r.kind == "written"]
    elif content_type == 'article':
        records = _without_opening(records, named)
        records = _credits_after_images(records)
        from .pairing import join
        records, solved = join(records)
        if solved:
            counts["answer-section"] = counts.get("answer-section", 0) + solved
        _prepare_practice(records,notes)
        levels=[int(r.style[-1]) for r in records if r.kind=='heading' and not TOPIC_HEADING_RE.match(r.plain)]
        if levels and min(levels)>1:
            shift=min(levels)-1
            for r in records:
                if r.kind=='heading' and not TOPIC_HEADING_RE.match(r.plain):r.style='HEADING_'+str(int(r.style[-1])-shift)

    written = [x for x in arranged if x[2].get("written")]
    arranged = [x for x in arranged if not x[2].get("written")]
    questions = arranged if builder else _question_ranges(records, whole_set=content_type == "mcq-set", notes=notes)
    taken = {k for start, end, _ in questions for k in range(start, end)}
    frqs = written if builder else _frq_ranges(records, taken) + [(k, k + 1, r.parsed) for k, r in enumerate(records) if r.kind == "written"]
    taken |= {k for a, b, _ in frqs for k in range(a, b)}
    _with_their_figures(records, [*questions, *frqs], taken)
    if content_type=='article' and not builder:
        frqs += _unanswered_practice(records,taken,notes)
        frqs.sort(key=lambda x:x[0])
    for _, _, frq in frqs:
        if frq["capped"]:
            notes.append(f"FRQ at {_excerpt(frq['part'].plain)} has more than {FRQ_INTRO_LIMIT} paragraphs before it; they were left as prose. Move its setup into the question if needed.")
        elif frq["intro"] and frq["part"]:
            notes.append(f"FRQ at {_excerpt(frq['part'].plain)} took {len(frq['intro'])} item(s) before it as its setup, starting {_excerpt(frq['intro'][0].plain or '[image]')}. Move any article prose back out.")
    starts = {start: ("mcq", end, parsed) for start, end, parsed in questions}
    starts.update({start: ("frq", end, parsed) for start, end, parsed in frqs})
    consumed, attached = (set(), 0) if builder else _answer_sections(records, questions, content_type, notes)
    if content_type=='article':_attach_frq_solutions(records,frqs,consumed,notes)
    for _,_,parsed in [*questions,*frqs]:
        if not parsed.get('topic') and supplied_topics:parsed['topic']=', '.join(supplied_topics)
    if given:
        from .arrange import attach_key, lines
        attached += attach_key(lines(given, counts, "mcq-set"), [q for _, _, q in questions], counts, notes)
    if attached:
        counts["answer-section"] = attached
    mcq_set, frq_set = content_type == "mcq-set", content_type == "frq-set"
    if content_type in {"article","mcq-set"} and questions and not builder:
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
        if content_type == "frq-set" and PART_RE.match(text):
            return False        # a part label, however it is styled
        if SET_KEEP_RE.match(text):
            if rec.kind == "heading":
                rec.kind = "para"
                rec.groups = [Group(text, bold=True)]
                rec.bullet = None
                notes.append(f"Kept heading as bold text (sets cannot show headings): {_excerpt(text)}")
            return False
        if rec.kind == "para" and CREDIT_RE.match(text) and len(text) < 160:
            notes.append(f"Removed editorial credit line: {text}")
        elif rec.kind in {"para", "heading"} and BYLINE_RE.match(text):
            for name in _authors(text):
                if name not in authors:
                    authors.append(name)
            notes.append(f"Removed byline (names are in authors): {text}")
        elif rec.kind == "heading":
            if SET_LAYOUT_HEADING_RE.match(text) or _section_label(replace(rec, kind="para", bullet=None)):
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
        from .settle import ONLY_LINK, caption as credited
        if ONLY_LINK.match(text) and not URL_ONLY_RE.match(SOURCE_RE.sub("", text).strip()):
            counts["caption-url"] = counts.get("caption-url", 0) + 1
            return (escape_text(text) if mcq_set else credited(text, inline_fhm(rec.groups, counts=counts))), j
        address = SOURCE_RE.sub("", text).strip()
        if URL_ONLY_RE.match(address):
            # An underscore in a pasted address can come through as a subscript.
            url = re.sub(f"{SUB_O}([^{SUB_C}]*){SUB_C}", r"_\1", SOURCE_RE.sub("", "".join(g.text for g in rec.groups)))
            url = re.sub(f"\\s+|[{SUP_O}{SUP_C}]", "", url).replace("(", "%28").replace(")", "%29")
            if SAFE_URL_RE.fullmatch(url):
                counts["caption-url"] = counts.get("caption-url", 0) + 1
                return (f"Image Source: {url}" if mcq_set else f"[Image Source]({url})"), j         # a test cannot show links
        # "–Adapted from Campbell Biology, 2021", "Created by hub34" directly under a picture
        attribution = j == index + 1 and len(text.split()) <= 10 and (re.match(r"[-–—]\s*[A-Z]", text) or re.match(r"(?:adapted|taken|drawn|created|made)\s+(?:from|by)\b", text, re.I))
        linked = j == index + 1 and all(g.link or not re.search(r"\w", g.text) for g in rec.groups)       # nothing but the link to where it is from
        if attribution or linked or FIGURE_RE.match(text) or SOURCE_RE.match(text) or IMAGE_CREDIT_RE.match(text):
            counts["caption-figure"] = counts.get("caption-figure", 0) + 1
            return (inline_fhm(rec.groups, counts=counts) if mcq_set else credited(text, inline_fhm(rec.groups, counts=counts))), j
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
            if _table_has_math(rec.node, counts):
                table = _array(rec.node, counts)
                # Card fields are read line by line, so a table in one must be a single line.
                return " ".join(table.split("\n")) if table.startswith("$@") else table
            return _native_table(rec.node, counts)
        if rec.kind == 'para' and PART_LABEL_RE.match(rec.plain):
            return _para_line(rec, counts)
        if rec.bullet:
            return ((rec.mark or "1.") + " " if rec.ordered else "- ") + inline_fhm(rec.groups, counts=counts)
        return _para_line(rec, counts)

    seen_plain_h1 = False
    i = 0
    if builder and content_type != "article":
        blocks.extend((builder.frq_blocks if frq_set else builder.mcq_blocks)(render_record))
    elif frq_set:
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
            if pending and not any("::: question" in b for b in blocks):
                notes.append(COVER_NOTE + _excerpt(re.sub(r"[*_]", "", " / ".join(p.split("\n")[0] for p in pending)), 160))
                pending.clear()         # a cover page stands before the directions of a test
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
            if TOPIC_HEADING_RE.match(rec.plain) and not builder:
                counts["topic-heading"] = counts.get("topic-heading", 0) + 1
                notes.append(f"Removed topic-number heading: {rec.plain.strip()}")
                i += 1
                continue
            if not builder and _is_prose_heading(rec.plain):
                counts["heading-prose"] = counts.get("heading-prose", 0) + 1
                blocks.append(_para_line(rec, counts))
            elif not builder and _is_math_heading(rec):
                counts["heading-math"] = counts.get("heading-math", 0) + 1
                plain_groups = [Group(g.text, False, g.italic, False, g.link) for g in rec.groups]
                blocks.append(escape_line(inline_fhm(plain_groups, counts=counts)))
            else:
                level = int(rec.style[-1]) if builder else _heading_level(rec, seen_plain_h1)
                if level != min(3, int(rec.style.split("_")[-1] or 1)):
                    counts["subheading"] = counts.get("subheading", 0) + 1
                if level == 1 and not all(g.bold for g in rec.groups if g.text.strip()):
                    seen_plain_h1 = True
                text = heading_text(escape_text(_plain(rec.groups).rstrip(": ")))
                blocks.append("#" * level + " " + text)
            i += 1
            continue
        # paragraph or list item
        if CREDIT_RE.match(rec.plain) and len(rec.plain) < 160 and not rec.bullet:
            notes.append(f"Removed editorial credit line: {rec.plain}")
            i += 1
            continue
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
            number = _list_start(records, i, consumed) if ordered and content_type == "article" else 1
            first_number = number
            depths: list[int] = []
            for item in items:
                # A list cut out of a deeper one starts at the left, and no item skips a level.
                own = (item.bullet or {}).get("nestingLevel", 0) or 0
                while len(depths) > 1 and depths[-1] > own or depths and depths[-1] > own:
                    depths.pop()
                if not depths or depths[-1] < own:
                    depths.append(own)
                level = len(depths) - 1
                marker = f"{number}." if ordered and level == 0 else ("1." if ordered else "-")
                if level == 0:
                    number += 1
                lines.append("   " * level + marker + " " + inline_fhm(item.groups, counts=counts))
            if ordered and content_type == "article" and first_number > 1:
                # The website starts inner lists at the outer list's number, so what is nested becomes a list of its own.
                parts: list[list[str]] = []
                for line in lines:
                    inner = line.startswith("   ")
                    if not parts or inner != inside:
                        parts.append([])
                    inside = inner
                    parts[-1].append(line[3:] if inner else line)
                for part in parts:
                    emit("\n".join(part))
            else:
                emit("\n".join(lines))
            i = j
            continue
        if _bold_label(rec) and not mcq_set and not builder:
            counts["subheading"] = counts.get("subheading", 0) + 1
            emit("## " + escape_text(rec.plain.rstrip(": ")))
            i += 1
            continue
        emit(_para_line(rec, counts))
        i += 1

    pasted = counts.pop("_pasted_table", None)
    if isinstance(pasted, str):
        notes.append(PASTED_TABLE + _excerpt(pasted, 40))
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
    if content_type == "article":
        # Sections with no main section above them are main sections.
        heads = [(k, re.match(r"#+(?= )", b)) for k, b in enumerate(blocks)]
        heads = [(k, len(m[0])) for k, m in heads if m]
        ahead = heads[:next((n for n, (_, level) in enumerate(heads) if level == 1), len(heads))]
        above = min((level for _, level in ahead), default=1) - 1
        for k, _ in ahead if above else ():
            blocks[k] = blocks[k][above:]
    text = "\n".join(front) + "\n\n" + "\n\n".join(b for b in blocks if b.strip()) + "\n"
    text, _ = autofix_text(text)
    # An export writes "[equation]" where it lost a formula. Stuck to a typed formula, it is that formula's lost twin.
    text, twins = re.subn(r"(\$@[^$\n]+\$[*_]*[.,;]?)\\?\[equation\]", r"\1", text)
    if twins:
        notes.append(LOST_TWINS + str(twins))
    text = _consistent(text, title)
    if content_type == "article":
        from .settle import hide_links
        cards, shown = False, []
        for line in text.split("\n"):
            cards = line.strip() != ":::" if line.startswith(":::") else cards
            shown.append(line if cards or line.startswith(("```", "youtube:")) else hide_links(line))
        text = "\n".join(shown)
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
