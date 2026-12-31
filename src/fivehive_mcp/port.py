"""Natural-language porting jobs.

A job folder holds the source snapshot, a read-only reference pre-draft built
from the source, the editable draft (FiveHive Markdown), and staging state.
The agent only reads and writes draft text; this module owns JSON, image
uploads, IDs, hashes and staging.
"""

from __future__ import annotations

import hashlib
import json
import threading
import os
import re
import time
import uuid
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from . import session
from .assets import MAX_SOURCE_BYTES, prepare_image_upload
from .fhm.autofix import autofix_text, describe
from .fhm.katex_check import render_findings
from .fhm.lint import Finding, lint, report, without_leaks, _pieces
from .fhm.parse import compile_document, content_type_for, parse_document
from .fhm.predraft import build_predraft
from .validation import validate

JOB_FILES = ("job.json", "source.json", "reference.md", "draft.md")
CONTENT_TYPES = {"article": "chapter", "mcq-set": "test", "frq-set": "frq"}
REFERENCE_VERSION = 'assessment-source-3'
GOOGLE_HOSTS = ("docs.google.com",)


class PortError(Exception):
    """A user-facing problem with a plain-English recovery step."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ports_root(config) -> Path:
    root = (config.data_dir / "ports").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def job_root(config, job_id: str) -> Path:
    root = ports_root(config)
    path = (root / job_id).resolve()
    if path.parent != root or not re.fullmatch(r"[0-9a-f-]{36}", job_id):
        raise PortError("Unknown port job. Call port_status() to list jobs.")
    if not path.exists():
        raise PortError("Unknown port job. Call port_status() to list jobs.")
    return path


def _read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write_json(path: Path, value) -> None:
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def latest_job(config) -> str | None:
    """The newest port of this chat, or else the newest one no other open chat is working on."""
    jobs = []
    for path in ports_root(config).iterdir():
        job = _read_json(path / "job.json")
        if job:
            jobs.append((job.get("session") == session.current(config), job.get("createdAt", ""), path.name, job.get("session")))
    return next((name for _, _, name, owner in sorted(jobs, key=lambda j: j[:3], reverse=True) if not session.elsewhere(config, owner)), None)


def resolve_job(config, job_id: str | None) -> tuple[Path, dict]:
    job_id = job_id or latest_job(config)
    if not job_id:
        raise PortError("No port job exists yet. Call start_port first.")
    if job_id.strip("[]. ").isdigit():       # the number the replies give the document
        from .batch import job_named
        job_id = job_named(config, job_id.strip("[]. ")) or job_id
    root = job_root(config, job_id)
    return root, _read_json(root / "job.json")


def _record(root: Path, job: dict, event: str, **extra) -> None:
    job.setdefault("events", []).append({"event": event, "at": _now(), **extra})
    _write_json(root / "job.json", job)


# ---------------------------------------------------------------- start

def _outline(text: str) -> list[str]:
    doc = parse_document(text)
    out = []
    questions = 0
    for block in doc.blocks:
        if block["t"] == "heading" and block["level"] == 1:
            out.append(f"line {block['line']}: {re.sub(r'[*_=]', '', block['text'])[:80]}")
        elif block["t"] == "question":
            questions += 1
    if questions:
        out.append(f"{questions} practice question(s)")
    return out


def _source_text(snapshot: dict, images: list[dict]) -> str:
    """Readable original source; no math conversion or editorial repair."""
    numbers = {image['assetId']: image['n'] for image in images}
    def runs(items):
        out=[]
        for r in items:
            if r.get('assetId') in numbers:
                out.append(f"[image {numbers[r['assetId']]}]"); continue
            text=r.get('content','')
            offset=(r.get('style') or r.get('textStyle') or {}).get('baselineOffset')
            tag={'SUPERSCRIPT':'sup','SUBSCRIPT':'sub'}.get(offset)
            if tag and text.strip():
                text=text[:len(text)-len(text.lstrip())]+f'<{tag}>'+text.strip()+f'</{tag}>'+text[len(text.rstrip()):]
            out.append(text)
        return ''.join(out)
    out = []
    for node in snapshot.get('normalized', []):
        if node.get('kind') == 'table':
            for row in node.get('rows', []):
                def paragraphs(cell):
                    if 'paragraphs' in cell:
                        return cell['paragraphs']
                    return [[e.get('textRun', {}) for e in p.get('paragraph', {}).get('elements', [])]
                            for p in cell.get('content', [])]
                out.append(' | '.join(' '.join(runs(p).strip() for p in paragraphs(cell)) for cell in row))
        else:
            out.append(runs(node.get('runs', [])).rstrip('\n'))
    return '\n\n'.join(out) + '\n'


def _source_images(snapshot):
    """Stable image numbering directly from the original selected source."""
    images = []
    for node in snapshot.get('normalized', []):
        for run in node.get('runs', []):
            if run.get('kind') == 'image':
                images.append({'n':len(images)+1, 'assetId':run['assetId'], 'line':None})
    return images


def _table_count(text):
    doc = parse_document(text)
    count = sum(b['t']=='table' for b in doc.blocks)
    from .fhm.autofix import iter_math_spans
    text = re.sub(r'^```[^\n]*\n[\s\S]*?^```', '', text, flags=re.M)
    for _, _, tex in iter_math_spans(text):
        depth = 0
        for command, _ in re.findall(r'\\(begin|end)\{(array|[bBpPvV]?matrix)\}',tex):
            if command == 'begin':
                count += depth == 0
                depth += 1
            else:
                depth = max(0,depth-1)
    return count


def start(config, *, snapshot: dict, content_type: str, destination: dict, title: str | None = None, time_minutes: float | None = None) -> dict:
    if content_type not in CONTENT_TYPES:
        raise PortError('content_type must be "article", "mcq-set" or "frq-set".')
    job_id = str(uuid.uuid4())
    root = ports_root(config) / job_id
    (root / "assets").mkdir(parents=True)
    predraft = build_predraft(snapshot, content_type=content_type, title=title)
    from .port_tools import source_settings
    settings=source_settings(config,snapshot)
    if time_minutes is None:time_minutes=settings.get('time_minutes')
    if time_minutes is not None:
        if type(time_minutes) not in (float,int) or not 0<time_minutes<=1440:raise PortError('Duration must be more than zero and no more than 1440 minutes.')
        predraft.text=predraft.text.replace('\ntime:\n',f'\ntime: {time_minutes:g}\n',1)
    rendered = {i['assetId']:i for i in predraft.images}
    images = [{**i,'line':rendered.get(i['assetId'],{}).get('line')} for i in _source_images(snapshot)]
    slim = {k: v for k, v in snapshot.items() if k not in {"raw"}}
    slim["tabs"] = [{"tabId": t.get("tabId"), "title": t.get("title")} for t in snapshot.get("tabs", [])]
    _write_json(root / "source.json", slim)
    (root / 'source.txt').write_text(_source_text(slim, images), encoding='utf-8', newline='\n')
    (root / "reference.md").write_text(predraft.text, encoding="utf-8", newline='\n')
    (root / "draft.md").write_text(predraft.text, encoding="utf-8", newline='\n')
    job = {"jobId": job_id, "session": session.current(config), "createdAt": _now(), "contentType": content_type, "destination": destination,
           "referenceVersion":REFERENCE_VERSION,
           'sourceCoverage':predraft.coverage,
           'userSettings':{**settings,'time_minutes':time_minutes},
           "documentId": snapshot.get("documentId"), "images": images, "rules": predraft.rules, "notes": predraft.notes,
           "state": "drafting", "checks": 0, "finishes": 0, "events": []}
    _record(root, job, "started")
    from .port_tools import source_fragments
    fragments=source_fragments(config,job_id)
    result = {
        "job": job_id,
        "draft": str(root / "draft.md"),
        "source": str(root / "source.txt"),
        "reference": str(root / "reference.md"),
        "lines": predraft.text.count("\n") + 1,
        "images": len(images),
        'sourceFragments':len(fragments),
        'settingsNeeded':['assessment duration in minutes'] if content_type!='article' and time_minutes is None else [],
        'appliedSettings':([f'Assessment duration: {time_minutes:g} minutes — explicitly supplied by the user or remembered from the user’s decision for this source tab. Do not ask again.'] if time_minutes is not None else [])+
            (['Absent source author: leave blank — remembered user decision.'] if settings.get('allow_missing_author') else []),
        "outline": _outline(predraft.text),
        "report": "Source imported and cached locally. Author the complete draft structure, including practice questions, then call check_port to identify specific math repairs. Do not rewrite every formula or fetch Google Drive again. Read source.txt for original wording; reference.md is the converted baseline.",
    }
    if predraft.notes:
        result["converterNotes"] = predraft.notes[:30]
    from PIL import Image
    by_asset={a['assetId']:a for a in snapshot.get('assets',[])}
    result['sourceImageFiles']=[]
    for image in images:
        local=by_asset.get(image['assetId'],{}).get('localPath')
        entry={'image':image['n'],'localPath':local,'available':bool(local and Path(local).is_file())}
        if entry['available']:
            try:
                with Image.open(local) as picture:entry.update(width=picture.width,height=picture.height)
            except (OSError,ValueError):entry['dimensionsAvailable']=False
        result['sourceImageFiles'].append(entry)
    if content_type!='article':
        document=parse_document(predraft.text)
        questions=[b for b in document.blocks if b['t'] in {'question','frq'}]
        result['questionInventory']=[
            f'Question {i}: '+(f'{len(q["choices"])} choices; '+('supplied key assigned' if any(c['correct'] for c in q['choices']) else 'key not assigned')+('; explanation assigned' if q['explanation'] else '; explanation not assigned')
            if q['t']=='question' else '; '.join(f'Part {p["label"]}: {len(p["criteria"])} criteria, {sum(c["points"] for c in p["criteria"]):g} points' for p in q['parts']))
            for i,q in enumerate(questions,1)]
        result['unassignedPassages']=[f'Lines {b["line"]}–{b["end"]}: {str(b.get("text",b["t"]))[:160]}' for b in document.blocks if b['t'] not in {'question','frq','directions','stimulus'}]
    return result


def attach_key(config, job_id: str, key: dict) -> bool:
    """Join an answer key that is a document of its own to the set it answers, and rebuild the draft. False if it answers something else."""
    root, job = resolve_job(config, job_id)
    source = _read_json(root / "source.json", {})
    old = parse_document((root / "draft.md").read_text(encoding="utf-8"))
    named = lambda items: [{**i, "nodeId": f'key-{i.get("nodeId")}'} for i in items]
    joined = {**source, "answerKey": True, "normalized": source.get("normalized", []) + named(key.get("normalized", [])),
              "assets": source.get("assets", []) + named(key.get("assets", []))}
    predraft = build_predraft(joined, content_type=job["contentType"], title=old.meta.get("title"))
    cards = [b for b in parse_document(predraft.text).blocks if b["t"] == "question"]
    if sum(any(c["correct"] for c in b["choices"]) for b in cards) < 0.8 * len(cards):
        return False
    if old.meta.get("time"):
        predraft.text = predraft.text.replace("\ntime:\n", f'\ntime: {old.meta["time"]}\n', 1)
    _write_json(root / "source.json", joined)
    for name in ("draft.md", "reference.md"):
        (root / name).write_text(predraft.text, encoding="utf-8", newline="\n")
    lines = {i["assetId"]: i.get("line") for i in predraft.images}
    images = [{**i, "line": lines.get(i["assetId"])} for i in _source_images(joined)]
    (root / "source.txt").write_text(_source_text(joined, images), encoding="utf-8", newline="\n")
    job.update(images=images, notes=predraft.notes, sourceCoverage=predraft.coverage)
    _record(root, job, "keyed")
    from .port_tools import source_fragments
    source_fragments(config, job_id)
    return True


def replaced_pictures(config, job_id: str, numbers: list[int]) -> None:
    """Pictures whose whole content is now typed text need not appear on the page."""
    root, job = resolve_job(config, job_id)
    job["typedPictures"] = sorted({*job.get("typedPictures", []), *numbers})
    _write_json(root / "job.json", job)


def rearrange(config, job_id: str, layout) -> None:
    """Rebuild a freshly imported draft with a layout the author model read off the source lines."""
    root, job = resolve_job(config, job_id)
    source = _read_json(root / "source.json", {})
    old = parse_document((root / "draft.md").read_text(encoding="utf-8")).meta
    predraft = build_predraft(source, content_type=job["contentType"], title=old.get("title"), layout=layout)
    if old.get("time"):
        predraft.text = predraft.text.replace("\ntime:\n", f'\ntime: {old["time"]}\n', 1)
    for name in ("draft.md", "reference.md"):
        (root / name).write_text(predraft.text, encoding="utf-8", newline="\n")
    lines = {i["assetId"]: i.get("line") for i in predraft.images}
    job["images"] = [{**i, "line": lines.get(i["assetId"])} for i in job["images"]]
    job.update(notes=predraft.notes, sourceCoverage={**predraft.coverage, "arrangedTables": layout.tables})
    _record(root, job, "arranged")


# ---------------------------------------------------------------- draft text

def read_text(config, job_id, start_line=1, end_line=None) -> str:
    root, _ = resolve_job(config, job_id)
    lines = (root / "draft.md").read_text(encoding="utf-8").split("\n")
    start_line = max(1, int(start_line or 1))
    end_line = min(len(lines), start_line+499, int(end_line or min(len(lines), start_line + 499)))
    width = len(str(end_line))
    return "\n".join(f"{n:>{width}}| {lines[n - 1]}" for n in range(start_line, end_line + 1))


def read_source_text(config, job_id=None, start_line=1, end_line=None) -> str:
    root, job = resolve_job(config, job_id)
    path = root / 'source.txt'
    if not path.exists():
        path.write_text(_source_text(_read_json(root/'source.json'), job.get('images', [])), encoding='utf-8', newline='\n')
    lines = path.read_text(encoding='utf-8').splitlines()
    first = max(1, start_line); last = min(len(lines), first+499,end_line or first + 499)
    return '\n'.join(f'{i}| {lines[i-1]}' for i in range(first, last+1))


def replace_lines(config, job_id, edits: list[dict]) -> dict:
    """Ranges refer to one current draft snapshot, not to earlier edits in this batch."""
    root, _ = resolve_job(config, job_id)
    text = (root/'draft.md').read_text(encoding='utf-8')
    trailing = text.endswith('\n')
    lines = text.splitlines()
    ordered = sorted(edits, key=lambda e:e['start_line'])
    if not ordered:
        raise PortError('Provide at least one line replacement.')
    previous_end = 0
    for edit in ordered:
        first, last = edit['start_line'], edit['end_line']
        if type(first) is not int or type(last) is not int or first < 1 or last < first or last > len(lines):
            raise PortError(f'Choose an existing line range between 1 and {len(lines)}. Nothing was saved.')
        if first <= previous_end:
            raise PortError('Line replacement ranges overlap. Nothing was saved.')
        if not isinstance(edit.get('new_text'), str):
            raise PortError('Each line replacement needs new_text. Nothing was saved.')
        previous_end = last
    for edit in reversed(ordered):
        lines[edit['start_line']-1:edit['end_line']] = _line_endings(edit['new_text']).splitlines()
    write_text(config, job_id, '\n'.join(lines) + ('\n' if trailing else ''))
    return {'applied':True, 'edits':len(ordered), 'lineCount':len(lines),
            'lineShifts':[{'afterOriginalLine':e['end_line'], 'delta':len(_line_endings(e['new_text']).splitlines())-(e['end_line']-e['start_line']+1)} for e in ordered],
            'message':'Replaced the requested lines. Ranges used the original snapshot; use the returned line shifts before another edit.'}


def edit_text(config, job_id, old: str, new: str, replace_all: bool = False) -> str:
    root, job = resolve_job(config, job_id)
    path = root / "draft.md"
    text = path.read_text(encoding="utf-8")
    old, new = _line_endings(old), _line_endings(new)
    count = text.count(old) if old else 0
    if count == 0:
        raise PortError("That text was not found in the draft. Copy it exactly (read_draft_text shows the current lines).")
    if count > 1 and not replace_all:
        raise PortError(f"That text appears {count} times. Include more surrounding text, or set replace_all=true.")
    text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    path.write_text(text, encoding="utf-8", newline='\n')
    line = text[: text.find(new)].count("\n") + 1 if new and new in text else None
    return f"Edited the draft ({count if replace_all else 1} change{'s' if replace_all and count > 1 else ''})" + (f" at line {line}." if line else ".")


def batch_edit_text(config, job_id, edits: list[dict], atomic: bool = False) -> dict:
    """Save matched edits together; report unmatched items without discarding valid edits."""
    if not isinstance(edits, list) or not edits:
        raise PortError('Provide at least one literal replacement.')
    root, _ = resolve_job(config, job_id)
    path = root / 'draft.md'
    text = _line_endings(path.read_text(encoding='utf-8'))
    matches, errors, replacements = [], [], 0
    for index, edit in enumerate(edits, 1):
        if (not isinstance(edit, dict) or not isinstance(edit.get('old_text'), str)
                or not edit['old_text'] or not isinstance(edit.get('new_text'), str)
                or type(edit.get('expected_matches')) is not int or edit['expected_matches'] < 1):
            raise PortError(f'Edit {index} needs nonempty old_text, new_text and a positive integer expected_matches.')
        old, new = _line_endings(edit['old_text']), _line_endings(edit['new_text'])
        actual = text.count(old)
        matches.append(actual)
        if actual != edit['expected_matches']:
            errors.append({'edit': index, 'expected_matches': edit['expected_matches'], 'actual_matches': actual,
                           'message': f'Edit {index}: expected {edit["expected_matches"]} matches, found {actual}.'})
        else:
            text = text.replace(old, new)
            replacements += actual
            if len(text) > 2_000_000:
                raise PortError(f'Edit {index} would make the draft too large (over 2 MB). No edits were saved.')
    if errors and (atomic or not replacements):
        return {'applied': False, 'complete':False, 'replacements': 0, 'matches': matches, 'errors': errors,
                'message': 'No edits were saved. Correct only the unmatched items; counts are evaluated in order.'}
    temporary = path.with_name(f'.draft-{uuid.uuid4()}.tmp')
    try:
        temporary.write_text(text, encoding='utf-8', newline='\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return {'applied': True, 'complete':not errors, 'replacements': replacements, 'matches': matches, 'errors': errors,
            'message': f'Saved {replacements} literal replacements.' + (' Retry only the unmatched items; matched edits are already saved.' if errors else '')}


def write_text(config, job_id, text: str) -> str:
    root, _ = resolve_job(config, job_id)
    if len(text) > 2_000_000:
        raise PortError("The draft is too large (over 2 MB).")
    text = _line_endings(text)
    (root / "draft.md").write_text(text, encoding="utf-8", newline='\n')
    return f"Saved the draft ({text.count(chr(10)) + 1} lines)."


# ---------------------------------------------------------------- check

def _line_endings(text):
    return re.sub(r'\r+\n|\r', '\n', text)


@lru_cache(maxsize=16)
def _source_math_errors(reference: str) -> tuple[int, ...]:
    """Check immutable source math once, so damaged TeX is not a fidelity oracle."""
    lines = {f.line for f in render_findings(reference) if f.kind == 'must_fix'}
    lines.update(f.line for f in lint(reference) if f.kind == 'must_fix')
    lines.update(i for i, text in enumerate(reference.splitlines(), 1)
                 if '`' in text and ('$' in text or re.search(r'```\s*(?:latex|tex)\b', text)))
    return tuple(sorted(lines))


def _finding_scope(text, finding):
    if finding.scope:
        return finding.scope
    pieces = list(_pieces(parse_document(text)))
    preceding = [(n, value, kind) for n, value, kind in pieces if n <= finding.line]
    affected = max(preceding, key=lambda x: x[0], default=(0, text.split('---', 2)[1] if '---' in text else text, 'metadata'))
    if finding.line < min((n for n, _, _ in pieces), default=999999):
        affected = (0, parse_document(text).meta, 'metadata')
    return hashlib.sha256(json.dumps(affected[1:], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _unwaivable(f):
    return f.kind == 'must_fix' and ((f.code or '').startswith('SOURCE_')
        or f.message.startswith(('Formula $@', 'Source image', '[image ')) or 'the marked answer differs' in f.message)


def _source_comparison(f):
    return f.code in {'SOURCE_VALUE_CHANGE','SOURCE_OPERATOR_CHANGE','SOURCE_PROSE_CHANGE',
                      'SOURCE_MATH_CHANGE','SOURCE_CONTENT_MISSING','SOURCE_ANSWER_CHANGE','SOURCE_AUTHOR_CHANGE'} or (
        f.scope is not None and f.kind=='must_fix')


def review_finding(config, job_id, line, message, classification, reason):
    """Record an evidence-backed review, never blanket acceptance of a draft."""
    classification = re.sub(r'[\s_]+', '-', classification.strip().casefold())
    if classification not in {'false-positive', 'source-limitation', 'user-decision','agent-override'} or not reason.strip():
        raise PortError('Choose false-positive, source-limitation, user-decision or agent-override and explain the evidence or reason for proceeding.')
    root, job = resolve_job(config, job_id)
    saved = _read_json(root / 'findings.json', {})
    # Accept exactly the display wrapper produced by report(), not arbitrary
    # fuzzy wording. A message mismatch is different from an edited draft.
    message = re.sub(r'^Lines? [\d, ]+:\s*', '', message)
    matched = [f for f in saved.get('findings', []) if f['line'] == line and f['message'] == message]
    if not matched:
        candidates=[f for f in saved.get('findings',[]) if f['message']==message]
        if len(candidates)==1:matched=candidates
    text = (root / 'draft.md').read_text(encoding='utf-8')
    if saved.get('draftHash') != hashlib.sha256(text.encode()).hexdigest():
        old_scope = matched[0].get('reviewScope') if matched else None
        check(config, job_id)
        saved = _read_json(root / 'findings.json', {})
        text = (root / 'draft.md').read_text(encoding='utf-8')
        candidates = [f for f in saved.get('findings', []) if f['message'] == message
                      and old_scope and f.get('reviewScope') == old_scope]
        matched = candidates if len(candidates) == 1 else []
        _, job = resolve_job(config, job_id)
    if not matched:
        raise PortError('This review no longer matches a current finding. Read the saved report and use its current line and message; nothing was accepted.')
    matched = [{k:v for k,v in f.items() if k != 'reviewScope'} for f in matched]
    f = Finding(**matched[0])
    if classification=='agent-override' and f.kind!='source_warning':
        raise PortError('Agent overrides apply to source-comparison warnings. Draft syntax and image failures still need correction.')
    if _unwaivable(f):
        raise PortError('This is a confirmed math, image-coverage or answer-key defect. Correct the draft; it cannot be waived as a review decision.')
    job.setdefault('reviews', []).append({'message':message, 'kind':f.kind, 'scope':_finding_scope(text,f),
        'source':hashlib.sha256((root/'source.json').read_bytes()).hexdigest(), 'classification':classification, 'reason':reason.strip()})
    _record(root, job, 'finding-reviewed', classification=classification)
    return 'Review recorded for this content. Relevant changes reopen it. If corrections are complete, call finish_port; it includes the final local check.'


def review_findings(config, job_id, findings):
    accepted, errors = 0, []
    for i, item in enumerate(findings, 1):
        try:
            review_finding(config, job_id, **item)
            accepted += 1
        except PortError as error:
            errors.append({'item':i, 'message':str(error)})
    return {'reviewed':accepted, 'errors':errors}


def read_report(config, job_id=None, start_line=1, end_line=None):
    root, _ = resolve_job(config, job_id)
    path = root / 'check-report.txt'
    if not path.exists(): raise PortError('No report exists yet. Finish authoring, then call check_port.')
    lines = path.read_text(encoding='utf-8').splitlines()
    first = max(1, start_line); end = min(len(lines), end_line or first + 199)
    return '\n'.join(f'{i}| {lines[i-1]}' for i in range(first, end+1))

def check(config, job_id=None) -> dict:
    started = time.perf_counter()
    root, job = resolve_job(config, job_id)
    path = root / "draft.md"
    text = _line_endings(path.read_text(encoding="utf-8"))
    fixed, totals = autofix_text(text)
    if fixed != text:
        path.write_text(fixed, encoding="utf-8", newline='\n')
    source = _read_json(root/'source.json', {})
    reference_path=root/'reference.md'
    if job.get('referenceVersion') != REFERENCE_VERSION:
        # Older converters flattened rich-text powers in question stems. Read
        # their original snapshot with the corrected converter, preserving both
        # the old baseline and the authored draft for audit/replay.
        original=parse_document(reference_path.read_text(encoding='utf-8'))
        baseline=build_predraft(source,content_type=job['contentType'],title=original.meta.get('title'))
        corrected=baseline.text
        job['sourceCoverage']=baseline.coverage
        (root/'comparison-reference.md').write_text(corrected,encoding='utf-8',newline='\n')
        job['referenceVersion']=REFERENCE_VERSION
        job['comparisonReference']='comparison-reference.md'
    if job.get('comparisonReference')=='comparison-reference.md':
        reference_path=root/'comparison-reference.md'
    reference=reference_path.read_text(encoding='utf-8')
    # Also fixes coverage on older jobs whose converter silently omitted an
    # image from both draft and baseline. Do not trust that baseline as an
    # independent inventory of original assets.
    original_images = _source_images(source)
    from .port_tools import derived_assets,covered_originals
    derivatives=derived_assets(root)
    used_crops=[e for e in derivatives if re.search(r'\[image '+str(e['n'])+r'\]',fixed)]
    covered=covered_originals(fixed,derivatives)
    old_images = {i['assetId']:i for i in job.get('images', [])}
    job['images'] = [{**i,'line':old_images.get(i['assetId'],{}).get('line')} for i in original_images]+used_crops
    typed = {n for n in job.get('typedPictures', []) if f'[image {n}]' not in fixed}
    expected_images=[i['n'] for i in original_images if i['n'] not in typed]+[e['n'] for e in used_crops]
    findings = lint(fixed, reference, expected_images,
                    source_math_error_lines=_source_math_errors(reference))
    findings=[f for f in findings if not any(f.message.startswith(f'Source image {n} is missing.') for n in covered)]
    if job.get('userSettings',{}).get('allow_missing_author'):
        findings=[f for f in findings if not (f.kind=='ask_user' and f.message.startswith('The source author is missing'))]
    rubric_rows=job.get('sourceCoverage',{}).get('rubricRows',{})
    from .fhm.assessment_coverage import findings as assessment_findings
    findings += assessment_findings(root,source,job['contentType'],fixed,rubric_rows)
    expected_tables = sum(n.get('kind')=='table' and n.get('nodeId') not in rubric_rows for n in source.get('normalized', [])) - job.get('sourceCoverage',{}).get('arrangedTables',0)
    if expected_tables and job['contentType']=='article':
        actual_tables = _table_count(fixed)
        if actual_tables < expected_tables:
            findings.append(Finding('must_fix',1,
                f'The original source has {expected_tables} table(s), but the draft preserves only {actual_tables}. Recover the missing table from source.txt; do not omit its cells.',code='SOURCE_TABLE_MISSING'))
    doc, compiled = compile_document(fixed, lambda n: f"https://staging.invalid/{n}")
    from .fhm.lint import text_tokens,_skeleton
    for rows in rubric_rows.values():
        for row in rows:
            try:
                q=compiled.content['questions'][row['question']-1]
                part=next(p for p in q['parts'] if p['title']=='Part '+row['part'])
                criterion=part['criteria'][row['criterion']]
                present=criterion['points']==row['points'] and _skeleton(text_tokens(row['text'])) in _skeleton(text_tokens(criterion['description']))
            except (KeyError,IndexError,StopIteration):present=False
            if not present:findings.append(Finding('source_warning',1,f'Scoring row for question {row["question"]}, part {row["part"]} no longer matches its assigned criterion or point value. Check the original row.',code='SOURCE_RUBRIC_CHANGE'))
    known = {(f.line, f.message) for f in findings}
    findings += [Finding(p.kind, p.line, p.message) for p in compiled.problems if (p.line, p.message) not in known]
    findings += render_findings(fixed)
    # A comparison is evidence for review, not proof that valid authored math
    # is wrong. Keep syntax, actual asset coverage and render checks separate.
    for f in findings:
        if f.kind=='must_fix' and _source_comparison(f):
            f.kind='source_warning'
    findings = without_leaks(findings)
    findings.sort(key=lambda f: f.line)
    all_findings = list(findings)
    source_hash = hashlib.sha256((root/'source.json').read_bytes()).hexdigest()
    reviewed = []
    for f in findings:
        if _unwaivable(f):
            continue
        match = next((r for r in job.get('reviews', []) if r['message']==f.message and r['kind']==f.kind
                      and r['source']==source_hash and r['scope']==_finding_scope(fixed,f)), None)
        if match: reviewed.append((f,match))
    findings = [f for f in findings if f.kind=='source_warning' or not any(f is done for done, _ in reviewed)]
    fixes = describe(totals) + [f"{k}: {v}" for k, v in compiled.autofixes.items()]
    previous={tuple(item) for item in job.get('lastFindings',[])}
    current={(f.kind,f.line,f.message) for f in findings}
    delta={'new':len(current-previous),'resolved':len(previous-current),'remaining':len(current)}
    unchanged=job.get('lastCheckedHash')==hashlib.sha256(fixed.encode()).hexdigest()
    job['lastCheckedHash']=hashlib.sha256(fixed.encode()).hexdigest()
    job['lastFindings']=[list(item) for item in sorted(current)]
    job["checks"] = job.get("checks", 0) + 1
    _record(root, job, "checked", mustFix=sum(f.kind == "must_fix" for f in findings), seconds=round(time.perf_counter()-started,3))
    change_note=f"Since the previous check: {delta['resolved']} resolved, {delta['new']} new, {delta['remaining']} remaining.\n" if previous else ''
    full_report = change_note+report(findings, fixes)
    from .port_tools import correction_fields
    corrections=correction_fields(fixed,findings)
    if corrections:
        full_report+='\nEditable fields — fix confirmed issues together in one replace_draft_lines batch. Ranges refer to this check; use the cached original source for meaning.\n'
        full_report+='\n\n'.join(f'{item["label"]} — lines {item["start_line"]}–{item["end_line"]}:\n```text\n{item["text"]}\n```' for item in corrections)
    if unchanged and any(f.kind=='must_fix' for f in findings):
        full_report += '\nThis exact draft has already been checked. Repeating check_port or finish_port will not resolve these findings. Use the cached source/report, correct confirmed errors or review evidence-supported false positives. If required source data cannot be recovered, report that dependency and continue other independent articles.'
    if reviewed:
        full_report += '\nReviewed for this unchanged content:\n' + '\n'.join(f'- Line {f.line}: {r["classification"]}: {r["reason"]}' for f,r in reviewed)
    if not any(f.kind == 'must_fix' for f in findings):
        full_report += '\nNext: call finish_port now. It includes the final local check; do not repeat check_port on the unchanged draft.'
    if any(f.kind=='source_warning' for f in all_findings):
        full_report += '\nSource-comparison warnings do not block staging. Check the source; fix real mistakes or record agent-override with a reason. Preserve and disclose unresolved differences rather than repeating checks to remove the warning.'
    (root/'check-report.txt').write_text(full_report,encoding='utf-8')
    _write_json(root/'findings.json',{'draftHash':hashlib.sha256(fixed.encode()).hexdigest(),
        'findings':[{**asdict(f),'reviewScope':_finding_scope(fixed,f)} for f in all_findings]})
    return {"report": full_report, "reportPath":str(root/'check-report.txt'), "reviewed":len(reviewed), "changes":delta, 'unchanged':unchanged, "mustFix": sum(f.kind == "must_fix" for f in findings),
            '_sourceWarnings':[(f,next((r for done,r in reviewed if done is f),None)) for f in all_findings if f.kind=='source_warning'],
            "askUser": [f"Line {f.line}: {f.message}" for f in findings if f.kind == "ask_user"],
            "seconds": round(time.perf_counter() - started, 2), "_findings": findings, "_compiled": compiled, "_text": fixed}


# ---------------------------------------------------------------- images

def _safe_google(uri: str) -> bool:
    parts = urlsplit(uri)
    host = parts.hostname or ""
    return (parts.scheme == "https" and not parts.username and not parts.password and parts.port in (None, 443)
            and (host in GOOGLE_HOSTS or host.endswith(".googleusercontent.com")))


def _source_bytes(root: Path, asset: dict) -> bytes:
    cache_dir = (root / "assets").resolve()
    asset_id = asset["assetId"]
    cached = (cache_dir / hashlib.sha256(asset_id.encode()).hexdigest()).resolve()
    if cached.parent != cache_dir:
        raise PortError("Invalid image ID in the source.")
    if cached.exists():
        return cached.read_bytes()
    data = None
    local = asset.get("localPath")
    if local:
        local_path = Path(local).resolve()
        allowed = Path(asset['_imageDir']).resolve() if asset.get('_imageDir') else None
        if allowed is None or local_path.parent != allowed or not local_path.is_file():
            raise PortError(f"Source image {asset_id} is not available locally. Start the port again from the DOCX file.")
        if local_path.stat().st_size > MAX_SOURCE_BYTES:
            raise PortError(f"Source image {asset_id} is larger than 50 MiB.")
        data = local_path.read_bytes()
    else:
        uri = asset.get("contentUri") or ""
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            for _ in range(4):
                if not _safe_google(uri):
                    raise PortError("A source image link left Google's servers, so it was not downloaded.")
                with client.stream("GET", uri) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        uri = urljoin(uri, response.headers.get("location", ""))
                        continue
                    if response.status_code != 200:
                        raise PortError(f"Google did not return the source image (HTTP {response.status_code}). "
                                        "Its signed link may have expired. Keep the existing draft; recover the image from its saved DOCX or refreshed source access.")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > MAX_SOURCE_BYTES:
                            raise PortError(f"Source image {asset_id} is larger than 50 MiB.")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    break
        if data is None:
            raise PortError(f"Source image {asset_id} redirected too many times.")
    # A picture used twice is fetched by two threads; neither may see the other's half-written file.
    partial = cached.with_name(f"{cached.name}.{os.getpid()}.{threading.get_ident()}")
    partial.write_bytes(data)
    os.replace(partial, cached)
    return data


def cache_source_images(config, snapshot):
    """Freeze original bytes before authoring; share them across selected tabs."""
    identity = snapshot.get('revisionId') or snapshot.get('snapshotHash')
    if not identity:
        identity = hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    key=hashlib.sha256((str(snapshot.get('documentId'))+'\0'+str(identity)).encode()).hexdigest()
    root=config.data_dir/'source-images'/key
    (root/'assets').mkdir(parents=True,exist_ok=True)
    numbers={i['assetId']:i['n'] for i in _source_images(snapshot)}
    assets=[a for a in snapshot.get('assets',[]) if a['assetId'] in numbers]
    def one(asset):
        try:
            data=_source_bytes(root,{**asset, '_imageDir': snapshot.get('imageDir')})
            _mime(data,asset.get('contentType'))
            path=root/'assets'/hashlib.sha256(asset['assetId'].encode()).hexdigest()
            asset['localPath']=str(path.resolve())
            return None
        except (PortError,httpx.HTTPError,OSError) as error:
            # No signed URLs or IDs in agent-facing recovery notes.
            return {'image':numbers[asset['assetId']], 'message':str(error) if isinstance(error,PortError) else 'Source image download failed.'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        problems=[p for p in pool.map(one,assets) if p]
    snapshot['imageDir']=str((root/'assets').resolve())
    return {'cached':len(assets)-len(problems),'total':len(assets),'problems':problems}


def _mime(data: bytes, hint: str | None) -> str:
    try:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            mime = Image.MIME.get(image.format)
    except Exception:
        mime = None
    if not mime:
        raise PortError("A source image is not in a supported format.")
    return mime


def _content_query(subject_slug: str, unit_id: str, content_type: str, content_id: str) -> str:
    return "/api/mcp/v1/content?" + urlencode({
        "subjectSlug": subject_slug,
        "unitId": unit_id,
        "contentType": content_type,
        "contentId": content_id,
    })


def _website_url(config, path_or_url: str | None) -> str | None:
    if not path_or_url:
        return None
    if path_or_url.startswith(("http://", "https://")):
        return path_or_url
    base = config.website_base_url.rstrip("/")
    return base + (path_or_url if path_or_url.startswith("/") else "/" + path_or_url)


def _upload_images(config, client, root: Path, job: dict, _unused: str | None = None) -> dict:
    """Upload every source image once; returns n -> websiteAsset (cached in assets.json)."""
    cache_path = root / "assets.json"
    cache = _read_json(cache_path, {})
    if cache.get("version") != "content-assets-1":
        cache = {"version": "content-assets-1", "images": {}}
    snapshot = _read_json(root / "source.json", {})
    # Old uploads depended on revision-only routes. Re-upload original bytes
    # to ordinary Storage before reusing a saved local job.
    for key, upload in list(cache["images"].items()):
        if "/api/mcp/v1/assets/" in str(upload.get("url", "")):
            del cache["images"][key]
    todo = [i for i in job.get("images", []) if not (cache["images"].get(str(i["n"])) or {}).get("url")]
    # A port may outlive its signed Google URLs or lose a temporary image
    # cache. Recover original bytes from its already-downloaded DOCX here;
    # restarting the authored port cannot improve those URLs.
    source_path=job.get('sourcePath')
    needed={i['assetId'] for i in todo}
    if source_path and Path(source_path).is_file() and any(
            a['assetId'] in needed and not (a.get('localPath') and Path(a['localPath']).is_file())
            for a in snapshot.get('assets',[])):
        from .docx_images import cache_docx_images
        recovery=root/'docx-recovery'
        recovery.mkdir(exist_ok=True)
        cache_docx_images(recovery,snapshot,source_path,snapshot['documentId'])
        image_dir=(recovery/'assets').resolve()
        for asset in snapshot.get('assets',[]):
            local=image_dir/asset['assetId']
            if local.is_file(): asset['localPath']=str(local)
        # Per-asset local paths can also come from the original shared cache.
        # Keep their containment roots instead of imposing one new directory.
        _write_json(root/'source.json',snapshot)
    from .port_tools import derived_assets
    derived = derived_assets(root)
    derived_ids = {a['assetId'] for a in derived}
    assets = {a.get("assetId"): a for a in snapshot.get("assets", [])+derived}

    def one(image):
        asset = dict(assets.get(image["assetId"]) or {})
        if not asset:
            raise PortError(f"Image {image['n']} has no source file.")
        # Containment roots come from the source/cache registry, never from
        # the file being checked. Recovery and derived files have fixed roots.
        recovery_dir = (root/'docx-recovery'/'assets').resolve()
        if image['assetId'] in derived_ids:
            asset['_imageDir'] = str((root/'derived-images').resolve())
        elif asset.get('localPath') and Path(asset['localPath']).resolve().parent == recovery_dir:
            asset['_imageDir'] = str(recovery_dir)
        else:
            asset['_imageDir'] = snapshot.get('imageDir')
        data = _source_bytes(root, asset)
        upload_bytes, upload_type, dimensions, transformation = prepare_image_upload(data, _mime(data, asset.get("mimeType")))
        uploaded = client.post_bytes("/api/mcp/v1/content/assets", upload_bytes, upload_type)
        if not isinstance(uploaded, dict) or not uploaded.get("url"):
            raise PortError(f"Image {image['n']} upload did not return a durable URL.")
        uploaded = dict(uploaded)
        uploaded["dimensions"] = list(dimensions)
        if transformation:
            uploaded["transformation"] = transformation
        return image["n"], uploaded

    if todo:
        failures=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures={pool.submit(one,image):image['n'] for image in todo}
            for future in as_completed(futures):
                try:
                    n,uploaded=future.result()
                    cache['images'][str(n)]=uploaded
                    _write_json(cache_path,cache)
                except (PortError,httpx.HTTPError,OSError,ValueError) as error:
                    failures.append((futures[future],error))
        if failures:
            numbers=', '.join(str(n) for n,_ in sorted(failures))
            detail=' '.join(dict.fromkeys(str(e) for _,e in failures if isinstance(e,PortError)))
            raise PortError(f'Images {numbers} could not be prepared. Successful uploads and the authored draft are saved; do not restart the port. {detail}'.strip())
    return {int(k): v for k, v in cache["images"].items()}


# ---------------------------------------------------------------- finish

def _draft_line(pointer: str, block_lines: list) -> int | None:
    m = re.match(r"^/blocks/(\d+)(?:/data/questions/(\d+))?", pointer or "")
    if not m:
        m = re.match(r"^/questions/(\d+)", pointer or "")
        if m and block_lines:
            index = int(m.group(1))
            return block_lines[index]["line"] if index < len(block_lines) else None
        return None
    index = int(m.group(1))
    if index >= len(block_lines):
        return None
    entry = block_lines[index]
    if '/data/items/' in pointer:
        for value in re.findall(r'/items/(\d+)', pointer):
            items = entry.get('items', [])
            if int(value) >= len(items):
                return None
            entry = items[int(value)]
        return entry['line']
    if m.group(2) is not None and entry.get("questions"):
        q = int(m.group(2))
        if q < len(entry["questions"]):
            return entry["questions"][q]["line"]
    return entry["line"]


def preview_fields(config, job_id, fields):
    root,_=resolve_job(config,job_id)
    staged=_read_json(root/'server.json',{})
    out=[]
    for field in fields:
        value=str(field).strip()
        if value.startswith('/'):
            out.append(value);continue
        match=re.fullmatch(r'(?:line\s+)?(\d+)',value,re.I)
        if not match:
            raise PortError('Use a draft line number, "line 53", or a field pointer from the render report.')
        current=hashlib.sha256((root/'draft.md').read_text(encoding='utf-8').encode()).hexdigest()
        if current!=staged.get('draftHash'):
            raise PortError('The draft changed since staging, or this older preview has no line map. Use its field pointers or finish the current draft first.')
        line=int(match[1]);pointer=None
        for i,block in enumerate(staged.get('blockLines',[])):
            if block['line']<=line<=block['end']:
                pointer=f'/blocks/{i}/data' if staged.get('contentType')=='chapter' else f'/questions/{i}'
                for q,question in enumerate(block.get('questions',[])):
                    if question['line']<=line<=question['end']:pointer+=f'/questions/{q}';break
                break
        if not pointer:raise PortError(f'Line {line} has no rendered field. Use a content line from the current staged draft.')
        out.append(pointer)
    return list(dict.fromkeys(out))


def _layout_notices(rendered, content):
    """Mobile-only wide source tables are disclosed, not a reason to restage."""
    diagnostics=rendered.get('diagnostics',[])
    scoped=[d for d in diagnostics if d.get('code')=='HORIZONTAL_OVERFLOW' and d.get('viewport')=='mobile' and d.get('targetPointer') not in (None,'/')]
    notices=[]
    for d in scoped:
        m=re.match(r'/blocks/(\d+)',d.get('targetPointer',''))
        if not m or int(m[1])>=len(content.get('blocks',[])):continue
        block=content['blocks'][int(m[1])]
        if block.get('type')=='table' or re.search(r'\\begin\{(?:array|[bp]?matrix)\}',json.dumps(block)):
            notices.append(d)
    if scoped and len(notices)==len(scoped):
        notices.extend(d for d in diagnostics if d.get('code')=='HORIZONTAL_OVERFLOW' and d.get('viewport')=='mobile' and d.get('targetPointer')=='/')
    return notices


RENDER_MESSAGES = {
    "KATEX_RENDER_ERROR": "A formula does not render. Fix its LaTeX.",
    "VISIBLE_MATH_DELIMITER": "A $@ delimiter shows as text; a math span is not closed or is malformed.",
    "VISIBLE_ORPHAN_MATH": "LaTeX shows as plain text; wrap it in $@...$.",
    "MATH_CONVERSION_REVIEW": "Source-style math (√, ², subscripts) shows outside math; convert it to $@...$.",
    "IMAGE_LOAD_FAILED": "An image did not load.",
    "HORIZONTAL_OVERFLOW": "Something is wider than the page (often a wide table or long formula).",
    "VISIBLE_HTML_TAG": "HTML tags show as text, usually inside a table cell.",
    "QUESTION_RENDER_COUNT": "Not every question rendered.",
    "QUESTION_HYDRATION_FAILED": "An interactive article question card did not hydrate in the preview.",
    "RENDERED_TEXT_DIFFERENCE": "Some saved text did not appear on the page.",
    "RENDERED_MATH_DIFFERENCE": "A formula did not appear on the page.",
    "EMPTY_FIGURE_CAPTION": "A caption did not appear under its image.",
    "DETACHED_IMAGE_CAPTION": "An image credit sits in a paragraph below the image; move it into caption:.",
    "RENDER_CHECK_UNAVAILABLE": "The page check could not run (website or browser unavailable).",
    "PREVIEW_RENDER_FAILED": "The website could not render part of the page.",
}


def finish(config, client, job_id=None, accept_remaining: bool = False, render_check=None, verification_key=None, force_render=False) -> dict:
    started = time.perf_counter()
    root, job = resolve_job(config, job_id)
    checked = check(config, job["jobId"])
    findings, text = checked["_findings"], checked["_text"]
    must = [f for f in findings if f.kind == "must_fix"]
    job = _read_json(root / "job.json")
    job["finishes"] = job.get("finishes", 0) + 1
    if must and not accept_remaining:
        _record(root, job, "finish-refused", mustFix=len(must))
        return {"status": "not staged", "report": checked["report"] + "\nNothing was staged. Resolve the confirmed findings using the cached source or the review tools before finishing; an unchanged retry cannot help."}
    content_type = CONTENT_TYPES[job["contentType"]]
    doc = parse_document(text)
    if content_type_for(doc) != content_type:
        raise PortError(f'The draft front matter says type: {doc.meta.get("type")}, but this job is a {job["contentType"]}. Change the type: line back.')

    staging_path = root / "server.json"
    staging = _read_json(staging_path, {})
    uploads = _upload_images(config, client, root, job)

    _, compiled = compile_document(text, lambda n: uploads.get(n, {}).get("url", ""))
    blocking = [p for p in compiled.problems if p.kind == "must_fix"]
    if blocking:
        return {"status": "not staged", "report": "The draft has format errors:\n" + "\n".join(f"- Line {p.line}: {p.message}" for p in blocking[:20])}
    content = compiled.content
    schema_errors = [d for d in validate(content_type, content) if d.get("severity") == "blocking"]
    if schema_errors:
        lines = {(_draft_line(d.get("targetPointer", ""), compiled.block_lines) or 0, d.get("message", "")) for d in schema_errors}
        return {"status": "not staged", "report": "The compiled page failed the website's format rules:\n" + "\n".join(f"- Line {l}: {m}" for l, m in sorted(lines)[:20])}

    image_refs = []
    for image in compiled.images:
        uploaded = uploads.get(image["n"])
        if uploaded:
            image_refs.append({"targetPointer": image["pointer"], "sha256": uploaded.get("sha256"), "url": uploaded.get("url")})
    accepted = [f"Line {f.line}: {f.message}" for f in must]
    source_warnings = []
    for finding, review in checked.get('_sourceWarnings', []):
        message = f'Line {finding.line}: {finding.message}'
        if review:
            message += f' Reviewed as {review["classification"]}: {review["reason"]}'
        else:
            message += ' Not reviewed; source fidelity is unresolved.'
        source_warnings.append(message)

    base_dest = dict(job.get("destination") or {})
    subject_slug = base_dest.get("subjectSlug", "")
    unit_id = base_dest.get("unitId", "")
    if staging.get("contentId"):
        mode = "update"
        content_id = staging["contentId"]
        expected_updated_at = staging.get("contentVersion")
    elif base_dest.get("mode") == "update" and base_dest.get("contentId"):
        mode = "update"
        content_id = base_dest["contentId"]
        expected_updated_at = job.get("expectedUpdatedAt")
    else:
        mode = "create"
        content_id = base_dest.get("contentId")
        expected_updated_at = None

    dest_payload = {"subjectSlug": subject_slug, "unitId": unit_id, "mode": mode}
    if content_id:
        dest_payload["contentId"] = content_id

    post_metadata = {"title": compiled.metadata.get("title", "")}
    if compiled.metadata.get("author"):
        post_metadata["author"] = compiled.metadata["author"]

    # Hash before stamping the save time so an unchanged draft reuses its cached save.
    hash_input = {
        "contentType": content_type,
        "subjectSlug": subject_slug,
        "unitId": unit_id,
        "metadata": post_metadata,
        "content": content,
    }
    payload_hash = hashlib.sha256(json.dumps(hash_input, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    reuse = bool(staging.get("contentId")) and staging.get("payloadHash") == payload_hash
    if content_type == "chapter":
        content["time"] = staging.get("contentTime") if reuse else int(time.time() * 1000)
    key = "port-" + payload_hash[:40]
    if reuse:
        result = {k: staging[k] for k in ("contentId", "contentType", "destination", "editorUrl", "previewUrl", "contentVersion") if k in staging}
    else:
        if mode == "update" and expected_updated_at is None:
            existing = client.get(_content_query(subject_slug, unit_id, content_type, content_id))
            expected_updated_at = existing.get("contentVersion")
            if not expected_updated_at:
                raise PortError("Existing website content did not return contentVersion; cannot safely update without concurrency protection.")
        payload = {
            "contentType": content_type,
            "destination": dest_payload,
            "metadata": post_metadata,
            "content": content,
        }
        if expected_updated_at is not None:
            payload["expectedUpdatedAt"] = expected_updated_at
        result = client.post("/api/mcp/v1/content", payload, key)

    saved_content_id = result.get("contentId") or content_id
    saved_dest = result.get("destination") or dest_payload
    saved_subject = saved_dest.get("subjectSlug", subject_slug)
    saved_unit = saved_dest.get("unitId", unit_id)
    saved_type = result.get("contentType", content_type)
    if not reuse:
        staging.update({
            "contentId": saved_content_id,
            "contentType": saved_type,
            "destination": {
                "subjectSlug": saved_subject,
                "unitId": saved_unit,
                "contentId": saved_content_id,
                "mode": "update",
            },
            "editorUrl": result.get("editorUrl"),
            "previewUrl": result.get("previewUrl"),
            "contentVersion": result.get("contentVersion"),
            "payloadHash": payload_hash,
            "contentTime": content.get("time"),
            "draftHash": hashlib.sha256(text.encode()).hexdigest(),
            "blockLines": compiled.block_lines,
        })
        _write_json(staging_path, staging)

    render_check = render_check or (lambda s, u, t, cid, ver: {})
    try:
        saved = client.get(_content_query(saved_subject, saved_unit, saved_type, saved_content_id))
        saved_content = saved.get("content")
        saved_version = saved.get("contentVersion")
        expected_version = result.get("contentVersion")
        if saved_version is not None and expected_version is not None and saved_version != expected_version:
            raise PortError(
                f"CONCURRENT_EDIT: The saved content ({saved_content_id}) was modified externally "
                f"(expected version {expected_version}, found {saved_version}). "
                "Inspect the current website content before saving again."
            )
        if saved.get("editorUrl"):
            result["editorUrl"] = saved["editorUrl"]
            staging["editorUrl"] = saved["editorUrl"]
        if saved.get("previewUrl"):
            result["previewUrl"] = saved["previewUrl"]
            staging["previewUrl"] = saved["previewUrl"]
        # The website may add fields of its own, such as a test's listing name; everything sent must come back unchanged.
        readback_ok = isinstance(saved_content, dict) and {k: saved_content.get(k) for k in content} == content
    except PortError:
        raise
    except Exception:
        saved_content, readback_ok = None, False
    context = verification_key(saved_content, image_refs) if callable(verification_key) and readback_ok else (verification_key if not callable(verification_key) else None)
    # Review notes change local disclosures, but do not change rendered content.
    # Readback still verifies every save; only visual evidence may be reused
    # when content, assets, renderer and viewport context match.
    visual_content = json.loads(json.dumps(saved_content)) if readback_ok else None
    if content_type == 'chapter' and visual_content:
        visual_content.pop('time', None)
    if visual_content:
        from .quality import pointer_get
        for ref in image_refs:
            parent, leaf = ref['targetPointer'].rsplit('/', 1)
            target = pointer_get(visual_content, parent)
            target[int(leaf) if isinstance(target, list) else leaf] = 'verified-asset:' + (ref.get('sha256') or ref.get('url') or '')
    evidence_key = hashlib.sha256(json.dumps([visual_content, compiled.metadata, context], sort_keys=True).encode()).hexdigest() if context else None
    cached = _read_json(root / 'render-evidence.json', {})
    reused_render = bool(not force_render and evidence_key and cached.get('key') == evidence_key)
    rendered = dict(cached['result']) if reused_render else (render_check(saved_subject, saved_unit, saved_type, saved_content_id, result.get("contentVersion")) or {})
    if reused_render:
        rendered.update(contentId=saved_content_id, contentVersion=result.get("contentVersion"))
        rendered['diagnostics'] = [d for d in rendered.get('diagnostics', []) if d.get('code') != 'SOURCE_COMPARISON_WARNING']
    if (rendered.get('status') != 'checked' or rendered.get('coverage','full') != 'full') and not rendered.get('diagnostics'):
        rendered = {**rendered, 'diagnostics':[{'code':'RENDER_CHECK_UNAVAILABLE','targetPointer':'/'}]}
    layout_notes = _layout_notices(rendered, content)
    deterministic={'VISIBLE_MATH_DELIMITER','VISIBLE_ORPHAN_MATH','VISIBLE_HTML_TAG','KATEX_RENDER_ERROR',
                   'MATH_CONVERSION_REVIEW','HORIZONTAL_OVERFLOW','RENDERED_MATH_DIFFERENCE','RENDERED_TEXT_DIFFERENCE'}
    reusable=all(d in layout_notes or d.get('code') in deterministic or
                 (d.get('code')=='SOURCE_COMPARISON_WARNING' and d.get('severity')=='warning')
                 for d in rendered.get('diagnostics',[]))
    if not reused_render and evidence_key and rendered.get('status') == 'checked' and rendered.get('coverage','full')=='full' and reusable:
        _write_json(root/'render-evidence.json', {'key':evidence_key,'result':rendered})

    problems: list[str] = []
    layout_messages=[]
    for d in rendered.get("diagnostics", []):
        # The website echoes staged editorial diagnostics alongside rendered
        # observations. Do not turn our preserved warning back into a render
        # failure; it is already disclosed verbatim below.
        if d.get('code')=='SOURCE_COMPARISON_WARNING' and d.get('severity')=='warning':
            continue
        line = _draft_line(d.get("targetPointer", ""), compiled.block_lines)
        message = RENDER_MESSAGES.get(d.get("code"), d.get("message", "Rendering problem."))
        if d.get('code')=='RENDERED_TEXT_DIFFERENCE' and d.get('message'):message=d['message']
        if d.get("viewport") == "mobile":
            message += " (phone width)"
        pointer=d.get('targetPointer','/')
        if d in layout_notes:
            layout_messages.append((f'Line {line}: ' if line else '')+message)
        else:
            problems.append((f"Line {line}: " if line else "") + message + f' [field: {pointer}]')
    problems = list(dict.fromkeys(problems))
    obs = rendered.get("observations") or {}
    editor_link = _website_url(config, result.get("editorUrl") or staging.get("editorUrl"))
    preview_link = _website_url(config, result.get("previewUrl") or staging.get("previewUrl"))
    lines = ["Saved as nonpublic draft (not published)."]
    if editor_link:
        lines.append(f"Editor: {editor_link}")
    if preview_link:
        lines.append(f"Published preview URL: {preview_link}")
    if obs:
        lines.append(f"Rendered check: {obs.get('loadedImageCount', 0)}/{obs.get('imageCount', 0)} images loaded, "
                     f"{obs.get('renderedMathCount', 0)} formulas rendered, {obs.get('mathErrorCount', 0)} formula errors, "
                     f"{obs.get('questionCount', 0)}/{obs.get('expectedQuestionCount', 0)} questions shown.")
    lines.append("Saved copy matches the draft." if readback_ok else "WARNING: the saved copy does not match the draft. Call finish_port again.")
    if problems:
        lines.append("Unresolved rendered findings. Correct the indicated fields before finishing; unchanged content reuses this result (force_render is available for a changed browser environment):")
        lines += [f"- {p}" for p in problems]
    if layout_messages:
        lines.append('Layout notes (tell the user; no additional stage is required):')
        lines += [f'- {m}' for m in dict.fromkeys(layout_messages)]
    if accepted:
        lines.append("Staged with these unresolved items (tell the user):")
        lines += [f"- {a}" for a in accepted]
    if source_warnings:
        lines.append('WARNING — source-comparison differences remain recorded. Staging and render success do not establish source fidelity. Tell the user:')
        lines += [f'- {message}' for message in source_warnings]
    if checked["askUser"]:
        lines.append("Ask the user:")
        lines += [f"- {a}" for a in checked["askUser"]]
    if checked.get('reviewed'):
        lines.append(f"{checked['reviewed']} source limitation(s) or false positive(s) already reviewed for this content; see check-report.txt for the evidence.")
    if not problems and readback_ok and not accepted and not checked['askUser'] and not source_warnings:
        lines.append("Done. Tell the user the editor link (and the published preview URL once published) and anything listed above. Publishing happens in the dashboard.")
    job["state"] = "staged" if not problems and readback_ok and not accepted else "staged-with-problems"
    job["contentId"] = saved_content_id
    job["contentVersion"] = result.get("contentVersion")
    job["editorUrl"] = editor_link
    job["previewUrl"] = preview_link
    job['sourceWarningCount']=len(source_warnings)
    _record(root, job, "finished", seconds=round(time.perf_counter() - started, 1), problems=len(problems), reusedRender=reused_render)
    text_report = "\n".join(lines)
    (root/'finish-report.txt').write_text(text_report,encoding='utf-8')
    return {
        "status": job["state"],
        "contentId": saved_content_id,
        "contentVersion": result.get("contentVersion"),
        "editorUrl": editor_link,
        "previewUrl": preview_link,
        "preview": preview_link or editor_link,
        "report": text_report,
        "reusedRender": reused_render,
        "seconds": round(time.perf_counter() - started, 1),
    }


# ---------------------------------------------------------------- status

def status(config, job_id=None) -> dict:
    if job_id is None:
        jobs = []
        for path in sorted(ports_root(config).iterdir()):
            job = _read_json(path / "job.json")
            if job:
                jobs.append({"job": job["jobId"], "created": job["createdAt"], "type": job["contentType"], "state": job.get("state"),
                             "contentId": job.get("contentId"), "editorUrl": job.get("editorUrl"), "preview": job.get("previewUrl")})
        jobs.sort(key=lambda j: j["created"], reverse=True)
        return {"jobs": jobs[:10]}
    root, job = resolve_job(config, job_id)
    events = job.get("events", [])
    elapsed = None
    if events:
        first = datetime.fromisoformat(events[0]["at"])
        last = datetime.fromisoformat(events[-1]["at"])
        elapsed = round((last - first).total_seconds())
    return {"job": job["jobId"], "state": job.get("state"), "draft": str(root / "draft.md"), "type": job["contentType"],
            "checks": job.get("checks", 0), "finishes": job.get("finishes", 0),
            "contentId": job.get("contentId"), "contentVersion": job.get("contentVersion"),
            "editorUrl": job.get("editorUrl"), "preview": job.get("previewUrl"),
            "secondsFromStartToLastStep": elapsed,
            "elapsedScope":"Successful source import to last recorded step; excludes initial fetching/setup and final reporting."}
