from copy import deepcopy
from fivehive_mcp.artifacts import readback_matches


def test_only_bound_revision_url_rewrite_is_equivalent():
    content = {'blocks': [{'type': 'image', 'data': {'file': {'url': '/api/mcp/v1/assets/figure?revisionId=import'}}}], 'answer': 'A'}
    remote = deepcopy(content)
    remote['blocks'][0]['data']['file']['url'] = '/api/mcp/v1/assets/figure?revisionId=revision'
    bindings = [{'assetId': 'figure', 'targetPointer': '/blocks/0/data/file/url'}]
    assert readback_matches(content, remote, bindings, 'import', 'revision')
    assert not readback_matches(content, remote, [], 'import', 'revision')
    remote['answer'] = 'B'
    assert not readback_matches(content, remote, bindings, 'import', 'revision')
    remote['answer'] = 'A'
    remote['blocks'][0]['data']['file']['url'] = '/api/mcp/v1/assets/other?revisionId=revision'
    assert not readback_matches(content, remote, bindings, 'import', 'revision')


def test_external_and_unrelated_revision_urls_are_not_rewritten():
    for url in ('https://other.test/api/mcp/v1/assets/figure?revisionId=import', '/api/mcp/v1/assets/figure?revisionId=unrelated'):
        content = {'url': url}
        assert not readback_matches(content, {'url': '/api/mcp/v1/assets/figure?revisionId=revision'}, [{'assetId': 'figure', 'targetPointer': '/url'}], 'import', 'revision')
