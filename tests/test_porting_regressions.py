import pytest
from fivehive_mcp.fhm.mathconv import convert_prose
from fivehive_mcp.fhm.autofix import autofix_text
from fivehive_mcp.fhm.lint import lint
from fivehive_mcp.fhm.predraft import build_predraft

HEAD = '---\ntype: article\ntitle: Example\nauthors: Author\n---\n\n'

def para(text, *, ordered=False, heading=None):
    return dict(kind='paragraph', nodeId=text, runs=[{'content':text+'\n','style':{}}],
                style={'namedStyleType':heading or 'NORMAL_TEXT'},
                **({'bullet':{'listId':'l','nestingLevel':0},'listDefinition':{'nestingLevels':[{'glyphType':'DECIMAL'}]}} if ordered else {}))

def test_url_and_currency_are_not_math():
    url='https://commons.wikimedia.org/wiki/File:%D8%B3.png'
    assert convert_prose(url)==url
    assert convert_prose('It costs $20 or $1,250.00.')=='It costs $20 or $1,250.00.'

@pytest.mark.parametrize('source',[r'$ @x^2$', '$＠x^2$', '$\u200b@x^2$', '$$x^2$$', '$@$@x^2$$', r'\$@x^2$'])
def test_recover_delimiters_before_conversion(source):
    fixed,_=autofix_text(HEAD+source)
    assert fixed.endswith('$@x^2$')
    assert autofix_text(fixed)[0]==fixed
    converted=convert_prose(source)
    assert '$@$@' not in converted and '$@2$' not in converted

def test_residual_dollars_raw_commands_and_missing_chemistry_backslash():
    for value in ['A stray $ remains.', r'f\left(x\right)', '$@ce{O2}$']:
        assert any(f.kind=='must_fix' for f in lint(HEAD+value)),value
    assert not any(f.kind=='must_fix' for f in lint(HEAD+'It costs $20 or $1,250.00.'))

def test_numbered_choices_and_parenthesized_verdicts():
    nodes=[para('Practice Questions',heading='HEADING_1')]
    for n in range(1,4):
        nodes += [para(f'{n}. Which material is needed?',ordered=True),
                  *[para(f'{k}. {v}',ordered=True) for k,v in enumerate(['Water','Salt','Sand','Rock'],1)],
                  para('Answer: A'),para('(A) is correct. Water is needed.'),
                  para('(B) is incorrect. Salt is unsuitable.'),para('(C) is incorrect. Sand is unsuitable.'),para('(D) is incorrect. Rock is unsuitable.')]
    result=build_predraft({'title':'Example','normalized':nodes,'assets':[]})
    assert result.text.count('::: question mcq')==3
    assert result.text.count('A is correct. Water is needed.')==3

def test_clear_frq_without_solution_becomes_card():
    result=build_predraft({'title':'Example','assets':[],'normalized':[
        para('Practice Questions',heading='HEADING_1'),para('1. Explain why the process occurs.',ordered=True)]})
    assert '::: question frq' in result.text
    assert any('solution' in n.lower() for n in result.notes)

def test_array_column_overflow_is_reported():
    assert any(f.kind=='must_fix' and 'column' in f.message.lower() for f in lint(HEAD+r'$@\begin{array}{cc}a&b&c\\d&e&f\end{array}$'))
    valid_multi = r'$@\begin{array}{cc}\multicolumn{2}{c}{\text{A \& B}}\\x&y\end{array}$'
    assert not any('column' in f.message.lower() for f in lint(HEAD + valid_multi))

def test_written_question_parts_are_not_selectable_choices():
    nodes=[para('Practice',heading='HEADING_1'),
        para('1. Convert the point into polar form.',ordered=True),
        para('Part A: Find its radius.',ordered=True),
        para('Part B: Find its angle.',ordered=True),
        para('Part C: Justify its quadrant.',ordered=True),
        para('Part D: Give an equivalent point.',ordered=True),
        para('Answer Key',heading='HEADING_1'),para('PROBLEM #1'),para('The supplied solution.')]
    result=build_predraft({'title':'Example','normalized':nodes,'assets':[]})
    assert '::: question mcq' not in result.text
    assert 'Part A' in result.text and 'Part D' in result.text

def test_currency_code_paths_and_array_rows_remain_distinct():
    for text in [r'Use C:\work\$draft.', r'Visit https://example.test/$path.',
                 r'$@\begin{array}{cc}x&y\\z&w\end{array}$', 'Pay $20, then $1,250.00.']:
        assert not any(f.kind=='must_fix' and 'dollar sign' in f.message for f in lint(HEAD+text)),text


def test_trailing_at_orphan_ce_and_author_handle_heading():
    fixed, _ = autofix_text(HEAD + 'Value $@x^2@$ here.')
    assert '$@x^2$' in fixed and '@$' not in fixed
    assert any(f.kind == 'must_fix' for f in lint(HEAD + 'Dissolve ce{O2} in water.'))
    assert any(f.kind == 'must_fix' for f in lint(HEAD + r'Rate 2\timse 3.'))
    assert any(f.kind == 'optional' and 'space' in f.message.lower() for f in lint(HEAD + r'Use $@\ce{CO2}$from air.'))
    no_author = '---\ntype: article\ntitle: Example\nauthors: \n---\n\n# redflame\n\nBody text.'
    assert any(f.kind == 'ask_user' and 'redflame' in f.message for f in lint(no_author))


def test_three_choice_multi_sentence_flat_list_and_shared_stimulus_and_topics():
    nodes = [
        para('Topic 7.7: Equilibrium', heading='HEADING_1'),
        para('Previously in Topic 7.3 we studied Q.'),
        para('Practice Questions', heading='HEADING_1'),
        para('Questions 1-2 refer to the following setup.'),
        para('A sealed flask contains gas.'),
        para('1. First stem with context. Identify the shift?', ordered=True),
        *[para(f'{k}. {v}', ordered=True) for k, v in enumerate(['Forward', 'Reverse', 'No change'], 1)],
        para('2. Second stem. Determine the rate?', ordered=True),
        *[para(f'{k}. {v}', ordered=True) for k, v in enumerate(['Increases', 'Decreases', 'Unchanged'], 1)],
        para('Answers', heading='HEADING_1'),
        para('1. A is correct. Forward shift. B is incorrect. Not reverse. C is incorrect. Changes.'),
        para('2. B is correct. Decreases. A is incorrect. Not up. C is incorrect. Changes.'),
    ]
    result = build_predraft({'title': 'Topic 7.7: Equilibrium', 'normalized': nodes, 'assets': []})
    assert 'topics: 7.7\n' in result.text and '7.3' not in [l for l in result.text.splitlines() if l.startswith('topics:')][0]
    assert result.text.count('::: question mcq') == 2
    assert result.text.count('A sealed flask contains gas.') == 2


def test_mismatched_answers_section_is_reported_not_guessed():
    nodes = [
        para('Practice Questions', heading='HEADING_1'),
        para('1. First?'),
        para('A. One'), para('B. Two'),
        para('2. Second?'),
        para('A. Three'), para('B. Four'),
        para('Answers', heading='HEADING_1'),
        para('1. A is correct. One. B is incorrect. Not two.'),
        para('1. B is correct. Duplicate one.'),
    ]
    result = build_predraft({'title': 'Example', 'normalized': nodes, 'assets': []})
    assert any('did not map cleanly' in n.lower() or 'could not be matched' in n.lower() for n in result.notes)
