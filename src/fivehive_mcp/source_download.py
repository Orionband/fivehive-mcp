"""Materialize an authenticated connector's file reference as a verified DOCX.

Google authentication stays with the client connector. The MCP receives only
its short-lived download reference, streams the bytes to disk and rejects
partial responses before a document or its images can be used.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

import httpx

from .docx_source import MAX_MEMBERS, MAX_UNCOMPRESSED

STREAMING_RECOVERY = (
    "Download the source through the Google Drive connector's fetch tool with "
    "download_raw_file=true, include_base64=false and "
    "raw_export_mime_type=application/vnd.openxmlformats-officedocument.wordprocessingml.document, "
    "then pass its fresh file_uri to port_documents as source_file. "
    "The ordinary export endpoint is limited to 10 MB; do not switch to expiring image links."
)
CHUNK_SIZE = 64 * 1024


class SourceDownloadError(ValueError):
    pass


def _reference(value: dict) -> tuple[str, int | None]:
    if not isinstance(value, dict):
        raise SourceDownloadError("Pass the connector's file_uri or complete file response. " + STREAMING_RECOVERY)
    payload = value.get("structuredContent") or value
    if not isinstance(payload, dict):
        raise SourceDownloadError("The connector did not return a file reference. " + STREAMING_RECOVERY)
    ref = payload.get("file_uri") or payload
    if not isinstance(ref, dict) or not isinstance(ref.get("download_url"), str):
        raise SourceDownloadError("The connector did not return a downloadable file reference. " + STREAMING_RECOVERY)
    size = payload.get("file_size_bytes", payload.get("size", ref.get("size")))
    if size is not None:
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise SourceDownloadError("The connector returned an invalid file size.") from None
        if size < 0:
            raise SourceDownloadError("The connector returned an invalid file size.")
    return ref["download_url"], size


def _safe_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (parts.scheme == "https" and not parts.username and not parts.password
                and parts.port in (None, 443)
                and any(host == suffix or host.endswith("." + suffix)
                        for suffix in ("oaiusercontent.com", "openaiusercontent.com")))
    except ValueError:
        return False


def _verify(path: Path) -> None:
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            names = {e.filename for e in entries}
            if len(entries) > MAX_MEMBERS or sum(e.file_size for e in entries) > MAX_UNCOMPRESSED:
                raise SourceDownloadError("The DOCX archive exceeds the supported size limit.")
            if len(names) != len(entries) or any(e.flag_bits & 1 for e in entries):
                raise SourceDownloadError("The DOCX archive has duplicate or encrypted entries.")
            if not {"[Content_Types].xml", "word/document.xml"} <= names:
                raise SourceDownloadError("The downloaded file is not a complete DOCX document.")
            if archive.testzip() is not None:
                raise SourceDownloadError("The DOCX failed its archive integrity check; download it again.")
    except (BadZipFile, OSError, RuntimeError) as error:
        raise SourceDownloadError("The downloaded file is not a valid, complete DOCX document.") from None


def download_docx(source_file: dict, directory: Path, *, client: httpx.Client | None = None,
                  max_bytes: int = MAX_UNCOMPRESSED) -> Path:
    uri, expected = _reference(source_file)
    if expected is not None and expected > max_bytes:
        raise SourceDownloadError("The DOCX exceeds the supported download size limit.")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    owned = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(120, connect=20), follow_redirects=False)
    partial = None
    try:
        for _ in range(5):
            if not _safe_url(uri):
                raise SourceDownloadError("The file reference redirected outside the approved HTTPS file hosts.")
            with http.stream("GET", uri, headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    uri = urljoin(uri, response.headers.get("location", ""))
                    continue
                if response.status_code != 200:
                    raise SourceDownloadError(f"The source file download returned HTTP {response.status_code}. " + STREAMING_RECOVERY)
                length = response.headers.get("content-length")
                try:
                    length = int(length) if length is not None else None
                except ValueError:
                    raise SourceDownloadError("The file server returned an invalid download length.") from None
                if length is not None and length > max_bytes:
                    raise SourceDownloadError("The DOCX exceeds the supported download size limit.")
                digest, total = hashlib.sha256(), 0
                with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as out:
                    partial = Path(out.name)
                    for chunk in response.iter_bytes(chunk_size=CHUNK_SIZE):
                        total += len(chunk)
                        if total > max_bytes:
                            raise SourceDownloadError("The DOCX exceeds the supported download size limit.")
                        out.write(chunk)
                        digest.update(chunk)
                if any(n is not None and total != n for n in (expected, length)):
                    raise SourceDownloadError("The source download is incomplete; fetch a fresh file reference and retry.")
                _verify(partial)
                target = directory / (digest.hexdigest() + ".docx")
                partial.replace(target)
                partial = None
                return target.resolve()
        raise SourceDownloadError("The source file redirected too many times. " + STREAMING_RECOVERY)
    except httpx.HTTPError:
        raise SourceDownloadError("The source download was interrupted; no partial file was kept. " + STREAMING_RECOVERY) from None
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
        if owned:
            http.close()
