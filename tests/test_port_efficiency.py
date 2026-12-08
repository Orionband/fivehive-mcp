"""Reduce model round trips without accepting source or render damage."""
import json
from types import SimpleNamespace

from fivehive_mcp import port,port_tools
from fivehive_mcp.fhm.lint import align,lint
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.predraft import build_predraft
from test_port import snapshot,FakeClient

HEAD='---\ntype: mcq-set\ntitle: Set\nauthors: Writer\ntime: 30\n---\n\n'
Q='::: question mcq\n{stem}\n- [x] First\n- [ ] Second\nexplanation:\nA is correct. Supplied reason.\nB is incorrect. Supplied reason.\n:::\n'


def test_shared_stimulus_relocation_keeps_per_question_fidelity():
    passage='Questions 1–2 refer to this passage.\nThe sample has two intact layers.'
    reference=HEAD+''.join(Q.format(stem=f'Prompt {i}?\ncontent:\n{passage}\nstem:') for i in [1,2])+Q.format(stem='Prompt 3?')
    draft=HEAD+'::: stimulus\n'+passage+'\n:::\n'+''.join(Q.format(stem=f'Prompt {i}?') for i in [1,2,3])
    assert not align(parse_document(draft),parse_document(reference))
    damaged=draft.replace('two intact layers','three intact layers')
    assert align(parse_document(damaged),parse_document(reference))
    wrong=draft.replace('Questions 1–2','Questions 1–3')
    assert align(parse_document(wrong),parse_document(reference))


def test_shared_figures_may_repeat_in_owned_assessment_fields():
    text=HEAD+Q.format(stem='First?\n[image 1]\n[image 2]')+Q.format(stem='Second?\n[image 1]\n[image 2]')
    assert not any('source order' in f.message for f in lint(text,expected_images=[1,2]))
    assert any('Source image 3 is missing' in f.message for f in lint(text,expected_images=[1,2,3]))


def test_question_reference_ranges_are_not_mathematical_quantities():
    text=HEAD+Q.format(stem='Questions 15–16 refer to this cell. What is measured?')
    assert not any('number 16' in f.message for f in lint(text))


def test_stimulus_cannot_leak_before_the_named_range():
    from fivehive_mcp.fhm.parse import compile_document
    text=HEAD+'::: stimulus\nQuestions 2–3 refer to this passage.\nShared setup.\n:::\n'+''.join(Q.format(stem=f'Prompt {i}?') for i in [1,2,3,4])
    _,compiled=compile_document(text)
    assert [bool(q['content']['value']) for q in compiled.content['questions']]==[False,True,True,False]
    text=text.replace('refer to','deal with')
    _,compiled=compile_document(text)
    assert [bool(q['content']['value']) for q in compiled.content['questions']]==[False,True,True,False]


def test_import_bounds_shared_setup_without_requiring_a_specific_verb():
    from test_assessment_porting import p
    nodes=[p('Questions 1–2 deal with the following passage.'),p('The source setup.')]
    for i in range(1,4):nodes += [p(f'{i}. Prompt?'),p('A. First'),p('B. Second'),p('Answer: A')]
    r=build_predraft({'title':'Set','normalized':nodes,'assets':[]},'mcq-set')
    doc=parse_document(r.text);qs=[q for q in doc.blocks if q['t']=='question']
    assert [any('source setup' in value for _,value in q['content']) for q in qs]==[True,True,False]


def test_bold_frq_part_labels_are_structure_not_mathematical_variables():
    from test_assessment_porting import p
    question=p('Question 1',True);part=p('(b) Explain the result.')
    part['runs'][0]['style']={'bold':True}
    r=build_predraft({'title':'FRQ','normalized':[question,part,p('P1 (1 point): Supplied rubric.')],'assets':[]},'frq-set')
    block=next(b for b in parse_document(r.text).blocks if b['t']=='frq')
    prompt=' '.join(v for _,v in block['parts'][0]['prompt'])
    assert 'Explain' in prompt and '(b)' not in prompt and 'boldsymbol' not in prompt


def test_legacy_repeated_part_label_does_not_create_a_fidelity_loop():
    reference=HEAD.replace('mcq-set','frq-set')+'::: frq\npart B: Explain the result.\ncriterion (1 point): Source rubric.\n:::\n'
    old=reference.replace('Explain the result.',r'**($@\boldsymbol{b}$) Explain the result.**')
    assert not align(parse_document(old),parse_document(reference))
    assert align(parse_document(old.replace('boldsymbol{b}','boldsymbol{c}')),parse_document(reference))


def test_table_numbers_and_explicit_measurement_units_are_ready_at_import():
    from fivehive_mcp.fhm.predraft import _native_table,inline_fhm,Group
    table={'rows':[[{'paragraphs':[[{'content':'450','style':{}}]]},{'paragraphs':[[{'content':'32','style':{}}]]}]]}
    assert '$@450$' in _native_table(table,{},rich=True)
    assert '$@32$' in _native_table(table,{},rich=True)
    assert inline_fhm([Group('5'),Group(' µm')])==r'$@\qty{5}{\mu m}$'
    assert inline_fhm([Group('450 nm')])==r'$@\qty{450}{nm}$'
    from fivehive_mcp.fhm.mathconv import join_measurements
    link='[a](https://example.test/$@5$ µm)'
    assert join_measurements(link)==link


def test_shifted_unique_review_matches_content_without_accepting_changed_scope(tmp_path):
    c=SimpleNamespace(data_dir=tmp_path/'data')
    r=port.start(c,snapshot=snapshot(tmp_path),content_type='article',destination={})
    finding=next(f for f in port.check(c,r['job'])['_findings'] if f.kind=='ask_user')
    assert 'Review recorded' in port.review_finding(c,r['job'],finding.line+3,finding.message,'user-decision','User chose blank author.')


def test_source_figure_cannot_move_to_another_question_unnoticed(tmp_path):
    from fivehive_mcp.fhm.assessment_coverage import findings
    reference=HEAD+Q.format(stem='First?\n[image 1]')+Q.format(stem='Second?')
    (tmp_path/'reference.md').write_text(reference,encoding='utf-8')
    draft=HEAD+Q.format(stem='First?')+Q.format(stem='Second?\n[image 1]')
    problems=findings(tmp_path,{},'mcq-set',draft,{})
    assert sum(f.code=='SOURCE_IMAGE_OWNERSHIP' for f in problems)==2


def test_import_exposes_approved_settings_image_dimensions_and_whole_draft(tmp_path):
    c=SimpleNamespace(data_dir=tmp_path/'data')
    port_tools.remember_settings(c,'doc','t',30,True)
    result=port.start(c,snapshot=snapshot(tmp_path),content_type='mcq-set',destination={})
    assert any('user' in line.lower() and '30' in line for line in result['appliedSettings'])
    assert result['sourceImageFiles'][0]['width']==8
    assert result['sourceImageFiles'][0]['height']==8
    port.write_text(c,result['job'],'\n'.join('Row '+str(i) for i in range(1,451)))
    assert '450| Row 450' in port.read_text(c,result['job'])


def test_review_notes_do_not_repeat_rendering_unchanged_content(tmp_path):
    c=SimpleNamespace(data_dir=tmp_path/'data',website_base_url='http://localhost:3000')
    r=port.start(c,snapshot=snapshot(tmp_path),content_type='article',destination={})
    port.edit_text(c,r['job'],'Plants need water','Plants need rain')
    calls=[]
    def render(*args):
        calls.append(args)
        return {'status':'checked','diagnostics':[],'observations':{}}
    client=FakeClient()
    first=port.finish(c,client,r['job'],render_check=render,verification_key='renderer-one')
    finding=next(f for f in port.check(c,r['job'])['_findings'] if f.kind=='source_warning')
    port.review_finding(c,r['job'],finding.line,finding.message,'agent-override','Explicitly disclose this test difference.')
    second=port.finish(c,client,r['job'],render_check=render,verification_key='renderer-one')
    assert first['status']=='staged' and second['reusedRender']
    assert len(calls)==1
    assert any('Explicitly disclose' in d['message'] for _,payload,_ in client.posts if 'diagnostics' in payload for d in payload['diagnostics'])
