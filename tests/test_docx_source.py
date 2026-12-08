import hashlib
import struct
import zlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image

from fivehive_mcp.docx_source import snapshot_from_docx
from fivehive_mcp.fhm.predraft import build_predraft

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
NUM = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
HEADER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(buffer, "PNG")
    return buffer.getvalue()


def _run(text, **fmt):
    props = []
    if fmt.get("bold"):
        props.append("<w:b/>")
    if fmt.get("italic"):
        props.append("<w:i/>")
    if fmt.get("underline"):
        props.append('<w:u w:val="single"/>')
    if fmt.get("vert"):
        props.append(f'<w:vertAlign w:val="{fmt["vert"]}"/>')
    if fmt.get("color"):
        props.append(f'<w:color w:val="{fmt["color"]}"/>')
    if fmt.get("highlight"):
        props.append(f'<w:highlight w:val="{fmt["highlight"]}"/>')
    if fmt.get("size"):
        props.append(f'<w:sz w:val="{fmt["size"]}"/>')
    rpr = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _para(inner, style=None, num_id=None, level=0):
    bits = []
    if style:
        bits.append(f'<w:pStyle w:val="{style}"/>')
    if num_id:
        bits.append(f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num_id}"/></w:numPr>')
    props = f"<w:pPr>{''.join(bits)}</w:pPr>" if bits else ""
    return f"<w:p>{props}{inner}</w:p>"


def _document(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}" xmlns:a="{A}" xmlns:r="{R}" xmlns:m="{M}">'
        f"<w:body>{body}<w:sectPr/></w:body></w:document>"
    )


def _rels(items: list[tuple[str, str, str, bool]]) -> str:
    body = []
    for rel_id, rel_type, target, external in items:
        mode = ' TargetMode="External"' if external else ""
        body.append(f'<Relationship Id="{rel_id}" Type="{rel_type}" Target="{target}"{mode}/>')
    return f'<Relationships xmlns="{PKG}">{"".join(body)}</Relationships>'


def _numbering() -> str:
    bullet = """
    <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="●"/></w:lvl>
    <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="○"/></w:lvl>
    """
    decimal = '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>'
    return (
        f'<w:numbering xmlns:w="{W}">'
        f'<w:abstractNum w:abstractNumId="0">{bullet}</w:abstractNum>'
        f'<w:abstractNum w:abstractNumId="1">{decimal}</w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )


def _write(path: Path, document: str, rels: str | None = None, files: dict | None = None) -> Path:
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/_rels/document.xml.rels", rels or f'<Relationships xmlns="{PKG}"/>')
        for name, payload in (files or {}).items():
            archive.writestr(name, payload)
    return path


def _zip_with_sizes(members: list[tuple[str, bytes, int | None]]) -> bytes:
    """Build a zip whose central directory can overstate uncompressed size."""
    local_parts = []
    central_parts = []
    offset = 0
    for name, data, declared in members:
        encoded = name.encode()
        crc = zlib.crc32(data) & 0xFFFFFFFF
        size = len(data) if declared is None else declared
        local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc, len(data), size, len(encoded), 0) + encoded + data
        central = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc, len(data), size, len(encoded), 0, 0, 0, 0, 0, offset) + encoded
        local_parts.append(local)
        central_parts.append(central)
        offset += len(local)
    central = b"".join(central_parts)
    body = b"".join(local_parts)
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(members), len(members), len(central), len(body), 0)
    return body + central + end


def _rich(tmp_path: Path) -> tuple[Path, bytes, Path]:
    png = _png()
    image = f'<w:p><w:r><w:drawing><a:blip r:embed="rImg"/></w:drawing></w:r></w:p>'
    external = f'<w:p><w:r><w:drawing><a:blip r:embed="rExt"/></w:drawing></w:r></w:p>'
    math = (
        "<w:p><m:oMath><m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e>"
        "<m:sub><m:r><m:t>2</m:t></m:r></m:sub></m:sSub></m:oMath></w:p>"
    )
    table = (
        "<w:tbl><w:tr>"
        f"<w:tc>{_para(_run('Alpha', bold=True))}</w:tc>"
        f"<w:tc>{_para(_run('Beta', bold=True))}</w:tc>"
        "</w:tr><w:tr>"
        f"<w:tc>{_para(_run('Gamma'))}</w:tc>"
        f"<w:tc>{_para(_run('Delta'))}</w:tc>"
        "</w:tr></w:tbl>"
    )
    body = "".join([
        _para(_run("Doc Title"), style="Title"),
        _para(_run("Section"), style="Heading1"),
        _para(_run("Detail"), style="Heading2"),
        _para(_run("Bold words.", bold=True)),
        _para(_run("Italic", italic=True)),
        _para(_run("Under", underline=True)),
        _para(_run("x") + _run("2", vert="superscript")),
        _para(_run("y") + _run("2", vert="subscript")),
        _para(_run("Red", color="FF0000", highlight="yellow", size="24")),
        _para(f'<w:hyperlink r:id="rLink">{_run("Docs", underline=True)}</w:hyperlink>'),
        _para(f'<w:hyperlink r:id="rJs">{_run("Script")}</w:hyperlink>'),
        _para(f'<w:hyperlink r:id="rFile">{_run("Local")}</w:hyperlink>'),
        _para(_run("Apple"), num_id="1", level=0),
        _para(_run("Berry"), num_id="1", level=1),
        _para(_run("Gap")),
        _para(_run("One"), num_id="2", level=0),
        table,
        image,
        external,
        math,
    ])
    rels = _rels([
        ("rLink", LINK, "https://example.com/docs", True),
        ("rJs", LINK, "javascript:alert(1)", True),
        ("rFile", LINK, "file:///C:/secret.txt", True),
        ("rImg", IMAGE, "media/pic.png", False),
        ("rExt", IMAGE, "https://example.com/secret.png", True),
        ("rNum", NUM, "numbering.xml", False),
    ])
    core = (
        '<cp:coreProperties xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties">'
        "<dc:title>Porting Benchmark</dc:title></cp:coreProperties>"
    )
    images = tmp_path / "images"
    path = _write(tmp_path / "sample.docx", _document(body), rels, {
        "word/numbering.xml": _numbering(),
        "word/media/pic.png": png,
        "docProps/core.xml": core,
    })
    return path, png, images


def _plain(snapshot) -> list[str]:
    found = []
    for node in snapshot["normalized"]:
        if node["kind"] == "paragraph":
            found.append("".join(run.get("content", "") for run in node["runs"]))
    return found


def _run_with(snapshot, content_prefix: str, **style):
    for node in snapshot["normalized"]:
        if node["kind"] != "paragraph":
            continue
        for run in node["runs"]:
            if not run.get("content", "").startswith(content_prefix):
                continue
            if all(run.get("style", {}).get(key) == value for key, value in style.items()):
                return run
    raise AssertionError(f"missing run {content_prefix!r} {style}")


def test_snapshot_maps_formatting_lists_table_image_and_math(tmp_path):
    path, png, images = _rich(tmp_path)
    snapshot = snapshot_from_docx(path, tab_title="Article excerpts", image_dir=images)
    assert snapshot["sourceUrl"] is None and "raw" not in snapshot
    assert snapshot["title"] == "Porting Benchmark"
    assert snapshot["documentId"].startswith("docx:") and len(snapshot["documentId"]) == 21
    assert snapshot["snapshotHash"].startswith("sha256:")
    assert snapshot["tabs"] == [{"tabId": "tab-1", "title": "Article excerpts"}]
    assert snapshot["extractedAt"].endswith("+00:00")
    assert any(item["code"] == "DOCX_CURRENT_TAB_ONLY" for item in snapshot["diagnostics"])

    styles = [node["style"]["namedStyleType"] for node in snapshot["normalized"] if node["kind"] == "paragraph"]
    assert styles[:3] == ["TITLE", "HEADING_1", "HEADING_2"]
    assert _run_with(snapshot, "Bold", bold=True)
    assert _run_with(snapshot, "Italic", italic=True)
    assert _run_with(snapshot, "Under", underline=True)
    assert _run_with(snapshot, "2", baselineOffset="SUPERSCRIPT")
    assert _run_with(snapshot, "2", baselineOffset="SUBSCRIPT")
    colored = _run_with(snapshot, "Red")
    assert colored["style"]["foregroundColor"]["color"]["rgbColor"]["red"] == 1
    assert colored["style"]["backgroundColor"]["color"]["rgbColor"]["green"] == 1
    assert colored["style"]["fontSize"] == {"magnitude": 12, "unit": "PT"}
    assert _run_with(snapshot, "Docs")["style"]["link"] == {"url": "https://example.com/docs"}
    script = _run_with(snapshot, "Script")
    local = _run_with(snapshot, "Local")
    assert "link" not in script["style"] and "link" not in local["style"]

    bullets = [node for node in snapshot["normalized"] if node.get("bullet")]
    assert bullets[0]["bullet"] == {"listId": "1", "nestingLevel": 0}
    assert bullets[0]["listDefinition"]["glyphSymbol"] == "●"
    assert bullets[1]["bullet"]["nestingLevel"] == 1
    assert bullets[1]["listDefinition"]["glyphSymbol"] == "○"
    assert bullets[2]["bullet"]["listId"] == "2"
    assert "glyphSymbol" not in bullets[2]["listDefinition"]
    assert bullets[2]["listDefinition"]["glyphType"] == "decimal"

    table = next(node for node in snapshot["normalized"] if node["kind"] == "table")
    assert table["rows"][0][0]["columnSpan"] == 1 and table["rows"][0][0]["rowSpan"] == 1
    assert table["rows"][0][0]["paragraphs"][0][0]["content"].startswith("Alpha")
    assert table["rows"][1][1]["paragraphs"][0][0]["content"].startswith("Delta")
    assert "x₂" in "".join(_plain(snapshot))
    assert any(item["code"] == "DOCX_OMML_MATH" for item in snapshot["diagnostics"])

    assert len(snapshot["assets"]) == 1
    asset = snapshot["assets"][0]
    digest = hashlib.sha256(png).hexdigest()
    assert asset["assetId"] == f"docx.{digest[:12]}"
    assert asset["sha256"] == digest and asset["byteSize"] == len(png)
    assert asset["contentUri"] is None and asset["mimeType"] == "image/png"
    assert asset["nodeId"].startswith("tab-1:")
    written = Path(asset["localPath"])
    assert written.read_bytes() == png
    assert written.resolve().parent == images.resolve()
    assert {item.name for item in images.iterdir()} == {written.name}

    dumped = str(snapshot)
    assert "javascript:" not in dumped and "file:" not in dumped and "secret.png" not in dumped
    draft = build_predraft(snapshot).text
    assert "title: Doc Title" in draft
    assert "\n# Section\n" in draft and "\n## Detail\n" in draft
    assert "**Bold words.**" in draft and "*Italic*" in draft and "__Under__" in draft
    assert "[Docs](https://example.com/docs)" in draft
    assert "- Apple" in draft and "   - Berry" in draft and "1. One" in draft
    assert "| Alpha | Beta |" in draft and "|---|---|" in draft
    assert "[image 1]" in draft and len(build_predraft(snapshot).images) == 1


def test_tab_title_uses_markers_headers_or_the_whole_current_tab(tmp_path):
    marked = _write(tmp_path / "marked.docx", _document("".join([
        _para(_run("Article excerpts")),
        _para(_run("Keep")),
        _para(_run("Article excerpts")),
        _para(_run("Drop")),
    ])))
    marked_snapshot = snapshot_from_docx(marked, tab_title="Article excerpts", image_dir=tmp_path / "m")
    assert _plain(marked_snapshot) == ["Keep\n"]
    assert not any(item["code"] == "DOCX_CURRENT_TAB_ONLY" for item in marked_snapshot["diagnostics"])

    whole = _write(tmp_path / "whole.docx", _document(_para(_run("Hello"))))
    whole_snapshot = snapshot_from_docx(whole, tab_title="Article excerpts", image_dir=tmp_path / "w")
    assert _plain(whole_snapshot) == ["Hello\n"]
    assert any(item["code"] == "DOCX_CURRENT_TAB_ONLY" for item in whole_snapshot["diagnostics"])

    first = (
        "<w:p><w:pPr><w:sectPr><w:headerReference w:type=\"default\" r:id=\"rH1\"/></w:sectPr></w:pPr>"
        f"{_run('First')}</w:p>"
    )
    second = _para(_run("Second"))
    document = (
        f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>{first}{second}'
        '<w:sectPr><w:headerReference w:type="default" r:id="rH2"/></w:sectPr></w:body></w:document>'
    )
    header = lambda text: f'<w:hdr xmlns:w="{W}"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:hdr>'
    headers = _write(tmp_path / "headers.docx", document, _rels([
        ("rH1", HEADER, "header1.xml", False),
        ("rH2", HEADER, "header2.xml", False),
    ]), {"word/header1.xml": header("Intro"), "word/header2.xml": header("Article excerpts")})
    selected = snapshot_from_docx(headers, tab_title="Article excerpts", image_dir=tmp_path / "h")
    assert _plain(selected) == ["Second\n"]
    untitled = snapshot_from_docx(headers, image_dir=tmp_path / "h2")
    assert [tab["title"] for tab in untitled["tabs"]] == ["Intro", "Article excerpts"]
    assert len({node["tabId"] for node in untitled["normalized"]}) == 2

    with pytest.raises(ValueError, match="not found"):
        snapshot_from_docx(headers, tab_title="Missing", image_dir=tmp_path / "h3")


def test_rejects_unsafe_paths_and_zip_limits(tmp_path):
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="docx"):
        snapshot_from_docx(tmp_path / "notes.txt")
    (tmp_path / "fake.docx").write_text("not a zip", encoding="utf-8")
    with pytest.raises(ValueError, match="docx"):
        snapshot_from_docx(tmp_path / "fake.docx")
    folder = tmp_path / "folder.docx"
    folder.mkdir()
    with pytest.raises(ValueError, match="docx"):
        snapshot_from_docx(folder)

    bomb = tmp_path / "bomb.docx"
    bomb.write_bytes(_zip_with_sizes([("word/document.xml", b"<w:document/>", 201 * 1024 * 1024)]))
    with pytest.raises(ValueError, match="200 MiB"):
        snapshot_from_docx(bomb)

    document = _document(f'<w:p><w:r><w:drawing><a:blip xmlns:a="{A}" xmlns:r="{R}" r:embed="rImg"/></w:drawing></w:r></w:p>')
    huge_image = tmp_path / "huge.docx"
    huge_image.write_bytes(_zip_with_sizes([
        ("word/document.xml", document.encode(), None),
        ("word/_rels/document.xml.rels", _rels([("rImg", IMAGE, "media/a.png", False)]).encode(), None),
        ("word/media/a.png", _png(), 51 * 1024 * 1024),
    ]))
    with pytest.raises(ValueError, match="50 MiB"):
        snapshot_from_docx(huge_image, image_dir=tmp_path / "huge-images")

    escaped = _write(
        tmp_path / "escape.docx",
        _document(f'<w:p><w:r><w:drawing><a:blip r:embed="rImg"/></w:drawing></w:r></w:p>'),
        _rels([("rImg", IMAGE, "../outside.png", False)]),
        {"word/outside.png": _png()},
    )
    outside = tmp_path / "outside.png"
    with pytest.raises(ValueError, match="word/media"):
        snapshot_from_docx(escaped, image_dir=tmp_path / "escaped")
    assert not outside.exists()
    assert not any((tmp_path / "escaped").glob("*"))

    entities = tmp_path / "entities.docx"
    _write(entities, '<!DOCTYPE foo [<!ENTITY x "y">]><w:document xmlns:w="%s"/>' % W)
    with pytest.raises(ValueError, match="DTD"):
        snapshot_from_docx(entities)

    duplicate = tmp_path / "duplicate.docx"
    duplicate.write_bytes(_zip_with_sizes([
        ("word/document.xml", b"<w:document/>", None),
        ("word/document.xml", b"<w:document/>", None),
    ]))
    with pytest.raises(ValueError, match="duplicate"):
        snapshot_from_docx(duplicate)

    blocked = tmp_path / "file-as-dir"
    blocked.write_text("x", encoding="utf-8")
    good = _write(tmp_path / "plain.docx", _document(_para(_run("Hi"))))
    with pytest.raises(ValueError, match="image_dir"):
        snapshot_from_docx(good, image_dir=blocked)
