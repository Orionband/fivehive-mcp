import copy
from types import SimpleNamespace

import pytest

from fivehive_mcp.artifacts import create_artifact, read_artifact, update_artifact
from fivehive_mcp.sections import append_section


def node(i, text=None, **extra):
    return {'nodeId': str(i), 'tabId': 't', 'kind': 'paragraph', 'runs': [{'content': text or f'Source paragraph {i}.'}], **extra}


def source(nodes, assets=None):
    return {'snapshotId': 's', 'snapshotHash': 'hash', 'documentId': 'd', 'tabs': [{'tabId': 't'}], 'normalized': nodes, 'assets': assets or []}


def manifest():
    return {'metadata': {}, 'sourceMap': [], 'assetBindings': []}


def test_sections_preserve_author_edits_bindings_and_source_order():
    snapshot = source([node(i) for i in range(8)], [{'assetId': 'image', 'nodeId': '4'}])
    content, m, _ = append_section(snapshot, {'blocks': []}, manifest(), max_nodes=3)
    assert len(content['blocks']) == 3
    assert m['draftProgress']['nextNodeIndex'] == 3
    content['blocks'][0]['data']['text'] = 'Authored correction'
    first_id = content['blocks'][0]['id']
    content, m, _ = append_section(snapshot, content, m, max_nodes=3)
    assert content['blocks'][0]['id'] == first_id
    assert content['blocks'][0]['data']['text'] == 'Authored correction'
    assert m['assetBindings'][0]['targetPointer'] == '/blocks/5/data/file/url'
    m['assetBindings'][0]['websiteAsset'] = {'url': 'https://example.org/image'}
    content, m, _ = append_section(snapshot, content, m, max_nodes=3)
    assert m['draftProgress']['scaffoldComplete']
    assert m['assetBindings'][0]['websiteAsset']['url'].endswith('/image')
    assert [e['nodeId'] for e in m['sourceMap']] == list(map(str, range(8)))
    assert append_section(snapshot, content, m)[0] == content


def test_atomic_source_groups_and_heading_boundaries():
    snapshot = source([
        node(0), node(1, 'Figure 1: Caption'),
        node(2, 'Section', style={'namedStyleType': 'HEADING_1'}),
        node(3, 'Item', bullet={'listId': 'l'}, listDefinition={'glyphSymbol': '•'}),
        node(4, 'Nested', bullet={'listId': 'l', 'nestingLevel': 1}, listDefinition={'glyphSymbol': '•'}),
        node(5, 'Another section', style={'namedStyleType': 'HEADING_1'}), node(6),
    ], [{'assetId': 'image', 'nodeId': '0'}])
    c, m, _ = append_section(snapshot, {'blocks': []}, manifest(), max_nodes=1)
    assert m['draftProgress']['nextNodeIndex'] == 2  # keep caption with figure
    assert m['draftProgress']['sectionExceedsBudget']
    c, m, _ = append_section(snapshot, c, m, max_nodes=1)
    assert m['draftProgress']['nextNodeIndex'] == 5  # heading plus intact nested list
    assert c['blocks'][-1]['type'] == 'list'
    assert c['blocks'][-1]['data']['items'][0]['items'][0]['content'] == 'Nested'


def test_large_native_table_is_not_split_or_lost():
    table = {'nodeId': 'table', 'kind': 'table', 'rows': [[{'paragraphs': [[{'content': 'x' * 700}]]}]]}
    c, m, _ = append_section(source([table, node(1)]), {'blocks': []}, manifest(), max_characters=500)
    assert m['draftProgress']['nextNodeIndex'] == 1
    assert m['draftProgress']['sectionExceedsBudget']
    assert len(c['blocks'][0]['data']['content'][0][0]) == 700


def test_terminal_practice_waits_for_complete_source():
    snapshot = source([node(0, 'Practice Questions', style={'namedStyleType': 'HEADING_1'}), node(1, '1. Written response: Explain.'), node(2, 'Topic: Model'), node(3, 'Model answer: Source explanation.')])
    c, m, _ = append_section(snapshot, {'blocks': []}, manifest(), max_nodes=2)
    assert not any(b['type'] == 'questionsAddCard' for b in c['blocks'])
    c, m, _ = append_section(snapshot, c, m, max_nodes=2)
    assert c['blocks'][-1]['type'] == 'questionsAddCard'
    assert c['blocks'][-1]['data']['questions'][0]['explanation']['value'] == 'Source explanation.'
    assert all('/questions/0/' in e['targetPointer'] for e in m['sourceMap'][1:])


def test_source_change_and_invalid_bounds_do_not_mutate_input():
    snapshot = source([node(0), node(1)])
    c, m, _ = append_section(snapshot, {'blocks': []}, manifest(), max_nodes=1)
    original = copy.deepcopy((c, m))
    with pytest.raises(ValueError, match='Source changed'):
        append_section({**snapshot, 'snapshotHash': 'other'}, c, m)
    for kwargs in [{'max_nodes': 0}, {'max_nodes': 61}, {'max_nodes': True}, {'max_characters': 499}, {'max_characters': 24001}, {'table_format': 'other'}]:
        with pytest.raises(ValueError):
            append_section(snapshot, c, m, **kwargs)
    assert (c, m) == original


def test_server_appends_with_stale_hash_guard_and_noop_completion(tmp_path, monkeypatch):
    from fivehive_mcp import server
    cfg = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', cfg)
    a = create_artifact(cfg, source([node(i) for i in range(4)]), 'chapter', {}, {})
    first = server.scaffold_json(a['artifactId'], a['hash'], max_nodes=2)
    assert len(first['content']['blocks']) == 2
    edited = update_artifact(cfg, a['artifactId'], first['hash'], {**first['content'], 'blocks': [{**b, 'data': {'text': 'Edited'}} if i == 0 else b for i, b in enumerate(first['content']['blocks'])]})
    with pytest.raises(ValueError, match='hash mismatch'):
        server.append_article_section(a['artifactId'], first['hash'])
    second = server.append_article_section(a['artifactId'], edited['hash'])
    assert second['progress']['scaffoldComplete']
    assert len(second['section']['blocks']) == 2
    assert 'content' not in second  # do not echo the whole growing draft
    assert read_artifact(cfg, a['artifactId'])[1]['blocks'][0]['data']['text'] == 'Edited'
    root, _, _ = read_artifact(cfg, a['artifactId'])
    (root/'preview.json').write_text('{"status":"checked"}')
    done = server.append_article_section(a['artifactId'], second['hash'])
    assert done['hash'] == second['hash']
    assert (root/'preview.json').exists()  # a completed append is truly a no-op


def test_start_article_retains_complete_source_but_builds_only_first_section(tmp_path, monkeypatch):
    from fivehive_mcp import server
    cfg = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', cfg)
    document = {'documentId': 'source', 'body': {'content': [
        {'startIndex': i * 20 + 1, 'endIndex': i * 20 + 20, 'paragraph': {'elements': [{'textRun': {'content': f'Paragraph {i}.\n'}}]}}
        for i in range(25)
    ]}}
    first = server.start_article(document, {'subjectSlug': 'subject', 'unitId': 'unit'}, {}, max_nodes=4)
    assert len(first['content']['blocks']) == 4
    assert len(first['sectionSource']) == 4
    assert not first['progress']['scaffoldComplete']
    assert first['progress']['totalNodes'] == 25
    root, _, _ = read_artifact(cfg, first['artifactId'])
    import json
    assert len(json.loads((root/'source.json').read_text())['normalized']) == 25
    with pytest.raises(ValueError, match='empty chapter'):
        server.scaffold_json(first['artifactId'], first['hash'])


@pytest.mark.parametrize('kind', ['test', 'frq'])
def test_append_one_assessment_question_preserves_previous_questions(tmp_path, monkeypatch, kind):
    from fivehive_mcp import server
    cfg = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', cfg)
    monkeypatch.setattr(server, 'artifact_diagnostics', lambda *args: [])
    a = create_artifact(cfg, source([node(0), node(1)]), kind, {}, {})
    a = update_artifact(cfg, a['artifactId'], a['hash'], {'time': 10, 'questions': [{'question': 'Earlier authored question'}]})
    updated = server.append_question(a['artifactId'], a['hash'], {'question': 'Next source question'}, ['1'])
    assert [q['question'] for q in updated['content']['questions']] == ['Earlier authored question', 'Next source question']
    with pytest.raises(ValueError):
        server.append_question(a['artifactId'], a['hash'], {'question': 'Stale duplicate'}, ['1'])
    with pytest.raises(ValueError, match='source nodes'):
        server.append_question(a['artifactId'], updated['hash'], {}, [])
