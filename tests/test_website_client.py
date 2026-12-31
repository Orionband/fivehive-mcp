from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fivehive_mcp import website_client


def test_upload_threads_share_one_keyring_read(monkeypatch):
    reads = []
    monkeypatch.setattr(website_client, "load_secret", lambda profile, name: reads.append(name) or name)
    client = website_client.WebsiteClient(SimpleNamespace(profile="p", website_base_url="http://localhost"))
    with ThreadPoolExecutor(8) as pool:
        headers = list(pool.map(lambda _: client._headers(), range(50)))
    assert sorted(reads) == ["website-connection-id", "website-token"]
    assert all(h["Authorization"] == "Bearer website-token" for h in headers)
