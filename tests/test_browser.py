from fivehive_mcp.browser import _expected_caption_fields
from types import SimpleNamespace


def test_math_tables_do_not_join_words_but_missing_cell_text_is_detected():
    import pytest
    from playwright.sync_api import sync_playwright
    from fivehive_mcp import browser
    script = browser.OBSERVATION_SCRIPT
    raw='<table><thead><tr><th>Color</th><th>Rate</th></tr></thead><tbody><tr><td>Blue</td><td>$@32$</td></tr><tr><td>Green</td><td>$@4$</td></tr></tbody></table>'
    with sync_playwright() as p:
        try:instance=p.chromium.launch(headless=True)
        except Exception:pytest.skip('Install Chromium for rendered checks')
        try:
            page=instance.new_page()
            page.set_content('<section data-mcp-preview><div data-mcp-field="/table">'+raw.replace('$@32$','<span class="katex">32</span>').replace('$@4$','<span class="katex">4</span>')+'</div></section>')
            page.locator('[data-mcp-field]').evaluate('(el,raw)=>el.setAttribute("data-mcp-expected",raw)',raw)
            assert not page.evaluate(script,[])['failures']
            page.locator('td').filter(has_text='Green').evaluate('el=>el.textContent=""')
            problems=page.evaluate(script,[])['failures']
            assert any(f['code']=='RENDERED_TEXT_DIFFERENCE' and 'Green' in f['message'] for f in problems)
        finally:instance.close()


def test_empty_source_captions_do_not_create_browser_errors():
    content = {"blocks": [
        {"type": "image", "data": {"file": {"url": "/img"}, "caption": ""}},
        {"type": "paragraph", "data": {"text": "Text"}},
    ]}
    assert _expected_caption_fields(content) == []


def test_nonempty_plain_and_rich_captions_are_checked():
    content = {"blocks": [
        {"type": "image", "data": {"caption": "Figure 1. Caption"}},
        {"type": "image", "data": {"caption": "", "richCaption": {"blocks": [{"text": "Source credit"}]}}},
        {"type": "image", "data": {"caption": ""}},
    ]}
    assert _expected_caption_fields(content) == ["/blocks/0/data", "/blocks/1/data"]


def test_verification_context_tracks_renderer_and_actual_asset_identity(monkeypatch):
    from fivehive_mcp import browser
    renderer = {'qualityVersion':browser.CONTRACT_VERSION,'privateRevisionPreview':True,'rendererVersion':'one'}
    monkeypatch.setattr(browser,'capabilities',lambda _:renderer)
    etag=['asset-one']; calls=[]
    def head(url, **kwargs):
        calls.append((url,kwargs))
        return SimpleNamespace(headers={'etag':etag[0],'content-length':'20'},raise_for_status=lambda:None)
    monkeypatch.setattr(browser.httpx,'head',head)
    config=SimpleNamespace(website_base_url='http://localhost:3000')
    client=SimpleNamespace(_headers=lambda:{'Authorization':'Bearer test-only'})
    content={'image':'/api/mcp/v1/assets/a?revisionId=r'}; bindings=[{'targetPointer':'/image'}]
    first=browser.verification_context(config,content,bindings,client)
    assert first and browser.verification_context(config,content,bindings,client)==first
    content['image']='/api/mcp/v1/assets/a?revisionId=new-revision'
    assert browser.verification_context(config,content,bindings,client)==first
    assert calls[0][1]['headers']['Authorization']=='Bearer test-only'
    etag[0]='changed-bytes'
    assert browser.verification_context(config,content,bindings,client)!=first
    etag[0]='asset-one';renderer['rendererVersion']='two'
    assert browser.verification_context(config,content,bindings,client)!=first
    renderer['rendererVersion']=None
    assert browser.verification_context(config,content,bindings,client) is None


def test_failed_asset_never_reuses_previous_success(monkeypatch):
    from fivehive_mcp import browser
    monkeypatch.setattr(browser,'capabilities',lambda _:{'qualityVersion':browser.CONTRACT_VERSION,'privateRevisionPreview':True,'rendererVersion':'same'})
    monkeypatch.setattr(browser.httpx,'head',lambda *a,**kw: (_ for _ in ()).throw(RuntimeError('gone')))
    assert browser.verification_context(SimpleNamespace(website_base_url='http://localhost:3000'), {'image':'/gone'}, [{'targetPointer':'/image'}]) is None


def test_actual_dom_observer_distinguishes_scrolling_from_clipping():
    import pytest
    from playwright.sync_api import sync_playwright
    from fivehive_mcp import browser
    script = browser.OBSERVATION_SCRIPT
    with sync_playwright() as p:
        try: instance=p.chromium.launch(headless=True)
        except Exception: pytest.skip('Install Chromium to run actual DOM checks')
        try:
            page=instance.new_page(viewport={'width':390,'height':844})
            page.set_content('''<section data-mcp-preview style="width:350px">
              <div data-mcp-field="/wide"><span role="region" tabindex="0" style="display:inline-block;max-width:100%;overflow-x:auto"><table style="width:900px"><tr><td>Wide valid array</td></tr></table></span></div>
              <p data-mcp-field="/currency">Price $20.</p><code>$literal</code>
              <p data-mcp-field="/relation"><span class="katex">Q</span> &gt; <span class="katex">K</span></p>
              <div data-mcp-question>First</div><div data-mcp-question>Second</div>
              <div data-mcp-question data-mcp-field="/last"><span class="katex-error">Bad math</span><img src="data:image/png;base64,invalid"></div>
            </section>''')
            result=page.evaluate(script,[])
            assert result['questionCount']==3
            assert not any(f['code']=='HORIZONTAL_OVERFLOW' for f in result['failures'])
            assert any(f['code']=='KATEX_RENDER_ERROR' and f['targetPointer']=='/last' for f in result['failures'])
            assert any(f['code']=='IMAGE_LOAD_FAILED' for f in result['failures'])
            assert not any(f['code']=='VISIBLE_MATH_DELIMITER' for f in result['failures'])
            page.locator('[data-mcp-preview]').evaluate("e=>{const x=document.createElement('p');x.style.width='900px';x.textContent='Clipped';e.appendChild(x);}")
            assert any(f['code']=='HORIZONTAL_OVERFLOW' for f in page.evaluate(script,[])['failures'])
            scoped=browser._observe(page,script,[],['/last'])
            assert any(f['code']=='KATEX_RENDER_ERROR' for f in scoped['failures'])
            assert not any(f['code']=='HORIZONTAL_OVERFLOW' for f in scoped['failures'])
            assert browser._observe(page,script,[],['/last/value'])['mathErrorCount'] == scoped['mathErrorCount']
            assert browser._observe(page,script,[],['/missing'])['failures'][0]['code']=='PREVIEW_FIELD_NOT_FOUND'
        finally: instance.close()


def test_check_content_uses_preview_session_and_plain_content_readback(tmp_path, monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlsplit
    import pytest
    from playwright.sync_api import sync_playwright
    from fivehive_mcp import browser

    with sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
            b.close()
        except Exception:
            pytest.skip('Install Chromium to run actual DOM checks')

    requests = []
    saved_doc = {
        'contentId': 'c1',
        'contentType': 'chapter',
        'destination': {'subjectSlug': 'chem', 'unitId': 'u1', 'contentId': 'c1', 'mode': 'update'},
        'editorUrl': '/admin/subjects/chem/units/u1/chapters/c1',
        'previewUrl': '/chem/u1/c1',
        'contentVersion': 'ver-1',
        'metadata': {'title': 'Sample'},
        'content': {'time': 1, 'version': '2.30.2', 'blocks': [{'id': 'p1', 'type': 'paragraph', 'data': {'text': 'Plants grow tall.'}}]},
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
            requests.append(('POST', self.path, body))
            if self.path == '/api/mcp/v1/content/preview-session':
                payload = json.dumps({'url': '/mcp-preview/tool-token-123', 'expiresAt': '2030-01-01T00:00:00Z'}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(404)
            self.end_headers()

        def do_GET(self):
            requests.append(('GET', self.path, None))
            if self.path.startswith('/api/mcp/v1/content?'):
                qs = parse_qs(urlsplit(self.path).query)
                assert qs == {'subjectSlug': ['chem'], 'unitId': ['u1'], 'contentType': ['chapter'], 'contentId': ['c1']}
                payload = json.dumps(saved_doc).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == '/mcp-preview/tool-token-123':
                html = ('<!doctype html><html><body>'
                        '<section data-mcp-preview data-preview-ready="true" data-content-id="c1">'
                        '<p data-mcp-field="/blocks/0/data/text">Plants grow tall.</p>'
                        '</section></body></html>').encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            self.send_response(404)
            self.end_headers()

    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f'http://127.0.0.1:{server.server_port}'
        monkeypatch.setattr(browser, 'capabilities', lambda _: {'qualityVersion': browser.CONTRACT_VERSION, 'contentPreview': True, 'rendererVersion': 'r1'})
        config = SimpleNamespace(website_base_url=base)
        client = SimpleNamespace(_headers=lambda: {'Authorization': 'Bearer test-token'})
        screenshot = tmp_path / 'preview.png'
        result = browser.check_content(config, client, 'chem', 'u1', 'chapter', 'c1', expected_version='ver-1', screenshot_path=screenshot)
        assert result['status'] == 'checked', json.dumps(result)
        assert result['readyForNextItem'] is True
        assert result['contentId'] == 'c1'
        assert result['contentVersion'] == 'ver-1'
        assert 'revisionId' not in result
        assert screenshot.exists()
        assert ('POST', '/api/mcp/v1/content/preview-session', {'subjectSlug': 'chem', 'unitId': 'u1', 'contentType': 'chapter', 'contentId': 'c1'}) in requests
        assert any(method == 'GET' and path.startswith('/api/mcp/v1/content?') for method, path, _ in requests)
        assert not any('revisions' in path or 'imports' in path for _, path, _ in requests)

        stale = browser.check_content(config, client, 'chem', 'u1', 'chapter', 'c1', expected_version='ver-0')
        assert stale['status'] == 'unverified'
        assert stale['diagnostics'][0]['code'] == 'RENDER_CHECK_UNAVAILABLE'
        assert stale['diagnostics'][0]['checkPhase'] == 'content-readback'
    finally:
        server.shutdown()


def test_resolve_preview_url_blocks_external_and_protocol_relative_urls():
    import pytest
    from fivehive_mcp import browser
    assert browser._resolve_preview_url('http://localhost:3000', '/mcp-preview/abc') == 'http://localhost:3000/mcp-preview/abc'
    assert browser._resolve_preview_url('http://localhost:3000', 'http://localhost:3000/mcp-preview/abc') == 'http://localhost:3000/mcp-preview/abc'
    for bad in ('', '//evil.test/x', 'https://evil.test/mcp-preview/abc', 'javascript:alert(1)'):
        with pytest.raises(RuntimeError):
            browser._resolve_preview_url('http://localhost:3000', bad)
