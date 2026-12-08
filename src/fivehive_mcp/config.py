from pathlib import Path
import os
import tomllib
from platformdirs import user_config_path, user_data_path
from pydantic import BaseModel, field_validator
from urllib.parse import urlsplit


class Config(BaseModel):
    website_base_url: str = "http://localhost:3000"
    profile: str = "default"

    @field_validator("website_base_url")
    @classmethod
    def website_url(cls, value):
        parsed = urlsplit(value)
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"} or not parsed.hostname:
            raise ValueError("Use a website origin without credentials, path, query or fragment")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Use HTTPS except for a loopback development website")
        return value.rstrip("/")

    @field_validator("profile")
    @classmethod
    def profile_name(cls, value):
        if not value or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in value):
            raise ValueError("Profile must be a plain name, not a path")
        return value

    @property
    def data_dir(self) -> Path:
        path = user_data_path("fivehive-mcp") / self.profile
        path.mkdir(parents=True, exist_ok=True)
        return path


def load_config() -> Config:
    explicit = os.getenv("FIVEHIVE_MCP_CONFIG")
    # Keep the config location aligned with the Windows installer:
    # %LOCALAPPDATA%/fivehive-mcp/config.toml. platformdirs otherwise adds a
    # second application-author directory on Windows.
    path = Path(explicit) if explicit else user_config_path("fivehive-mcp", appauthor=False) / "config.toml"
    values: dict = {}
    if path.exists():
        values = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    return Config.model_validate(values)
