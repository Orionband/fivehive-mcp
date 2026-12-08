from fivehive_mcp.browser import _expected_caption_fields
from types import SimpleNamespace


def test_math_tables_do_not_join_words_but_missing_cell_text_is_detected():
    import ast,inspect
    import pytest
    from playwright.sync_api import sync_playwright
    from fivehive_mcp import browser
    tree=ast.parse(inspect.getsource(browser.check_revision))
    script=next(n.value.value for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='observation_script' for t in n.targets))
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
    import ast
    import inspect
    import pytest
    from playwright.sync_api import sync_playwright
    from fivehive_mcp import browser
    tree=ast.parse(inspect.getsource(browser.check_revision))
    script=next(n.value.value for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='observation_script' for t in n.targets))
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
