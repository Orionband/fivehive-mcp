"""Isolated, local website verification. No desktop/browser takeover."""
from datetime import datetime, timezone
from urllib.parse import urlsplit
import httpx
CHECKER_VERSION = 'porting-batched-review-10'
CHECKER_CAPABILITIES = ['residual-dollar-currency-exception', 'source-practice-coverage', 'local-katex', 'question-explanation-alignment', 'scoped-math-repair', 'scoped-question-checks', 'complete-grouped-findings', 'review-decisions', 'verification-reuse', 'original-source-coverage', 'eager-source-assets', 'precise-list-lines', 'scoped-review-refresh']
CHECKER_CAPABILITIES += ['assessment-source-copy', 'verified-choice-crops', 'native-assessment-tables', 'explicit-frq-scoring-rows', 'remembered-source-settings']
from .quality import finding, CONTRACT_VERSION, strings, visible
from .website_client import safe_website_error


def capabilities(config):
    response = httpx.get(config.website_base_url.rstrip("/") + "/api/mcp/v1/capabilities", timeout=15, follow_redirects=False)
    response.raise_for_status()
    return response.json()


def doctor(config, connected=False):
    import importlib.metadata
    result = {"website": config.website_base_url, "qualityVersion": CONTRACT_VERSION, "websiteConnected": connected, "checks": [], 'portingCheckerVersion':CHECKER_VERSION, 'portingChecks':CHECKER_CAPABILITIES}
    try:
        remote = capabilities(config)
        result["checks"].append({"name": "website", "status": "available" if remote.get("qualityVersion") == CONTRACT_VERSION and remote.get("privateRevisionPreview") else "incompatible", "capabilities": remote})
    except (httpx.HTTPError, ValueError):
        result["checks"].append({"name": "website", "status": "unavailable", "action": "Check the configured website and matching server version."})
    if connected:
        from .website_client import WebsiteClient
        try:
            WebsiteClient(config).get("/api/mcp/v1/destinations")
            result["checks"].append({"name": "connection", "status": "available"})
        except Exception as error:
            result["checks"].append({"name": "connection", "status": "unavailable", "error": safe_website_error(error), "action": "Resolve the structured website error, then retry the connection check."})
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        result["checks"].append({"name": "browser", "status": "available", "playwrightVersion": importlib.metadata.version("playwright")})
    except Exception:
        result["checks"].append({"name": "browser", "status": "unavailable", "action": "Run fivehive-mcp install-browser, then rerun fivehive-mcp doctor."})
    return result


def _expected_caption_fields(content):
    """Only require a rendered caption when the saved image has one."""
    fields = []
    for index, block in enumerate(content.get("blocks", [])):
        if not isinstance(block, dict) or block.get("type") != "image":
            continue
        data = block.get("data", {})
        if not isinstance(data, dict):
            continue
        caption = data.get("caption", "")
        rich_caption = data.get("richCaption")
        rich_text = " ".join(text for _, text in strings(rich_caption)) if rich_caption else ""
        if visible(str(caption)).strip() or visible(rich_text).strip():
            fields.append(f"/blocks/{index}/data")
    return fields


def verification_context(config, content, bindings, client=None):
    """Reuse only a successful check with a known renderer and unchanged assets."""
    import hashlib
    import json
    from concurrent.futures import ThreadPoolExecutor
    try:
        remote = capabilities(config)
        if not remote.get('rendererVersion') or remote.get('qualityVersion') != CONTRACT_VERSION or not remote.get('privateRevisionPreview'): return None
        from .quality import pointer_get
        from urllib.parse import urljoin
        urls = sorted({urljoin(config.website_base_url, pointer_get(content,b['targetPointer'])) for b in bindings})
        def identity(url):
            headers = client._headers() if client and urlsplit(url).netloc == urlsplit(config.website_base_url).netloc else {}
            response = httpx.head(url, headers=headers, timeout=2, follow_redirects=False)
            response.raise_for_status()
            etag = response.headers.get('etag')
            return [url,etag,response.headers.get('content-length')] if etag else None
        with ThreadPoolExecutor(max_workers=6) as pool:
            assets = list(pool.map(identity,urls))
        if any(a is None for a in assets): return None
        by_url=dict(zip(urls,assets))
        identities=sorted([[b.get('assetId',b['targetPointer']),b['targetPointer'],*by_url[urljoin(config.website_base_url,pointer_get(content,b['targetPointer']))][1:]] for b in bindings])
        return hashlib.sha256(json.dumps([config.website_base_url,CHECKER_VERSION,remote['rendererVersion'],remote.get('qualityVersion'),identities,[1280,390]],sort_keys=True).encode()).hexdigest()
    except Exception:
        return None  # No cache is safer than treating stale/unavailable assets as verified.


def _observe(page, script, captions, fields=None):
    if not fields:
        return page.evaluate(script,captions)
    scoped = script.replace("const root = document.querySelector('[data-mcp-preview]');", "const root = selected;")
    run = "args => { const fields=[...document.querySelectorAll('[data-mcp-preview] [data-mcp-field]')]; const exact=fields.find(e=>e.getAttribute('data-mcp-field')===args.field); const ancestor=fields.filter(e=>args.field.startsWith(e.getAttribute('data-mcp-field')+'/')).sort((a,b)=>b.getAttribute('data-mcp-field').length-a.getAttribute('data-mcp-field').length)[0]; const selectedFields=exact?[exact]:ancestor?[ancestor]:fields.filter(e=>e.getAttribute('data-mcp-field').startsWith(args.field+'/')); if(!selectedFields.length)return null; return selectedFields.map(selected=>(" + scoped + ")(args.captions)); }"
    combined={'failures':[], 'questionCount':0,'imageCount':0,'loadedImageCount':0,'renderedMathCount':0,'mathErrorCount':0}
    for field in dict.fromkeys(fields):
        result=page.evaluate(run,{'field':field,'captions':captions})
        if result is None:
            combined['failures'].append({'code':'PREVIEW_FIELD_NOT_FOUND','targetPointer':field,'message':'This field is not present in the staged preview; inspect the current revision.'})
        else:
            for item in result:
                combined['failures'].extend(item.pop('failures'))
                for key in combined:
                    if key!='failures': combined[key]+=item.get(key,0)
    return combined


def check_revision(config, client, revision_id, expected_hash=None, screenshot_path=None, field_pointers=None):
    result = {"revisionId": revision_id, "revisionHash": expected_hash, "status": "unverified", "diagnostics": [], "checkedAt": datetime.now(timezone.utc).isoformat()}
    phase = "compatibility"
    try:
        remote = capabilities(config)
        if remote.get("qualityVersion") != CONTRACT_VERSION or not remote.get("privateRevisionPreview"):
            raise RuntimeError("incompatible website")
        from playwright.sync_api import sync_playwright
        phase = "browser"
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                base = config.website_base_url.rstrip("/")
                phase = "preview-session"
                session = context.request.post(base + f"/api/mcp/v1/revisions/{revision_id}/preview-session", headers=client._headers(), timeout=30_000)
                if not session.ok:
                    raise RuntimeError("preview authentication unavailable")
                # Playwright's APIRequestContext has an independent cookie jar
                # in some supported runtimes. The preview page makes its own
                # unauthenticated Firebase client request, authorized by this
                # short-lived, revision-scoped HttpOnly cookie. Transfer only
                # that cookie to the isolated browser context, never its value
                # to logs or results.
                set_cookie = session.headers.get("set-cookie", "")
                cookie_pair = next((part.strip() for part in set_cookie.split(";") if part.strip().startswith(f"fh-preview-{revision_id}=")), None)
                if cookie_pair is None:
                    raise RuntimeError("preview session did not issue its browser cookie")
                cookie_value = cookie_pair.split("=", 1)[1]
                hostname = urlsplit(base).hostname
                context.add_cookies([{
                    "name": f"fh-preview-{revision_id}",
                    "value": cookie_value,
                    "url": base + "/",
                    "httpOnly": True,
                    "secure": urlsplit(base).scheme == "https",
                    "sameSite": "Strict",
                }])
                preview_path = session.json()["previewUrl"]
                if not preview_path.startswith("/admin/imports/"):
                    raise RuntimeError("unexpected preview destination")
                readback = context.request.get(base + f"/api/mcp/v1/revisions/{revision_id}").json()
                phase = "revision-readback"
                revision = readback.get("revision", {})
                if expected_hash and revision.get("revisionHash") != expected_hash:
                    raise RuntimeError("revision changed")
                result["revisionHash"] = revision.get("revisionHash")
                page = context.new_page()
                phase = "navigation"
                errors = []
                page.on("pageerror", lambda _: errors.append("The website preview raised a browser error."))
                response = page.goto(base + preview_path, wait_until="domcontentloaded", timeout=60_000)
                if not response or not response.ok:
                    raise RuntimeError("preview page unavailable")
                page.locator('[data-mcp-preview][data-preview-ready="true"]').wait_for(timeout=45_000)
                phase = "rendered-content"
                page.locator('[data-mcp-preview] img').evaluate_all("imgs => imgs.forEach(img => img.loading = 'eager')")
                if page.locator("[data-mcp-preview]").get_attribute("data-revision-id") != revision_id:
                    raise RuntimeError("wrong revision displayed")
                phase = "images"
                try:
                    page.wait_for_function("Array.from(document.querySelectorAll('[data-mcp-preview] img')).every(img => img.complete)", timeout=20_000)
                except Exception:
                    result['diagnostics'].append(finding('IMAGE_LOAD_FAILED','/','Some preview images did not finish loading. Retry image verification.'))
                diagnostics = page.locator("[data-mcp-diagnostics]").text_content()
                import json
                result["diagnostics"].extend(json.loads(diagnostics or "[]"))
                saved_content = revision.get("content", {})
                expected_caption_fields = _expected_caption_fields(saved_content)
                observation_script = r"""expectedCaptionFields => {
                  const root = document.querySelector('[data-mcp-preview]');
                  const failures = [];
                  if (root.querySelector('[data-mcp-render-failed]')) failures.push({code:'PREVIEW_RENDER_FAILED', targetPointer:'/', message:'The website could not render part of this saved revision.'});
                  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
                  let node;
                  while (node = walker.nextNode()) {
                    if (node.parentElement.closest('.katex, .katex-error, code, pre, script, style')) continue;
                    const text = (node.textContent || '')
                      .replace(/(?:https?:\/\/|www\.)[^\s<>]+|(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\)[^\s<>]+/g,'')
                      .replace(/(?<![\w$\\])\$(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?(?![\w$]|[.,]\d|[+*/^_=<>])(?=$|\s|[;:!?)]|[.,](?:\s|$))/g,'');
                    const pointer = node.parentElement.closest('[data-mcp-field]')?.getAttribute('data-mcp-field') || '/';
                    if (/[√∫∑]|[⁄]|(?:lim|sin|cos|tan)\s*[(ₓₜ]|[₀-₉²³]/u.test(text)) failures.push({code:'MATH_CONVERSION_REVIEW',targetPointer:pointer,message:'Source-style mathematical notation remains outside KaTeX; compare with the source and convert formulas.'});
                    if (text.includes('$')) failures.push({code:'VISIBLE_MATH_DELIMITER',targetPointer:pointer,message:'A dollar sign remains visible outside math or clear currency; inspect the formula delimiters.'});
                    if (/\\(?:sqrt|frac|dfrac|sin|cos|lim|vec|langle|rangle|left|right|ce|text|begin|end)\b|[\^_]\{[^}]+\}/.test(text) || /(?<![\\A-Za-z])ce\{/.test(text)) failures.push({code:'VISIBLE_ORPHAN_MATH',targetPointer:pointer,message:'Unconverted mathematical notation is visible outside rendered math.'});
                    if (/<\/?(?:br|b|u|i|sup|sub|p|div|span)\b[^>]*>/i.test(text)) failures.push({code:'VISIBLE_HTML_TAG',targetPointer:pointer,message:'Literal HTML markup is visible in rendered text (for example inside a plain-text table cell).'});
                  }
                  for (const err of root.querySelectorAll('.katex-error')) {
                    const pointer = err.closest('[data-mcp-field]')?.getAttribute('data-mcp-field') || '/';
                    failures.push({code:'KATEX_RENDER_ERROR',targetPointer:pointer,message:'A math expression failed to render in KaTeX.'});
                  }
                  if (root.scrollWidth > root.clientWidth + 4) failures.push({code:'HORIZONTAL_OVERFLOW',targetPointer:'/',message:'Content overflows the preview width; inspect tables and long formulas at this viewport.'});
                  for (const field of root.querySelectorAll('[data-mcp-field], table, [role="region"]')) {
                    const box=field.getBoundingClientRect();
                    // An inner array can be wider than its accessible scroll region.
                    // Only suppress that inner geometry when the region itself fits.
                    let contained=false;
                    for(let parent=field.parentElement;parent && parent!==root;parent=parent.parentElement){
                      const css=getComputedStyle(parent), bounds=parent.getBoundingClientRect(), outer=root.getBoundingClientRect();
                      if (['auto','scroll'].includes(css.overflowX) && parent.clientWidth>0 && bounds.left>=outer.left-4 && bounds.right<=outer.right+4){contained=true;break;}
                    }
                    if(contained) continue;
                    if (box.right > root.getBoundingClientRect().right+4 || (field.scrollWidth>field.clientWidth+4 && getComputedStyle(field).overflowX==='visible')) {
                      failures.push({code:'HORIZONTAL_OVERFLOW',targetPointer:field.closest('[data-mcp-field]')?.getAttribute('data-mcp-field')||'/',message:'A question, table or formula exceeds its available width; inspect this field.'});
                    }
                  }
                  for (const fig of root.querySelectorAll('figure')) {
                    const cap = fig.querySelector('figcaption');
                    const next = fig.nextElementSibling;
                    if (cap && !cap.textContent.trim() && next && /^(?:Image Source|Source:|Credit:)/i.test((next.textContent || '').trim())) {
                      const pointer = next.getAttribute('data-mcp-field') || '/';
                      failures.push({code:'DETACHED_IMAGE_CAPTION',targetPointer:pointer,message:'Image source/credit is in a paragraph below the figure instead of inside its caption.'});
                    }
                  }
                  for (const caption of root.querySelectorAll('figcaption')) {
                    const pointer = caption.closest('[data-mcp-field]')?.getAttribute('data-mcp-field') || '/';
                    if (expectedCaptionFields.includes(pointer) && !caption.textContent.trim()) failures.push({code:'EMPTY_FIGURE_CAPTION',targetPointer:pointer,message:'The saved caption has text but the rendered figure caption is empty.'});
                  }
                  for (const img of root.querySelectorAll('img')) if (!img.complete || !img.naturalWidth || !img.naturalHeight) failures.push({code:'IMAGE_LOAD_FAILED', targetPointer:'/', message:'An image failed to load in the saved preview.'});
                  for (const field of [root,...root.querySelectorAll('[data-mcp-field]')]) {
                    const raw = field.getAttribute('data-mcp-expected') || '';
                    const prose = raw.replace(/\$@[^$]+\$/g, ' ').replace(/\[image:[^\]]+\]/g, ' ').replace(/```[\s\S]*?```/g, ' ')
                      .replace(/<\/(?:td|th|tr|p|div|li)>|<br\s*\/?>/gi, '$& ');
                    const template = document.createElement('template'); template.innerHTML = prose;
                    const words = (template.content.textContent || '').match(/[\p{L}\p{N}]{3,}/gu) || [];
                    const actual = field.textContent || '';
                    const missing = [...new Set(words.filter(word => !actual.includes(word)))];
                    if (missing.length) failures.push({code:'RENDERED_TEXT_DIFFERENCE', targetPointer:field.getAttribute('data-mcp-field'), message:'Saved prose may be missing: '+missing.slice(0,8).join(', ')+'. Inspect this field against the cached source.'});
                    const mathText = raw.replace(/<code\b[^>]*>[\s\S]*?<\/code>|```[\s\S]*?```|`[^`]*`/g, '');
                    const expectedMath = (mathText.match(/\$@[^$]+\$/g) || []).length;
                    if (expectedMath > field.querySelectorAll('.katex, .katex-error').length) failures.push({code:'RENDERED_MATH_DIFFERENCE', targetPointer:field.getAttribute('data-mcp-field'), message:'A saved math span did not survive the website rendering path.'});
                  }
                  return {failures, questionCount:root.querySelectorAll('[data-mcp-question]').length, imageCount:root.querySelectorAll('img').length, loadedImageCount:[...root.querySelectorAll('img')].filter(img=>img.complete && img.naturalWidth>0 && img.naturalHeight>0).length, renderedMathCount:root.querySelectorAll('.katex').length, mathErrorCount:root.querySelectorAll('.katex-error').length};
                }"""
                observations = _observe(page, observation_script, expected_caption_fields, field_pointers)
                page.set_viewport_size({"width": 390, "height": 844})
                mobile = _observe(page, observation_script, expected_caption_fields, field_pointers)
                result["mobileObservations"] = {k: v for k, v in mobile.items() if k != 'failures'}
                result["diagnostics"].extend(finding(d["code"], d["targetPointer"], d["message"], viewport='mobile') for d in mobile['failures'])
                page.set_viewport_size({"width": 1280, "height": 900})
                result["diagnostics"].extend(finding(d["code"], d["targetPointer"], d["message"]) for d in observations.pop("failures"))
                result["diagnostics"].extend(finding("PREVIEW_BROWSER_ERROR", "/", error) for error in errors)
                result["observations"] = observations
                expected_count = len(saved_content.get("questions", [])) if revision.get("contentType") != "chapter" else sum(len(block.get("data", {}).get("questions", [])) for block in saved_content.get("blocks", []) if block.get("type") == "questionsAddCard")
                observations["expectedQuestionCount"] = expected_count
                observations["questionCoverage"] = "matched" if expected_count == observations["questionCount"] else "mismatch"
                if observations["questionCoverage"] == "mismatch" and not field_pointers:
                    result["diagnostics"].append(finding("QUESTION_RENDER_COUNT", "/questions", "The rendered review did not expose every saved question. Inspect the preview before claiming complete coverage."))
                if revision.get("contentType") == "chapter" and expected_count > 0 and not field_pointers:
                    mounted_cards = page.locator('[data-mcp-preview] [class*="questions-block-"]').count()
                    if mounted_cards:
                        empty_cards = page.evaluate("""() => Array.from(document.querySelectorAll('[data-mcp-preview] [class*="questions-block-"]')).filter(el => !el.children.length).length""")
                        if empty_cards:
                            result["diagnostics"].append(finding("QUESTION_HYDRATION_FAILED", "/questions", "An interactive article question card did not hydrate in the preview."))
                        else:
                            # The static review above exposes every saved question.
                            # Exercise each interactive card without repeating global walks.
                            for card in page.locator('[data-mcp-preview] [class*="questions-block-"]').all():
                                for _ in range(expected_count):
                                    for width in (1280, 390):
                                        page.set_viewport_size({'width':width,'height':900})
                                        if card.locator('.katex-error').count():
                                            result['diagnostics'].append(finding('KATEX_RENDER_ERROR','/questions','An interactive question formula failed to render.',viewport='mobile' if width==390 else 'desktop'))
                                        if card.locator('img').evaluate_all('imgs => imgs.some(img => !img.complete || !img.naturalWidth || !img.naturalHeight)'):
                                            result['diagnostics'].append(finding('IMAGE_LOAD_FAILED','/questions','An interactive question image failed to load.'))
                                    next_btn=card.locator('button:has-text("Next")').first
                                    if not next_btn.count() or not next_btn.is_enabled(): break
                                    next_btn.click()
                                page.set_viewport_size({'width':1280,'height':900})
                unique={}
                for d in result['diagnostics']:
                    unique[(d.get('code'),d.get('targetPointer'),d.get('viewport'))]=d
                result['diagnostics']=list(unique.values())
                if screenshot_path:
                    page.screenshot(path=str(screenshot_path), full_page=True)
                # Checked means observations were collected, not that the item
                # is ready. Make unresolved findings impossible to mistake for
                # a successful completion signal in the tool response.
                result["status"] = "checked"
                result['coverage']='selected-fields-only' if field_pointers else 'full'
                if field_pointers:
                    result['selectedFields']=field_pointers
                    observations['questionCoverage']='not-a-full-review'
                result["readyForNextItem"] = not field_pointers and not bool(result["diagnostics"])
                result["next"] = ("Inspect each finding, correct confirmed errors and recheck this item before starting the next. Document source evidence for false positives."
                                  if result["diagnostics"] else "Compare every source formula, figure and question with the screenshot and saved readback before marking the item complete.")
                result["reviewStatus"] = "findings" if result["diagnostics"] else "automated-checks-passed"
                result["sourceFidelity"] = "requires-agent-comparison"
            finally:
                browser.close()
    except Exception as error:
        # Never expose session cookies, bearer headers, temporary image URLs, or exception HTML.
        result["diagnostics"].append(finding("RENDER_CHECK_UNAVAILABLE", "/", f"Local verification stopped during {phase}. Run doctor and inspect private preview access; this content remains unverified.", checkPhase=phase, errorType=type(error).__name__))
    return result
