from fivehive_mcp.fhm.parse import compile_document, parse_document
from fivehive_mcp.fhm.assessments import render_mcq_set
from fivehive_mcp.fhm.predraft import build_predraft

HEAD='---\ntype: mcq-set\ntitle: Sample\nauthors: Writer\ntime: 30\n---\n\n'


def p(text,heading=False):
    return {'kind':'paragraph','nodeId':text,'style':{'namedStyleType':'HEADING_1' if heading else 'NORMAL_TEXT'},'runs':[{'content':text+'\n','style':{}}]}


def test_table_in_assessment_field_survives_compile_and_readback():
    text=HEAD+'::: question mcq\nWhat does the table show?\n- [x] First\n- [ ] Second\ncontent:\n| Item | Value |\n| --- | --- |\n| A | $@2$ |\nexplanation:\nFrom the supplied table.\n:::\n'
    _,compiled=compile_document(text)
    value=compiled.content['questions'][0]['content']['value']
    assert '<table>' in value and '<th>Item</th>' in value and '<td>$@2$</td>' in value
    rendered=render_mcq_set(compiled.content,compiled.metadata)
    _,again=compile_document(rendered)
    assert again.content['questions'][0]['content']['value']==value


def test_image_choice_question_cannot_swallow_next_question():
    nodes=[p('1. Which diagram is correct?'),{'kind':'paragraph','nodeId':'fig','runs':[{'kind':'image','assetId':'fig'}]},
           p('2. Which value is correct?'),p('A. First'),p('B. Second'),p('Answer: B')]
    result=build_predraft({'title':'Set','normalized':nodes,'assets':[{'assetId':'fig','nodeId':'fig'}]},'mcq-set')
    assert 'Which diagram is correct?' in result.text
    assert 'Which value is correct?' in result.text
    questions=[b for b in parse_document(result.text).blocks if b['t']=='question']
    assert len(questions)==2


def test_shared_stimulus_expires_after_explicit_range():
    text=HEAD+'::: stimulus\nQuestions 1–2 refer to this passage.\nShared passage.\n:::\n'
    for i in range(1,4):text+=f'::: question mcq\nQuestion {i}?\n- [x] Yes\n- [ ] No\nexplanation:\nYes.\n:::\n'
    _,compiled=compile_document(text)
    qs=compiled.content['questions']
    assert 'Shared passage' in qs[0]['content']['value'] and 'Shared passage' in qs[1]['content']['value']
    assert not qs[2]['content']['value']


def test_explicit_frq_headings_and_inline_parts_remain_separate():
    nodes=[]
    for i in range(1,4):nodes += [p(f'Question {i}',True),p('Supplied setup.'),p('(a) Explain the result.'),p('P1 (2 points): Supplied criterion.')]
    result=build_predraft({'title':'FRQ','normalized':nodes,'assets':[]},'frq-set')
    doc=parse_document(result.text);qs=[b for b in doc.blocks if b['t']=='frq']
    assert len(qs)==3
    assert all(len(q['parts'])==1 and q['parts'][0]['criteria'][0]['points']==2 for q in qs)


def test_crop_batch_preserves_original_and_accounts_for_source_figure(tmp_path):
    from types import SimpleNamespace
    from pathlib import Path
    from test_port import snapshot
    from fivehive_mcp import port,port_tools
    from PIL import Image
    config=SimpleNamespace(data_dir=tmp_path/'data')
    source=snapshot(tmp_path);original=Path(source['assets'][0]['localPath']).read_bytes()
    result=port.start(config,snapshot=source,content_type='mcq-set',destination={},time_minutes=30)
    port.write_text(config,result['job'],HEAD+'::: question mcq\nWhich diagram?\n[image 1]\n- [x] A\n- [ ] B\n- [ ] C\n- [ ] D\nexplanation:\nA is supplied as correct.\n:::\n')
    crops=[{'image':1,'question':1,'choice':letter,'box':[i%2*4,i//2*4,i%2*4+4,i//2*4+4]} for i,letter in enumerate('ABCD')]
    output=port_tools.crop_choices(config,result['job'],crops)
    numbers=[c['image'] for c in output['crops']]
    assert len(set(numbers))==4 and all(Image.open(c['path']).size==(4,4) for c in output['crops'])
    assert Path(source['assets'][0]['localPath']).read_bytes()==original
    assert [c['image'] for c in port_tools.crop_choices(config,result['job'],crops)['crops']]==numbers
    port_tools.confirm_crops(config,result['job'],numbers,'All labels and diagram regions checked against source.',True)
    checked=port.check(config,result['job'])
    assert not any('Source image 1 is missing' in f.message for f in checked['_findings'])
    assert len(checked['_compiled'].images)==4
    assert not any('missing' in f.message or 'outside math' in f.message for f in checked['_findings'])


def test_batch_copy_retains_source_text_and_correct_question_field(tmp_path):
    from types import SimpleNamespace
    from test_port import snapshot
    from fivehive_mcp import port,port_tools
    config=SimpleNamespace(data_dir=tmp_path/'data')
    result=port.start(config,snapshot=snapshot(tmp_path),content_type='mcq-set',destination={},time_minutes=30)
    port.write_text(config,result['job'],HEAD+'::: question mcq\nPrompt?\n- [x] A\n- [ ] B\nexplanation:\n:::\n')
    fragments=port_tools.source_fragments(config,result['job']);n=next(f['number'] for f in fragments if 'Plants need' in f['text'])
    port_tools.copy_fragments(config,result['job'],[{'question':1,'field':'explanation','source_start':n,'source_end':n}])
    root,_=port.resolve_job(config,result['job']);q=next(b for b in parse_document((root/'draft.md').read_text()).blocks if b['t']=='question')
    assert 'Plants need water' in q['explanation'][0][1]
    from fivehive_mcp.fhm.assessment_coverage import findings
    original=(root/'draft.md').read_text(encoding='utf-8')
    source=__import__('json').loads((root/'source.json').read_text(encoding='utf-8'))
    assert not any(f.code=='SOURCE_COPY_CHANGED' for f in findings(root,source,'mcq-set',original,{}))
    # Moving lines elsewhere does not invalidate a copy, but changing the
    # copied field does, even though all the original words exist elsewhere.
    changed=original.replace('Plants need water','Plants need sunlight')+'\nPlants need water\n'
    assert any(f.code=='SOURCE_COPY_CHANGED' for f in findings(root,source,'mcq-set',changed,{}))


def test_inline_key_verdict_does_not_mark_a_conditionally_correct_distractor():
    nodes=[p('1. Which helps?'),p('A. First'),p('B. Second'),p('Answer Key and Explanations',True),
           p('AP Science',True),p('1. Topic: 2.1 (A) is the correct answer. (B) is false. (B) is correct about one property; however, its conclusion is wrong.')]
    result=build_predraft({'title':'Set','normalized':nodes,'assets':[]},'mcq-set')
    q=next(b for b in parse_document(result.text).blocks if b['t']=='question')
    assert [c['correct'] for c in q['choices']]==[True,False]
    assert 'however' in str(q['explanation'])


def test_autofix_preserves_checkbox_and_image_boundaries():
    from fivehive_mcp.fhm.autofix import autofix_text
    text=HEAD+'::: question mcq\nPrompt?\n- [x] $@x=(2$\n- [ ] $@x=3$\n  [image 1]\nexplanation:\nSupplied.\n:::\n'
    fixed,_=autofix_text(text)
    q=next(b for b in parse_document(fixed).blocks if b['t']=='question')
    assert len(q['choices'])==2 and [c['correct'] for c in q['choices']]==[True,False]
    assert '[image 1]' in q['choices'][1]['text']
    assert autofix_text(fixed)[0]==fixed


def test_source_table_cell_check_catches_loss_without_changing_table_count(tmp_path):
    from fivehive_mcp.fhm.assessment_coverage import findings
    source={'normalized':[{'kind':'table','nodeId':'t','rows':[[{'paragraphs':[[{'content':'Unique observation'}]]}]]}]}
    text=HEAD+'::: question mcq\nPrompt?\ncontent:\n| Header |\n| --- |\n| Different observation |\n- [x] A\n- [ ] B\n:::\n'
    assert any(f.code=='SOURCE_TABLE_CELLS' for f in findings(tmp_path,source,'mcq-set',text,{}))
    assert not findings(tmp_path,source,'mcq-set',text,{'t':[]})


def test_restarted_numbering_uses_explicit_key_section_not_last_question():
    nodes=[]
    for label in ['AP Biology','AP Chemistry']:
        nodes += [p(label,True),p('1. Which value?'),p('A. First'),p('B. Second')]
    nodes += [p('Answer Key and Explanations',True),p('AP Biology',True),p('1. (A) is correct. (B) is incorrect.'),p('AP Chemistry',True),p('1. (B) is correct. (A) is incorrect.')]
    result=build_predraft({'title':'Set','normalized':nodes,'assets':[]},'mcq-set')
    qs=[b for b in parse_document(result.text).blocks if b['t']=='question']
    assert len(qs)==2
    assert [[c['correct'] for c in q['choices']] for q in qs]==[[True,False],[False,True]]


def test_coverage_compares_rich_text_leaves_not_entire_markdown(monkeypatch):
    from fivehive_mcp.fhm import assessment_coverage
    real=assessment_coverage.text_tokens
    def leaf(value):
        assert '\n' not in value
        return real(value)
    monkeypatch.setattr(assessment_coverage,'text_tokens',leaf)
    text='\n'.join(['::: question mcq','Prompt?','- [x] Yes','- [ ] No','[image 1]',':::']*20)
    assert assessment_coverage.signature(text)
