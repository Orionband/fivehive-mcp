import pytest

from fivehive_mcp import clients


@pytest.fixture(autouse=True)
def a_client_not_met_yet(monkeypatch):
    """The server remembers its client for as long as it runs; each test is a server of its own."""
    monkeypatch.setattr(clients, "tight", False)
