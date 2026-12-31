"""What the source's own structure says, read once for every later step.

Word keeps list numbers, heading styles and line breaks apart from the text. The numbers are
counted here the way Word counts them, and paragraphs that hold two different things, a
heading with its first sentence or a credit with the text after it, become two records.
"""
from __future__ import annotations

import re
from dataclasses import replace

LINK = re.compile(r"https?://[^\s<>]+?(?=[).,;]*(?:\s|$))")
ONLY_LINK = re.compile(r"^\W*(?:(?:image |photo |picture |figure )?(?:credits?|source|courtesy|from|via|link)\b(?: (?:to|of|from|by))?\W*)?https?://\S+\W*$", re.I)
ROMAN = ("I", "II", "III", "IV", "V", "VI")


def _letter(n: int) -> str:
    return chr(64 + n) if n <= 26 else str(n)


def _roman(n: int) -> str:
    out = ""
    for value, sign in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out, n = out + sign, n - value
    return out


def label(glyph: str, n: int) -> str:
    """What the list prints before its n-th item."""
    shown = _roman(n) if "Roman" in glyph else _letter(n) if "Letter" in glyph else str(n)
    return (shown.lower() if glyph.startswith("lower") else shown) + "."


def number(records: list) -> None:
    """Count every list as Word does: a number goes on wherever its list goes on, and a deeper level starts again under each item."""
    counts: dict = {}
    seen = None
    for rec in records:
        if not rec.bullet or rec.kind not in {"para", "heading"} or rec.node is seen:
            continue
        seen = rec.node
        definition = (rec.node or {}).get("listDefinition") or {}
        key, level = rec.bullet.get("listId"), rec.bullet.get("nestingLevel") or 0
        path = counts.setdefault(key, {})
        for deeper in [k for k in path if k > level]:
            del path[deeper]
        path[level] = path.get(level, (definition.get("startNumber") or 1) - 1) + 1
        rec.glyph = definition.get("glyphType") or ""
        rec.order = path[level]
        rec.mark = label(rec.glyph, rec.order) if rec.ordered else ""


def _lines(groups) -> list:
    from .arrange import _split
    from .predraft import _plain
    return [p for p in ([g for g in part if g.text] for part in _split(groups, "\n")) if _plain(p)]


def _says(text: str) -> bool:
    """A whole sentence rather than a name."""
    return len(text.split()) > 12 or bool(re.search(r"[.!?]$", text.strip()))


def _parts(rec, groups_of: list) -> list:
    """One record per piece; only the first keeps the list mark and the heading style."""
    from .predraft import Record, _plain
    out = []
    for k, groups in enumerate(groups_of):
        out.append(replace(rec, groups=groups, plain=_plain(groups)) if not k else Record("para", rec.node, groups, _plain(groups), "NORMAL_TEXT"))
    return out


def headings(records: list) -> list:
    """A heading is a name. The sentence typed under it in the same paragraph is text, and what stands in line with a heading is one too."""
    from .predraft import _plain
    named = lambda text: bool(re.search(r":$", text)) and len(text.split()) <= 8
    split, out = [], []
    for rec in records:
        parts = _lines(rec.groups) if rec.kind == "heading" else []
        if len(parts) < 2 or not any(_says(_plain(p)) for p in parts):
            split.append([rec])
        elif _says(_plain(parts[0])):
            split.append([replace(p, kind="para", style="NORMAL_TEXT") for p in _parts(rec, parts)])
        else:
            split.append(_parts(rec, [parts[0], [g for n, p in enumerate(parts[1:]) for g in ([type(p[0])(" ")] if n else []) + p]]))
    # Lists whose items open with a name on its own line, or are nothing but a name, follow the one the author styled.
    styled = {(r[0].bullet.get("listId"), r[0].bullet.get("nestingLevel") or 0): r[0] for r in split if r[0].kind == "heading" and r[0].bullet}
    patterned = next((r[0] for r in split if len(r) == 2 and r[0].kind == "heading" and r[0].bullet and named(r[0].plain)), None)
    plain_styles = {r[0].style for r in split if r[0].kind == "heading" and not r[0].bullet}

    def under(model) -> str:
        """A list of headings stands below the heading over it."""
        depth = int(re.sub(r"\D", "", model.style) or 1) + (model.bullet.get("nestingLevel") or 0)
        return f"HEADING_{depth + (model.style in plain_styles)}"
    for group in split:
        rec = group[0]
        if rec.kind == "heading" and rec.bullet and styled:
            group = [replace(rec, bullet=None, ordered=False, style=under(rec)), *group[1:]]
        elif rec.kind == "para" and rec.bullet and styled:
            parts, own = _lines(rec.groups), styled.get((rec.bullet.get("listId"), rec.bullet.get("nestingLevel") or 0))
            bold = all(g.bold for g in rec.groups if g.text.strip())
            model = own if own and len(parts) == 1 and bold and not _says(rec.plain) else patterned if patterned and len(parts) == 2 and named(_plain(parts[0])) else None
            if model:
                head, *rest = _parts(rec, parts)
                group = [replace(head, kind="heading", style=under(model), bullet=None, ordered=False), *rest]
        out += group
    return out


def _is_credit(text: str) -> bool:
    from .predraft import IMAGE_CREDIT_RE, SOURCE_RE
    return len(text.split()) <= 14 and bool(ONLY_LINK.match(text) or IMAGE_CREDIT_RE.match(text) or SOURCE_RE.match(text))


def credits(records: list) -> list:
    """The credit of a picture, typed in one paragraph with the text that follows it, stands by itself."""
    from .predraft import _plain
    out, above = [], None
    for rec in records:
        if rec.kind == "para" and above is not None and above.kind == "image":
            parts = _lines(rec.groups)
            if len(parts) > 1 and _is_credit(_plain(parts[0])):
                credit = replace(rec, groups=parts[0], plain=_plain(parts[0]), bullet=None, ordered=False)
                rest = [g for n, p in enumerate(parts[1:]) for g in ([type(p[0])("\n")] if n else []) + p]
                out += [credit, replace(rec, groups=rest, plain=_plain(rest))]
                above = out[-1]
                continue
        out.append(rec)
        if rec.kind != "blank":
            above = rec
    return out


def caption(text: str, shown: str) -> str:
    """A credit with its address behind words: visitors see where a picture is from, not a web address."""
    if ONLY_LINK.match(text):
        url = LINK.search(text)
        return f"[Image Source]({_safe(url[0])})" if url else shown
    return hide_links(shown)


def _safe(url: str) -> str:
    return url.replace("(", "%28").replace(")", "%29")


SHOWN_LINK = re.compile(r"\[(https?://[^\]]*)\]\((https?://[^)\s]+)\)|(?<![(\[/\w])(https?://[^\s<>\])]+)")


def hide_links(line: str) -> str:
    """Web addresses that would show on the page become the word "link"."""
    def named(m):
        url = m[2] or m[3]
        tail = "" if m[2] else re.search(r"[.,;:]*$", url)[0]
        return f"[link]({_safe(url[:len(url) - len(tail)] if tail else url)}){tail}"
    return SHOWN_LINK.sub(named, line)


def statements(stem: list, choices: list) -> None:
    """Choices such as "II > I" speak of statements I, II, III; the list of statements shows those names."""
    said = {w for c in choices for w in re.findall(r"\b[IVX]+\b", c.plain)}
    if len(said) < 2 or not said <= set(ROMAN):
        return
    size = max(ROMAN.index(w) for w in said) + 1
    items = [r for r in stem[1:] if r.kind == "para"]
    if len(items) == size and not any(re.match(r"\(?[IVX]+[.):]", r.plain) for r in items):
        for sign, rec in zip(ROMAN, items):
            rec.groups = [type(rec.groups[0])(sign + ". ")] + rec.groups
            rec.plain, rec.bullet, rec.ordered = f"{sign}. {rec.plain}", None, False


def settle(records: list) -> list:
    number(records)
    return credits(headings(records))
