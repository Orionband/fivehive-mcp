import httpx
import re
import threading
from .config import Config
from .credentials import load_secret
from mcp.server.mcpserver.exceptions import ToolError


def checked_json(response: httpx.Response):
    if response.is_error:
        try:
            body = response.json()
            code = body.get("error", {}).get("code", "WEBSITE_ERROR")
            request_id = body.get("requestId", "unavailable")
        except (ValueError, AttributeError):
            code, request_id = "WEBSITE_ERROR", "unavailable"
        # Don't emit request headers, response HTML, or bearer/source URLs.
        actions = {
            "REVISION_CONFLICT": "Reread the current import and destination revision before editing.",
            "CONTENT_CONFLICT": "Reread the current website content and its contentVersion before saving again.",
            "VERSION_CONFLICT": "Reread the current website content and its contentVersion before saving again.",
            "CONCURRENT_EDIT": "Reread the current website content and its contentVersion before saving again.",
            "INVALID_CONTENT": "Run validate_json and compare the saved content with its content-type schema.",
            "INVALID_REVISION": "Read the saved revision and check its content-type schema.",
            "DASHBOARD_REQUIRED": "Publication is available only through the signed-in dashboard.",
            "COURSE_SCOPE": "Pair with the intended course or choose an authorized destination.",
            "CONNECTION_INVALID": "Reconnect to the configured website.",
            "IDEMPOTENCY_CONFLICT": "Read job status; use a new key only for a changed request.",
        }
        default_action = "Reread the current website content and its contentVersion before saving again." if response.status_code == 409 else "Inspect job status before retrying the same idempotency key."
        action = actions.get(code, default_action)
        raise ToolError(f"{code}: website returned HTTP {response.status_code}; requestId={request_id}. {action}")
    return response.json()


def safe_website_error(error: Exception) -> dict:
    """Expose backend phase/code/status without returning headers or request bodies."""
    if isinstance(error, ToolError):
        text = str(error)
        match = re.match(r"([A-Z][A-Z0-9_]+): website returned HTTP (\d+); requestId=([A-Za-z0-9_-]+)", text)
        if match:
            code = match[1]
            actions = {
                "BACKEND_UNAVAILABLE": "Start Firebase Auth and Firestore emulators, then retry.",
                "CONNECTION_INVALID": "Reconnect this MCP to the configured website.",
                "COURSE_SCOPE": "Pair with an account that is authorized for the selected destination.",
                "CONTENT_CONFLICT": "Reread the current website content and its contentVersion before saving again.",
                "VERSION_CONFLICT": "Reread the current website content and its contentVersion before saving again.",
                "CONCURRENT_EDIT": "Reread the current website content and its contentVersion before saving again.",
            }
            return {
                "code": code, "httpStatus": int(match[2]), "requestId": match[3],
                "message": "Website returned a structured error. Use the code and request ID to diagnose it.",
                "next": actions.get(code, "Check the website and retry after resolving the reported error."),
            }
    if isinstance(error, RuntimeError) and "Website is not connected" in str(error):
        return {"code": "WEBSITE_NOT_CONNECTED", "message": "Pair the MCP with this website before requesting destinations."}
    if isinstance(error, httpx.TimeoutException):
        return {"code": "WEBSITE_TIMEOUT", "message": "The website request timed out; check website and emulator health."}
    if isinstance(error, httpx.TransportError):
        return {"code": "WEBSITE_NETWORK_ERROR", "message": "The website request could not reach its configured origin."}
    return {"code": "WEBSITE_REQUEST_FAILED", "message": "The website request failed; sensitive exception details were withheld."}


_keyring = threading.Lock()


class WebsiteClient:
    def __init__(self, config: Config):
        self.config = config
        self._lock = threading.Lock()
        self._credentials: tuple[str, str | None] | None = None

    def _load_credentials(self) -> tuple[str, str | None]:
        """Read the system keyring once. It is not safe to use from several upload threads: it can fail or hang."""
        with self._lock, _keyring:
            if self._credentials is None:
                token = load_secret(self.config.profile, "website-token")
                if not token:
                    raise RuntimeError("Website is not connected. Call connect_website first.")
                self._credentials = token, load_secret(self.config.profile, "website-connection-id")
            return self._credentials

    def _headers(self) -> dict[str, str]:
        token, connection_id = self._load_credentials()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if connection_id:
            headers["x-fivehive-connection-id"] = connection_id
        return headers

    def get(self, path: str):
        response = httpx.get(self.config.website_base_url.rstrip("/") + path, headers=self._headers(), timeout=30)
        return checked_json(response)

    def post(self, path: str, payload: dict, idempotency_key: str | None = None):
        headers = self._headers()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        response = httpx.post(self.config.website_base_url.rstrip("/") + path, headers=headers, json=payload, timeout=30)
        return checked_json(response)

    def post_bytes(self, path: str, data: bytes, content_type: str):
        headers = self._headers()
        headers["Content-Type"] = content_type
        response = httpx.post(self.config.website_base_url.rstrip("/") + path, headers=headers, content=data, timeout=30)
        return checked_json(response)

    def put_bytes(self, path: str, data: bytes, content_type: str):
        headers = self._headers()
        headers["Content-Type"] = content_type
        response = httpx.put(self.config.website_base_url.rstrip("/") + path, headers=headers, content=data, timeout=30)
        return checked_json(response)

    def delete(self, path: str):
        response = httpx.delete(self.config.website_base_url.rstrip("/") + path, headers=self._headers(), timeout=30)
        return checked_json(response)
