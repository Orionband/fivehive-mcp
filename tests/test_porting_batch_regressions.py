"""Source-completeness and workflow failures from multi-article imports.

All examples are synthetic; no private benchmark content is bundled.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fivehive_mcp import port
from fivehive_mcp.fhm.lint import lint
from fivehive_mcp.fhm.parse import compile_document
from fivehive_mcp.fhm.predraft import build_predraft

HEAD = '---\ntype: article\ntitle: Lesson\nauthors: Writer\n---\n\n'


def paragraph(text, **kwargs):
    return {'kind': 'paragraph', 'nodeId': text, 'runs': [{'content': text+'\n', 'style': {}}],
            'style': {'namedStyleType': kwargs.get('heading', 'NORMAL_TEXT')}}


def image(n):
    return {'kind': 'paragraph', 'nodeId': f'image-{n}', 'runs': [{'kind':'image', 'assetId':f'asset-{n}'}]}


def snapshot(nodes):
    return {'title': 'Lesson', 'documentId': 'synthetic', 'normalized': nodes,
            'assets': [{'assetId':r['assetId'], 'nodeId':n['nodeId']} for n in nodes
                       for r in n.get('runs', []) if r.get('kind')=='image']}


def test_nested_list_diagnostic_maps_to_the_actual_item():
    text = HEAD + '- First\n- Second\n   - Nested\n- Fourth\n'
    _, compiled = compile_document(text)
    assert port._draft_line('/blocks/0/data/items/2/content', compiled.block_lines) == 10
    assert port._draft_line('/blocks/0/data/items/1/items/0/content', compiled.block_lines) == 9


def test_source_images_survive_numbered_answer_section():
    source = snapshot([paragraph('Practice Questions', heading='HEADING_1'),
                       paragraph('1. Explain the pattern.'), paragraph('Answer Key', heading='HEADING_1'),
                       paragraph('1.'), paragraph('The supplied explanation.'), image(1)])
    result = build_predraft(source)
    assert len(result.images) == len(source['assets'])
    assert '[image 1]' in result.text


def test_subscript_spacing_does_not_swallow_following_word():
    node = paragraph('unused')
    node['runs'] = [{'content':'The formula is CO','style':{}},
                    {'content':'2 ','style':{'baselineOffset':'SUBSCRIPT'}},
                    {'content':'from the sample.','style':{}}]
    result = build_predraft(snapshot([node])).text
    assert r'\ce{CO2}' in result
    assert '$ from the sample.' in result
    assert 'from$' not in result


def test_prose_before_bold_explicit_math_preserves_word_boundary():
    node = paragraph('unused')
    node['runs'] = [{'content':'Measured by the function ','style':{}},
                    {'content':r'h\left(t\right)=4e^{-t}', 'style':{'bold':True}},
                    {'content':' over time.', 'style':{}}]
    text = build_predraft(snapshot([node])).text
    assert 'function $@' in text
    assert 'functionh' not in text


def test_url_used_as_link_label_is_not_a_chemical_formula():
    text = HEAD + '[image 1]\ncaption: Source: [https://example.org/%B3.png](https://example.org/%B3.png)\n'
    assert not any(f.kind=='must_fix' and 'B3' in f.message for f in lint(text, expected_images=[1]))


def test_nonterminal_worked_example_does_not_create_a_fix_per_body_block():
    text = HEAD + '# Worked Example\n\n::: question frq\nExplain the result.\nexplanation:\nIt follows.\n:::\n\n# Discussion\n\n'
    text += '\n\n'.join(f'Background passage {n}.' for n in range(40))
    findings = [f for f in lint(text) if 'Article content remains after' in f.message]
    assert len(findings) <= 1
    assert not any(f.kind=='must_fix' for f in findings)


def test_terminal_question_section_still_reports_unattached_material_once():
    text = HEAD + '# Practice Questions\n\n::: question frq\nExplain the result.\nexplanation:\nIt follows.\n:::\n\n'
    text += '\n\n'.join('Detached answer text.' for _ in range(12))
    findings = [f for f in lint(text) if 'Article content remains after' in f.message]
    assert len(findings) == 1
    assert findings[0].kind == 'must_fix'


def test_review_accepts_display_prefix_without_confusing_it_with_staleness(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    result = port.start(config, snapshot=snapshot([paragraph('A supplied sentence.')]),
                        content_type='article', destination={'subjectSlug':'s','unitId':'u'})
    checked = port.check(config, result['job'])
    root, _ = port.resolve_job(config, result['job'])
    saved = json.loads((root/'findings.json').read_text(encoding='utf-8'))
    f = next(f for f in saved['findings'] if f['kind']=='ask_user')
    assert 'Review recorded' in port.review_finding(config, result['job'], f['line'],
        f"Line {f['line']}: {f['message']}", 'user-decision', 'User chose blank authors.')


def test_unrelated_edit_does_not_require_a_manual_recheck_for_review(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    result = port.start(config, snapshot=snapshot([paragraph('A supplied sentence.')]),
                        content_type='article', destination={'subjectSlug':'s','unitId':'u'})
    port.check(config, result['job'])
    root, _ = port.resolve_job(config, result['job'])
    f = next(f for f in json.loads((root/'findings.json').read_text())['findings'] if f['kind']=='ask_user')
    port.edit_text(config, result['job'], 'supplied sentence', 'supplied sentence ')
    assert 'Review recorded' in port.review_finding(config, result['job'], f['line'], f['message'],
        'user-decision', 'User chose blank authors.')


def test_original_inventory_catches_omissions_even_if_baseline_lost_them(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    table = {'kind':'table','rows':[[{'paragraphs':[[{'content':'x'}]]},
                                   {'paragraphs':[[{'content':'3'}]]}]]}
    result = port.start(config, snapshot=snapshot([paragraph('Keep the chart.'), image(1), table]),
                        content_type='article',destination={'subjectSlug':'s','unitId':'u'})
    root, job = port.resolve_job(config,result['job'])
    for file in ['draft.md','reference.md']:
        (root/file).write_text(HEAD+'Keep the chart.\n',encoding='utf-8')
    job['images']=[]
    (root/'job.json').write_text(json.dumps(job),encoding='utf-8')
    checked=port.check(config,result['job'])
    assert any(f.message.startswith('Source image 1 is missing') for f in checked['_findings'])
    assert any(f.code=='SOURCE_TABLE_MISSING' for f in checked['_findings'])


def test_explicit_shared_prompt_is_attached_to_its_named_questions():
    nodes=[paragraph('Practice Questions',heading='HEADING_1')]
    for n in range(1,4):
        if n==2:nodes += [paragraph('Use this prompt for questions 2-3.'), paragraph('A sample changes color.')]
        nodes += [paragraph(f'{n}. Which result follows?'),paragraph('A. Red'),paragraph('B. Blue'),paragraph('Answer: A')]
    text=build_predraft(snapshot(nodes)).text
    doc,_=compile_document(text)
    questions=[b for b in doc.blocks if b['t']=='question']
    assert len(questions)==3
    assert not questions[0].get('content')
    assert all('A sample changes color.' in str(q.get('content')) for q in questions[1:])


def test_unlabelled_written_questions_use_explicit_solution_numbering():
    nodes=[paragraph('Practice',heading='HEADING_1'),
           paragraph('A point is shown on the axis.'),paragraph('Part A: Give its coordinate.'),
           paragraph('Convert the length into meters.'),paragraph('Find the distance traveled.'),
           paragraph('Answer Key',heading='HEADING_1'),
           paragraph('PROBLEM #1'),paragraph('The coordinate is supplied.'),
           paragraph('PROBLEM #2'),paragraph('The length is supplied.'),image(1),
           paragraph('PROBLEM #3'),paragraph('The distance is supplied.')]
    result=build_predraft(snapshot(nodes))
    doc,_=compile_document(result.text)
    questions=[b for b in doc.blocks if b['t']=='question']
    assert len(questions)==3
    assert '[image 1]' in str(questions[1]['explanation'])
    assert 'coordinate is supplied' in str(questions[0]['explanation'])


def test_editor_menu_is_removed_without_requiring_it_back_in_alignment():
    source=HEAD+'A supplied paragraph.\n\nSelect an Image\n\nAdd row aboveAdd row belowDelete row\n'
    clean=HEAD+'A supplied paragraph.\n'
    assert not [f for f in lint(clean,source) if f.kind=='must_fix']
    quoted=HEAD+'The guide says “Select an Image” when describing the editor.\n'
    assert not [f for f in lint(quoted,quoted) if 'Editor controls' in f.message]


def test_source_images_are_cached_before_authoring_and_reused(tmp_path, respx_mock):
    import httpx
    from io import BytesIO
    from PIL import Image
    data=BytesIO();Image.new('RGB',(2,2),'red').save(data,'PNG')
    url='https://lh3.googleusercontent.com/fresh'
    route=respx_mock.get(url).mock(return_value=httpx.Response(200,content=data.getvalue()))
    source=snapshot([image(1)])
    source['revisionId']='revision-one'
    source['assets'][0]['contentUri']=url
    config=SimpleNamespace(data_dir=tmp_path)
    result=port.cache_source_images(config,source)
    assert result['cached']==1 and not result['problems']
    assert Path(source['assets'][0]['localPath']).read_bytes()==data.getvalue()
    repeated=snapshot([image(1)]);repeated['revisionId']='revision-one'
    repeated['assets'][0]['contentUri']=url
    port.cache_source_images(config,repeated)
    assert route.call_count==1


def test_confirmed_author_is_not_repeated_as_a_body_heading():
    from fivehive_mcp.fhm.autofix import autofix_text
    text=HEAD.replace('Writer','editor_42')+'# editor_42\n\n# Introduction\n\nThe article names editor_42 in context.\n'
    fixed,_=autofix_text(text)
    assert '# editor_42' not in fixed
    assert 'authors: editor_42' in fixed
    assert 'names editor_42 in context' in fixed
    assert fixed.count('\n')==text.count('\n')


def test_tab_punctuation_normalizes_only_when_selection_is_unique():
    from fivehive_mcp.server import _google_tab_ids
    document={'tabs':[{'tabId':'t.one','title':'07 — Sample Topic'}]}
    assert _google_tab_ids(document,'07 Sample Topic')==['t.one']
    assert _google_tab_ids(document,'t.one')==['t.one']
    document['tabs'].append({'tabId':'t.two','title':'07 - Sample Topic'})
    with pytest.raises(Exception,match='ambiguous'):_google_tab_ids(document,'07 sample topic')


def test_unescaped_math_names_are_repaired_but_words_in_text_are_kept():
    text=HEAD+r'Compare $@\dfrac{pi}{2}$ with $@\text{pi}$.'
    findings=lint(text,text)
    assert any(f.code=='MATH_NAME_REVIEW' and f.kind=='optional' for f in findings)
    from fivehive_mcp.fhm.autofix import autofix_text
    assert autofix_text(text)[0]==HEAD+r'Compare $@\dfrac{\pi}{2}$ with $@\text{pi}$.'


def test_unchanged_check_does_not_instruct_another_identical_retry(tmp_path):
    config=SimpleNamespace(data_dir=tmp_path)
    result=port.start(config,snapshot=snapshot([paragraph(r'$@\begin{array}{cc}a&b&c\\d&e&f&g\end{array}$')]),
                      content_type='article',destination={'subjectSlug':'s','unitId':'u'})
    port.check(config,result['job'])
    repeated=port.check(config,result['job'])
    assert repeated['unchanged']
    assert 'Repeating check_port or finish_port will not resolve' in repeated['report']
    assert repeated['mustFix']>0


def test_refreshed_source_can_reuse_docx_only_for_the_same_verified_revision():
    from fivehive_mcp.server import _verified_source_document
    previous={'documentId':'one','revisionId':'revision-one'}
    fresh={**previous,'freshImageLinks':True}
    assert _verified_source_document(previous,fresh) is fresh
    for changed in [{**fresh,'documentId':'two'},{**fresh,'revisionId':'other'}, {'documentId':'one'}]:
        with pytest.raises(Exception,match='same document and verified revision'):
            _verified_source_document(previous,changed)


def test_author_relocation_uses_confirmed_draft_metadata_when_source_field_was_empty():
    source=HEAD.replace('authors: Writer','authors: ')+'# writer_42\n\n# Introduction\n\nKeep this paragraph.\n'
    draft=source.replace('authors: ','authors: writer_42').replace('# writer_42\n\n','')
    assert not [f for f in lint(draft,source) if f.kind=='must_fix']


def test_raw_tex_emphasis_boundaries_compare_like_repaired_math():
    from fivehive_mcp.fhm.lint import text_tokens
    source=r'The function **h\\left(t\\right)=500e^{-t}** is measured.'
    draft=r'The function $@h\left(t\right)=500e^{-t}$ is measured.'
    assert text_tokens(source)==text_tokens(draft)
    changed=draft.replace('500','600')
    assert any(f.kind=='must_fix' for f in lint(HEAD+changed,HEAD+source))


def test_splitting_written_question_stems_does_not_lose_a_prompt():
    source=HEAD+'# Practice\n\n::: question frq\nFind the first result.\n\nFind the second result.\nexplanation:\nThe supplied result.\n:::\n'
    draft=HEAD+'# Practice\n\n::: question frq\nFind the first result.\nexplanation:\nThe supplied result.\n:::\n\n::: question frq\nFind the second result.\nexplanation:\n:::\n'
    assert not [f for f in lint(draft,source) if f.kind=='must_fix']
    assert any(f.kind=='must_fix' for f in lint(draft.replace('Find the second result.','Find a different result.'),source))


def test_raw_source_interval_commands_compare_without_weakening_value_checks():
    source=HEAD+r'The interval is \\left(-\\infty,2\\right).'
    draft=HEAD+r'The interval is $@\left(-\infty,2\right)$.'
    assert not [f for f in lint(draft,source) if f.kind=='must_fix']
    assert any(f.kind=='must_fix' for f in lint(draft.replace(',2',',3'),source))


def test_consumed_answer_label_is_layout_but_its_equation_is_still_required():
    source=HEAD+'::: question frq\nFind the result.\nexplanation:\n:::\n\nExplanations\n\n$@x=5$\n'
    draft=HEAD+'::: question frq\nFind the result.\nexplanation:\n$@x=5$\n:::\n'
    from fivehive_mcp.fhm.lint import align
    from fivehive_mcp.fhm.parse import parse_document
    assert not align(parse_document(draft),parse_document(source))
    assert any(f.kind=='must_fix' for f in align(parse_document(draft.replace('x=5','x=6')),parse_document(source)))


def test_plain_practice_explanations_can_be_attached_only_to_their_own_stems():
    from fivehive_mcp.fhm.lint import align
    from fivehive_mcp.fhm.parse import parse_document
    source=HEAD+'# Practice\n\nWhich material helps?\n\n1. Water\n2. Salt\n\n\\Explanation:\n\nWater supports growth.\n\nWhich material harms?\n\n1. Water\n2. Salt\n\n\\Explanation:\n\nSalt harms roots.\n'
    draft=HEAD+'# Practice\n\n::: question mcq\nWhich material helps?\n- [x] Water\n- [ ] Salt\nexplanation:\nWater supports growth.\n:::\n\n::: question mcq\nWhich material harms?\n- [ ] Water\n- [x] Salt\nexplanation:\nSalt harms roots.\n:::\n'
    assert not align(parse_document(draft),parse_document(source))
    swapped=draft.replace('Water supports growth.','TEMP').replace('Salt harms roots.','Water supports growth.').replace('TEMP','Salt harms roots.')
    assert any(f.kind=='must_fix' for f in align(parse_document(swapped),parse_document(source)))


def test_explicit_parenthesized_division_and_fraction_have_same_comparison():
    from fivehive_mcp.fhm.lint import text_tokens
    source=r'$@g\left(\left(a+b\right)/\left(c-d\right)\right)$'
    draft=r'$@g\left(\dfrac{a+b}{c-d}\right)$'
    assert text_tokens(source)==text_tokens(draft)
    assert text_tokens(source)!=text_tokens(draft.replace('{a+b}','{a-b}'))
    assert text_tokens(r'$@(a+b)/(c-d)$')!=text_tokens(r'$@a+b/c-d$')


def test_written_stem_keeps_rich_text_superscript():
    source=snapshot([paragraph('Practice Questions',heading='HEADING_1'),
        {**paragraph('1. Find the value.'),'runs':[{'content':'1. Find f(0)=π','style':{}},
            {'content':'2','style':{'baselineOffset':'SUPERSCRIPT'}},{'content':'.','style':{}}]}])
    result=build_predraft(source)
    assert 'π2' not in result.text
    assert '^{2}' in result.text
    assert 'π<sup>2</sup>' in port._source_text(source,[])


def test_finish_recovers_lost_image_cache_from_saved_docx_without_google(tmp_path,monkeypatch):
    from test_docx_images import fixture
    path,source,original=fixture(tmp_path)
    source['normalized'][1]['runs']=[{'kind':'image','assetId':'figure'}]
    source['assets'][0]['contentUri']='https://lh3.googleusercontent.com/expired'
    config=SimpleNamespace(data_dir=tmp_path/'data')
    created=port.start(config,snapshot=source,content_type='article',destination={})
    root,job=port.resolve_job(config,created['job'])
    job['sourcePath']=str(path)
    uploads=[]
    client=SimpleNamespace(post_bytes=lambda url,data,mime: uploads.append(data) or {'url':'/image'})
    def no_network(*args,**kwargs):raise AssertionError('DOCX image should not need Google')
    monkeypatch.setattr(port.httpx,'Client',no_network)
    result=port._upload_images(config,client,root,job,'import')
    assert set(result)=={1} and uploads
    saved=json.loads((root/'source.json').read_text(encoding='utf-8'))
    assert Path(saved['assets'][0]['localPath']).read_bytes()==original


def test_identical_stems_do_not_allow_swapping_their_explanations():
    from fivehive_mcp.fhm.lint import align
    from fivehive_mcp.fhm.parse import parse_document
    def question(answer):
        return f'::: question frq\nExplain the displayed figure.\nexplanation:\n{answer}\n:::\n'
    source=HEAD+question('The first figure has three bars.')+question('The second figure has five bars.')
    swapped=HEAD+question('The second figure has five bars.')+question('The first figure has three bars.')
    assert any(f.kind=='must_fix' for f in align(parse_document(swapped),parse_document(source)))


def test_partial_image_uploads_are_reused_after_one_image_fails(tmp_path,monkeypatch):
    from io import BytesIO
    from PIL import Image
    data=BytesIO();Image.new('RGB',(2,2),'red').save(data,'PNG')
    config=SimpleNamespace(data_dir=tmp_path)
    created=port.start(config,snapshot=snapshot([image(1),image(2)]),content_type='article',destination={})
    root,job=port.resolve_job(config,created['job'])
    failing=True
    def source_bytes(root,asset):
        if asset['assetId']=='asset-2' and failing: raise port.PortError('Google refused the image (HTTP 403).')
        return data.getvalue()
    monkeypatch.setattr(port,'_source_bytes',source_bytes)
    uploads=[]
    client=SimpleNamespace(post_bytes=lambda url,data,mime: uploads.append(url) or {'url':'/image'})
    with pytest.raises(port.PortError,match='do not restart'):
        port._upload_images(config,client,root,job,'import')
    assert len(uploads)==1
    failing=False
    assert len(port._upload_images(config,client,root,job,'import'))==2
    assert len(uploads)==2  # first successful upload was not repeated


def test_general_practice_headings_and_no_literal_table_overfit():
    for title in ('Review Questions', 'Exercises', 'Check Your Understanding'):
        nodes = [paragraph(title, heading='HEADING_1'),
                 paragraph('1. Which factor changes the rate?'),
                 paragraph('A. Temperature'), paragraph('B. Color'), paragraph('Answer: A')]
        predrafted = build_predraft(snapshot(nodes)).text
        assert '::: question mcq' in predrafted
        plain_practice = HEAD + f'# {title}\n\n1. Which factor changes the rate?\n'
        assert any('Practice content remains' in f.message for f in lint(plain_practice))
    ap_nodes = [paragraph('AP Style Problems', heading='HEADING_1'),
                paragraph('1. Which choice is best?'), paragraph('A. One'), paragraph('B. Two'), paragraph('Answer: A')]
    assert '::: question frq' not in build_predraft(snapshot(ap_nodes)).text
    assert not any('flattened table' in f.message for f in lint(HEAD + 'f(x)Guarantees kIn Words\n'))
