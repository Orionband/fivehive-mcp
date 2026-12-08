import pytest
from mcp.server.mcpserver.exceptions import ToolError


@pytest.mark.parametrize('destination', [{'subjectId': 'porting', 'unitId': 'precalc4'}, {'subject_slug': 'porting', 'unit_id': 'precalc4'}])
def test_wrong_destination_keys_report_required_contract_before_ingestion(monkeypatch, destination):
    from fivehive_mcp import server
    monkeypatch.setattr(server, '_active_artifact_id', None)
    monkeypatch.setattr(server, 'ingest_source_document', lambda *a, **k: pytest.fail('Invalid destination must not ingest source'))
    with pytest.raises(ToolError, match='subjectSlug.*unitId'):
        server.start_article({}, destination, {'title': 'Benchmark'})
