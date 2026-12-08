"""FiveHive JSON -> FHM text (readback, scoring, editing existing content)."""

from __future__ import annotations

import re

from . import inline
from .parse import escape_line, _math_open

PLACEHOLDER_RE = re.compile(r"\[image:([A-Za-z0-9_.:-]+)\]")


def _escape_text_block(text: str) -> str:
    """Escape each line of multi-line text, skipping lines inside an open math span."""
    out = []
    buffer = ""
    for line in text.split("\n"):
        if _math_open(buffer):
            out.append(line)
        else:
            out.append(escape_line(line))
        buffer = (buffer + "\n" + line) if buffer else line
    return "\n".join(out)


def _paragraph(text_html: str) -> str:
    text = inline.html_to_fhm(text_html)
    text = re.sub(r"\n+$", "", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return _escape_text_block(text.strip(" "))


def _question_text(buffer, image_number) -> list[str]:
    if not isinstance(buffer, dict):
        return []
    value = buffer.get("value", "") or ""
    files = {f.get("key"): f for f in buffer.get("files", []) if isinstance(f, dict)}
    out_lines: list[str] = []
    pieces = PLACEHOLDER_RE.split(value)
    text_acc = ""
    for index, piece in enumerate(pieces):
        if index % 2 == 0:
            converted = inline.html_to_fhm(piece, "question")
            if index and converted and not converted.startswith("\n"):
                converted = "\n" + converted.lstrip(" ")
            text_acc += converted
        else:
            file = files.get(piece, {})
            number = image_number(file.get("url", "")) if image_number else None
            if number is None:
                match = re.match(r"image-(\d+)$", piece)
                number = int(match.group(1)) if match else None
            marker = f"[image {number}]" if number is not None else "[image ?]"
            text_acc = text_acc.rstrip(" ")
            if text_acc and not text_acc.endswith("\n"):
                text_acc += "\n"
            text_acc += marker
    text = text_acc.rstrip("\n")
    lines = []
    buffer_text = ""
    for line in text.split("\n"):
        if re.fullmatch(r"\[image (\d+|\?)\]", line):
            lines.append(line)
        elif _math_open(buffer_text):
            lines.append(line)
        else:
            lines.append(escape_line(line))
        buffer_text = buffer_text + "\n" + line if buffer_text else line
    return lines if text else []


def _answer_positions(question) -> set[int]:
    options = question.get("options", []) or []
    positions = set()
    for answer in question.get("answers", []) or []:
        text = str(answer)
        if text.isdigit() and 1 <= int(text) <= len(options):
            positions.add(int(text))
        else:
            for index, option in enumerate(options):
                if str(option.get("id")) == text:
                    positions.add(index + 1)
    return positions


def render_question(question: dict, image_number=None) -> str:
    kind = {"mcq": "mcq", "multi-answer": "multi", "frq": "frq"}.get(question.get("type"), "mcq")
    out = [f"::: question {kind}"]
    topic = (question.get("topic") or "").strip()
    out.append(f"topic: {topic}")
    content = _question_text(question.get("content"), image_number)
    if content:
        out.append("content:")
        out.extend(content)
        out.append("stem:")
    out.extend(_question_text(question.get("question"), image_number))
    if kind != "frq":
        correct = _answer_positions(question)
        for index, option in enumerate(question.get("options", []) or []):
            lines = _question_text(option.get("value"), image_number) or [""]
            mark = "x" if index + 1 in correct else " "
            out.append(f"- [{mark}] {lines[0]}".rstrip())
            out.extend("  " + line for line in lines[1:])
    explanation = _question_text(question.get("explanation"), image_number)
    if explanation:
        out.append("explanation:")
        out.extend(explanation)
    out.append(":::")
    return "\n".join(out)


def _list(items, level=0, ordered=False, start=1) -> list[str]:
    out = []
    for index, item in enumerate(items or []):
        if isinstance(item, str):
            content, children = item, []
        else:
            content, children = item.get("content", ""), item.get("items", [])
        text = inline.html_to_fhm(content).strip()
        marker = f"{start + index}." if ordered else "-"
        lines = text.split("\n") if text else [""]
        indent = "   " * level
        out.append(f"{indent}{marker} {lines[0]}".rstrip())
        out.extend(f"{indent}   {line}" for line in lines[1:])
        out.extend(_list(children, level + 1, ordered, 1))
    return out


def _cell(value) -> str:
    text = inline.html_to_fhm(str(value or ""), "plain")
    out, in_math, i = [], False, 0
    while i < len(text):
        if not in_math and text.startswith("$@", i):
            in_math = True
            out.append("$@")
            i += 2
            continue
        ch = text[i]
        if in_math and ch == "$":
            in_math = False
        if not in_math and ch == "|":
            out.append("\\|")
        elif ch == "\n":
            out.append("<br>")
        else:
            out.append(ch)
        i += 1
    return "".join(out).strip()


def render_block(block: dict, image_number=None) -> str:
    t = block.get("type")
    data = block.get("data", {}) or {}
    if t == "header":
        text = inline.html_to_fhm(data.get("text", "")).replace("\n", " ").strip()
        return "#" * max(1, min(3, int(data.get("level", 1) or 1))) + " " + text
    if t == "paragraph":
        return _paragraph(data.get("text", ""))
    if t == "list":
        style = data.get("style", "unordered")
        start = (data.get("meta") or {}).get("start", 1) if style == "ordered" else 1
        return "\n".join(_list(data.get("items", []), 0, style == "ordered", int(start or 1)))
    if t == "table":
        rows = data.get("content", []) or []
        if not rows:
            return ""
        lines = ["| " + " | ".join(_cell(c) for c in rows[0]) + " |"]
        if data.get("withHeadings"):
            lines.append("|" + "|".join("---" for _ in rows[0]) + "|")
        lines.extend("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows[1:])
        return "\n".join(lines)
    if t == "image":
        url = (data.get("file") or {}).get("url") or data.get("url") or ""
        number = image_number(url) if image_number else None
        out = [f"[image {number if number is not None else '?'}]"]
        rich = data.get("richCaption")
        caption = inline.segments_to_fhm(rich) if isinstance(rich, list) and rich else inline.html_to_fhm(data.get("caption", "") or "")
        caption = caption.replace("\n", " ").strip()
        if caption:
            out.append(f"caption: {caption}")
        alt = (data.get("altText") or "").strip()
        default_alt = inline.plain_text(caption, keep_math=False).strip() if caption else ""
        if alt and alt != default_alt:
            out.append(f"alt: {alt}")
        return "\n".join(out)
    if t == "quote":
        lines = ["> " + line if line else ">" for line in inline.html_to_fhm(data.get("text", "")).strip().split("\n")]
        attribution = inline.html_to_fhm(data.get("caption", "") or "").strip()
        if attribution:
            lines.append("> -- " + attribution)
        return "\n".join(lines)
    if t == "code":
        return "```\n" + (data.get("code", "") or "") + "\n```"
    if t == "embed":
        return "youtube: " + (data.get("source") or data.get("embed") or "")
    if t == "delimiter":
        return "---"
    if t == "alert":
        return f"::: alert {data.get('type', 'info')}\n" + _escape_text_block(inline.html_to_fhm(data.get("message", "")).strip()) + "\n:::"
    if t == "math":
        return "::: math\n" + (data.get("text", "") or "") + "\n:::"
    if t == "questionsAddCard":
        return "\n\n".join(render_question(q, image_number) for q in data.get("questions", []) or [])
    return f"\\::: unsupported block {t}"


def render_front_matter(meta: dict) -> str:
    lines = ["---"]
    for key in ("type", "title", "authors", "topics", "time", "calculator"):
        if meta.get(key) not in (None, ""):
            lines.append(f"{key}: {meta[key]}")
    lines.append("---")
    return "\n".join(lines)


def render_chapter(content: dict, metadata: dict | None = None, image_number=None) -> str:
    metadata = metadata or {}
    meta = {"type": "article", "title": metadata.get("title", ""), "authors": metadata.get("author", ""),
            "topics": ", ".join(metadata.get("topics", []) or [])}
    parts = [render_front_matter(meta)]
    for block in content.get("blocks", []) or []:
        rendered = render_block(block, image_number)
        if rendered != "":
            parts.append(rendered)
    return "\n\n".join(parts) + "\n"


def render_content(content_type: str, content: dict, metadata: dict | None = None, image_number=None) -> str:
    if content_type == "chapter":
        return render_chapter(content, metadata, image_number)
    from .assessments import render_frq_set, render_mcq_set
    if content_type == "test":
        return render_mcq_set(content, metadata or {}, image_number)
    return render_frq_set(content, metadata or {}, image_number)
