import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fivehive_mcp.artifacts import create_artifact, update_artifact
from fivehive_mcp.quality import checks, coverage, repair_candidates, comparison_source
from fivehive_mcp.source_documents import snapshot_from_document
from fivehive_mcp.scaffold import scaffold
from fivehive_mcp.validation import validate_artifact


def article(text):
    return {"time": 1, "version": "2.30.2", "blocks": [{"id": "p", "type": "paragraph", "data": {"text": text}}]}


def test_quality_is_advisory_and_valid_examples_survive():
    for text in ['Price $25. <b>Valid</b> $@0 < x < 2$; H2O.', '<code>&lt;br&gt; \\sqrt{x}</code>', 'Meaningful\tspacing\nand Unicode →']:
        assert not checks(article(text))
    found = checks(article('bad\x00 text; &lt;br&gt; A is correct. A is correct.'))
    assert {d['code'] for d in found} >= {'CONTROL_CHARACTER', 'ESCAPED_HTML', 'DUPLICATE_RATIONALE'}
    assert all(d['severity'] == 'warning' for d in found)


def test_repairs_require_source_and_are_idempotent():
    content = article('The value is $\\sqrt{4}$\x00.')
    snapshot = {'normalized': [{'nodeId': 'n', 'kind': 'paragraph', 'runs': [{'content': 'The value is $\\sqrt{4}$.'}]}]}
    manifest = {'sourceMap': [{'nodeId': 'n', 'targetPointer': '/blocks/0/data/text'}]}
    unchanged, changes = repair_candidates(content, {}, snapshot)
    assert unchanged == content and not changes
    repaired, changes = repair_candidates(content, manifest, snapshot)
    assert repaired['blocks'][0]['data']['text'] == 'The value is $@\\sqrt{4}$.'
    assert changes[0]['before'] == content['blocks'][0]['data']['text']
    assert not repair_candidates(repaired, manifest, snapshot)[1]
    assert not repair_candidates(article('Cost $25; `\\x00`'), manifest, snapshot)[1]


def test_written_practice_and_partial_conversion_get_actionable_pointers():
    content = {'time': 1, 'version': '2.30.2', 'blocks': [
        {'id': 'h', 'type': 'header', 'data': {'text': 'Practice Questions', 'level': 1}},
        {'id': 'p', 'type': 'paragraph', 'data': {'text': '1.) Explain the model.'}},
    ]}
    findings = checks(content)
    assert {d['code'] for d in findings} >= {'PRACTICE_SECTION_UNCONVERTED', 'PRACTICE_NUMBERED_PROSE'}
    content['blocks'].append({'id': 'q', 'type': 'questionsAddCard', 'data': {'questions': [{'type': 'mcq', 'question': {'value': 'Select all that apply.'}, 'options': []}]}})
    found = next(d for d in checks(content) if d['code'] == 'QUESTION_TYPE_WORDING')
    assert found['targetPointer'] == '/blocks/2/data/questions/0'


def test_native_equations_links_and_lists_remain_accounted_for():
    source = {'documentId': 'synthetic', 'lists': {'L': {'listProperties': {'nestingLevels': [{'glyphSymbol': '•'}]}}}, 'body': {'content': [
        {'paragraph': {'bullet': {'listId': 'L'}, 'elements': [{'textRun': {'content': 'A linked item', 'textStyle': {'link': {'url': 'https://example.org/resource'}}}}, {'equation': {'suggestedInsertionIds': []}}]}},
        {'table': {'tableRows': [{'tableCells': [{'content': [{'paragraph': {'elements': [{'textRun': {'content': 'Retained cell'}}]}}]}]}]}}
    ]}}
    snapshot = snapshot_from_document(source)
    assert snapshot['normalized'][0]['listDefinition']['glyphSymbol'] == '•'
    assert snapshot['normalized'][0]['runs'][1]['kind'] == 'equation'
    assert any(d['code'] == 'SOURCE_ELEMENT_REQUIRES_REVIEW' for d in snapshot['diagnostics'])
    content, mappings, _, _ = scaffold(snapshot, article('') | {'blocks': []})
    assert content['blocks'][0]['type'] == 'list'
    assert 'https://example.org/resource' in json.dumps(content)
    assert 'Retained cell' in json.dumps(content)
    assert len(mappings) == 2


def test_mapping_empty_output_does_not_prove_fidelity():
    snapshot = {'normalized': [{'nodeId': 'n', 'kind': 'paragraph', 'runs': [{'content': 'The complete educational paragraph contains six important concepts.'}]}]}
    manifest = {'sourceMap': [{'nodeId': 'n', 'targetPointer': '/blocks/0/data/text'}]}
    assert any(d['code'] == 'SOURCE_CONTENT_DIFFERENCE' for d in coverage(article(''), manifest, snapshot))
    assert all(d['severity'] == 'warning' for d in validate_artifact('chapter', article(''), manifest, snapshot))


def test_structural_labels_and_typed_settings_do_not_look_like_lost_prose():
    content = {'time': 720, 'calculatorDefault': 'allowed', 'questions': [{'answers': ['2'], 'options': [{'value': {'value': 'Choice'}}], 'question': {'value': 'Find the rate.'}}]}
    normalized, findings = comparison_source('Time: 12 minutes. Calculator: allowed.', [{'targetPointer': '/time'}], content)
    assert normalized == '' and not findings
    content['time'] = 719
    assert comparison_source('Time: 12 minutes. Calculator: allowed.', [{'targetPointer': '/time'}], content)[1][0]['code'] == 'SOURCE_CONFIGURATION_DIFFERENCE'
    assert comparison_source('7. Find the rate.', [{'targetPointer': '/questions/0/question/value'}], content)[0] == 'Find the rate.'
    assert comparison_source('A. Choice', [{'targetPointer': '/questions/0/options/0/value/value'}], content)[0] == 'Choice'
    assert comparison_source('B. Choice', [{'targetPointer': '/questions/0/options/0/value/value'}], content)[0] == 'B. Choice'
    assert not comparison_source('Answer B', [{'targetPointer': '/questions/0/answers'}], content)[1]
    assert not comparison_source('Answer B', [{'targetPointer': '/questions/0/answers/0'}], content)[1]
    assert comparison_source('Answer C', [{'targetPointer': '/questions/0/answers'}], content)[1][0]['code'] == 'SOURCE_ANSWER_DIFFERENCE'
    assert comparison_source('1 liter is supplied.', [{'targetPointer': '/questions/0/question/value'}], content)[0].startswith('1 liter')


def test_changed_artifact_invalidates_render_evidence(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    artifact = create_artifact(config, {'snapshotId': 's', 'documentId': 'd', 'tabs': []}, 'chapter', {}, {})
    root = tmp_path / 'jobs' / artifact['artifactId']
    (root / 'preview.json').write_text('{"status":"checked"}')
    updated = update_artifact(config, artifact['artifactId'], artifact['hash'], article('New content'))
    assert updated['hash'] != artifact['hash']
    assert not (root / 'preview.json').exists()
    with pytest.raises(ValueError):
        update_artifact(config, artifact['artifactId'], artifact['hash'], article('Stale write'))


def test_shared_contracts_match_website_checkout_when_present():
    root = Path(__file__).resolve().parents[1]
    website = root.parent / 'website' / 'src' / 'lib' / 'mcp-contract'
    if not website.exists():
        pytest.skip('Website checkout not present')
    for path in (root / 'schemas').glob('*.json'):
        assert json.loads(path.read_text()) == json.loads((website / path.name).read_text())
    assert json.loads((root / 'src/fivehive_mcp/resources/quality-contract.json').read_text()) == json.loads((website / 'quality-contract.json').read_text())


def test_submit_stages_with_advisory_findings_before_review(tmp_path, monkeypatch):
    from fivehive_mcp import server
    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', config)
    snapshot = {'snapshotId': 's', 'documentId': 'd', 'tabs': [], 'normalized': [{'nodeId': 'missing', 'runs': [{'content': 'Unresolved source'}]}]}
    artifact = create_artifact(config, snapshot, 'chapter', {'subjectSlug': 'subject', 'unitId': 'unit'}, {'title': 'Synthetic'})
    updated = update_artifact(config, artifact['artifactId'], artifact['hash'], article('A\x00B'))
    requests = []
    class Website:
        def __init__(self, config): pass
        def post(self, path, payload, key):
            requests.append((path, payload))
            return {'importId': 'i', 'revisionId': 'r', 'revisionHash': 'h', 'previewUrl': '/admin/imports/i?revisionId=r'}
    monkeypatch.setattr(server, 'WebsiteClient', Website)
    result = server.submit_draft(artifact['artifactId'], idempotency_key='synthetic')
    assert result['revisionId'] == 'r'
    assert requests[0][0] == '/api/mcp/v1/imports'
    assert all(d['severity'] == 'warning' for d in result['diagnostics'])
    assert server.check_draft(artifact['artifactId'])['status'] == 'unverified'  # no real browser/website
    review = server.review_json(artifact['artifactId'], updated['hash'])
    assert review['renderStatus'] == 'unverified'
    assert not hasattr(server, 'publish_revision')


def test_benchmark_regression_checks_and_scaffold_table_plain_text():
    # Table scaffolding must not emit HTML tags that website plainText escapes literally.
    source = {'documentId': 'doc', 'body': {'content': [
        {'table': {'tableRows': [{'tableCells': [{'content': [{'paragraph': {'elements': [{'textRun': {'content': 'Header\vLine', 'textStyle': {'bold': True, 'underline': True}}}]}}]}]}]}}
    ]}}
    snapshot = snapshot_from_document(source)
    content, _, _, diagnostics = scaffold(snapshot, article('') | {'blocks': []})
    cell = content['blocks'][0]['data']['content'][0][0]
    assert '<b>' not in cell and '<u>' not in cell and '<br>' not in cell and '\v' not in cell
    assert any(d['code'] == 'TABLE_FORMATTING_REVIEW' for d in diagnostics)

    bad = {'time': 1, 'version': '2.30.2', 'directions': 'Join discord.gg/test', 'blocks': [
        {'id': 'h1', 'type': 'header', 'data': {'text': 'Calculating $@A^{-1}$', 'level': 1}},
        {'id': 't1', 'type': 'table', 'data': {'withHeadings': False, 'content': [['<b>Cell</b><br>']]}},
        {'id': 'p1', 'type': 'paragraph', 'data': {'text': 'x<sup>2</sup>+y<sup>2</sup>=5 and ***Note ↔️'}},
        {'id': 'p2', 'type': 'paragraph', 'data': {'text': 'Part (A) P1: lim<sub>x→1</sub> f(x)'}},
        {'id': 'p3', 'type': 'paragraph', 'data': {'text': 'Which?A.) CO2 and B is correct, The end.'}},
        {'id': 'i1', 'type': 'image', 'data': {'file': {'url': 'https://example.org/a.png'}, 'caption': ''}},
        {'id': 'p4', 'type': 'paragraph', 'data': {'text': 'Source: CED'}},
    ]}
    codes = {d['code'] for d in checks(bad)}
    assert codes >= {
        'TEST_BOILERPLATE',
        'HEADER_FORMAT',
        'TABLE_HTML_IN_PLAIN_TEXT',
        'HTML_SUB_SUP_MATH',
        'UNCONVERTED_MARKDOWN_OR_EMOJI',
        'FRQ_IN_PROSE',
        'JAMMED_PROSE',
        'DETACHED_IMAGE_CAPTION',
    }
