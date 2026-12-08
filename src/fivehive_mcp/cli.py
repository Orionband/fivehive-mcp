import argparse
import json
import subprocess
import sys
from pathlib import Path

SKILL_FILES = ("SKILL.md", "guidelines.md", "fhm-spec.md")

def main() -> None:
    parser = argparse.ArgumentParser(description="FiveHive draft porting MCP")
    parser.add_argument("command", nargs="?", choices=["serve", "doctor", "install-browser", "install-skill"], default="serve")
    parser.add_argument("--path", type=Path, help="Skill installation directory")
    args = parser.parse_args()
    if args.command == "install-browser":
        raise SystemExit(subprocess.call([sys.executable, "-m", "playwright", "install", "chromium"]))
    if args.command == "install-skill":
        from .resource_files import resource_text
        folder = (args.path or Path.home() / ".codex" / "skills") / "fivehive-porting"
        folder.mkdir(parents=True, exist_ok=True)
        for name in SKILL_FILES:
            target = folder / name
            content = resource_text(f"skills/fivehive-porting/{name}")
            if target.exists() and target.read_text(encoding="utf-8") != content:
                backup = target.with_suffix(".md.bak")
                if backup.exists():
                    backup.unlink()
                backup.write_bytes(target.read_bytes())
            target.write_text(content, encoding="utf-8")
            print(str(target))
        return
    if args.command == "doctor":
        from .config import load_config
        from .browser import doctor
        from .credentials import load_secret
        config = load_config()
        print(json.dumps(doctor(config, bool(load_secret(config.profile, "website-token"))), indent=2))
        return
    from .server import mcp
    mcp.run()
