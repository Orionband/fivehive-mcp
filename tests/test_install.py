import os
from pathlib import Path
import shutil
import subprocess
import pytest


@pytest.mark.skipif(os.getenv('RUN_FIVEHIVE_INSTALL_TEST') != '1' or not shutil.which('pwsh'), reason='Opt-in isolated Windows wheel/setup integration')
def test_installer_preserves_config_and_uses_locked_noneditable_wheel(tmp_path):
    root = Path(__file__).resolve().parents[1]
    cache = subprocess.check_output(['uv', 'cache', 'dir'], text=True).strip()
    env = {**os.environ, 'UV_CACHE_DIR': cache, 'UV_TOOL_DIR': str(tmp_path / 'tools'), 'UV_TOOL_BIN_DIR': str(tmp_path / 'bin'), 'LOCALAPPDATA': str(tmp_path / 'local'), 'USERPROFILE': str(tmp_path / 'profile')}
    config = tmp_path / 'local/fivehive-mcp/config.toml'
    config.parent.mkdir(parents=True)
    original = 'website_base_url = "http://localhost:3000"\nprofile = "verification"\ncustom_setting = "keep me"\n'
    config.write_text(original)
    invalid = subprocess.run(['pwsh', '-NoProfile', '-File', str(root / 'install.ps1'), '-Targets', 'unknown', '-SkipBrowser'], env=env, capture_output=True, text=True)
    assert invalid.returncode != 0 and not (tmp_path / 'tools').exists()
    result = subprocess.run(['pwsh', '-NoProfile', '-File', str(root / 'install.ps1'), '-Targets', 'command-only', '-SkipBrowser'], env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr
    assert 'Restart or disconnect/reconnect the configured MCP client' in result.stdout
    assert config.read_text() == original
    executable = tmp_path / 'bin/fivehive-mcp.exe'
    assert executable.exists()
    changed = subprocess.run(['pwsh', '-NoProfile', '-File', str(root / 'install.ps1'), '-Targets', 'command-only', '-SkipBrowser', '-WebsiteBaseUrl', 'http://127.0.0.1:3000'], env=env, capture_output=True, text=True, timeout=180)
    assert changed.returncode == 0, changed.stderr
    assert config.read_text() == original.replace('http://localhost:3000', 'http://127.0.0.1:3000')
    assert config.with_suffix('.toml.bak').read_text() == original
