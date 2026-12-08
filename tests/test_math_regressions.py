from fivehive_mcp.quality import checks, repair_candidates
from fivehive_mcp.scaffold import runs_html


def chapter(text):
    return {'blocks': [{'type': 'paragraph', 'data': {'text': text}}]}


def test_detects_valid_but_wrong_math_and_unwrapped_subscripts():
    assert 'DOUBLED_MATH_COMMAND' in {d['code'] for d in checks(chapter(r'$@\\left\\|v(t)\\right\\|$'))}
    for expression in [r'v_{y}(t)<0', r'\langle x,y\rangle', r'\sin(t)', r'\lim_{x\to0}', r'x^{2}', r'\|v(t)\|']:
        assert 'ORPHAN_MATH' in {d['code'] for d in checks(chapter(expression))}, expression
    assert not checks(chapter(r'Cost $25. <code>x_{i}</code> $@\begin{array}{cc}1&2\\3&4\end{array}$'))


def test_soft_line_break_is_preserved_as_a_line_break():
    assert runs_html([{'content': 'First\vSecond'}]) == 'First<br>Second'
    content = chapter('First\vSecond')
    snapshot = {'normalized': [{'nodeId': 'n', 'kind': 'paragraph', 'runs': [{'content': 'First\vSecond'}]}]}
    manifest = {'sourceMap': [{'nodeId': 'n', 'targetPointer': '/blocks/0/data/text'}]}
    repaired, changes = repair_candidates(content, manifest, snapshot)
    assert repaired['blocks'][0]['data']['text'] == 'First<br>Second'
    assert changes and not repair_candidates(repaired, manifest, snapshot)[1]


def test_docs_paragraph_terminator_does_not_become_extra_html_break():
    assert runs_html([{'content': 'First\nSecond\n'}]) == 'First<br>Second'
    assert runs_html([{'content': 'Styled '}, {'content': 'end\n', 'style': {'bold': True}}]) == 'Styled <b>end</b>'
    assert runs_html([{'content': '\n', 'style': {'bold': True}}]) == ''


def test_reports_nested_delimiters_and_option_prefixes():
    assert 'MATH_DELIMITERS' in {d['code'] for d in checks(chapter('$@x + $@y$'))}
    content = {'questions': [{'type': 'mcq', 'topic': '', 'options': [{'id': '1', 'value': {'value': 'A. $@2$'}}]}]}
    assert {'OPTION_LABEL_PREFIX', 'MISSING_TOPIC'} <= {d['code'] for d in checks(content)}


def test_source_backed_command_escape_repair_preserves_array_row_breaks():
    text=r'If v_{y}(t)<0, use $@\\left\\|v(t)\\right\\|$.'
    snapshot={'normalized':[{'nodeId':'n','kind':'paragraph','runs':[{'content':text}]}]}
    mapping={'sourceMap':[{'nodeId':'n','targetPointer':'/blocks/0/data/text'}]}
    repaired,changes=repair_candidates(chapter(text),mapping,snapshot)
    assert repaired['blocks'][0]['data']['text']==r'If $@v_{y}(t)<0$, use $@\left\|v(t)\right\|$.'
    assert changes and changes[0]['requiresRenderCheck']
    array=r'$@\begin{array}{cc}1&2\\3&4\end{array}$'
    snapshot['normalized'][0]['runs'][0]['content']=array
    assert not repair_candidates(chapter(array),mapping,snapshot)[1]
