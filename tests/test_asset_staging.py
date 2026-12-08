from io import BytesIO
from types import SimpleNamespace

import httpx
from PIL import Image

from fivehive_mcp.artifacts import create_artifact, read_artifact


def test_source_image_redirect_stages_upload_and_resolves_pointer(tmp_path, monkeypatch, respx_mock):
    from fivehive_mcp import server
    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, "config", config)
    uri = "https://docs.google.com/docs-images-rt/source"
    snapshot = {"snapshotId": "snap", "documentId": "doc", "tabs": [], "assets": [{"assetId": "img1", "contentUri": uri}]}
    artifact = create_artifact(config, snapshot, "chapter", {"subjectSlug": "sample-course", "unitId": "u1"}, {"title": "Title"})
    server.update_json(artifact["artifactId"], artifact["hash"], content={"time": 1, "version": "2.30.2", "blocks": [{"id": "image", "type": "image", "data": {"file": {"url": "local:image"}}}]}, manifest={**artifact["manifest"], "assetBindings": [{"assetId": "img1", "targetPointer": "/blocks/0/data/file/url"}]})
    buffer = BytesIO()
    Image.new("RGB", (2, 3)).save(buffer, format="PNG")
    respx_mock.get(uri).mock(return_value=httpx.Response(302, headers={"location": "https://lh3.googleusercontent.com/image"}))
    respx_mock.get("https://lh3.googleusercontent.com/image").mock(return_value=httpx.Response(200, content=buffer.getvalue()))
    calls = []

    class Website:
        def __init__(self, config): pass
        def post(self, path, payload, key):
            calls.append(path)
            return {"importId": "server-id"}
        def put_bytes(self, path, data, mime):
            calls.append(path)
            assert data == buffer.getvalue()
            assert mime == "image/png"
            return {"assetId": "img1", "size": len(data)}

    monkeypatch.setattr(server, "WebsiteClient", Website)
    result = server.upload_asset(artifact["artifactId"], "img1", uri, "image/png")
    assert result["status"] == "uploaded"
    assert calls == ["/api/mcp/v1/imports/prepare", "/api/mcp/v1/imports/server-id/assets/img1"]
    _, content, manifest = read_artifact(config, artifact["artifactId"])
    assert content["blocks"][0]["data"]["file"]["url"] == "/api/mcp/v1/assets/img1?revisionId=server-id"
    assert manifest["assetBindings"][0]["targetPointer"] == "/blocks/0/data/file/url"
    assert result["asset"]["dimensions"] == [2, 3]


def test_asset_prepare_failure_returns_phase_code_without_source_uri(tmp_path, monkeypatch):
    from fivehive_mcp import server
    from mcp.server.mcpserver.exceptions import ToolError
    import json

    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, "config", config)
    uri = "https://docs.google.com/docs-images-rt/source?key=temporary-secret"
    snapshot = {"snapshotId": "snap", "documentId": "doc", "tabs": [], "assets": [{"assetId": "img1", "contentUri": uri}]}
    artifact = create_artifact(config, snapshot, "chapter", {"subjectSlug": "sample-course", "unitId": "u1"}, {"title": "Title"})
    server.update_json(artifact["artifactId"], artifact["hash"], content={"time": 1, "version": "2.30.2", "blocks": [{"id": "image", "type": "image", "data": {"file": {"url": "local:image"}}}]}, manifest={**artifact["manifest"], "assetBindings": [{"assetId": "img1", "targetPointer": "/blocks/0/data/file/url"}]})

    class Website:
        def __init__(self, config): pass
        def post(self, path, payload, key):
            raise ToolError("DESTINATION_NOT_FOUND: website returned HTTP 404; requestId=req-123. Safe server response.")

    monkeypatch.setattr(server, "WebsiteClient", Website)
    result = server.upload_asset(artifact["artifactId"], "img1", uri, "image/png")
    assert result == {
        "status": "failed", "phase": "prepare", "code": "DESTINATION_NOT_FOUND",
        "retryable": False, "message": "Website rejected the request; use its error code and request ID to diagnose it.",
        "httpStatus": 404, "requestId": "req-123",
    }
    assert uri not in json.dumps(result)


def test_finish_draft_stops_with_structured_asset_failure(tmp_path, monkeypatch):
    from fivehive_mcp import server

    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, "config", config)
    uri = "https://docs.google.com/docs-images-rt/source"
    snapshot = {"snapshotId": "snap", "documentId": "doc", "tabs": [], "assets": [{"assetId": "img1", "contentUri": uri}]}
    artifact = create_artifact(config, snapshot, "chapter", {"subjectSlug": "sample-course", "unitId": "u1"}, {"title": "Title"})
    updated = server.update_json(artifact["artifactId"], artifact["hash"], content={"time": 1, "version": "2.30.2", "blocks": [{"id": "image", "type": "image", "data": {"file": {"url": "local:image"}}}]}, manifest={**artifact["manifest"], "assetBindings": [{"assetId": "img1", "targetPointer": "/blocks/0/data/file/url"}]})
    monkeypatch.setattr(server, "upload_asset", lambda *args: {"status": "failed", "phase": "prepare", "code": "DESTINATION_NOT_FOUND"})
    result = server.finish_draft(artifact["artifactId"], updated["hash"])
    assert result["status"] == "asset-upload-failed"
    assert result["assetId"] == "img1"
    assert result["upload"]["code"] == "DESTINATION_NOT_FOUND"
