from fivehive_mcp.quality import checks, repair_candidates
from fivehive_mcp.scaffold import runs_html, scaffold
from fivehive_mcp.validation import validate_artifact


def chapter(text):
    return {'blocks': [{'type': 'paragraph', 'data': {'text': text}}]}


def test_benchmark_math_style_failures_are_actionable_and_code_is_exempt():
    text = r'$@\lim_{x\to0}f(x)+\frac{1}{2}+√(25)$'
    codes = {d['code'] for d in checks(chapter(text))}
    assert {'MISSING_DISPLAYSTYLE', 'USE_DFRAC', 'UNICODE_RADICAL', 'MISSING_LEFT_RIGHT'} <= codes
    assert not checks(chapter('<code>' + text + '</code>'))
    assert not checks(chapter(r'$@\displaystyle\lim_{x\to0}f\left(x\right)+\dfrac12+\sqrt{25}$'))


def test_source_scripts_survive_scaffolding_and_require_math_review():
    text = runs_html([{'content': 'f'}, {'content': '1', 'style': {'baselineOffset': 'SUBSCRIPT'}}, {'content': '(x)\n'}])
    assert text == 'f<sub>1</sub>(x)'
    assert 'HTML_SUB_SUP_MATH' in {d['code'] for d in checks(chapter(text))}


def test_empty_source_layout_has_valid_accounting_without_empty_blocks():
    source = {'normalized': [{'nodeId': 'blank', 'kind': 'paragraph', 'runs': [{'content': '\n'}], 'style': {'namedStyleType': 'HEADING_1'}}], 'assets': []}
    content, mapping, _, _ = scaffold(source, {})
    assert content['blocks'] == []
    findings = validate_artifact('chapter', content, {'sourceMap': mapping}, source)
    assert not any(d['code'] == 'SOURCE_NODE_UNMAPPED' for d in findings)


def test_escaped_table_newline_repair_preserves_latex_commands():
    source = {'normalized': [{'nodeId': 'n', 'kind': 'paragraph', 'runs': [{'content': 'First\nSecond\n'}]}]}
    content = chapter(r'First\nSecond $@x\neq y$')
    repaired, _ = repair_candidates(content, {'sourceMap': [{'nodeId': 'n', 'targetPointer': '/blocks/0/data/text'}]}, source)
    assert repaired['blocks'][0]['data']['text'] == 'First\nSecond $@x\\neq y$'
