import httpx
from types import SimpleNamespace

from mcp.server.mcpserver.exceptions import ToolError
from fivehive_mcp.website_client import safe_website_error


def test_structured_backend_error_keeps_code_without_exposing_body():
    result = safe_website_error(ToolError(
        "BACKEND_UNAVAILABLE: website returned HTTP 503; requestId=req-123. Sensitive body omitted."
    ))
    assert result == {
        "code": "BACKEND_UNAVAILABLE",
        "httpStatus": 503,
        "requestId": "req-123",
        "message": "Website returned a structured error. Use the code and request ID to diagnose it.",
        "next": "Start Firebase Auth and Firestore emulators, then retry.",
    }


def test_destinations_returns_actionable_error_instead_of_generic_tool_failure(monkeypatch):
    from fivehive_mcp import server

    class FailingWebsite:
        def __init__(self, config): pass
        def get(self, path):
            raise ToolError("BACKEND_UNAVAILABLE: website returned HTTP 503; requestId=req-456. Hidden response body.")

    monkeypatch.setattr(server, "WebsiteClient", FailingWebsite)
    result = server.list_destinations()
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "BACKEND_UNAVAILABLE"
    assert result["error"]["httpStatus"] == 503
    assert result["error"]["requestId"] == "req-456"
    assert "do not create an artifact" in result["next"].casefold()


def test_connect_website_returns_backend_error_without_creating_pairing_state(tmp_path, monkeypatch, respx_mock):
    from fivehive_mcp import server

    monkeypatch.setattr(server, "config", SimpleNamespace(website_base_url="http://localhost:3000", data_dir=tmp_path))
    respx_mock.post("http://localhost:3000/api/mcp/v1/pairings").mock(
        return_value=httpx.Response(503, json={"error": {"code": "BACKEND_UNAVAILABLE"}, "requestId": "req-pair"})
    )
    result = server.connect_website()
    assert result["connected"] is False
    assert result["error"]["code"] == "BACKEND_UNAVAILABLE"
    assert result["error"]["requestId"] == "req-pair"
    assert not (tmp_path / "pairing.json").exists()
