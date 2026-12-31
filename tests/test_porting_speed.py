"""Speed fixes must remove duplicate work without accepting content damage."""
import pytest

from fivehive_mcp.fhm.lint import Finding, align, lint, report
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.predraft import build_predraft

HEAD = '---\ntype: article\ntitle: Lesson\nauthors: Writer\n---\n\n'


@pytest.mark.parametrize('source,expected', [
    ('$Q$', '$@Q$'), ('$Q > K$', '$@Q > K$'),
    (r'$@P=left[A\right]RT$', r'$@P=\left[A\right]RT$'),
    (r'$@x=\ unit { M }$', r'$@x=\unit{ M }$'),
    (r'$@\\dfrac{1}{2}$', r'$@\dfrac{1}{2}$'),
    (r'$@$@x=2$', r'$@x=2$'),
    (r'The constant is $@K_c.', r'The constant is $@K_c$.'),
    (r'$@x=0.500\unit{atm}', r'$@x=0.500\unit{atm}$'),
    (r'$@x=\n0.180$', r'$@x= 0.180$'),
    (r'$@\begin{array}{c}x\\y\end{matrix}$', r'$@\begin{array}{c}x\\y\end{array}$'),
    (r'$@\begin{array}{c}x\\y$', r'$@\begin{array}{c}x\\y\end{array}$'),
    ('$@\\ce｛OCl^{-}(aq)}$', r'$@\ce{OCl^{-}(aq)}$'),
    (r'$@x__\text{eq}=2$', r'$@x_\text{eq}=2$'),
    (r'$@\ce{NH4+(aq)}}$', r'$@\ce{NH4+(aq)}$'),
    ('$@K=\\fr\n\nac{x}{y}$', r'$@K=\frac{x}{y}$'),
])
def test_safe_syntax_repairs_happen_without_model_edits(source, expected):
    from fivehive_mcp.fhm.syntax import normalize_math
    assert normalize_math(source) == expected
    assert normalize_math(expected) == expected


def test_safe_syntax_repairs_leave_currency_urls_and_real_row_breaks():
    from fivehive_mcp.fhm.syntax import normalize_math
    text = r'Price $20. `\ unit { M }` https://example.org/$Q$ $@\begin{array}{c}a\\b\end{array}$'
    assert normalize_math(text) == text
    assert normalize_math('Price $20 and compare $Q$.') == 'Price $20 and compare $@Q$.'
    assert normalize_math(r'An unfinished $@x requires discussion.') == r'An unfinished $@x$ requires discussion.'


def test_consistent_array_layout_repairs_preserve_cell_values():
    from fivehive_mcp.fhm.syntax import normalize_math
    assert normalize_math(r'$@\begin{array}{c}a&b\\c&d\end{array}$') == r'$@\begin{array}{cc}a&b\\c&d\end{array}$'
    assert normalize_math(r'$@\begin{array}{cc}\text{Reaction}\&N_2\\0&1\end{array}$') == r'$@\begin{array}{cc}\text{Reaction}&N_2\\0&1\end{array}$'
    legitimate = r'$@\begin{array}{c}\text{A\&B}\\x\end{array}$'
    assert normalize_math(legitimate) == legitimate


def test_adjacent_valid_math_spans_are_not_stray_dollars():
    from fivehive_mcp.fhm.syntax import residual
    assert '$' not in residual(r'$@Q$ = $@+$$@\infty$')


def test_complete_report_does_not_require_another_validation():
    text = report([Finding('must_fix', n, 'Repair the formula.') for n in range(1, 101)])
    assert '100 to fix' in text
    assert '100' in text and 'check again' not in text
    assert 'Repair the formula.' in text


def test_raw_urls_are_protected_but_visible_link_labels_are_checked():
    findings = lint(HEAD + 'https://upload.wikimedia.org/%B3.png\n')
    assert not any('B3' in f.message for f in findings)
    assert any('B3' in f.message for f in lint(HEAD + '[B3](https://example.test)\n'))


def test_format_repairs_do_not_change_source_meaning():
    source = HEAD + r'The angle is $ @\left(pi\right)$.'
    draft = HEAD + r'The angle is $@\left(\pi\right)$.'
    assert not align(parse_document(draft), parse_document(source))


def test_escaped_source_math_is_decoded_before_comparison():
    source = HEAD + r'The pressure is $ @\\left(P_\\ce{H2}\\right) \\unit{atm}$.'
    draft = HEAD + r'The pressure is $@\left(P_\ce{H2}\right)\unit{atm}$.'
    assert not align(parse_document(draft), parse_document(source))


def test_relocated_explanations_do_not_look_deleted_or_added():
    source = HEAD + 'A is incorrect. Salt harms roots.\n\nB is correct. Water is needed.\n'
    draft = HEAD + 'B is correct. Water is needed.\n\nA is incorrect. Salt harms roots.\n'
    assert not align(parse_document(draft), parse_document(source))
    changed = draft.replace('Water is needed.', 'Water is unnecessary.')
    assert any(f.kind == 'must_fix' for f in align(parse_document(changed), parse_document(source)))


def test_explanations_cannot_be_swapped_between_questions():
    def question(prompt, explanation):
        return f'::: question mcq\n{prompt}\n- [x] Yes\n- [ ] No\nexplanation:\n{explanation}\n:::\n'
    source = HEAD + question('Does water help?', 'A is correct. Water supports growth.') + question('Does light help?', 'A is correct. Light supports photosynthesis.')
    draft = HEAD + question('Does water help?', 'A is correct. Light supports photosynthesis.') + question('Does light help?', 'A is correct. Water supports growth.')
    assert any(f.kind == 'must_fix' for f in align(parse_document(draft), parse_document(source)))


def test_missing_duplicate_sentence_is_still_detected():
    source = HEAD + 'Keep this sentence.\n\nKeep this sentence.\n'
    assert any(f.kind == 'must_fix' for f in align(parse_document(HEAD + 'Keep this sentence.\n'), parse_document(source)))


@pytest.mark.parametrize('source,draft', [
    (r'If $Q > K$, form reactants.', r'If $@Q > K$, form reactants.'),
    (r'$@P = left[A\right]RT$', r'$@P = \left[A\right]RT$'),
    (r'$@K = \dfrac{1}{2$', r'$@K = \dfrac{1}{2}$'),
    (r'$ @K=\\frac{1}{2}', r'$@K=\dfrac{1}{2}$'),
])
def test_broken_source_math_does_not_demand_restoring_damage(source, draft):
    findings = align(parse_document(HEAD + draft), parse_document(HEAD + source))
    assert not any(f.kind == 'must_fix' for f in findings)
    assert not any('groupstart' in f.message or 'groupend' in f.message for f in findings)


def test_broken_source_math_does_not_hide_changed_values_or_prose():
    source = HEAD + r'Water is required. $@K=\dfrac{1}{2$'
    for changed in [r'Water is required. $@K=\dfrac{1}{3}$', r'Water is optional. $@K=\dfrac{1}{2}$']:
        assert any(f.kind == 'must_fix' for f in align(parse_document(HEAD + changed), parse_document(source)))


@pytest.mark.parametrize('original,changed', [
    (r'$@x=2$', r'$@x=3$'), (r'$@x<2$', r'$@x>2$'),
    (r'$@x^{2}$', r'$@x_{2}$'), (r'$@\sqrt{x}$', r'$@x$'),
    (r'$@\sqrt{x+y}$', r'$@\sqrt{x}+y$'),
    (r'$@\vec{x}$', r'$@x$'),
    (r'$@\ce{2H2 + O2 -> 2H2O}$', r'$@\ce{H2 + O2 -> 2H2O}$'),
    (r'$@x=1.5$', r'$@x=15$'),
    (r'$@f[x]$', r'$@fx$'),
])
def test_math_mutations_remain_confirmed_defects(original, changed):
    assert any(f.kind == 'must_fix' for f in align(parse_document(HEAD + changed), parse_document(HEAD + original)))


def test_answer_key_with_repeated_choices_and_separate_verdicts():
    def p(text):
        return {'kind': 'paragraph', 'style': {'namedStyleType': 'NORMAL_TEXT'}, 'runs': [{'content': text, 'style': {}}]}
    source = {'title': 'Lesson', 'normalized': [p(t) for t in [
        'Practice Questions:', '1. Which helps plants?', 'A. Salt', 'B. Water',
        '2. Which harms plants?', 'A. Salt', 'B. Water', 'Answer Key:',
        'Question 1:', 'A.) Salt', 'Incorrect. Salt harms roots.', 'B.) Water', 'Correct. Water is needed.',
        'Question 2:', 'A.) Salt', 'Correct. Salt harms roots.', 'B.) Water', 'Incorrect. Water is needed.',
    ]]}
    result = build_predraft(source, content_type='article')
    doc = parse_document(result.text)
    questions = [b for b in doc.blocks if b['t'] == 'question']
    assert len(questions) == 2
    assert [c['correct'] for c in questions[0]['choices']] == [False, True]
    assert [c['correct'] for c in questions[1]['choices']] == [True, False]
    assert 'A is incorrect.' in result.text and 'B is correct.' in result.text
    assert '**Answer Key' not in result.text


def test_explanation_labels_are_equivalent_but_wrong_keys_are_not():
    source = HEAD + '::: question mcq\nWhich helps?\n- [ ] Salt\n- [x] Water\nexplanation:\nA.) Incorrect. Salt harms roots.\nB.) Correct. Water is needed.\n:::\n'
    draft = source.replace('A.) Incorrect.', 'A is incorrect.').replace('B.) Correct.', 'B is correct.')
    assert not align(parse_document(draft), parse_document(source))
    wrong = draft.replace('- [ ] Salt', '- [x] Salt').replace('- [x] Water', '- [ ] Water')
    assert any(f.kind == 'must_fix' for f in align(parse_document(wrong), parse_document(source)))


def test_ordered_summary_key_is_attached_without_inventing_rationales():
    def p(text):
        return {'kind':'paragraph','style':{'namedStyleType':'NORMAL_TEXT'},'runs':[{'content':text,'style':{}}]}
    result=build_predraft({'title':'Lesson','normalized':[p(t) for t in [
        'Practice Questions:', '1. Which helps?', 'A. Salt', 'B. Water',
        'Answer Key:', 'Answer B is correct: water is needed. Answer A harms roots.',
    ]]})
    q=next(b for b in parse_document(result.text).blocks if b['t']=='question')
    assert [c['correct'] for c in q['choices']]==[False,True]
    assert result.text.rstrip().endswith('explanation:\nB is correct: water is needed.\n\nA harms roots.\n:::')


def test_changed_choice_restatement_is_preserved_not_silently_dropped():
    def p(text):
        return {'kind':'paragraph','style':{'namedStyleType':'NORMAL_TEXT'},'runs':[{'content':text,'style':{}}]}
    r=build_predraft({'title':'Lesson','normalized':[p(t) for t in [
        'Practice Questions:', '1. Which helps?', 'A. Salt', 'B. Water',
        'Answer Key:', 'Question 1:', 'A.) Sodium salt', 'Incorrect. Harms roots.',
        'B.) Water', 'Correct. Needed.',
    ]]})
    assert 'Sodium salt' in r.text
    assert any('restated differently' in n for n in r.notes)
