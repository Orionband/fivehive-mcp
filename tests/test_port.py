import copy
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from fivehive_mcp import port
from fivehive_mcp.quality import pointer_get


def paragraph(i, text, style="NORMAL_TEXT"):
    return {"nodeId": f"n{i}", "tabId": "t", "kind": "paragraph", "style": {"namedStyleType": style},
            "runs": [{"content": text + "\n", "style": {}}]}


def snapshot(tmp_path):
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    png = image_dir / "a1.png"
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, "PNG")
    png.write_bytes(buffer.getvalue())
    return {
        "documentId": "doc", "title": "Synthetic", "tabs": [{"tabId": "t", "title": "Tab"}], "imageDir": str(image_dir),
        "normalized": [
            paragraph(1, "Synthetic Lesson", "HEADING_1"),
            paragraph(2, "Plants need water to grow tall."),
            {"nodeId": "n3", "tabId": "t", "kind": "paragraph", "style": {"namedStyleType": "NORMAL_TEXT"},
             "runs": [{"kind": "image", "assetId": "kix.a1"}]},
            paragraph(4, "Figure 1: A synthetic plant."),
        ],
        "assets": [{"assetId": "kix.a1", "nodeId": "n3", "localPath": str(png), "contentUri": None}],
    }


class FakeClient:
    def __init__(self, existing=None):
        self.posts, self.puts, self.asset_uploads, self.gets = [], [], [], []
        self.items = dict(existing or {})
        self.counter = 0

    def _key(self, subject, unit, content_type, content_id):
        return (subject, unit, content_type, content_id)

    def post(self, path, payload, key=None):
        from mcp.server.mcpserver.exceptions import ToolError
        self.posts.append((path, payload, key))
        assert path == "/api/mcp/v1/content"
        dest = payload["destination"]
        subject, unit, mode = dest["subjectSlug"], dest["unitId"], dest["mode"]
        content_type = payload["contentType"]
        if mode == "update":
            content_id = dest["contentId"]
            record = self.items.get(self._key(subject, unit, content_type, content_id))
            if record is None:
                raise ToolError("NOT_FOUND: website returned HTTP 404; requestId=req-404.")
            if payload.get("expectedUpdatedAt") != record["contentVersion"]:
                raise ToolError("CONTENT_CONFLICT: website returned HTTP 409; requestId=req-409. Reread the current website content and its contentVersion before saving again.")
        else:
            self.counter += 1
            content_id = dest.get("contentId") or f"content-{self.counter}"
        self.counter += 1
        version = f"v{self.counter}"
        record = {
            "contentId": content_id,
            "contentType": content_type,
            "destination": {"subjectSlug": subject, "unitId": unit, "contentId": content_id, "mode": "update"},
            "editorUrl": f"/admin/subjects/{subject}/units/{unit}/{content_type}/{content_id}/edit",
            "previewUrl": f"/{subject}/{unit}/{content_id}",
            "contentVersion": version,
            "content": copy.deepcopy(payload["content"]),
            "metadata": copy.deepcopy(payload["metadata"]),
        }
        self.items[self._key(subject, unit, content_type, content_id)] = record
        return {k: record[k] for k in ("contentId", "contentType", "destination", "editorUrl", "previewUrl", "contentVersion")}

    def post_bytes(self, path, data, content_type):
        import hashlib
        assert path == "/api/mcp/v1/content/assets"
        self.asset_uploads.append((path, data, content_type))
        digest = hashlib.sha256(data).hexdigest()
        n = len(self.asset_uploads)
        return {
            "url": f"https://firebasestorage.googleapis.com/v0/b/fivehive/o/asset-{n}.png?alt=media",
            "storagePath": f"content-assets/asset-{n}.png",
            "contentType": content_type,
            "size": len(data),
            "sha256": digest,
        }

    def get(self, path):
        from urllib.parse import parse_qs, urlsplit
        self.gets.append(path)
        parsed = urlsplit(path)
        assert parsed.path == "/api/mcp/v1/content"
        qs = parse_qs(parsed.query, keep_blank_values=True)
        key = (qs["subjectSlug"][0], qs["unitId"][0], qs["contentType"][0], qs["contentId"][0])
        return copy.deepcopy(self.items[key])


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(data_dir=tmp_path / "data", website_base_url="http://localhost:3000")


def start(config, tmp_path):
    return port.start(config, snapshot=snapshot(tmp_path), content_type="article", destination={"subjectSlug": "s", "unitId": "u"})


def test_start_writes_readable_draft_and_outline(config, tmp_path):
    result = start(config, tmp_path)
    draft = open(result["draft"], encoding="utf-8").read()
    assert "# Synthetic Lesson" in draft and "[image 1]" in draft and "caption: Figure 1" in draft
    assert result["images"] == 1 and result["outline"] == ["line 7: Synthetic Lesson"]
    assert 'Author the complete draft' in result['report']
    assert 'Fix these' not in result['report']
    assert 'source author is missing' in port.check(config)['report']


def test_edit_requires_unique_text_and_read_shows_line_numbers(config, tmp_path):
    start(config, tmp_path)
    with pytest.raises(port.PortError, match="not found"):
        port.edit_text(config, None, "absent words", "x")
    draft = (port.resolve_job(config, None)[0] / "draft.md").read_text(encoding="utf-8")
    port.write_text(config, None, draft + "\nPlants\n")
    with pytest.raises(port.PortError, match="appears 2 times"):
        port.edit_text(config, None, "Plants", "Trees")
    assert "Edited the draft" in port.edit_text(config, None, "Plants need", "Plants need", replace_all=False)
    assert port.read_text(config, None, 7, 7).endswith("7| # Synthetic Lesson")


def test_batch_edit_is_atomic_and_reports_all_mismatches(config, tmp_path):
    result = start(config, tmp_path)
    path = port.resolve_job(config, None)[0] / 'draft.md'
    before = path.read_bytes()
    response = port.batch_edit_text(config, result['job'], [
        {'old_text': 'Plants need', 'new_text': 'Trees need', 'expected_matches': 1},
        {'old_text': 'absent', 'new_text': 'x', 'expected_matches': 1},
        {'old_text': 'water', 'new_text': 'light', 'expected_matches': 2},
    ], atomic=True)
    assert response['applied'] is False
    assert [(e['edit'], e['actual_matches']) for e in response['errors']] == [(2, 0), (3, 1)]
    assert path.read_bytes() == before


def test_batch_edit_handles_literal_latex_quotes_and_crlf(config, tmp_path):
    start(config, tmp_path)
    text = "Let's inspect $@\\frac{1}{2}$.\r\nRepeat.\r\nRepeat."
    port.write_text(config, None, text)
    response = port.batch_edit_text(config, None, [
        {'old_text': "Let's inspect $@\\frac{1}{2}$.", 'new_text': "Let's inspect $@\\dfrac{1}{2}$.", 'expected_matches': 1},
        {'old_text': 'Repeat.\r\nRepeat.', 'new_text': 'Both.', 'expected_matches': 1},
    ])
    assert response['applied'] is True and response['replacements'] == 2
    assert response['matches'] == [1, 1]
    raw = (port.resolve_job(config, None)[0] / 'draft.md').read_bytes()
    assert b'\r' not in raw and raw.decode() == "Let's inspect $@\\dfrac{1}{2}$.\nBoth."


@pytest.mark.parametrize('edits', [[], [{'old_text': '', 'new_text': 'x', 'expected_matches': 1}],
    [{'old_text': 'Plants', 'new_text': 'x', 'expected_matches': 0}],
    [{'old_text': 'Plants', 'new_text': 'x', 'expected_matches': True}]])
def test_batch_edit_rejects_invalid_requests(config, tmp_path, edits):
    start(config, tmp_path)
    with pytest.raises(port.PortError):
        port.batch_edit_text(config, None, edits)


def test_batch_edit_applies_in_order_and_checks_each_count(config, tmp_path):
    start(config, tmp_path)
    port.write_text(config, None, 'Same. Same.')
    result = port.batch_edit_text(config, None, [
        {'old_text': 'Same.', 'new_text': 'New.', 'expected_matches': 2},
        {'old_text': 'New. New.', 'new_text': 'Final.', 'expected_matches': 1},
    ])
    assert result['matches'] == [2, 1] and result['replacements'] == 3
    assert (port.resolve_job(config, None)[0] / 'draft.md').read_text() == 'Final.'


def test_batch_keeps_matched_edits_and_reports_unmatched(config, tmp_path):
    start(config, tmp_path)
    result = port.batch_edit_text(config, None, [
        {'old_text':'Plants', 'new_text':'Trees', 'expected_matches':1},
        {'old_text':'not present', 'new_text':'x', 'expected_matches':1},
    ])
    assert result['applied'] and not result['complete']
    assert result['replacements'] == 1 and result['errors'][0]['edit'] == 2
    assert 'Trees' in port.read_text(config, None)


def test_source_text_preserves_original_corruption_and_tables(config, tmp_path):
    snap = snapshot(tmp_path)
    snap['normalized'].append(paragraph(5, r'Original $ @x=2$ and `latex` remain.'))
    result = port.start(config, snapshot=snap, content_type='article', destination={'subjectSlug':'s','unitId':'u'})
    assert result['source'].endswith('source.txt') and result['reference'].endswith('reference.md')
    text = port.read_source_text(config, result['job'], 1, 100)
    assert r'Original $ @x=2$ and `latex` remain.' in text
    assert '[image 1]' in text


def test_line_edits_use_one_snapshot_and_reject_overlap(config, tmp_path):
    start(config, tmp_path)
    port.write_text(config, None, 'A\nB\nC\nD\n')
    port.replace_lines(config, None, [{'start_line':1,'end_line':1,'new_text':'First\nSecond'},
                                    {'start_line':4,'end_line':4,'new_text':'Last'}])
    assert (port.resolve_job(config, None)[0]/'draft.md').read_text() == 'First\nSecond\nB\nC\nLast\n'
    before = port.read_text(config, None)
    with pytest.raises(port.PortError, match='overlap'):
        port.replace_lines(config, None, [{'start_line':1,'end_line':3,'new_text':'x'},
                                        {'start_line':3,'end_line':4,'new_text':'y'}])
    assert port.read_text(config, None) == before


def test_source_comparison_warns_and_explicit_override_stays_visible(config, tmp_path):
    start(config, tmp_path)
    root, _ = port.resolve_job(config, None)
    original = (root/'reference.md').read_text()
    (root/'reference.md').write_text(original + '\nThe value is $@x=2$.\n')
    port.write_text(config, None, original + '\nThe value is $@x=3$.\n')
    result = port.check(config)
    finding = next(f for f in result['_findings'] if f.kind=='source_warning')
    assert result['mustFix']==0
    assert 'WARNING' in result['report'] and 'no problems found' not in result['report']
    port.review_finding(config,None,finding.line,finding.message,'agent-override',
                        'Proceeding with this difference for reviewer inspection; it is not a correction.')
    client=FakeClient()
    rendered={'status':'checked','observations':{},'diagnostics':[
        {'code':'SOURCE_COMPARISON_WARNING','severity':'warning','message':'The website echoes the recorded comparison warning.'}]}
    staged=port.finish(config,client,render_check=lambda *a:rendered)
    assert staged['status']=='staged'
    assert 'WARNING' in staged['report'] and 'Proceeding with this difference' in staged['report']
    assert 'diagnostics' not in client.posts[-1][1]
    port.edit_text(config,None,'x=3','x=4')
    assert any(f.kind=='source_warning' for f in port.check(config)['_findings'])


def test_source_warning_does_not_refuse_staging_without_override(config,tmp_path):
    start(config,tmp_path)
    port.edit_text(config,None,'Plants need water','Plants need extra water')
    checked=port.check(config)
    assert checked['mustFix']==0 and any(f.kind=='source_warning' for f in checked['_findings'])
    result=port.finish(config,FakeClient(),render_check=lambda *a:{'status':'checked','diagnostics':[]})
    assert result['status']=='staged' and 'WARNING' in result['report']


def test_batch_tool_routes_validated_edits_to_job(config, tmp_path, monkeypatch):
    from fivehive_mcp import server
    result = start(config, tmp_path)
    monkeypatch.setattr(server, 'config', config)
    reply = server.batch_edit_draft([server.DraftReplacement(
        old_text='Plants need', new_text='Trees need', expected_matches=1)], job=result['job'])
    assert reply['applied'] and reply['matches'] == [1]
    assert 'Trees need' in port.read_text(config, result['job'])


def test_batch_edit_write_failure_preserves_original_and_cleans_temp(config, tmp_path, monkeypatch):
    from pathlib import Path
    start(config, tmp_path)
    root, _ = port.resolve_job(config, None)
    original = (root / 'draft.md').read_bytes()
    replace = Path.replace
    def fail_draft_save(path, target):
        if path.name.startswith('.draft-'):
            raise OSError('Simulated write failure')
        return replace(path, target)
    monkeypatch.setattr(Path, 'replace', fail_draft_save)
    with pytest.raises(OSError, match='Simulated'):
        port.batch_edit_text(config, None, [{'old_text':'Plants', 'new_text':'Trees', 'expected_matches':1}])
    assert (root / 'draft.md').read_bytes() == original
    assert not list(root.glob('.draft-*.tmp'))


def test_check_reports_added_words_and_autofixes_math(config, tmp_path):
    start(config, tmp_path)
    port.edit_text(config, None, "Plants need water to grow tall.", "Plants need lots of water to grow tall. $@\\frac{1}{2}$")
    result = port.check(config)
    assert result["mustFix"] == 0 and "not in the source" in result["report"]
    assert 'WARNING' in result['report']
    root, _ = port.resolve_job(config, None)
    assert "\\dfrac{1}{2}" in (root / "draft.md").read_text(encoding="utf-8")


def test_check_includes_compile_problems(config, tmp_path):
    start(config, tmp_path)
    port.edit_text(config, None, "Plants need water to grow tall.", "Plants need water to grow tall.\n\nyoutube: https://example.com/video")
    result = port.check(config)
    assert "youtube: needs a YouTube video URL." in result["report"]


def test_finish_refuses_until_fixed_then_saves_with_durable_assets(config, tmp_path):
    start(config, tmp_path)
    port.edit_text(config, None, "Plants need water", "Plants need $ water")
    client = FakeClient()
    refused = port.finish(config, client)
    assert refused["status"] == "not staged" and client.posts == []
    port.edit_text(config, None, "Plants need $ water", "Plants need water")
    result = port.finish(config, client, render_check=lambda *a: {"status": "checked", "diagnostics": [], "observations": {"imageCount": 1, "loadedImageCount": 1}})
    assert result["status"] == "staged", result["report"]
    assert "Saved copy matches the draft." in result["report"]
    assert result["editorUrl"] in result["report"] and result["previewUrl"] in result["report"]
    assert result["contentId"] == "content-1"
    submitted = client.posts[-1][1]
    assert submitted["destination"] == {"subjectSlug": "s", "unitId": "u", "mode": "create"}
    assert submitted["contentType"] == "chapter"
    assert "assetBindings" not in submitted and "preparedImportId" not in submitted and "diagnostics" not in submitted
    assert submitted["content"]["blocks"][2]["data"]["file"]["url"].startswith("https://firebasestorage.googleapis.com/")
    assert len(client.asset_uploads) == 1
    assert not any("imports" in p or "revisions" in p for p, _, _ in client.posts)
    root, _ = port.resolve_job(config, None)
    cached_stage = json.loads((root / "server.json").read_text(encoding="utf-8"))
    assert cached_stage["contentId"] == "content-1"
    assert cached_stage["contentVersion"] == result["contentVersion"]
    assert cached_stage["editorUrl"] == "/admin/subjects/s/units/u/chapter/content-1/edit"
    again = port.finish(config, client, render_check=lambda *a: {"status": "checked"})
    assert again["status"] == "staged" and len(client.asset_uploads) == 1 and len(client.posts) == 1


def test_finish_maps_render_problems_to_draft_lines(config, tmp_path):
    start(config, tmp_path)
    render = lambda *a: {"diagnostics": [{"code": "KATEX_RENDER_ERROR", "targetPointer": "/blocks/1/data/text"}]}
    result = port.finish(config, FakeClient(), render_check=render)
    assert result["status"] == "staged-with-problems"
    assert "Line 9: A formula does not render." in result["report"]


def test_preview_line_numbers_resolve_to_staged_fields(config, tmp_path):
    start(config, tmp_path)
    port.finish(config, FakeClient(), render_check=lambda *a: {'status': 'checked', 'diagnostics': []})
    assert port.preview_fields(config, None, ['line 9', 9]) == ['/blocks/1/data']
    port.edit_text(config, None, 'Plants need', 'Trees need')
    with pytest.raises(port.PortError, match='changed since staging'):
        port.preview_fields(config, None, ['line 9'])


def test_wide_source_table_is_disclosed_without_another_stage(config, tmp_path):
    start(config, tmp_path)
    root, _ = port.resolve_job(config, None)
    original = (root / 'draft.md').read_text()
    table = '\n\n| Heading | Value |\n| --- | --- |\n| Text | Data |\n'
    (root / 'reference.md').write_text(original + table)
    port.write_text(config, None, original + table)
    rendered = {'status': 'checked', 'diagnostics': [
        {'code': 'HORIZONTAL_OVERFLOW', 'targetPointer': '/', 'viewport': 'mobile'},
        {'code': 'HORIZONTAL_OVERFLOW', 'targetPointer': '/blocks/3/data', 'viewport': 'mobile'}]}
    result = port.finish(config, FakeClient(), render_check=lambda *a: rendered)
    assert result['status'] == 'staged', result['report']
    assert 'Layout notes' in result['report'] and 'phone' in result['report']
    rendered['diagnostics'].append({'code': 'IMAGE_LOAD_FAILED', 'targetPointer': '/'})
    assert port.finish(config, FakeClient(), render_check=lambda *a: rendered)['status'] == 'staged-with-problems'


def test_accept_remaining_stages_and_discloses(config, tmp_path):
    start(config, tmp_path)
    port.edit_text(config, None, "Plants need water", "Plants need extra water")
    result = port.finish(config, FakeClient(), accept_remaining=True, render_check=lambda *a: {})
    assert "WARNING" in result["report"]
    assert result['status'] == 'staged-with-problems'
    assert '\nDone.' not in result['report']


def test_job_ids_cannot_escape_ports_folder(config):
    for bad in ("..", "../x", "C:\\Windows", "00000000-0000-0000-0000-000000000000"):
        with pytest.raises(port.PortError):
            port.job_root(config, bad)


def test_google_image_hosts_are_allowlisted():
    assert port._safe_google("https://lh3.googleusercontent.com/abc")
    assert port._safe_google("https://docs.google.com/x")
    for bad in ("http://lh3.googleusercontent.com/a", "https://evil.com/googleusercontent.com", "https://googleusercontent.com.evil.com/a",
                "https://user:pw@docs.google.com/a", "https://docs.google.com:8443/a"):
        assert not port._safe_google(bad), bad


def test_local_images_must_stay_in_the_export_folder(config, tmp_path):
    start(config, tmp_path)
    root, _ = port.resolve_job(config, None)
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"x")
    with pytest.raises(port.PortError, match="not available locally"):
        port._source_bytes(root, {"assetId": "kix.z", "localPath": str(outside), "_imageDir": str(tmp_path / "images")})


def test_destination_accepts_exact_id_or_site_unit_segment(monkeypatch):
    from fivehive_mcp import server
    client = SimpleNamespace(get=lambda path: {"destinations": [{"id": "porting", "title":"AP Porting", "units": [{"id": "other", "title": "O"}, {"id": "localimports", "title": "Local imports"}]}]})
    assert server._resolve_destination(client, "porting", "localimports")["unitId"] == "localimports"
    assert server._resolve_destination(client, "porting", "unit-2-localimports")["unitId"] == "localimports"
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="Available units"):
        server._resolve_destination(client, "porting", "unit-1-localimports")
    assert server._resolve_destination(client, "AP PORTING", "local IMPORTS")['unitId'] == 'localimports'
    assert server._resolve_destination(client, "AP Chemistry", "Local imports")['subjectSlug'] == 'porting'
    ambiguous = SimpleNamespace(get=lambda path:{'destinations':[{'id':'one'},{'id':'two'}]})
    with pytest.raises(ToolError, match='Available subjects'):
        server._resolve_destination(ambiguous, 'missing', 'localimports')


def test_status_lists_jobs_and_elapsed_time(config, tmp_path):
    result = start(config, tmp_path)
    port.check(config)
    listed = port.status(config)
    assert listed["jobs"][0]["job"] == result["job"]
    detail = port.status(config, result["job"])
    assert detail["checks"] == 1 and detail["secondsFromStartToLastStep"] is not None


def test_review_survives_unrelated_edits_but_not_affected_content(config, tmp_path):
    start(config, tmp_path)
    first = port.check(config)
    finding = next(f for f in first['_findings'] if f.kind == 'ask_user')
    port.review_finding(config, None, finding.line, finding.message, 'user-decision', 'User chose to leave absent authors blank.')
    assert not port.check(config)['askUser']
    port.edit_text(config, None, 'Plants need water', 'Plants need clean water')
    assert not port.check(config)['askUser']
    port.edit_text(config, None, 'title: Synthetic', 'title: Another lesson')
    assert port.check(config)['askUser']


def test_stale_review_is_rejected_and_report_read_does_not_validate(config, tmp_path):
    start(config, tmp_path)
    checked = port.check(config)
    finding = checked['_findings'][0]
    assert port.read_report(config)
    assert port.status(config, port.latest_job(config))['checks'] == 1
    # Change the affected metadata, rather than an unrelated body paragraph.
    port.edit_text(config, None, 'authors: ', 'authors: Writer')
    with pytest.raises(port.PortError, match='no longer matches'):
        port.review_finding(config, None, finding.line, finding.message, 'false-positive', 'Some evidence')


def test_render_evidence_reuse_and_invalidation(config, tmp_path):
    start(config, tmp_path)
    client = FakeClient(); calls = []
    def render(*args):
        calls.append(args)
        return {'status':'checked', 'diagnostics':[], 'observations':{'imageCount':1,'loadedImageCount':1}}
    first = port.finish(config, client, render_check=render, verification_key='version-one')
    again = port.finish(config, client, render_check=render, verification_key='version-one')
    assert len(calls) == 1 and again['reusedRender']
    port.finish(config, client, render_check=render, verification_key='renderer-changed')
    assert len(calls) == 2
    port.finish(config, client, render_check=render, verification_key='renderer-changed', force_render=True)
    assert len(calls) == 3
    port.edit_text(config, None, 'Plants need water', 'Plants need rain')
    port.finish(config, client, accept_remaining=True, render_check=render, verification_key='renderer-changed')
    assert len(calls) == 4


def test_failed_render_is_always_retryable(config, tmp_path):
    start(config, tmp_path)
    calls = []; client = FakeClient()
    def render(*args):
        calls.append(args)
        return {'status':'checked','diagnostics':[{'code':'IMAGE_LOAD_FAILED'}]}
    for _ in range(2):
        assert port.finish(config, client, render_check=render, verification_key='same')['status'] == 'staged-with-problems'
    assert len(calls) == 2


def test_unchanged_deterministic_render_failure_is_reused_without_becoming_success(config,tmp_path):
    start(config,tmp_path)
    calls=[];client=FakeClient()
    def render(*args):
        calls.append(args)
        return {'status':'checked','diagnostics':[{'code':'VISIBLE_MATH_DELIMITER','targetPointer':'/blocks/1/data/text'}]}
    first=port.finish(config,client,render_check=render,verification_key='same')
    second=port.finish(config,client,render_check=render,verification_key='same')
    assert first['status']==second['status']=='staged-with-problems'
    assert second['reusedRender'] and len(calls)==1
    port.finish(config,client,render_check=render,verification_key='same',force_render=True)
    assert len(calls)==2


def test_line_endings_are_normalized_before_writing(config, tmp_path):
    start(config, tmp_path)
    port.write_text(config, None, 'one\r\r\ntwo\r\nthree\n')
    root, _ = port.resolve_job(config, None)
    assert (root/'draft.md').read_bytes() == b'one\ntwo\nthree\n'


def test_missing_browser_verification_is_never_complete(config, tmp_path):
    start(config,tmp_path)
    result=port.finish(config,FakeClient(),render_check=lambda *a:{})
    assert result['status']=='staged-with-problems'
    assert '\nDone.' not in result['report']


def test_repeat_save_updates_expected_version_and_detects_concurrent_edits(config, tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError
    start(config, tmp_path)
    client = FakeClient()
    render = lambda *a: {'status': 'checked', 'diagnostics': [], 'observations': {'imageCount': 1, 'loadedImageCount': 1}}
    first = port.finish(config, client, render_check=render)
    assert first['contentVersion'] == 'v2'
    assert client.posts[0][1]['destination'] == {'subjectSlug': 's', 'unitId': 'u', 'mode': 'create'}
    assert 'expectedUpdatedAt' not in client.posts[0][1]

    port.edit_text(config, None, 'Plants need water', 'Plants need clean water')
    second = port.finish(config, client, accept_remaining=True, render_check=render)
    assert second['contentVersion'] == 'v3'
    assert client.posts[1][1]['destination'] == {'subjectSlug': 's', 'unitId': 'u', 'contentId': first['contentId'], 'mode': 'update'}
    assert client.posts[1][1]['expectedUpdatedAt'] == 'v2'

    # External edit while local draft is unchanged is detected on GET readback.
    client.items[('s', 'u', 'chapter', first['contentId'])]['contentVersion'] = 'v-external'
    with pytest.raises(port.PortError, match='CONCURRENT_EDIT'):
        port.finish(config, client, accept_remaining=True, render_check=render)

    # External edit followed by local edit fails on POST expectedUpdatedAt conflict.
    port.edit_text(config, None, 'Plants need clean water', 'Plants need fresh water')
    with pytest.raises(ToolError, match='CONTENT_CONFLICT'):
        port.finish(config, client, accept_remaining=True, render_check=render)


def test_update_existing_human_article_uses_get_content_version(config, tmp_path):
    existing = {
        ('s', 'u', 'chapter', 'human-article-1'): {
            'contentId': 'human-article-1',
            'contentType': 'chapter',
            'destination': {'subjectSlug': 's', 'unitId': 'u', 'contentId': 'human-article-1', 'mode': 'update'},
            'editorUrl': '/admin/subjects/s/units/u/chapter/human-article-1/edit',
            'previewUrl': '/s/u/human-article-1',
            'contentVersion': 'human-ver-9',
            'content': {'time': 1, 'version': '2.30.2', 'blocks': []},
            'metadata': {'title': 'Old Title'},
        }
    }
    client = FakeClient(existing=existing)
    port.start(config, snapshot=snapshot(tmp_path), content_type='article',
               destination={'subjectSlug': 's', 'unitId': 'u', 'mode': 'update', 'contentId': 'human-article-1'})
    result = port.finish(config, client, render_check=lambda *a: {'status': 'checked', 'diagnostics': [], 'observations': {'imageCount': 1, 'loadedImageCount': 1}})
    assert result['status'] == 'staged'
    assert result['contentId'] == 'human-article-1'
    assert client.gets[0].startswith('/api/mcp/v1/content?')
    posted = client.posts[0][1]
    assert posted['destination'] == {'subjectSlug': 's', 'unitId': 'u', 'contentId': 'human-article-1', 'mode': 'update'}
    assert posted['expectedUpdatedAt'] == 'human-ver-9'
    assert 'isImport' not in posted['content'] and 'importId' not in posted['content']


def test_start_port_update_and_recheck_preview_use_plain_content_api(config, tmp_path, monkeypatch):
    from fivehive_mcp import server
    existing = {
        ('porting', 'localimports', 'chapter', 'existing-7'): {
            'contentId': 'existing-7',
            'contentType': 'chapter',
            'destination': {'subjectSlug': 'porting', 'unitId': 'localimports', 'contentId': 'existing-7', 'mode': 'update'},
            'editorUrl': '/admin/subjects/porting/units/localimports/chapter/existing-7/edit',
            'previewUrl': '/porting/localimports/existing-7',
            'contentVersion': 'ver-existing',
            'content': {'time': 1, 'version': '2.30.2', 'blocks': []},
            'metadata': {'title': 'Existing'},
        }
    }
    fake = FakeClient(existing=existing)
    fake.get_destinations = lambda: {'destinations': [{'id': 'porting', 'title': 'Porting', 'units': [{'id': 'localimports', 'title': 'Local'}]}]}
    orig_get = fake.get
    def get_with_destinations(path):
        if path == '/api/mcp/v1/destinations':
            return fake.get_destinations()
        return orig_get(path)
    fake.get = get_with_destinations

    snap = snapshot(tmp_path)
    monkeypatch.setattr(server, 'config', config)
    monkeypatch.setattr(server, 'WebsiteClient', lambda _: fake)
    monkeypatch.setattr(server, '_resolve_destination', lambda c, s, u: {'subjectSlug': 'porting', 'unitId': 'localimports', 'mode': 'create'})
    monkeypatch.setattr(server, 'snapshot_from_document', lambda *a, **kw: snap)
    fake_doc = {'documentId': 'doc', 'tabs': [{'tabProperties': {'tabId': 't', 'title': 'Tab'}, 'documentTab': {'body': {'content': []}}}]}

    started = server.start_port('porting', 'localimports', google_doc=fake_doc, content_id='existing-7')
    assert started['resolvedDestination'] == {'subjectSlug': 'porting', 'unitId': 'localimports', 'mode': 'update', 'contentId': 'existing-7'}

    recheck_calls = []
    def fake_check_content(cfg, client, subject_slug, unit_id, content_type, content_id, expected_version=None, screenshot_path=None, field_pointers=None):
        recheck_calls.append((subject_slug, unit_id, content_type, content_id, expected_version, field_pointers))
        return {'status': 'checked', 'diagnostics': [], 'observations': {'imageCount': 1, 'loadedImageCount': 1}}

    monkeypatch.setattr(server, 'check_content', fake_check_content)
    report_text = server.finish_port(job=started['job'])
    assert 'Editor: http://localhost:3000/admin/subjects/porting/units/localimports/chapter/existing-7/edit' in report_text
    assert 'Published preview URL: http://localhost:3000/porting/localimports/existing-7' in report_text
    assert fake.posts[0][1]['expectedUpdatedAt'] == 'ver-existing'

    rechecked = server.recheck_port_preview(['line 9'], job=started['job'])
    assert rechecked['status'] == 'checked'
    assert len(recheck_calls) == 2
    assert recheck_calls[-1][:4] == ('porting', 'localimports', 'chapter', 'existing-7')
    assert recheck_calls[-1][5] == ['/blocks/1/data']
