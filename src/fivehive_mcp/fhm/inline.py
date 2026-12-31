"""Inline FHM <-> website HTML.

Inline FHM marks: **bold**, *italic*, __underline__, ==highlight==,
[text](https://url), math $@...$. Everything else is literal text. A
backslash before one of ``\\ * _ = [ ] $ <`` makes that character literal.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

MATH_RE = re.compile(r"\$@[^$]+\$")
ESCAPABLE = set("\\*_=[]$<")
PASSTHROUGH_TAGS = ("<sup>", "</sup>", "<sub>", "</sub>")
MARKS = (("**", "b"), ("__", "u"), ("==", "mark"), ("*", "i"))
SAFE_URL_RE = re.compile(r"https?://[^\s()<>\"']+(?:\([^\s()<>\"']*\)[^\s()<>\"']*)*", re.I)


# ---------------------------------------------------------------- parsing

def parse_inline(text: str) -> list:
    nodes, _ = _parse_seq(text, 0, None)
    return _merge_text(nodes)


def _parse_seq(s: str, i: int, closer: str | None):
    nodes: list = []
    n = len(s)
    while i < n:
        if closer and s.startswith(closer, i):
            return nodes, i
        c = s[i]
        if c == "\\" and i + 1 < n and s[i + 1] in ESCAPABLE:
            if s[i + 1] == "$" and s.startswith("@", i + 2):
                nodes.append(("text", "$@"))
                i += 3
            else:
                nodes.append(("text", s[i + 1]))
                i += 2
            continue
        if s.startswith("$@", i):
            end = s.find("$", i + 2)
            if end > i + 2:
                nodes.append(("math", s[i:end + 1]))
                i = end + 1
                continue
            nodes.append(("text", s[i:]))
            return nodes, n if closer is None else -1
        if c == "<":
            tag = next((t for t in PASSTHROUGH_TAGS if s.startswith(t, i)), None)
            if tag:
                nodes.append(("tag", tag))
                i += len(tag)
                continue
        if c == "[":
            link = _try_link(s, i)
            if link:
                node, i = link
                nodes.append(node)
                continue
        mark = next(((d, name) for d, name in MARKS if s.startswith(d, i)), None)
        if mark:
            delim, name = mark
            inner_start = i + len(delim)
            if inner_start < n and not s[inner_start].isspace():
                inner, j = _parse_seq(s, inner_start, delim)
                if j > inner_start and j != -1 and j < n and not s[j - 1].isspace():
                    nodes.append((name, _merge_text(inner)))
                    i = j + len(delim)
                    continue
            nodes.append(("text", delim))
            i += len(delim)
            continue
        if c == "\n":
            nodes.append(("br",))
            i += 1
            continue
        j = i + 1
        while j < n and s[j] not in "\\$<[*_=\n" and not (closer and s.startswith(closer, j)):
            j += 1
        nodes.append(("text", s[i:j]))
        i = j
    if closer is not None:
        return nodes, -1
    return nodes, i


def _try_link(s: str, i: int):
    inner, j = _parse_seq(s, i + 1, "](")
    if j == -1 or j <= i + 1:
        return None
    url_start = j + 2
    depth = 0
    k = url_start
    while k < len(s):
        ch = s[k]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif ch.isspace():
            return None
        k += 1
    if k >= len(s):
        return None
    url = s[url_start:k]
    if not SAFE_URL_RE.fullmatch(url):
        return None
    return ("a", url, _merge_text(inner)), k + 1


def _merge_text(nodes: list) -> list:
    merged: list = []
    for node in nodes:
        if node[0] == "text" and merged and merged[-1][0] == "text":
            merged[-1] = ("text", merged[-1][1] + node[1])
        elif node[0] != "text" or node[1]:
            merged.append(node)
    return merged


# ---------------------------------------------------------------- output

def _esc(value: str) -> str:
    return html.escape(value, quote=False)


def _around_math(inner: str, opening: str, closing: str) -> str:
    """The website cleans the text between formulas piece by piece, so a tag must open and close within one piece."""
    parts = re.split(r"(\$@[^$]+\$)", inner)
    return "".join(part if index % 2 or not part.strip() else opening + part + closing for index, part in enumerate(parts))


def nodes_to_html(nodes: list, mode: str = "block") -> str:
    """mode: block (article prose), question (question rich text), plain (table cells)."""
    out = []
    for node in nodes:
        kind = node[0]
        if kind == "text":
            out.append(node[1] if mode == "plain" else _esc(node[1]))
        elif kind == "math":
            out.append(node[1] if mode == "plain" else _esc(node[1]))
        elif kind == "br":
            out.append("<br>" if mode == "block" else "\n")
        elif kind == "tag":
            out.append("" if mode == "plain" else node[1])
        elif kind == "a":
            inner = nodes_to_html(node[2], mode)
            if mode == "block":
                out.append(f'<a href="{html.escape(node[1], quote=True)}">{inner}</a>')
            else:
                out.append(inner)
        else:
            inner = nodes_to_html(node[1], mode)
            out.append(inner if mode == "plain" else _around_math(inner, f"<{kind}>", f"</{kind}>"))
    return "".join(out)


def to_html(text: str, mode: str = "block") -> str:
    return nodes_to_html(parse_inline(text), mode)


def plain_text(text: str, keep_math: bool = True) -> str:
    """Visible text of inline FHM: marks removed, math kept (with delimiters)."""
    def walk(nodes):
        parts = []
        for node in nodes:
            if node[0] == "text":
                parts.append(node[1])
            elif node[0] == "math":
                parts.append(node[1] if keep_math else node[1][2:-1])
            elif node[0] == "br":
                parts.append("\n")
            elif node[0] == "tag":
                continue
            elif node[0] == "a":
                parts.append(walk(node[2]))
            else:
                parts.append(walk(node[1]))
        return "".join(parts)
    return walk(parse_inline(text))


def links(text: str) -> list[str]:
    found = []
    def walk(nodes):
        for node in nodes:
            if node[0] == "a":
                found.append(node[1])
                walk(node[2])
            elif node[0] in {"b", "i", "u", "mark"}:
                walk(node[1])
    walk(parse_inline(text))
    return found


def caption_segments(text: str) -> list[dict]:
    """Inline FHM caption -> website richCaption segments."""
    segments: list[dict] = []
    def walk(nodes, marks):
        for node in nodes:
            if node[0] in {"text", "math"}:
                segments.append({"text": node[1], "marks": [dict(m) for m in marks]})
            elif node[0] == "br":
                segments.append({"text": " ", "marks": [dict(m) for m in marks]})
            elif node[0] == "a":
                walk(node[2], marks + [{"type": "link", "href": node[1]}])
            elif node[0] in {"b", "i", "u", "mark"}:
                kind = {"b": "bold", "i": "italic", "u": "underline", "mark": "highlight"}[node[0]]
                walk(node[1], [{"type": kind}] + marks)
    walk(parse_inline(text), [])
    merged: list[dict] = []
    for segment in segments:
        if merged and merged[-1]["marks"] == segment["marks"]:
            merged[-1]["text"] += segment["text"]
        else:
            merged.append(segment)
    return merged


def segments_to_fhm(segments: list) -> str:
    out = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        text = escape_with_math(str(segment.get("text", "")))
        marks = segment.get("marks") or []
        kinds = {m.get("type") for m in marks if isinstance(m, dict)}
        if "bold" in kinds:
            text = f"**{text}**"
        if "italic" in kinds:
            text = f"*{text}*"
        if "underline" in kinds:
            text = f"__{text}__"
        if "highlight" in kinds:
            text = f"=={text}=="
        link = next((m for m in marks if isinstance(m, dict) and m.get("type") == "link"), None)
        if link and SAFE_URL_RE.fullmatch(str(link.get("href", ""))):
            text = f"[{text}]({link['href']})"
        out.append(text)
    return "".join(out)


# ---------------------------------------------------------------- escaping

def escape_text(value: str) -> str:
    """Escape literal text (no math) so FHM parses it back unchanged."""
    out = []
    i = 0
    n = len(value)
    while i < n:
        c = value[i]
        if c in "\\*[":
            out.append("\\" + c)
        elif c in "_=" and ((i + 1 < n and value[i + 1] == c) or (i > 0 and value[i - 1] == c)):
            out.append("\\" + c)
        elif c == "$" and value.startswith("$@", i):
            out.append("\\$")
        elif c == "<" and any(value.startswith(t, i) for t in PASSTHROUGH_TAGS):
            out.append("\\<")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def escape_with_math(value: str) -> str:
    """Escape text but keep complete $@...$ spans as math."""
    out = []
    last = 0
    for match in MATH_RE.finditer(value):
        out.append(escape_text(value[last:match.start()]))
        out.append(match.group(0))
        last = match.end()
    out.append(escape_text(value[last:]))
    return "".join(out)


# ---------------------------------------------------------------- HTML -> FHM

class _HtmlToFhm(HTMLParser):
    MARK_FOR = {"b": "**", "strong": "**", "i": "*", "em": "*", "u": "__", "mark": "=="}

    def __init__(self, mode: str):
        super().__init__(convert_charrefs=True)
        self.mode = mode
        self.out: list[str] = []
        self.stack: list[tuple[str, str | None]] = []
        self.text: list[str] = []
        # True only until the first text flush after an opening mark or link.
        self.expect_body = False

    def _flush(self):
        if self.text:
            text = "".join(self.text)
            self.text = []
            if self.expect_body and self.out:
                stripped = text.lstrip()
                if stripped != text:
                    self.out.insert(len(self.out) - 1, text[:len(text) - len(stripped)])
                    text = stripped
            self.out.append(escape_with_math(text))
        self.expect_body = False

    def _close_mark(self, closer: str):
        trailing = ""
        if self.out and self.out[-1] and self.out[-1][-1:].isspace() and self.out[-1] != "\n":
            piece = self.out[-1]
            stripped = piece.rstrip()
            trailing = piece[len(stripped):]
            self.out[-1] = stripped
        self.out.append(closer)
        if trailing:
            self.out.append(trailing)

    def handle_starttag(self, tag, attrs):
        if tag in self.MARK_FOR:
            self._flush()
            self.out.append(self.MARK_FOR[tag])
            self.stack.append((tag, self.MARK_FOR[tag]))
            self.expect_body = True
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self._flush()
            if SAFE_URL_RE.fullmatch(href):
                self.out.append("[")
                self.stack.append(("a", href))
                self.expect_body = True
            else:
                self.stack.append(("a", None))
        elif tag == "br":
            self._flush()
            self.out.append("\n")
        elif tag in {"sup", "sub"}:
            self._flush()
            self.out.append(f"<{tag}>")
            self.stack.append((tag, None))
        elif tag in {"div", "p", "li"}:
            self._flush()
            if self.out and not "".join(self.out).endswith("\n"):
                self.out.append("\n")
            self.stack.append((tag, None))
        else:
            self.stack.append((tag, None))

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self._flush()
            self.out.append("\n")

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                break
        else:
            if tag in {"sup", "sub"}:
                self._flush()
                self.out.append(f"</{tag}>")
            return
        while len(self.stack) > index:
            name, extra = self.stack.pop()
            self._flush()
            if name in self.MARK_FOR:
                self._close_mark(self.MARK_FOR[name])
            elif name == "a" and extra:
                self._close_mark(f"]({extra})")
            elif name in {"sup", "sub"}:
                self.out.append(f"</{name}>")

    def handle_data(self, data):
        self.text.append(data)

    def result(self) -> str:
        self._flush()
        while self.stack:
            self.handle_endtag(self.stack[-1][0])
        return "".join(self.out)


def html_to_fhm(value: str, mode: str = "block") -> str:
    if not isinstance(value, str):
        return ""
    if mode == "plain":
        return escape_with_math(html.unescape(value))
    tables=[]
    def table_markdown(match):
        class Table(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=False);self.rows=[];self.row=[];self.cell=None;self.heading=False
            def handle_starttag(self,tag,attrs):
                if tag=='tr':self.row=[]
                elif tag in {'td','th'}:self.cell=[];self.heading |= tag=='th'
                elif self.cell is not None:self.cell.append(self.get_starttag_text())
            def handle_endtag(self,tag):
                if tag in {'td','th'} and self.cell is not None:
                    self.row.append(html_to_fhm(''.join(self.cell),'question').replace('\n','<br>').replace('|',r'\|'));self.cell=None
                elif tag=='tr':self.rows.append(self.row)
                elif self.cell is not None:self.cell.append('</'+tag+'>')
            def handle_data(self,data):
                if self.cell is not None:self.cell.append(data)
            def handle_entityref(self,name):self.handle_data('&'+name+';')
            def handle_charref(self,name):self.handle_data('&#'+name+';')
        parser=Table();parser.feed(match[0]);parser.close()
        rows=['| '+' | '.join(row)+' |' for row in parser.rows]
        if parser.heading and rows:rows.insert(1,'| '+' | '.join('---' for _ in parser.rows[0])+' |')
        token=f'FHTABLEPLACEHOLDER{len(tables)}END';tables.append('\n'.join(rows));return token
    value=re.sub(r'<table\b[^>]*>[\s\S]*?</table>',table_markdown,value,flags=re.I)
    if mode == "question":
        # Question rich text keeps real newlines; protect them from the HTML parser.
        value = value.replace("\r\n", "\n")
    parser = _HtmlToFhm(mode)
    parser.feed(value)
    parser.close()
    text = parser.result()
    text=re.sub(r"\*\*\*\*|____|====", "", text)
    for i,table in enumerate(tables):text=text.replace(f'FHTABLEPLACEHOLDER{i}END',table)
    return text
