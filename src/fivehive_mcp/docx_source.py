"""Build a pipeline snapshot from a local DOCX file.

Google's DOCX download of a multi-tab document contains the current tab only:
one ``word/document.xml``, no tab-boundary elements, and a final section
properties block. ``tab_title`` names that tab. When a file does carry
boundaries — a header whose text is the tab title, a body paragraph whose
entire text is the tab title, or a mid-document section break — ``tab_title``
selects that region.
"""

from __future__ import annotations

import os
import hashlib
import json
import posixpath
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from .docx_images import NS, _xml
from .source_documents import PROPOSED_SHARE

W = NS["w"]
A = NS["a"]
R = NS["r"]
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
MAX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_IMAGE = 50 * 1024 * 1024
MAX_MEMBERS = 4096

_SUB_FROM = "0123456789+-=()aehijklmnoprstuvx"
_SUB_TO = "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"
_SUP_FROM = "0123456789+-=()abcdefghijklmnoprstuvwxyz"
_SUP_TO = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ"
_SUB = str.maketrans(_SUB_FROM, _SUB_TO)
_SUP = str.maketrans(_SUP_FROM, _SUP_TO)

_HIGHLIGHTS = {
    "yellow": (1.0, 1.0, 0.0),
    "green": (0.0, 1.0, 0.0),
    "cyan": (0.0, 1.0, 1.0),
    "magenta": (1.0, 0.0, 1.0),
    "blue": (0.0, 0.0, 1.0),
    "red": (1.0, 0.0, 0.0),
    "darkBlue": (0.0, 0.0, 0.5),
    "darkCyan": (0.0, 0.5, 0.5),
    "darkGreen": (0.0, 0.5, 0.0),
    "darkMagenta": (0.5, 0.0, 0.5),
    "darkRed": (0.5, 0.0, 0.0),
    "darkYellow": (0.5, 0.5, 0.0),
    "darkGray": (0.5, 0.5, 0.5),
    "lightGray": (0.75, 0.75, 0.75),
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
}
_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "emf": "image/x-emf",
    "wmf": "image/x-wmf",
}
_OFF = {"0", "false", "off", "none"}
_HEADER_RE = re.compile(r"header\d+\.xml")


def _local(element) -> str:
    tag = element.tag
    return tag.split("}", 1)[-1] if isinstance(tag, str) else ""


def _attr(element, name: str, ns: str = W):
    if element is None:
        return None
    value = element.get(f"{{{ns}}}{name}")
    return element.get(name) if value is None else value


def _child(element, name: str):
    return element.find(f"w:{name}", NS)


def _rgb(red: float, green: float, blue: float) -> dict:
    return {"color": {"rgbColor": {"red": red, "green": green, "blue": blue}}}


def _rgb_hex(value: str | None) -> dict | None:
    if not value:
        return None
    text = value.strip()
    if text.lower() in {"auto", "none"}:
        return None
    if len(text) == 8 and all(c in "0123456789abcdefABCDEF" for c in text):
        text = text[-6:]
    if len(text) != 6 or any(c not in "0123456789abcdefABCDEF" for c in text):
        return None
    channels = [int(text[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return _rgb(*channels)


def _flag(rpr, name: str) -> bool:
    element = _child(rpr, name)
    if element is None:
        return False
    value = _attr(element, "val")
    return value is None or value.lower() not in _OFF


def _run_style(rpr, link: str | None) -> dict:
    style: dict = {}
    if rpr is not None:
        if _flag(rpr, "b"):
            style["bold"] = True
        if _flag(rpr, "i"):
            style["italic"] = True
        if _flag(rpr, "u"):
            style["underline"] = True
        align = _attr(_child(rpr, "vertAlign"), "val") if _child(rpr, "vertAlign") is not None else None
        if align == "superscript":
            style["baselineOffset"] = "SUPERSCRIPT"
        elif align == "subscript":
            style["baselineOffset"] = "SUBSCRIPT"
        color = _rgb_hex(_attr(_child(rpr, "color"), "val") if _child(rpr, "color") is not None else None)
        if color:
            style["foregroundColor"] = color
        background = _background(rpr)
        if background:
            style["backgroundColor"] = background
        size = _attr(_child(rpr, "sz"), "val") if _child(rpr, "sz") is not None else None
        if size and size.isdigit():
            style["fontSize"] = {"magnitude": int(size) / 2, "unit": "PT"}
    if link:
        style["link"] = {"url": link}
    return style


def _background(rpr) -> dict | None:
    shade = _child(rpr, "shd")
    color = _rgb_hex(_attr(shade, "fill")) if shade is not None else None
    highlight = _attr(_child(rpr, "highlight"), "val") if _child(rpr, "highlight") is not None else None
    if highlight and highlight.lower() not in _OFF:
        channels = _HIGHLIGHTS.get(highlight)
        if channels:
            color = _rgb(*channels)
    return color


def _named_style(style_id: str | None) -> str:
    key = re.sub(r"[\s_-]+", "", style_id or "").lower()
    if key == "title":
        return "TITLE"
    match = re.fullmatch(r"heading([1-6])", key)
    return f"HEADING_{match.group(1)}" if match else "NORMAL_TEXT"


def _paragraph_text(paragraph) -> str:
    return "".join(node.text or "" for node in paragraph.findall(".//w:t", NS))


def _style_id(paragraph) -> str | None:
    style = paragraph.find("w:pPr/w:pStyle", NS)
    return _attr(style, "val") if style is not None else None


def _omml(element) -> str:
    tag = _local(element)
    if tag == "t":
        return element.text or ""
    children = list(element)

    def part(name: str) -> str:
        for child in children:
            if _local(child) == name:
                return _omml(child)
        return ""

    if tag == "sSub":
        return part("e") + part("sub").translate(_SUB)
    if tag == "sSup":
        return part("e") + part("sup").translate(_SUP)
    if tag == "sSubSup":
        return part("e") + part("sub").translate(_SUB) + part("sup").translate(_SUP)
    if tag == "sPre":
        return part("sub").translate(_SUB) + part("sup").translate(_SUP) + part("e")
    if tag == "f":
        return f"({part('num')})/({part('den')})"
    if tag == "rad":
        degree = part("deg")
        body = part("e")
        return f"√[{degree}]({body})" if degree else f"√({body})"
    if tag == "d":
        begin, end = "(", ")"
        for child in children:
            if _local(child) != "dPr":
                continue
            for prop in child:
                if _local(prop) == "begChr" and _attr(prop, "val", MATH):
                    begin = _attr(prop, "val", MATH)
                elif _local(prop) == "endChr" and _attr(prop, "val", MATH):
                    end = _attr(prop, "val", MATH)
        return begin + "".join(_omml(child) for child in children if _local(child) == "e") + end
    if tag == "nary":
        symbol = "∫"
        for child in children:
            if _local(child) != "naryPr":
                continue
            for prop in child:
                if _local(prop) == "chr" and _attr(prop, "val", MATH):
                    symbol = _attr(prop, "val", MATH)
        return symbol + part("sub").translate(_SUB) + part("sup").translate(_SUP) + part("e")
    text = element.text or ""
    for child in children:
        text += _omml(child)
        if child.tail:
            text += child.tail
    return text


def _level(level) -> tuple[str, str, int]:
    fmt, text, start = "bullet", "•", 1
    for child in level:
        name = _local(child)
        if name == "numFmt" and _attr(child, "val"):
            fmt = _attr(child, "val")
        elif name == "lvlText" and _attr(child, "val") is not None:
            text = _attr(child, "val")
        elif name == "start" and (_attr(child, "val") or "").isdigit():
            start = int(_attr(child, "val"))
    return fmt, text, start


def _numbering(root) -> dict:
    abstracts: dict = {}
    for abstract in root:
        if _local(abstract) != "abstractNum":
            continue
        levels = {}
        for level in abstract:
            if _local(level) == "lvl":
                levels[int(_attr(level, "ilvl") or 0)] = _level(level)
        abstracts[_attr(abstract, "abstractNumId")] = levels
    numbers = {}
    for num in root:
        if _local(num) != "num":
            continue
        abstract_id = next((_attr(child, "val") for child in num if _local(child) == "abstractNumId"), None)
        levels = dict(abstracts.get(abstract_id, {}))
        for override in num:
            if _local(override) != "lvlOverride":
                continue
            index = int(_attr(override, "ilvl") or 0)
            level = next((child for child in override if _local(child) == "lvl"), None)
            if level is not None:
                levels[index] = _level(level)
        numbers[_attr(num, "numId")] = levels
    return numbers


def _safe_media(target: str) -> str:
    if not target or "\x00" in target or target.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", target):
        raise ValueError("DOCX image relationship leaves word/media")
    target = target.replace("\\", "/")
    member = posixpath.normpath(posixpath.join("word", target))
    if not member.startswith("word/media/") or member == "word/media" or ".." in member.split("/"):
        raise ValueError("DOCX image relationship leaves word/media")
    return member


def _safe_header(target: str) -> str:
    if not target or "\x00" in target or target.startswith(("/", "\\")) or ":" in target:
        raise ValueError("DOCX header relationship leaves word/")
    target = target.replace("\\", "/")
    if any(part == ".." for part in target.split("/")):
        raise ValueError("DOCX header relationship leaves word/")
    member = posixpath.normpath(posixpath.join("word", target))
    name = posixpath.basename(member)
    if member != f"word/{name}" or not _HEADER_RE.fullmatch(name):
        raise ValueError("DOCX header relationship leaves word/")
    return member


class _Package:
    def __init__(self, archive: zipfile.ZipFile):
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            raise ValueError("DOCX archive has too many members")
        if len({info.filename for info in infos}) != len(infos):
            raise ValueError("DOCX contains duplicate archive members")
        if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED:
            raise ValueError("DOCX uncompressed size exceeds 200 MiB")
        self.archive = archive
        self.used = 0
        self.cache: dict[str, bytes] = {}
        self.rels = self._relationships()
        self.numbering = self._load_numbering()
        self.assets: list[dict] = []
        self.diagnostics: list[dict] = []
        self.image_root: Path | None = None
        self._style_numbering: dict | None = None
        self.proposed: list[str] = []
        self.suggested_page = False     # written in "suggesting" mode, so the proposals are the page

    def read(self, name: str) -> bytes:
        if name in self.cache:
            return self.cache[name]
        info = self.archive.getinfo(name)
        if info.file_size > MAX_UNCOMPRESSED or self.used + info.file_size > MAX_UNCOMPRESSED:
            raise ValueError("DOCX uncompressed size exceeds 200 MiB")
        blob = self.archive.read(name)
        if self.used + len(blob) > MAX_UNCOMPRESSED:
            raise ValueError("DOCX uncompressed size exceeds 200 MiB")
        self.used += len(blob)
        self.cache[name] = blob
        return blob

    def xml(self, name: str):
        return _xml(self.read(name))

    def _relationships(self) -> dict:
        try:
            root = self.xml("word/_rels/document.xml.rels")
        except KeyError:
            return {}
        rels = {}
        for rel in root:
            if _local(rel) != "Relationship" or not rel.get("Id"):
                continue
            rels[rel.get("Id")] = {
                "type": rel.get("Type") or "",
                "target": rel.get("Target") or "",
                "external": rel.get("TargetMode") == "External",
            }
        return rels

    def _load_numbering(self) -> dict:
        try:
            return _numbering(self.xml("word/numbering.xml"))
        except KeyError:
            return {}

    def style_numbering(self) -> dict:
        """List settings that a paragraph inherits from its style, such as Word's "List Number"."""
        if self._style_numbering is None:
            self._style_numbering = {}
            try:
                styles = self.xml("word/styles.xml").findall("w:style", NS)
            except KeyError:
                styles = []
            for style in styles:
                found = style.find("w:pPr/w:numPr", NS)
                if found is not None and found.find("w:numId", NS) is not None:
                    self._style_numbering[_attr(style, "styleId")] = found
        return self._style_numbering

    def hyperlink(self, rel_id: str | None) -> str | None:
        rel = self.rels.get(rel_id or "")
        if not rel or not rel["type"].endswith("/hyperlink"):
            return None
        target = rel["target"].strip()
        if target.lower().startswith(("http://", "https://")):
            return target
        return None

    def note_math(self, node_id: str):
        self.diagnostics.append({
            "code": "DOCX_OMML_MATH",
            "severity": "warning",
            "category": "quality",
            "source": {"nodeId": node_id},
            "message": "OMML math was converted to plain Unicode text.",
        })

    def add_image(self, embed: str | None, linked: str | None, node_id: str) -> dict | None:
        rel_id = embed or linked
        rel = self.rels.get(rel_id or "")
        if rel is None or rel.get("external") or not embed or not rel["type"].endswith("/image"):
            self.diagnostics.append({
                "code": "DOCX_EXTERNAL_IMAGE",
                "severity": "warning",
                "source": {"nodeId": node_id},
                "message": "Skipped an image relationship that is external or unresolved.",
            })
            return None
        member = _safe_media(rel["target"])
        try:
            info = self.archive.getinfo(member)
        except KeyError as exc:
            raise ValueError("DOCX image is missing from word/media") from exc
        if info.file_size > MAX_IMAGE:
            raise ValueError("DOCX image exceeds 50 MiB")
        blob = self.read(member)
        if len(blob) > MAX_IMAGE:
            raise ValueError("DOCX image exceeds 50 MiB")
        digest = hashlib.sha256(blob).hexdigest()
        asset_id = f"docx.{digest[:12]}"
        ext = posixpath.splitext(member)[1].lstrip(".").lower()
        if ext not in _MIME:
            ext = "bin"
        dest = self._image_dest(asset_id, ext)
        if not dest.exists() or dest.read_bytes() != blob:      # another chat may be reading the pictures of this same file
            partial = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
            partial.write_bytes(blob)
            partial.replace(dest)
        asset = {
            "assetId": asset_id,
            "nodeId": node_id,
            "mimeType": _MIME.get(ext, "application/octet-stream"),
            "localPath": str(dest),
            "contentUri": None,
            "sha256": digest,
            "byteSize": len(blob),
            "description": None,
        }
        self.assets.append(asset)
        return {"assetId": asset_id, "kind": "image"}

    def _image_dest(self, asset_id: str, ext: str) -> Path:
        root = self.image_root
        if root is None or "/" in asset_id or "\\" in asset_id or asset_id.startswith("."):
            raise ValueError("Image path escapes image_dir")
        dest = (root / f"{asset_id}.{ext}").resolve()
        if dest.parent != root:
            raise ValueError("Image path escapes image_dir")
        return dest


def _pieces(run):
    pieces = []
    text: list[str] = []

    def flush():
        if text:
            pieces.append(("text", "".join(text)))
            text.clear()

    for element in run.iter():
        if element is run:
            continue
        if element.tag == f"{{{W}}}t" and element.text:
            text.append(element.text)
        elif element.tag == f"{{{W}}}tab":
            text.append("\t")
        elif element.tag == f"{{{W}}}br" and _attr(element, "type") in (None, "textWrapping"):
            text.append("\u000b")
        elif element.tag == f"{{{W}}}cr":
            text.append("\n")
        elif element.tag == f"{{{A}}}blip":
            flush()
            pieces.append(("blip", element.get(f"{{{R}}}embed"), element.get(f"{{{R}}}link")))
    flush()
    return pieces


def _consume_run(run, runs: list, link: str | None, package: _Package, node_id: str):
    style = _run_style(run.find("w:rPr", NS), link)
    for kind, *rest in _pieces(run):
        if kind == "text":
            runs.append({"content": rest[0], "style": dict(style)})
        else:
            image = package.add_image(rest[0], rest[1], node_id)
            if image:
                runs.append(image)


def _walk(parent, runs: list, link: str | None, package: _Package, node_id: str):
    for child in list(parent):
        tag = _local(child)
        if tag == "r":
            _consume_run(child, runs, link, package, node_id)
        elif tag == "hyperlink":
            _walk(child, runs, package.hyperlink(child.get(f"{{{R}}}id")) or link, package, node_id)
        elif tag in {"oMath", "oMathPara"}:
            package.note_math(node_id)
            text = _omml(child)
            if text:
                runs.append({"content": text, "style": {}})
        elif tag == "drawing":
            for element in child.iter():
                if _local(element) == "blip":
                    image = package.add_image(element.get(f"{{{R}}}embed"), element.get(f"{{{R}}}link"), node_id)
                    if image:
                        runs.append(image)
        elif tag == "ins" and not package.suggested_page:      # proposed, not accepted: a comment on the page, not a part of it
            package.proposed += [t for t in [_paragraph_text(child).strip()] if t]
        elif tag in {"ins", "smartTag", "sdt", "sdtContent", "fldSimple"}:
            _walk(child, runs, link, package, node_id)


def _close(runs: list) -> list:
    if not runs:
        return [{"content": "\n", "style": {}}]
    if "content" in runs[-1]:
        runs[-1]["content"] += "\n"
    else:
        runs.append({"content": "\n", "style": {}})
    return runs


def _paragraph_runs(paragraph, package: _Package, node_id: str) -> list:
    runs: list = []
    _walk(paragraph, runs, None, package, node_id)
    return _close(runs)


def _list_info(paragraph, package: _Package, node_id: str):
    numbering = paragraph.find("w:pPr/w:numPr", NS)
    if numbering is None:
        numbering = package.style_numbering().get(_style_id(paragraph) or "")
    if numbering is None:
        return None, None
    num_id = _attr(numbering.find("w:numId", NS), "val") if numbering.find("w:numId", NS) is not None else None
    if not num_id or num_id == "0":
        return None, None
    level_element = numbering.find("w:ilvl", NS)
    level = int(_attr(level_element, "val") or 0) if level_element is not None else 0
    bullet = {"listId": num_id, "nestingLevel": level}
    levels = package.numbering.get(num_id)
    if not levels or level not in levels:
        package.diagnostics.append({
            "code": "SOURCE_LIST_UNRESOLVED",
            "severity": "warning",
            "source": {"nodeId": node_id},
            "message": "List definition is unavailable; do not guess numbering.",
        })
        return bullet, None
    fmt, text, start = levels[level]
    if fmt == "none":
        return None, None
    definition = {"startNumber": start}
    if fmt == "bullet":
        symbol = text or "•"
        definition["glyphSymbol"] = symbol
        definition["glyphFormat"] = symbol
    else:
        definition["glyphType"] = fmt
    return bullet, definition


def _paragraph_node(paragraph, node_id: str, tab_id: str, package: _Package) -> dict:
    bullet, definition = _list_info(paragraph, package, node_id)
    return {
        "nodeId": node_id,
        "tabId": tab_id,
        "kind": "paragraph",
        "style": {"namedStyleType": _named_style(_style_id(paragraph))},
        "bullet": bullet,
        "listDefinition": definition,
        "runs": _paragraph_runs(paragraph, package, node_id),
    }


def _cell_content(paragraphs: list, styles: list[str]) -> list:
    content = []
    for runs, named in zip(paragraphs, styles):
        elements = []
        for run in runs:
            if run.get("kind") == "image":
                elements.append({"inlineObjectElement": {"inlineObjectId": run["assetId"]}})
            elif "content" in run:
                elements.append({"textRun": {"content": run["content"], "textStyle": dict(run.get("style") or {})}})
        content.append({"paragraph": {"elements": elements, "paragraphStyle": {"namedStyleType": named}}})
    return content


def _table_node(table, node_id: str, tab_id: str, package: _Package) -> dict:
    matrix = [[cell for cell in row if _local(cell) == "tc"] for row in table if _local(row) == "tr"]
    skip: set[tuple[int, int]] = set()
    spans: dict[tuple[int, int], int] = {}
    for row_index, row in enumerate(matrix):
        for col_index, cell in enumerate(row):
            merge = cell.find("w:tcPr/w:vMerge", NS)
            if merge is None:
                continue
            kind = (_attr(merge, "val") or "continue").lower()
            if kind != "restart":
                skip.add((row_index, col_index))
                continue
            span = 1
            for below in range(row_index + 1, len(matrix)):
                if col_index >= len(matrix[below]):
                    break
                follow = matrix[below][col_index].find("w:tcPr/w:vMerge", NS)
                if follow is None or (_attr(follow, "val") or "continue").lower() != "continue":
                    break
                span += 1
                skip.add((below, col_index))
            spans[(row_index, col_index)] = span
    rows = []
    for row_index, row in enumerate(matrix):
        cells = []
        for col_index, cell in enumerate(row):
            if (row_index, col_index) in skip:
                continue
            grid = cell.find("w:tcPr/w:gridSpan", NS)
            column_span = int(_attr(grid, "val")) if grid is not None and (_attr(grid, "val") or "").isdigit() else 1
            paragraphs, styles, nested = [], [], False
            for child in cell:
                tag = _local(child)
                if tag == "p":
                    styles.append(_named_style(_style_id(child)))
                    paragraphs.append(_paragraph_runs(child, package, node_id))
                elif tag == "tbl":
                    nested = True
            if nested:
                package.diagnostics.append({
                    "code": "DOCX_NESTED_TABLE",
                    "severity": "warning",
                    "source": {"nodeId": node_id},
                    "message": "Nested table text was not expanded.",
                })
            if not paragraphs:
                styles.append("NORMAL_TEXT")
                paragraphs.append([{"content": "\n", "style": {}}])
            cells.append({
                "content": _cell_content(paragraphs, styles),
                "paragraphs": paragraphs,
                "rowSpan": spans.get((row_index, col_index), 1),
                "columnSpan": column_span,
            })
        rows.append(cells)
    return {"nodeId": node_id, "tabId": tab_id, "kind": "table", "rows": rows}


CHOICE_LABEL = re.compile(r"\(?([A-Ea-e])\s*[.)]")


def _asks(cell) -> bool:
    """Whether a table cell holds a whole question: a line followed by lettered choices."""
    texts = [t for t in (_paragraph_text(p).strip() for p in cell if _local(p) == "p") if t]
    labels = [(m[1].upper() if (m := CHOICE_LABEL.match(t)) else "") for t in texts]
    return any(labels[n + 1:n + 4] == ["A", "B", "C"] and not labels[n] for n in range(len(texts)))


def _unpacked(blocks: list) -> list:
    """Tables that only set questions side by side, as their cells' own paragraphs, pictures and tables."""
    out = []
    for block in blocks:
        cells = [c for row in block if _local(row) == "tr" for c in row if _local(c) == "tc"] if _local(block) == "tbl" else []
        if any(_asks(c) for c in cells):
            for cell in cells:
                out += _unpacked([child for child in _body_children(cell) if _local(child) in {"p", "tbl", "oMath", "oMathPara"}])
        else:
            out.append(block)
    return out


def _nodes(blocks: list, tab_id: str, package: _Package) -> list:
    nodes = []
    for index, block in enumerate(blocks):
        node_id = f"{tab_id}:{index}"
        tag = _local(block)
        if tag == "tbl":
            nodes.append(_table_node(block, node_id, tab_id, package))
        elif tag in {"oMath", "oMathPara"}:
            package.note_math(node_id)
            text = _omml(block)
            nodes.append({
                "nodeId": node_id,
                "tabId": tab_id,
                "kind": "paragraph",
                "style": {"namedStyleType": "NORMAL_TEXT"},
                "bullet": None,
                "listDefinition": None,
                "runs": _close([{"content": text, "style": {}}] if text else []),
            })
        else:
            nodes.append(_paragraph_node(block, node_id, tab_id, package))
    return nodes


def _body_children(body):
    for child in list(body):
        if _local(child) == "sdt":
            content = child.find("w:sdtContent", NS)
            if content is not None:
                yield from _body_children(content)
            continue
        yield child


def _sections(body) -> list[dict]:
    current: list = []
    sections = []

    def close(props):
        nonlocal current
        if current:
            sections.append({"blocks": current, "props": props})
        elif sections and props is not None and sections[-1]["props"] is None:
            sections[-1]["props"] = props
        current = []

    for child in _body_children(body):
        tag = _local(child)
        if tag == "sectPr":
            close(child)
            continue
        if tag not in {"p", "tbl", "oMath", "oMathPara"}:
            continue
        current.append(child)
        if tag == "p":
            props = child.find("w:pPr/w:sectPr", NS)
            if props is not None:
                close(props)
    if current:
        sections.append({"blocks": current, "props": None})
    return sections or [{"blocks": [], "props": None}]


def _header_text(props, package: _Package) -> str | None:
    if props is None:
        return None
    for ref in props.findall("w:headerReference", NS):
        if _attr(ref, "type") not in (None, "default"):
            continue
        rel = package.rels.get(ref.get(f"{{{R}}}id") or "")
        if not rel or rel["external"] or not rel["type"].endswith("/header"):
            continue
        text = _paragraph_text(package.xml(_safe_header(rel["target"]))).strip()
        if text:
            return text
    return None


def _marker_indexes(blocks, title: str) -> list[int]:
    return [i for i, block in enumerate(blocks) if _local(block) == "p" and _paragraph_text(block).strip() == title]


def opening_line(blocks) -> str:
    return next((t for t in (_paragraph_text(b).strip() for b in blocks if _local(b) == "p") if t), "")[:120]


def list_tabs(path) -> list[str]:
    """The opening line of every tab in an exported document."""
    with zipfile.ZipFile(path) as archive:
        body = _Package(archive).xml("word/document.xml").find("w:body", NS)
        return [opening_line(s["blocks"]) for s in _sections(body)] if body is not None else []


def _select(sections: list[dict], tab_title: str | None, package: _Package, stem: str) -> list[tuple[str, list]]:
    described = [{"blocks": section["blocks"], "header": _header_text(section["props"], package)} for section in sections]
    if not tab_title:
        chosen = []
        for index, section in enumerate(described):
            title = section["header"] or (stem if len(described) == 1 else f"Tab {index + 1}")
            chosen.append((title, section["blocks"]))
        return chosen
    for section in described:
        if section["header"] == tab_title:
            return [(tab_title, section["blocks"])]
    # Exported tabs carry no names, so accept the position ("Tab 3") or the tab's opening line.
    wanted = tab_title.strip().casefold()
    for index, section in enumerate(described):
        if len(described) > 1 and wanted == f"tab {index + 1}":
            return [(opening_line(section["blocks"]) or tab_title, section["blocks"])]
    opened = [s for s in described if opening_line(s["blocks"]).casefold() == wanted]
    if len(described) > 1 and len(opened) == 1:
        return [(tab_title, opened[0]["blocks"])]
    for section in described:
        indexes = _marker_indexes(section["blocks"], tab_title)
        if not indexes:
            continue
        start = indexes[0] + 1
        end = indexes[1] if len(indexes) > 1 else len(section["blocks"])
        return [(tab_title, section["blocks"][start:end])]
    if len(described) == 1:
        package.diagnostics.append({
            "code": "DOCX_CURRENT_TAB_ONLY",
            "severity": "info",
            "message": "No tab markers were found. Google Docs exports the current tab only, so the whole file was used.",
        })
        return [(tab_title, described[0]["blocks"])]
    raise ValueError(f"Tab {tab_title!r} was not found in the DOCX")


def _regions(document, package: _Package):
    labels = (
        ("w:footnoteReference", "Footnotes"),
        ("w:endnoteReference", "Endnotes"),
        ("w:commentReference", "Comments"),
        ("w:txbxContent", "Text boxes"),
    )
    for path, label in labels:
        if document.find(f".//{path}", NS) is not None:
            package.diagnostics.append({
                "code": "SEPARATE_SOURCE_REGION",
                "severity": "warning",
                "message": f"{label} are stored separately and were not merged into the body.",
            })


def _document_title(package: _Package, stem: str) -> str:
    try:
        root = package.xml("docProps/core.xml")
    except KeyError:
        return stem
    for element in root.iter():
        if _local(element) == "title" and element.text and element.text.strip():
            return element.text.strip()
    return stem


def _image_root(image_dir) -> Path:
    if image_dir is None:
        root = Path(tempfile.mkdtemp(prefix="fivehive-docx-"))
    else:
        root = Path(image_dir)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError("image_dir is not a directory") from exc
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("image_dir is not a directory")
    return root


def snapshot_from_docx(path: str, tab_title: str | None = None, image_dir: str | Path | None = None) -> dict:
    source = Path(path)
    if source.suffix.lower() != ".docx" or not source.is_file():
        raise ValueError("Expected a .docx file")
    if source.stat().st_size > MAX_UNCOMPRESSED:
        raise ValueError("DOCX uncompressed size exceeds 200 MiB")
    data = source.read_bytes()
    file_hash = hashlib.sha256(data).hexdigest()
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("Expected a .docx file") from exc
    with archive:
        package = _Package(archive)
        package.image_root = _image_root(image_dir)
        try:
            document = package.xml("word/document.xml")
        except KeyError as exc:
            raise ValueError("DOCX is missing word/document.xml") from exc
        body = document.find("w:body", NS)
        if body is None:
            raise ValueError("DOCX is missing a document body")
        chosen = _select(_sections(body), tab_title.strip() if isinstance(tab_title, str) and tab_title.strip() else None, package, source.stem)
        said = lambda path: sum(len(t.text or "") for _, blocks in chosen for block in blocks for t in block.findall(path, NS))
        package.suggested_page = said(".//w:ins//w:t") > PROPOSED_SHARE * said(".//w:t")
        normalized = []
        tabs = []
        for index, (title, blocks) in enumerate(chosen):
            tab_id = f"tab-{index + 1}"
            tabs.append({"tabId": tab_id, "title": title})
            normalized.extend(_nodes(_unpacked(blocks), tab_id, package))
        _regions(document, package)
        title = _document_title(package, source.stem)
        assets = package.assets
        diagnostics = package.diagnostics
        proposed = package.proposed
    digest = hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        "snapshotId": str(uuid4()),
        "snapshotHash": f"sha256:{digest}",
        "documentId": f"docx:{file_hash[:16]}",
        "sourceUrl": None,
        "title": title,
        "extractedAt": datetime.now(timezone.utc).isoformat(),
        "tabs": tabs,
        "normalized": normalized,
        "assets": assets,
        "proposed": proposed,
        "diagnostics": diagnostics,
    }
