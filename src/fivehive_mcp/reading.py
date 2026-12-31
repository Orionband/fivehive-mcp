"""The final read: a finished document as a reader would see it, kept short enough to read in full.

Only what the harness decided needs a second look. Prose it passed through, and
formulas the author already wrote correctly, are cut to their opening words.
Sentences with recovered or converted math are shown in plain symbols between ‹
and ›, so a misplaced boundary is visible at a glance. Where the document
disagrees with itself about a symbol, the odd one out is marked.
"""
from __future__ import annotations

from collections import Counter

import re

from .fhm.autofix import iter_math_spans
from .fhm.mathconv import LABELLED
from .fhm.parse import parse_document, unescape_line
from .fhm.syntax import unicode_math
from .repairs import _sentences, atoms
from .survival import glued, missing

PAGE = 24_000       # characters; clients cut longer tool results
TIGHT = 8_000       # for a client whose limits are not known; the tightest common one is 10 KB


def readable(tex: str) -> str:
    if r"\begin" in tex:
        body = re.sub(r"\\(?:begin|end)\s*\{\w+\}(?:\{[^{}]*\})?|\\hline|\\rule(?:\[[^\]]*\])?(?:\{[^{}]*\})+", " ", tex)
        rows = [" | ".join(" ".join(unicode_math(c).split()) for c in row.split("&")) for row in body.split(r"\\") if row.strip()]
        return "table: " + " / ".join(rows)
    return " ".join(unicode_math(tex).split())


def symbols(text: str) -> set[str]:
    """Names this document itself treats as math: those it sets alone in a formula more than once."""
    alone = Counter(tex.strip() for _, end, tex in iter_math_spans(text) if end is not None)
    return {readable(tex) for tex, count in alone.items() if count > 1 and re.fullmatch(r"\\?[a-zA-Z]+(?:_\{?\w+\}?)?", tex)
            and (len(tex) == 1 and tex.islower() and tex != "a" or tex.startswith("\\") or "_" in tex)}


def _plain(prose: str) -> str:
    """Emphasis, links and escapes as a reader sees them, not as they are written."""
    prose = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", prose)
    return re.sub(r"\\([*_=\[\]$<>\\])|\*{1,3}|__|==", lambda m: m[1] or "", prose)


def _mark(prose: str, names: set[str]) -> str:
    prose = _plain(prose)

    def odd(m):
        before = prose[:m.start()].split()
        return m[0] if m[0] not in names or before and before[-1].lower() in LABELLED else f"⟨?{m[0]}⟩"
    return re.sub(r"(?<![\w'’*_\[(/.-])[^\W\d]\w{0,3}(?![\w'’*\])/-])", odd, prose)


def _as_read(raw: str) -> str:
    out, pos = [], 0
    for start, end, tex in iter_math_spans(raw):
        if end is None:
            break
        out += [_plain(raw[pos:start]), "‹" + readable(tex) + "›"]
        pos = end
    return " ".join("".join([*out, _plain(raw[pos:])]).split())


class Author:
    """What the source already said in well-formed math, so reading it again would only recheck the author."""

    def __init__(self, source: str):
        self.formulas = {tuple(atoms(tex)) for _, end, tex in iter_math_spans(source) if end is not None}
        self.cache: dict[str, bool] = {}

    def wrote(self, tex: str) -> bool:
        if tex not in self.cache:
            # A lone number, quantity or symbol leaves nothing to judge either.
            self.cache[tex] = len(tex) < 3 or not re.search(r"[A-Za-z=<>]", re.sub(r"\\(?:qty|unit|text)(?:\{[^{}]*\})+|\\[A-Za-z]+", "", tex)) or tuple(atoms(tex)) in self.formulas
        return self.cache[tex]


def _line(raw: str, names: set[str], author: Author) -> str:
    shown, skipped = [], False
    for a, b in _sentences(raw):
        part = raw[a:b]
        out, pos, decided = [], 0, False
        for start, end, tex in iter_math_spans(part):
            if end is None:
                break
            out += [_mark(part[pos:start], names), "‹" + readable(tex) + "›"]
            pos = end
            decided = decided or not author.wrote(tex)
        out.append(_mark(part[pos:], names))
        text = "".join(out)
        if decided or "⟨?" in text:
            shown.append(("… " if skipped else "") + text)
            skipped = False
        else:
            skipped = True
    return " ".join(shown) + (" …" if skipped and shown else "")


def view(text: str, source: str = "") -> list[tuple[int, str]]:
    """(draft line number, readable text) for every line worth reading."""
    lines = text.split("\n")
    body = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), 0) + 1
    names, author, seen, out, code = symbols(text), Author(source), set(), [], False
    for number, raw in enumerate(lines[body:], body + 1):
        if raw.startswith("```"):
            code = not code
        if not raw.strip() or raw.strip() in {":::", "topic:", "content:", "stem:"} or code:
            continue
        if len(raw) > 40 and raw in seen:
            continue        # a stimulus repeated for each of its questions
        seen.add(raw)
        raw = unescape_line(raw)
        shown = _line(raw, set() if raw.startswith("#") else names, author)       # a heading holds no formulas
        if shown:
            out.append((number, shown))
    return out


def losses(name: str, text: str, source: str) -> list[str]:
    """Differences from the source that need a decision, each tied to the draft line it most resembles."""
    lines = text.split("\n")
    words = [set(re.findall(r"[a-z]{3,}", line.lower())) for line in lines]
    out = []
    for sentence in missing(source, text)[:12]:
        wanted = set(re.findall(r"[a-z]{3,}", sentence.lower()))
        best = max(range(len(lines)), key=lambda n: len(wanted & words[n]) - len(words[n]) / 1000)
        out.append(f"{name}:{best + 1} differs from the source, which says: {sentence[:400]}")
    for word in glued(source, text):
        at = next((n for n, line in enumerate(lines, 1) if word in line.replace("*", "")), None)
        if at:
            out.append(f'{name}:{at} two words are joined: "{word}"')
    return out


INFERRED = "Answers you worked out. Read each question once more with its choice, and flag the line if another choice answers it better:"


def chosen(name: str, text: str, inferred: list[str]) -> list[str]:
    """Each question whose answer was worked out, with the choice now marked."""
    out = []
    for block in parse_document(text).blocks:
        if block["t"] == "question" and block["choices"]:
            stem = " ".join(v for _, v in block["stem"]).strip()
            picked = next((c["text"] for c in block["choices"] if c["correct"]), "")
            if picked and any(i.endswith(stem[-120:]) for i in inferred):
                out.append(f"{name}:{block['line']} {stem[-300:]} -> {picked}")
    return out


def pages(documents: list[tuple], limit: int = PAGE) -> list[str]:
    """Pack (number, title, draft text, source text) of finished documents into pages that fit one tool result."""
    from .recheck import sheet
    out, page = [], ""
    for name, title, text, source, *more in documents:
        found = losses(name, text, source)
        worked_out = chosen(name, text, more[0]) if more and more[0] else []
        page += "\n" if page else ""
        for line in [f"== {name} {title}", *([INFERRED, *worked_out] if worked_out else []), *(["Compare these first:", *found] if found else []), *sheet(name, text, source),
                     "Sentences:", *(f"{name}:{number} {shown}" for number, shown in view(text, source))]:
            if len(page) + len(line) + 1 > limit:
                out.append(page)
                page = f"== {name} {title} (continued)\n"
            page += line + "\n"
    return out + [page] if page else out
