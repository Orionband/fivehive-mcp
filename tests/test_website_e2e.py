"""Opt-in, loopback-only integration. Uses unique synthetic records, never personal ports."""
import base64
import hashlib
import json
import os
import secrets
import time
import uuid
from urllib.parse import urlsplit, quote
from io import BytesIO
from PIL import Image
import httpx
import pytest

pytestmark = pytest.mark.skipif(os.getenv('RUN_FIVEHIVE_E2E') != '1', reason='Opt-in local website/Firebase integration')


def field(value):
    if value is None: return {'nullValue': None}
    if isinstance(value, bool): return {'booleanValue': value}
    if isinstance(value, int): return {'integerValue': str(value)}
    if isinstance(value, str): return {'stringValue': value}
    if isinstance(value, list): return {'arrayValue': {'values': [field(v) for v in value]}}
    return {'mapValue': {'fields': {k: field(v) for k, v in value.items()}}}


def test_private_preview_repairs_updates_and_dashboard_publication(tmp_path):
    from playwright.sync_api import sync_playwright
    from fivehive_mcp.browser import check_revision
    from fivehive_mcp.config import Config
    base = os.getenv('FIVEHIVE_E2E_URL', 'http://localhost:3000').rstrip('/')
    assert urlsplit(base).hostname in {'localhost', '127.0.0.1'}
    db = 'http://127.0.0.1:8080/v1/projects/demo-aproject/databases/(default)/documents'
    name = 'mcp-check-' + uuid.uuid4().hex[:12]
    email, password = name + '@example.test', 'Synthetic-check-123!'
    records, imports, revisions = [], [], []
    token = None
    connection_id = None
    storage_objects = []
    http = httpx.Client(timeout=90)
    def write(path, value):
        response = http.patch(db + '/' + path, headers={'Authorization': 'Bearer owner'}, json={'fields': {k: field(v) for k, v in value.items()}})
        response.raise_for_status(); records.append(path)
    def post(path, payload, headers):
        response = http.post(base + path, json=payload, headers=headers)
        assert response.is_success, (response.status_code, response.text[:500])
        return response.json()
    started = time.monotonic()
    try:
        signup = http.post('http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/accounts:signUp?key=demo-api-key', json={'email': email, 'password': password, 'returnSecureToken': True})
        signup.raise_for_status(); user = signup.json(); token = user['idToken']
        write('users/' + user['localId'], {'access': 'member', 'username': name, 'displayName': 'Synthetic verifier', 'email': email})
        write('subjects/' + name, {'title': 'Synthetic verification', 'units': [{'id': 'u', 'title': 'Checks', 'chapters': [], 'tests': [], 'frqs': []}]})
        write(f'subjects/{name}/units/u', {'title': 'Checks', 'chapters': [], 'tests': [], 'frqs': []})
        verifier = secrets.token_urlsafe(32)
        pairing = post('/api/mcp/v1/pairings', {'codeChallenge': base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode(), 'label': 'Synthetic verification'}, {})
        records.append('mcpPairings/' + pairing['pairingId'])
        post('/api/mcp/v1/pairings/approve', {'pairingId': pairing['pairingId'], 'userCode': pairing['userCode'], 'subjectSlugs': [name]}, {'Authorization': 'Bearer ' + token})
        connected = post('/api/mcp/v1/pairings/exchange', {'pairingId': pairing['pairingId'], 'pairingSecret': pairing['pairingSecret'], 'codeVerifier': verifier}, {})
        connection_id = connected['connectionId']; records.append('mcpConnections/' + connection_id)
        headers = {'Authorization': 'Bearer ' + connected['connectionSecret'], 'x-fivehive-connection-id': connection_id}
        buffer = lambda text: {'value': text, 'files': []}
        question = {'type': 'mcq', 'question': buffer('Which value makes $@0 < x < 2$ true?'), 'options': [{'id': '1', 'value': buffer('$@1$')}, {'id': '2', 'value': buffer('$@3$')}], 'answers': ['1'], 'content': buffer(''), 'explanation': buffer('A is correct. Inside the interval.\n\nB is incorrect. Outside the interval.'), 'topic': ''}
        cases = {
            'chapter': {'time': 1, 'version': '2.30.2', 'blocks': [{'id': 'p', 'type': 'paragraph', 'data': {'text': 'Retained <b>styled prose</b> and $@\\ce{H2O}$, price $25.'}}, {'id': 'q', 'type': 'questionsAddCard', 'data': {'instanceId': name, 'questions': [question]}}]},
            'test': {'time': 60, 'directions': 'Choose an answer.', 'questions': [question]},
            'frq': {'title': 'Synthetic rubric', 'timeLimitMinutes': 5, 'directions': 'Explain the model.', 'questions': [{'id': 'q', 'stimulus': '$@\\sqrt{4}=2$', 'parts': [{'id': 'a', 'title': 'A', 'prompt': 'Explain why.', 'criteria': [{'id': 'c', 'description': 'Identifies the positive root.', 'points': 1}]}]}]},
        }
        class Client:
            def _headers(self): return headers
        staged = []
        later_checks = []
        for kind, content in cases.items():
            print('Checking private ' + kind, flush=True)
            key = name + '-' + kind
            payload = {'contentType': kind, 'content': content, 'metadata': {'title': 'Synthetic ' + kind}, 'destination': {'subjectSlug': name, 'unitId': 'u'}, 'diagnostics': [{'code': 'SOURCE_REVIEW_PENDING', 'severity': 'warning', 'category': 'quality', 'message': 'Synthetic advisory, not a publication gate.'}]}
            if kind == 'chapter':
                prepared = post('/api/mcp/v1/imports/prepare', {'artifactId': name, 'destination': payload['destination']}, headers)
                output = BytesIO(); Image.new('RGB', (3, 4), 'red').save(output, format='PNG'); original_bytes = output.getvalue()
                upload = http.put(base + f"/api/mcp/v1/imports/{prepared['importId']}/assets/picture", content=original_bytes, headers={**headers, 'Content-Type': 'image/png'})
                assert upload.is_success, upload.text
                uploaded = upload.json(); storage_objects.append(uploaded['storagePath']); records.append('contentAssets/' + prepared['importId'] + '_picture')
                image_url = f"/api/mcp/v1/assets/picture?revisionId={prepared['importId']}"
                content['blocks'].append({'id': 'img', 'type': 'image', 'data': {'file': {'url': image_url}, 'caption': 'Synthetic figure'}})
                payload.update({'preparedImportId': prepared['importId'], 'artifactId': name, 'assetBindings': [{'assetId': 'picture', 'targetPointer': '/blocks/2/data/file/url', 'websiteAsset': uploaded}]})
            draft = post('/api/mcp/v1/imports', payload, {**headers, 'Idempotency-Key': key})
            imports.append(draft['importId']); revisions.append(draft['revisionId']); staged.append((kind, draft, content))
            repeat = post('/api/mcp/v1/imports', payload, {**headers, 'Idempotency-Key': key})
            assert repeat['revisionId'] == draft['revisionId']
            assert http.get(base + '/api/mcp/v1/revisions/' + draft['revisionId']).status_code == 401
            forbidden = http.post(base + f"/api/mcp/v1/revisions/{draft['revisionId']}/publish", headers={**headers, 'Idempotency-Key': key}, json={'expectedRevisionHash': draft['revisionHash']})
            assert forbidden.status_code == 403
            checked = check_revision(Config(website_base_url=base), Client(), draft['revisionId'], draft['revisionHash'])
            assert checked['status'] == 'checked', checked
            assert not any(d['code'] in {'KATEX_RENDER_ERROR', 'IMAGE_LOAD_FAILED', 'PREVIEW_BROWSER_ERROR', 'RENDERED_TEXT_DIFFERENCE'} for d in checked['diagnostics']), checked
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.goto(base + '/login', wait_until='domcontentloaded')
            page.wait_for_function("Object.keys(document.querySelector('#email') || {}).some(key => key.startsWith('__reactFiber'))")
            page.locator('#email').fill(email); page.locator('#password').fill(password)
            page.get_by_role('button', name='Log In', exact=True).click()
            page.wait_for_url(lambda url: '/login' not in urlsplit(url).path, timeout=30_000)
            for kind, draft, content in staged:
                print('Publishing through dashboard: ' + kind, flush=True)
                page.goto(base + draft['previewUrl'], wait_until='domcontentloaded')
                page.locator('[data-preview-ready="true"]').wait_for(timeout=45_000)
                with page.expect_response(lambda response: response.url.endswith('/publish'), timeout=30_000) as publication:
                    page.get_by_role('button', name='Publish this revision').click()
                published = publication.value
                assert published.ok, (published.status, published.json())
                page.get_by_role('status').filter(has_text='Published').wait_for(timeout=10_000)
                live = http.get(base + '/api/mcp/v1/revisions/' + draft['revisionId'], headers=headers).json()['revision']
                assert live['state'] == 'published'
                live_path = live['livePath']; records.append(live_path)
                if kind == 'chapter':
                    anonymous = browser.new_context()
                    public_page = anonymous.new_page()
                    public_page.goto(base + published.json()['publicUrl'], wait_until='domcontentloaded')
                    public_page.get_by_text('Retained styled prose', exact=False).wait_for(timeout=30_000)
                    assert public_page.locator('img[src*="/api/mcp/v1/assets/picture"]').count() == 1
                    public_page.wait_for_function("""() => {
                        const img = document.querySelector('img[src*="/api/mcp/v1/assets/picture"]');
                        return img && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0;
                    }""", timeout=20_000)
                    assert public_page.locator('.katex').count() > 0, 'Public article math did not render'
                    anonymous.close()
                    original_url = base + f"/api/mcp/v1/assets/picture?revisionId={draft['revisionId']}"
                    assert http.get(original_url).content == original_bytes
                    replacement = BytesIO(); Image.new('RGB', (3, 4), 'blue').save(replacement, format='PNG')
                    upload = http.put(base + f"/api/mcp/v1/imports/{draft['importId']}/assets/picture", content=replacement.getvalue(), headers={**headers, 'Content-Type': 'image/png'})
                    assert upload.is_success, upload.text
                    storage_objects.append(upload.json()['storagePath'])
                    assert http.get(original_url).content == original_bytes, 'Replacing a source image changed an immutable published revision'
                    image_revision = post(f"/api/mcp/v1/imports/{draft['importId']}/revisions", {'content': content, 'expectedRevisionId': draft['revisionId'], 'assetBindings': [{'assetId': 'picture', 'targetPointer': '/blocks/2/data/file/url', 'websiteAsset': upload.json()}]}, {**headers, 'Idempotency-Key': name + '-image-update'})
                    revisions.append(image_revision['revisionId']); later_checks.append(image_revision)
                    assert http.get(base + f"/api/mcp/v1/assets/picture?revisionId={image_revision['revisionId']}").status_code == 401
                if kind == 'test':
                    # A later draft remains private and cannot publish against stale review.
                    next_content = {**content, 'directions': 'Updated directions. $@\\unknowncommand{x}$'}
                    updated = post(f"/api/mcp/v1/imports/{draft['importId']}/revisions", {'content': next_content, 'expectedRevisionId': draft['revisionId'], 'sourceMap': [{'nodeId': 'n', 'targetPointer': '/directions'}], 'resolutions': [], 'assetBindings': []}, {**headers, 'Idempotency-Key': key + '-update'})
                    revisions.append(updated['revisionId'])
                    saved = http.get(base + '/api/mcp/v1/revisions/' + updated['revisionId'], headers=headers).json()['revision']
                    stale = http.post(base + f"/api/mcp/v1/imports/{draft['importId']}/revisions", json={'content': next_content, 'expectedRevisionId': draft['revisionId']}, headers={**headers, 'Idempotency-Key': name + '-stale-edit'})
                    assert stale.status_code == 409
                    assert saved['content']['directions'] == next_content['directions'] and saved['sourceMap'][0]['nodeId'] == 'n'
                    assert saved['state'] == 'draft'
                    later_checks.append(updated)
                    page.goto(base + updated['previewUrl']); page.locator('[data-preview-ready="true"]').wait_for()
                    page.set_viewport_size({'width': 390, 'height': 844})
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
                    page.screenshot(path=str(tmp_path / 'mcp-preview-mobile.png'), full_page=True)
                    with page.expect_response(lambda response: response.url.endswith('/publish')) as publication:
                        page.get_by_role('button', name='Publish this revision').click()
                    assert publication.value.ok, 'A confirmed rendering error became a publication gate'
            browser.close()
        for updated in later_checks:
            checked = check_revision(Config(website_base_url=base), Client(), updated['revisionId'], updated['revisionHash'])
            assert checked['status'] == 'checked', checked
            if updated.get('importId') == staged[1][1]['importId']:
                assert any(d['code'] == 'KATEX_PARSE_ERROR' for d in checked['diagnostics']), checked
        # Role changes invalidate both the direct connection and scoped preview.
        write('users/' + user['localId'], {'access': 'user', 'username': name, 'email': email})
        assert http.get(base + '/api/mcp/v1/revisions/' + staged[0][1]['revisionId'], headers=headers).status_code == 403
        print(json.dumps({'formats': list(cases), 'checkedRevisions': len(revisions), 'seconds': round(time.monotonic() - started, 1), 'qualityPolicy': 'advisory', 'publication': 'dashboard-only'}))
    finally:
        # Delete only this test's generated records; never flush emulator databases.
        if token:
            for collection in ('mcpPreviewSessions', 'mcpImportIdempotency', 'mcpRevisionIdempotency'):
                query = {'structuredQuery': {'from': [{'collectionId': collection}], 'where': {'fieldFilter': {'field': {'fieldPath': 'ownerUid'}, 'op': 'EQUAL', 'value': {'stringValue': user['localId']}}}}}
                found = http.post(db + ':runQuery', headers={'Authorization': 'Bearer owner'}, json=query)
                if found.is_success:
                    for row in found.json():
                        if row.get('document'): records.append(row['document']['name'].split('/documents/', 1)[1])
        for revision in revisions: records.append('contentRevisions/' + revision)
        for imported in imports: records.append('mcpImports/' + imported)
        for path in reversed(records): http.delete(db + '/' + path, headers={'Authorization': 'Bearer owner'})
        for path in storage_objects: http.delete('http://127.0.0.1:9199/v0/b/demo-aproject.appspot.com/o/' + quote(path, safe=''), headers={'Authorization': 'Bearer owner'})
        if token: http.post('http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/accounts:delete?key=demo-api-key', json={'idToken': token})
        http.close()
