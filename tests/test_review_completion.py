import json
import pytest
from types import SimpleNamespace

from fivehive_mcp.artifacts import create_artifact, read_artifact, artifact_hash


def test_review_dedup_preserves_distinct_source_and_viewport_failures():
    from fivehive_mcp.quality import unique_findings
    first = {'code': 'IMAGE_LOAD_FAILED', 'targetPointer': '/blocks/0', 'source': {'nodeId': 'first'}}
    second = {**first, 'source': {'nodeId': 'second'}}
    mobile = {**first, 'viewport': 'mobile'}
    assert unique_findings([first, first.copy(), second, mobile]) == [first, second, mobile]


def test_interrupted_run_does_not_lock_new_batch_or_modify_old_artifact(tmp_path, monkeypatch):
    from fivehive_mcp import server
    from mcp.server.mcpserver.exceptions import ToolError
    monkeypatch.setattr(server, 'config', SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(server, '_active_artifact_id', None)
    monkeypatch.setattr(server, '_active_run_id', None)
    first = server.start_porting_timer('First benchmark')
    artifact = create_artifact(server.config, {'snapshotId': 's', 'documentId': 'd', 'tabs': [], 'normalized': [], 'assets': []}, 'chapter', {'subjectSlug': 'porting', 'unitId': 'u'}, {'title': 'Previous'})
    server._active_artifact_id = artifact['artifactId']
    root, _, _ = read_artifact(server.config, artifact['artifactId'])
    original = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    with pytest.raises(ToolError, match='RUN_ALREADY_ACTIVE'):
        server.start_porting_timer('Accidental duplicate')
    server.require_item_review()  # reviews no longer lock the next item
    server.interrupt_porting_timer(first['runId'], 'Benchmark setup failed')
    second = server.start_porting_timer('Fresh requested benchmark')
    assert second['previousIncompleteArtifactPreserved'] == artifact['artifactId']
    server.require_item_review()
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == original


def test_instructions_cached_per_subject_and_recoverable(monkeypatch):
    from fivehive_mcp import server
    monkeypatch.setattr(server, '_instruction_reads', set())
    assert 'workflow' in server.instructions('chapter', 'Biology')
    assert server.instructions('chapter', ' biology ')['status'] == 'already-read'
    assert 'workflow' in server.instructions('chapter', 'Biology', reread=True)
    assert 'workflow' in server.instructions('test', 'Biology')
    assert 'workflow' in server.instructions('chapter', 'Chemistry')


def test_browser_success_does_not_hide_source_findings(tmp_path, monkeypatch):
    from fivehive_mcp import server
    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', config)
    artifact = create_artifact(config, {'snapshotId': 's', 'documentId': 'doc', 'tabs': [], 'assets': [], 'normalized': []},
                               'chapter', {'subjectSlug': 'test', 'unitId': 'u'}, {'title': 'Review'})
    root, content, manifest = read_artifact(config, artifact['artifactId'])
    (root / 'server.json').write_text(json.dumps({'revisionId': 'r', 'artifactHash': artifact_hash(content, manifest)}))
    monkeypatch.setattr(server, 'WebsiteClient', lambda _: None)
    monkeypatch.setattr(server, 'check_revision', lambda *args: {'status': 'checked', 'diagnostics': []})
    monkeypatch.setattr(server, 'artifact_diagnostics', lambda *args: [{'code': 'SOURCE_IMAGE_UNBOUND'}])
    result = server.check_draft(artifact['artifactId'])
    assert result['readyForNextItem'] is False
    assert result['diagnostics'][0]['code'] == 'SOURCE_IMAGE_UNBOUND'
    assert 'before starting another' in result['next']
    assert json.loads((root / 'preview.json').read_text())['readyForNextItem'] is False


def test_review_requires_evidence_for_false_positives_without_locking(tmp_path, monkeypatch):
    from fivehive_mcp import server
    from mcp.server.mcpserver.exceptions import ToolError
    config = SimpleNamespace(data_dir=tmp_path)
    monkeypatch.setattr(server, 'config', config)
    snapshot = {'snapshotId': 's', 'documentId': 'doc', 'tabs': [], 'assets': [], 'normalized': []}
    artifact = create_artifact(config, snapshot, 'chapter', {'subjectSlug': 'test', 'unitId': 'u'}, {'title': 'Review'})
    monkeypatch.setattr(server, '_active_artifact_id', artifact['artifactId'])
    root, content, manifest = read_artifact(config, artifact['artifactId'])
    current_hash = artifact_hash(content, manifest)
    (root / 'server.json').write_text(json.dumps({'artifactHash': current_hash, 'importId': 'import', 'revisionId': 'r'}))
    monkeypatch.setattr(server, 'read_draft', lambda _: {'latestRevisionIsStaged': True, 'revision': {'content': content}})
    finding = {'code': 'HEADER_FORMAT', 'targetPointer': '/blocks/0'}
    monkeypatch.setattr(server, 'artifact_diagnostics', lambda *args: [finding])
    server.require_item_review()
    (root / 'preview.json').write_text(json.dumps({'status': 'checked', 'artifactHash': current_hash, 'diagnostics': []}))
    review = server.review_json(artifact['artifactId'], current_hash)
    assert not review['readyForNextItem']
    review = server.review_json(artifact['artifactId'], current_hash, [{**finding, 'disposition': 'false-positive', 'evidence': 'Compared heading with source and screenshot; source intentionally uses this heading.'}])
    assert review['readyForNextItem']
    server.require_item_review()
    monkeypatch.setattr(server, 'read_draft', lambda _: {'latestRevisionIsStaged': True, 'revision': {'content': {}}})
    assert not server.review_json(artifact['artifactId'], current_hash, [{**finding, 'disposition': 'false-positive', 'evidence': 'Source comparison checked.'}])['readyForNextItem']
