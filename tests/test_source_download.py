from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import httpx
import pytest

from fivehive_mcp.source_download import SourceDownloadError, download_docx

URL = "https://files.oaiusercontent.com/source.docx?sig=private-test-value"


def docx(padding=0):
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Source lesson.</w:t></w:r></w:p></w:body></w:document>')
        if padding:
            archive.writestr("word/media/padding.bin", b"x" * padding)
    return out.getvalue()


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_streamed_reference_over_export_limit_is_saved_completely(tmp_path):
    data = docx(11 * 1024 * 1024)
    reference = {"file_uri": {"download_url": URL}, "file_size_bytes": len(data)}
    with client(lambda request: httpx.Response(200, content=data)) as http:
        path = download_docx(reference, tmp_path, client=http)
    assert path.suffix == ".docx" and path.read_bytes() == data
    assert not list(tmp_path.rglob("*.part"))


def test_truncated_download_never_becomes_a_source(tmp_path):
    data = docx()
    with client(lambda request: httpx.Response(200, content=data)) as http:
        with pytest.raises(SourceDownloadError, match="incomplete"):
            download_docx({"download_url": URL, "size": len(data) + 1}, tmp_path, client=http)
    assert not list(tmp_path.rglob("*.docx"))
    assert not list(tmp_path.rglob("*.part"))


def test_html_login_response_is_not_accepted_as_docx(tmp_path):
    with client(lambda request: httpx.Response(200, content=b"<html>Sign in</html>")) as http:
        with pytest.raises(SourceDownloadError, match="DOCX"):
            download_docx({"download_url": URL}, tmp_path, client=http)
    assert not list(tmp_path.rglob("*.docx"))


def test_expired_reference_gives_streaming_recovery_without_leaking_url(tmp_path):
    with client(lambda request: httpx.Response(403)) as http:
        with pytest.raises(SourceDownloadError) as caught:
            download_docx({"download_url": URL}, tmp_path, client=http)
    assert "fetch" in str(caught.value) and "include_base64=false" in str(caught.value)
    assert "private-test-value" not in str(caught.value)


def test_redirect_must_stay_on_the_file_reference_hosts(tmp_path):
    requests = []
    def handler(request):
        requests.append(request.url)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
    with client(handler) as http:
        with pytest.raises(SourceDownloadError, match="host"):
            download_docx({"download_url": URL}, tmp_path, client=http)
    assert len(requests) == 1


def test_size_limit_is_enforced_while_streaming_without_a_length_header(tmp_path):
    with client(lambda request: httpx.Response(200, stream=httpx.ByteStream(docx(1024)))) as http:
        with pytest.raises(SourceDownloadError, match="limit"):
            download_docx({"download_url": URL}, tmp_path, client=http, max_bytes=100)
    assert not list(tmp_path.rglob("*.docx"))


def test_interrupted_stream_is_cleaned_up(tmp_path):
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield b"PK"
            raise httpx.ReadError("interrupted")
    with client(lambda request: httpx.Response(200, stream=Broken())) as http:
        with pytest.raises(SourceDownloadError, match="interrupted"):
            download_docx({"download_url": URL}, tmp_path, client=http)
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize("flattened", [False, True])
def test_start_port_preserves_selected_tab_and_caches_docx_image(tmp_path, monkeypatch, flattened):
    from types import SimpleNamespace
    from PIL import Image
    from fivehive_mcp import server, source_download, port

    buffer = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(buffer, "PNG")
    png = buffer.getvalue()
    package = BytesIO()
    with ZipFile(package, "w", compression=ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>
        <w:p><w:r><w:t>Before figure.</w:t></w:r></w:p>
        <w:p><w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p>
        <w:p><w:r><w:t>Figure caption.</w:t></w:r></w:p>
        <w:p><w:r><w:t>Other tab must not be imported.</w:t></w:r></w:p>
        </w:body></w:document>''')
        archive.writestr("word/_rels/document.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/a.png"/></Relationships>')
        archive.writestr("word/media/a.png", png)
        archive.writestr("word/media/padding.bin", b"x" * (11 * 1024 * 1024))
    data = package.getvalue()
    def paragraph(text):
        return {"paragraph": {"elements": [{"textRun": {"content": text + "\n"}}]}}
    google_doc = {"documentId": "doc", "title": "Source", "tabs": [
        {"tabProperties": {"tabId": "t1", "title": "Selected"}, "documentTab": {
            "body": {"content": [paragraph("Before figure."), {"paragraph": {"elements": [{"inlineObjectElement": {"inlineObjectId": "image1"}}]}}, paragraph("Figure caption.")]},
            "inlineObjects": {"image1": {"inlineObjectProperties": {"embeddedObject": {"imageProperties": {"contentUri": "https://docs.google.com/expired-image"}}}}}}},
        {"tabProperties": {"tabId": "t2", "title": "Other"}, "documentTab": {"body": {"content": [paragraph("Other tab must not be imported.")]}}}
    ]}
    if flattened:
        google_doc["tabs"] = [dict(tab["tabProperties"], **tab["documentTab"]) for tab in google_doc["tabs"]]
    captured = {}
    monkeypatch.setattr(server, "config", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(server, "WebsiteClient", lambda config: object())
    monkeypatch.setattr(server, "_resolve_destination", lambda *a: {"subjectSlug": "s", "unitId": "u"})
    original_start = server.port.start
    def capture_start(config, **kw):
        captured.update(kw)
        return original_start(config, **kw)
    monkeypatch.setattr(server.port, "start", capture_start)
    download = source_download.download_docx
    with client(lambda request: httpx.Response(200, content=data)) as http:
        monkeypatch.setattr(source_download, "download_docx", lambda ref, directory: download(ref, directory, client=http))
        result = server.start_port("s", "u", google_doc=google_doc, tab="Selected", source_file={"file_uri": {"download_url": URL}, "file_size_bytes": len(data)})
    snapshot = captured["snapshot"]
    assert [tab["title"] for tab in snapshot["tabs"]] == ["Selected"]
    assert "Other tab" not in str(snapshot["normalized"])
    assert len(snapshot["assets"]) == 1
    asset = dict(snapshot["assets"][0], _imageDir=snapshot["imageDir"])
    assert Path(asset["localPath"]).read_bytes() == png
    (tmp_path / "assets").mkdir()
    assert port._source_bytes(tmp_path, asset) == png
    assert Path(result["sourcePath"]).stat().st_size == len(data)
    reused = server.start_port('s','u', source_job=result['job'], tab='Other')
    assert reused['job'] != result['job']
    assert [t['title'] for t in captured['snapshot']['tabs']] == ['Other']
