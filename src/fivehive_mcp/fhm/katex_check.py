"""Render every formula in a draft with the website's KaTeX build before staging.

The bundled resources/katex files are the website's KaTeX version with mhchem,
and MACROS mirrors the website's src/lib/katexConfig.ts. Local checks use
Node (or Bun) only. Missing Node is reported; finish_port still verifies the real page.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib.resources import files

from .autofix import _code_ranges, iter_math_spans
from .lint import Finding
from .parse import parse_document

MACROS = {
    "\\unit": "\\,\\mathrm{#1}",
    "\\qty": "#1\\,\\mathrm{#2}",
    "\\Integer": "\\mathbb{Z}",
    "\\Natural": "\\mathbb{N}",
    "\\Real": "\\mathbb{R}",
    "\\mathdollar": "\\text{\\textdollar}",
}
SCRIPTS = ("katex.min.js", "mhchem.min.js", "check.js")
TIMEOUT_SECONDS = 60


def _resources():
    return files("fivehive_mcp") / "resources" / "katex"


def formulas(text: str) -> list[tuple[int, str, bool]]:
    """(line, tex, display) for every $@...$ span and ::: math block."""
    code = _code_ranges(text)
    found = [(text.count("\n", 0, start) + 1, tex, False) for start, end, tex in iter_math_spans(text)
             if end is not None and not any(a <= start < b for a, b in code)]
    found += [(b["line"], b["tex"], True) for b in parse_document(text).blocks if b["t"] == "math" and b["tex"]]
    return sorted(found)


def _run_node(payload: str) -> list | None:
    node = shutil.which("node") or shutil.which("bun")
    if not node:
        return None
    script = _resources() / "node_check.js"
    try:
        done = subprocess.run([node, str(script)], input=payload, capture_output=True, text=True,
                              encoding="utf-8", timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        return json.loads(done.stdout)
    except ValueError:
        return None


def _run_chromium(payload: str) -> list | None:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                for name in SCRIPTS:
                    page.add_script_tag(content=(_resources() / name).read_text(encoding="utf-8"))
                return page.evaluate("input => fivehiveCheck(input)", json.loads(payload))
            finally:
                browser.close()
    except Exception:
        return None


def render_errors(formulas_: list[str]) -> dict[int, str] | None:
    """{index: message} for formulas KaTeX rejects; None when Node is unavailable."""
    if not formulas_:
        return {}
    errors = _run_node(json.dumps({"macros": MACROS, "items": [{"tex": tex, "display": False} for tex in formulas_]}))
    if errors is None:
        return None
    return {e["index"]: re.sub(r" at (?:position \d+|end of input):.*$", "", e["message"].replace("KaTeX parse error: ", ""), flags=re.S) for e in errors}


def render_findings(text: str) -> list[Finding]:
    items = formulas(text)
    if not items:
        return []
    payload = json.dumps({"macros": MACROS, "items": [{"tex": tex, "display": display} for _, tex, display in items]})
    errors = _run_node(payload)
    if errors is None:
        return [Finding("optional", 1, "Local Node KaTeX verification is unavailable. Install Node to restore fast local checks; finish_port must verify these formulas in the rendered page.")]
    findings = []
    for error in errors:
        line, tex, _ = items[error["index"]]
        message = error["message"].replace("KaTeX parse error: ", "")
        message = re.sub(r"(at position \d+):.*$", r"\1", message, flags=re.S).strip()
        shown = tex if len(tex) <= 60 else tex[:57] + "..."
        findings.append(Finding("must_fix", line, f"Formula $@{shown}$ will not render on the website: {message}."))
    return findings
