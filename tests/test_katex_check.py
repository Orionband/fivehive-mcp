"""Local KaTeX rendering of draft formulas with the website's build and macros."""

import json
import re
import shutil
from pathlib import Path

import pytest

from fivehive_mcp.fhm import katex_check

HEAD = "---\ntype: article\ntitle: T\nauthors: A\n---\n\n"
DRAFT = HEAD + (
    "Good $@\\ce{H2O}$, $@5\\unit{m}$, $@\\qty{3}{s}$ and $@\\Real$.\n\n"
    "Bad $@\\frac{1}{$ here.\n\n"
    "Unknown $@\\foo x$.\n\n"
    "::: math\n\\begin{bmatrix}1&2\\\\3&4\\end{bmatrix}\n:::\n\n"
    "```\n$@\\notmath$\n```\n"
)
WEBSITE = Path(__file__).resolve().parents[2] / "website"


def payload(text):
    items = katex_check.formulas(text)
    return json.dumps({"macros": katex_check.MACROS, "items": [{"tex": t, "display": d} for _, t, d in items]})


def test_formulas_have_lines_display_flags_and_skip_code():
    items = katex_check.formulas(DRAFT)
    assert (13, "\\begin{bmatrix}1&2\\\\3&4\\end{bmatrix}", True) in items
    assert all("notmath" not in tex for _, tex, _ in items)
    assert {line for line, tex, _ in items if "foo" in tex} == {11}


@pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
def test_node_reports_only_broken_formulas_by_line():
    findings = katex_check.render_findings(DRAFT)
    assert [(f.kind, f.line) for f in findings] == [("must_fix", 9), ("must_fix", 11)]
    assert "Undefined control sequence: \\foo at position 1." in findings[1].message


def test_chromium_matches_node(monkeypatch):
    chromium = katex_check._run_chromium(payload(DRAFT))
    if chromium is None:
        pytest.skip("Chromium is not available")
    assert [e["index"] for e in chromium] == [4, 5]
    if shutil.which("node"):
        assert katex_check._run_node(payload(DRAFT)) == chromium


def test_unavailable_renderers_give_a_hint_not_an_error(monkeypatch):
    monkeypatch.setattr(katex_check, "_run_node", lambda _: None)
    monkeypatch.setattr(katex_check, "_run_chromium", lambda _: None)
    [finding] = katex_check.render_findings(DRAFT)
    assert finding.kind == "optional" and "finish_port" in finding.message


@pytest.mark.skipif(not WEBSITE.is_dir(), reason="website repository is not alongside")
def test_bundle_matches_the_website_katex_version_and_macros():
    version = json.loads((WEBSITE / "node_modules" / "katex" / "package.json").read_text(encoding="utf-8"))["version"]
    bundled = (Path(katex_check.__file__).parents[1] / "resources" / "katex" / "VERSION").read_text().strip()
    assert bundled == version
    config = (WEBSITE / "src" / "lib" / "katexConfig.ts").read_text(encoding="utf-8")
    macros = {k.replace("\\\\", "\\"): v.replace("\\\\", "\\") for k, v in re.findall(r'"(\\\\\w+)":\s*"((?:[^"\\]|\\.)*)"', config)}
    assert macros == katex_check.MACROS
