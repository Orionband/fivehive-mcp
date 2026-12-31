"""Questions answered in writing, joined to the solutions an author collected further down.

An author who writes "Practice" and later "Solutions" counts both, by typed numbers, by
the numbers of a list, or simply by leaving a blank line between questions. Each way of
counting is tried on both sides. Only when both sides come to the same number are they
joined, one to one and in order; otherwise nothing is touched and the page says so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .source_layout import PRACTICE_HEADING_RE

TYPED = re.compile(r"^(?:(?:Question|Problem|Exercise)\s*#?\s*(\d{1,3})\s*(?:[.):]+|$)|(\d{1,3})(?:\.\)|[.):])(?=\s|\$|$))\s*", re.I)
SPAN = re.compile(r"\bQuestions?\s+\d+\s*(?:[-–—]|to|through|and)\s*\d+", re.I)
SOLVED = re.compile(r"^(?:answers?|solutions?|explanations?)\b(?:\s+(?:key|and|to|for|of)\b.{0,50})?\s*:?$", re.I)
JUDGED = re.compile(r"^\(?[A-J]\)?(?:\s*[.):]|\s+is\b|$)")
CHOICE = re.compile(r"^\(?[A-J][.)]")


@dataclass
class Unit:
    lead: list = field(default_factory=list)        # what is said once for several questions
    body: list = field(default_factory=list)        # indexes of its own records


def _said(rec) -> str:
    return rec.plain.strip()


def _level(rec) -> int:
    return (rec.bullet or {}).get("nestingLevel") or 0


def _typed(records: list, a: int, b: int) -> list[int]:
    """Lines that carry the numbers 1, 2, 3 ... themselves."""
    starts = []
    for k in range(a, b):
        m = TYPED.match(_said(records[k])) if records[k].kind == "para" and not records[k].bullet else None
        if m and int(m[1] or m[2]) == len(starts) + 1:
            starts.append(k)
    return starts


def _listed(records: list, a: int, b: int) -> list[int]:
    """Top items of numbered lists, and "Question 27" standing where an item would."""
    items = [k for k in range(a, b) if records[k].kind == "para" and records[k].ordered and records[k].glyph in {"decimal", ""}]
    top = min((_level(records[k]) for k in items), default=0)
    named = [k for k in range(a, b) if records[k].kind == "para" and not records[k].bullet and re.fullmatch(r"(?:Question|Problem)\s*#?\s*\d+\s*[.):]?", _said(records[k]), re.I)]
    return sorted([k for k in items if _level(records[k]) == top] + named)


def _spaced(records: list, a: int, b: int) -> list[int]:
    """The first line after each blank one."""
    return [k for k in range(a, b) if records[k].kind == "para" and not records[k].bullet and (k == a or records[k - 1].kind in {"blank", "heading"})]


def _units(records: list, starts: list[int], end: int) -> list[Unit]:
    out, lead, edge = [], [], starts[0]
    for k in range(starts[0] - 1, -1, -1):          # "For Questions 1-4, ..." right above the first
        if records[k].kind == "blank":
            continue
        if records[k].kind == "para" and SPAN.search(_said(records[k])):
            lead = [k]
        break
    for start, stop in zip(starts, starts[1:] + [end]):
        unit = Unit(list(lead))
        for k in range(start, stop):
            rec = records[k]
            if rec.kind == "heading":
                lead = []
                edge = k
                break
            if k > start and rec.kind == "para" and not rec.bullet and SPAN.search(_said(rec)):
                lead = [k]
                continue
            if rec.kind != "blank":
                unit.body.append(k)
        out.append(unit)
    return out


def _has_choices(records: list, unit: Unit) -> bool:
    lettered = [k for k in unit.body[1:] if CHOICE.match(_said(records[k])) or records[k].ordered and records[k].glyph.startswith(("upper", "lower"))]
    typed = [k for k in unit.body[1:] if CHOICE.match(_said(records[k]))]
    return len(typed) >= 2 or len(lettered) >= 3


def _region(records: list, header: int) -> tuple[int, bool]:
    """Where the questions of a solutions section begin, and whether a heading says so."""
    for k in range(header - 1, -1, -1):
        if SOLVED.match(_said(records[k])) and records[k].kind in {"para", "heading"}:
            break
        if PRACTICE_HEADING_RE.match(_said(records[k])):
            return k + 1, True
    k = header
    while k and (records[k - 1].kind in {"blank", "image"} or records[k - 1].kind == "para" and records[k - 1].ordered):
        k -= 1
    return k, False


def _closing(records: list, header: int) -> int:
    end = header + 1
    rank = lambda r: int(re.sub(r"\D", "", r.style) or 1)
    while end < len(records):
        if records[end].kind == "heading" and (records[header].kind != "heading" or rank(records[end]) <= rank(records[header])):
            break
        end += 1
    if records[header].kind != "heading":
        # Under a plain label only the list itself is certain to be solutions.
        items = [k for k in range(header + 1, end) if records[k].ordered]
        if items and _spoken(records, header + 1) == items[0]:
            end = items[0]
            while end < len(records) and (records[end].kind in {"blank", "image"} or records[end].ordered):
                end += 1
    return end


def _spoken(records: list, k: int) -> int:
    while k < len(records) and records[k].kind == "blank":
        k += 1
    return k


def find(records: list, taken=frozenset()) -> list[tuple[int, int, list[Unit], list[Unit]]]:
    """(solutions header, end of the solutions, questions, solutions) for each section that counts up."""
    found = []
    for header, rec in enumerate(records):
        if rec.kind not in {"para", "heading"} or rec.bullet or not SOLVED.match(_said(rec)):
            continue
        a, titled = _region(records, header)
        end = _closing(records, header)
        if a >= header or any(k in taken for k in range(a, end)):
            continue
        match = None
        for solve in (_typed, _listed):
            solved = solve(records, header + 1, end)
            if not solved or _spoken(records, header + 1) != solved[0] or len(solved) < (1 if titled else 2):
                continue
            for ask in (_typed, _listed, _spaced) if titled else (_listed,):
                asked = ask(records, a, header)
                if len(asked) == len(solved):
                    match = asked, solved
                    break
            if match:
                break
        if not match:
            continue
        asked, solved = _units(records, match[0], header), _units(records, match[1], end)
        texts = [_said(records[u.body[0]]) for u in solved]
        if any(_has_choices(records, u) for u in asked) or sum(bool(JUDGED.match(TYPED.sub("", t))) for t in texts) * 2 > len(texts):
            continue        # multiple choice; its key is matched elsewhere
        found.append((header, end, asked, solved))
    return found


def _own(records: list, unit: Unit, drop: str = "") -> list:
    """A unit's records without its number, and with the numbers of the lists inside it written out."""
    out, path = [], []
    base = min((_level(records[k]) for k in unit.body[1:] if records[k].ordered), default=0)
    from .predraft import _strip_label
    for n, k in enumerate(unit.body):
        rec = replace(records[k])
        if n == 0:
            rec.bullet, rec.ordered, rec.mark = None, False, ""
            rest = TYPED.sub("", _said(rec))
            if TYPED.match(_said(rec)):
                rec.groups = _strip_label(rec.groups, re.compile(TYPED.pattern + r"(\S)", re.I)) if rest else []
                rec.plain = rest
            if not rest and rec.kind == "para" or drop and _bare(rest) == drop:
                continue        # the number alone, or the question said over again
        elif rec.ordered and rec.glyph in {"decimal", ""}:
            level = max(0, _level(rec) - base)
            path = (path + [0] * (level + 1))[:level + 1]
            path[level] += 1
            rec.mark = ".".join(str(max(1, p)) for p in path) + "."
        out.append(rec)
    return out


def _bare(text: str) -> str:
    return re.sub(r"\\(?:left|right|displaystyle)|\\[dt]?frac|\W", "", text).lower()


def join(records: list, taken=frozenset()) -> tuple[list, int]:
    """The records with every counted-up section replaced by finished questions of kind "written"."""
    from .predraft import Record
    swap, gone, joined = {}, set(), 0
    for header, end, asked, solved in find(records, taken):
        for q, s in zip(asked, solved):
            stem = _own(records, q) or [replace(records[k], bullet=None, ordered=False) for k in q.body]
            why = _own(records, s, _bare(TYPED.sub("", _said(records[q.body[0]]))))
            parsed = {"written": True, "intro": [replace(records[k]) for k in q.lead], "part": None, "prompt": stem, "points": why, "capped": False,
                      "number": 0, "empty_solution": not why}
            swap[q.body[0]] = Record("written", records[q.body[0]].node, parsed=parsed)
            gone |= {*q.lead, *q.body, *s.lead, *s.body}
            joined += 1
        left = [k for k in range(header + 1, end) if k not in gone and records[k].kind != "blank"]
        if not left:
            gone.add(header)
    return [swap.get(k, r) for k, r in enumerate(records) if k in swap or k not in gone], joined
