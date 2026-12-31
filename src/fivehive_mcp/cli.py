import argparse
import json
import subprocess
import sys
from pathlib import Path

SKILL_FILES = ("SKILL.md", "guidelines.md", "fhm-spec.md")

def shape(schema: dict, whole: dict) -> str:
    """A JSON schema as an example a reader can copy: {"id": text, "answer"?: text}."""
    if "$ref" in schema:
        schema = whole.get("$defs", {}).get(schema["$ref"].rsplit("/", 1)[-1], {})
    if "anyOf" in schema:
        kinds = dict.fromkeys(shape(s, whole) for s in schema["anyOf"] if s.get("type") != "null")
        return " or ".join(kinds)
    if "enum" in schema:
        return " or ".join(json.dumps(v) for v in schema["enum"])
    if schema.get("type") == "array":
        return f"[{shape(schema.get('items', {}), whole)}, ...]"
    if schema.get("properties"):
        needed = schema.get("required", [])
        return "{" + ", ".join(f'"{k}"{"" if k in needed else "?"}: {shape(v, whole)}' for k, v in schema["properties"].items()) + "}"
    return {"string": "text", "integer": "number", "boolean": "true or false", "object": "{...}"}.get(schema.get("type", ""), schema.get("type", "anything"))


def call(tool: str | None, arguments: str | None, chat: str) -> int:
    """Use a tool from a shell, for an agent whose chat started without this server. Each call waits until its work is done."""
    import asyncio
    import os
    os.environ.setdefault("FIVEHIVE_MCP_CHAT", chat)
    os.environ.setdefault("FIVEHIVE_MCP_CLIENT", "command line")
    os.environ.setdefault("FIVEHIVE_MCP_REPLY_SECONDS", "0")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    from . import clients
    from .server import mcp
    clients.tight = True
    if not tool:
        print(mcp.instructions, "\n")
        for known in asyncio.run(mcp.list_tools()):
            print(f"{known.name} {shape(known.input_schema, known.input_schema)}\n  {' '.join((known.description or '').split())}\n")
        print("A ? marks what may be left out.")
        return 0
    try:
        text = sys.stdin.read() if arguments == "-" else Path(arguments).read_text(encoding="utf-8-sig") if arguments and not arguments.lstrip().startswith("{") else arguments
        given = json.loads(text.lstrip("\ufeff")) if text and text.strip() else {}
    except (OSError, ValueError) as error:
        print(f"The arguments must be a JSON object, a file that holds one, or - for standard input: {error}", file=sys.stderr)
        return 2
    try:
        result = asyncio.run(mcp.call_tool(tool, given))
    except Exception as error:
        print(error, file=sys.stderr)
        known = next((t for t in asyncio.run(mcp.list_tools()) if t.name == tool), None)
        if known and "validation error" in str(error):
            print(f"{tool} takes {shape(known.input_schema, known.input_schema)}; a ? marks what may be left out.", file=sys.stderr)
        return 1
    for item in getattr(result, "content", None) or []:
        print(getattr(item, "text", None) or f"[{item.type}]")
    return int(bool(getattr(result, "is_error", False)))


def main() -> None:
    parser = argparse.ArgumentParser(description="FiveHive draft porting MCP")
    parser.add_argument("command", nargs="?", choices=["serve", "call", "doctor", "install-browser", "install-skill"], default="serve")
    parser.add_argument("tool", nargs="?", help="call: the tool to use; without one, all are listed")
    parser.add_argument("arguments", nargs="?", help="call: its arguments as JSON, the path of a JSON file, or - for standard input")
    parser.add_argument("--chat", default="default", help="call: a name of your own, so that chats at work at the same time stay apart")
    parser.add_argument("--path", type=Path, help="Skill installation directory")
    args = parser.parse_args()
    if args.command == "call":
        raise SystemExit(call(args.tool, args.arguments, args.chat))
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
