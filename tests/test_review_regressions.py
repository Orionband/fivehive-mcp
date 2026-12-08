import pytest
from fivehive_mcp.fhm.parse import parse_document
from fivehive_mcp.fhm.predraft import build_predraft
from test_assessment_porting import p, HEAD


def test_inline_conditional_verdict_is_not_an_answer():
    nodes = [p('1. Which helps?'), p('A. First'), p('B. Second'),
             p('A is correct. It supports the result.'),
             p('B is correct about one property; however, its conclusion is wrong.')]
    result = build_predraft({'title': 'Set', 'normalized': nodes, 'assets': []}, 'mcq-set')
    q = next(b for b in parse_document(result.text).blocks if b['t'] == 'question')
    assert [c['correct'] for c in q['choices']] == [True, False]


def test_bad_scoring_row_never_copies_rubric_into_prompt():
    def cell(value): return {'paragraphs': [[{'content': value}]]}
    rows = [['Part', 'Scoring Criteria', 'Points'], ['a', 'Secret criterion one', '1'],
            ['b', 'Secret criterion two', '?'], ['b', 'Secret criterion three', '1']]
    nodes = [p('Question 1'), p('Supplied stimulus.'), p('(a) Explain.'), p('(b) Calculate.'),
             p('Scoring Guidelines'), p('Question 1'),
             {'kind': 'table', 'nodeId': 'rubric', 'rows': [[cell(v) for v in r] for r in rows]}]
    result = build_predraft({'title': 'Set', 'normalized': nodes, 'assets': []}, 'frq-set')
    q = next(b for b in parse_document(result.text).blocks if b['t'] == 'frq')
    assert 'Secret criterion' not in str(q['stimulus'])
    assert 'Secret criterion' not in str([part['prompt'] for part in q['parts']])
    assert result.notes


@pytest.mark.parametrize('before,after', [('12', '123'), ('H2O', 'H2O2')])
def test_source_cell_matching_respects_token_boundaries(tmp_path, before, after):
    from fivehive_mcp.fhm.assessment_coverage import findings
    source = {'normalized': [{'kind': 'table', 'nodeId': 't', 'rows': [[{'paragraphs': [[{'content': before}]]}]]}]}
    text = HEAD + f'::: question mcq\nPrompt?\n- [x] {after}\n- [ ] Other\n:::\n'
    assert any(f.code == 'SOURCE_TABLE_CELLS' for f in findings(tmp_path, source, 'mcq-set', text, {}))


def test_multitab_requires_selection():
    from fivehive_mcp.server import _google_tab_ids
    doc = {'tabs': [{'tabProperties': {'tabId': 'a', 'title': 'First'}}, {'tabProperties': {'tabId': 'b', 'title': 'Second'}}]}
    with pytest.raises(Exception, match='[Tt]ab'):
        _google_tab_ids(doc, None)


def test_choice_crop_keeps_multiline_text_and_replaces_inline_parent(tmp_path):
    from types import SimpleNamespace
    from test_port import snapshot
    from fivehive_mcp import port, port_tools
    config = SimpleNamespace(data_dir=tmp_path/'data')
    created = port.start(config, snapshot=snapshot(tmp_path), content_type='mcq-set', destination={}, time_minutes=30)
    text = HEAD+'::: question mcq\nPrompt?\n- [x] Original choice [image 1]\n  Keep this continuation.\n- [ ] Other\nexplanation:\nSupplied.\n:::\n'
    port.write_text(config, created['job'], text)
    cropped = port_tools.crop_choices(config, created['job'], [{'image':1,'question':1,'choice':'A','box':[0,0,4,4]}])
    n = cropped['crops'][0]['image']
    port_tools.confirm_crops(config, created['job'], [n], 'Checked all labels.')
    root,_ = port.resolve_job(config, created['job'])
    q = next(b for b in parse_document((root/'draft.md').read_text(encoding='utf-8')).blocks if b['t']=='question')
    assert 'Keep this continuation.' in q['choices'][0]['text']
    assert '[image 1]' not in q['choices'][0]['text']
    assert q['choices'][0]['text'].count(f'[image {n}]') == 1
    assert not q['choices'][1]['correct']


def test_finish_rejects_local_image_outside_source_folder(tmp_path):
    import json
    from types import SimpleNamespace
    from test_port import snapshot, FakeClient
    from fivehive_mcp import port
    config = SimpleNamespace(data_dir=tmp_path/'data')
    source = snapshot(tmp_path)
    outside = tmp_path/'outside.png'
    outside.write_bytes(__import__('pathlib').Path(source['assets'][0]['localPath']).read_bytes())
    source['assets'][0]['localPath'] = str(outside)
    created = port.start(config, snapshot=source, content_type='article', destination={})
    root, job = port.resolve_job(config, created['job'])
    client = FakeClient()
    with pytest.raises(port.PortError, match='not available locally'):
        port._upload_images(config, client, root, job, 'import')
    assert not client.puts


def test_saved_document_excludes_signed_urls_recursively():
    from fivehive_mcp.server import _saved_source_document
    doc = {'documentId':'doc', 'revisionId':'r', 'tabs':[{'image':{'contentUri':'secret', 'thumbnailUri':'secret2', 'title':'Figure'}}]}
    assert _saved_source_document(doc) == {'documentId':'doc', 'revisionId':'r', 'tabs':[{'image':{'title':'Figure'}}]}
    assert doc['tabs'][0]['image']['contentUri'] == 'secret'


def test_source_copy_does_not_inject_frq_parts_or_criteria(tmp_path):
    import json
    from types import SimpleNamespace
    from test_port import snapshot
    from fivehive_mcp import port, port_tools
    config = SimpleNamespace(data_dir=tmp_path/'data')
    created = port.start(config, snapshot=snapshot(tmp_path), content_type='frq-set', destination={}, time_minutes=30)
    port.write_text(config, created['job'], HEAD.replace('mcq-set','frq-set')+'::: frq\nstimulus:\nSetup.\npart A: Explain.\ncriterion (1 points): Supplied.\n:::\n')
    root,_ = port.resolve_job(config, created['job'])
    (root/'source-fragments.json').write_text(json.dumps([{'number':1, 'kind':'paragraph','sourceNode':'n','text':'Supplied text.\npart B: literal label\ncriterion (9 points): literal rubric\n:::\n[image 1]'}]),encoding='utf-8')
    port_tools.copy_fragments(config, created['job'], [{'question':1,'part':'A','field':'prompt','source_start':1,'source_end':1}])
    doc = parse_document((root/'draft.md').read_text(encoding='utf-8'))
    assert not doc.problems
    qs = [b for b in doc.blocks if b['t']=='frq']
    assert len(qs)==1 and len(qs[0]['parts'])==1 and len(qs[0]['parts'][0]['criteria'])==1
    assert 'literal label' in str(qs[0]['parts'][0]['prompt'])


def test_docx_recovery_accepts_streamed_files_above_image_limit(tmp_path):
    from test_docx_images import fixture
    from fivehive_mcp.docx_images import cache_docx_images
    from zipfile import ZipFile, ZIP_STORED
    path, source, original = fixture(tmp_path)
    with ZipFile(path, 'a', compression=ZIP_STORED) as z:
        with z.open('padding.bin', 'w') as dest:
            for _ in range(51): dest.write(b'\0' * 1024 * 1024)
    assert path.stat().st_size > 50 * 1024 * 1024
    assert cache_docx_images(tmp_path, source, path, 'doc')['recovered']
