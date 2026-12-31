"""Plain-English checks for an FHM draft.

Findings point at draft line numbers and say what to change. Categories:
  must_fix  - guideline or fidelity problems; finish_port refuses while present
  ask_user  - information the source does not give (never invent it)
  optional  - worth a look; capped so reports stay short
"""

from __future__ import annotations

import difflib
import hashlib
import html
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from dataclasses import dataclass

from . import inline
from .autofix import MATH_SPAN_RE, iter_math_spans
from .mathconv import ELEMENTS, GREEK, NUMBER_EXEMPT_BEFORE, SYMBOLS, UNICODE_MATH
from .parse import IMAGE_LINE_RE, TOPIC_HEADING_RE, Document, parse_document
from .syntax import residual, array_problems, CURRENCY, prose_regions, normalize_math
from .source_layout import without_editor_controls, is_author_byline, PRACTICE_HEADING_RE

REPORT_LIMIT = None  # Complete grouped reports; never validate again to reveal hidden findings.


@dataclass
class Finding:
    kind: str       # must_fix | source_warning | ask_user | optional
    line: int
    message: str
    scope: str | None = None  # Exact comparison hunk; never a model-authored waiver.
    code: str | None = None


# ---------------------------------------------------------------- tokens

TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.U)
CHAR_MAP = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "‐": "-", "\u00a0": " ", "\ufe0f": "", "\ufe0e": ""}
_REVERSE = {}
for _table in (SYMBOLS, GREEK):
    for _char, _command in _table.items():
        if _command.startswith("\\") and _command[1:].isalpha():
            _REVERSE.setdefault(_command, _char)
_REVERSE.update({r"\leftrightarrow": "↔", r"\rightarrow": "→", r"\to": "→", r"\leftarrow": "←", r"\rightleftharpoons": "⇌",
                 r"\Rightarrow": "⇒", r"\Leftrightarrow": "⇔", r"\longrightarrow": "→", r"\leq": "≤", r"\geq": "≥", r"\neq": "≠"})
PROSE_MATH_CHARS = set(UNICODE_MATH) | set("↔→←⇌⇒⇔")
_KEEP_ARG = r"\\(?:text|textbf|textit|textrm|mathrm|mathbf|boldsymbol|ce|unit|operatorname|pu)\b"
_DROP = r"\\(?:dfrac|frac|tfrac|left|right|displaystyle|hline|big|Big|bigg|Bigg|limits|quad|qquad|middle)\b|\\[,;:! ]"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return "".join(CHAR_MAP.get(c, c) for c in s)


def _numeric_values(text: str):
    text = html.unescape(inline.plain_text(text, keep_math=True))
    text = html.unescape(text.replace(r'\&\#', '&#'))
    return {Decimal(n) for n in re.findall(r'\d+(?:\.\d+)?', text)}


def _parenthesized_divisions(tokens):
    """Canonicalize explicit (numerator)/(denominator), without algebra guesses."""
    def closing(start):
        depth = 0
        for end in range(start, len(tokens)):
            if tokens[end] == '(': depth += 1
            elif tokens[end] == ')':
                depth -= 1
                if not depth: return end
        return None
    result=[]; i=0
    while i<len(tokens):
        if tokens[i]=='(':
            end=closing(i)
            if end is not None and tokens[end+1:end+2]==['/'] and end+2<len(tokens):
                right=closing(end+2) if tokens[end+2]=='(' else None
                denominator=tokens[end+3:right] if right is not None else None
                if (denominator is None and tokens[end+2].isdigit()
                        and tokens[end+3:end+4] not in [['^'],['_']]):
                    right=end+2; denominator=[tokens[right]]
                if denominator is not None:
                    result += ['fraction','groupstart',*_parenthesized_divisions(tokens[i+1:end]),
                               'groupend','groupstart',*_parenthesized_divisions(denominator),'groupend']
                    i=right+1; continue
            if end is not None:
                result += ['(',*_parenthesized_divisions(tokens[i+1:end]),')']
                i=end+1; continue
        result.append(tokens[i]); i+=1
    return result


def math_tokens(tex: str) -> list[str]:
    """Rough visible tokens of a TeX span, without rendering."""
    t = re.sub(r"\\(begin|end)\{[^{}]*\}(\{[^{}]*\})?", " ", tex)
    t = t.replace('<=>', '⇌').replace('->', '→')
    t = re.sub(r"\\qty\{([^{}]*)\}\{([^{}]*)\}", r"\1 \2", t)
    t = re.sub(r"\\sqrt\[([^\]]*)\]", r" rootindex \1 \\sqrt", t)
    # Keep the extent of roots, fractions, powers and subscripts. Merely
    # stripping every brace would equate sqrt(x+y) with sqrt(x)+y.
    starts = set()
    for m in re.finditer(r'\\(?:[dt]?frac|sqrt)\s*|[\^_]\s*', t):
        i = m.end()
        for _ in range(2 if 'frac' in m[0] else 1):
            while i < len(t) and t[i].isspace(): i += 1
            if i >= len(t) or t[i] != '{': break
            starts.add(i); depth = 1; j = i + 1
            while j < len(t) and depth:
                if t[j] == '\\': j += 2; continue
                if t[j] == '{': depth += 1
                elif t[j] == '}': depth -= 1
                j += 1
            i = j
    depth = 0; ends = set()
    for i in starts:
        depth = 1; j = i + 1
        while j < len(t) and depth:
            if t[j] == '\\': j += 2; continue
            if t[j] == '{': depth += 1
            elif t[j] == '}': depth -= 1
            if depth == 0: ends.add(j)
            j += 1
    t = ''.join(' groupstart ' if i in starts else ' groupend ' if i in ends else c for i,c in enumerate(t))
    t = re.sub(r'\\(?:dfrac|tfrac|frac)\b', ' fraction ', t)
    t = re.sub(r'\\sqrt\b', ' radical ', t)
    t = re.sub(_KEEP_ARG, " ", t)
    t = re.sub(_DROP, " ", t)
    t = re.sub(r"\\(?:mathdollar)\b", "$", t)
    t = re.sub(r"\\[A-Za-z]+", lambda m: _REVERSE.get(m.group(0), m.group(0)[1:]), t)
    t = re.sub(r"\\\\|&|[{}]|\\(?=[^A-Za-z])", " ", t)
    return TOKEN_RE.findall(_norm(t))


def text_tokens(text: str) -> list[str]:
    text=re.sub(r'^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$', '',text,flags=re.M)
    text = without_editor_controls(text)
    out: list[str] = []
    # Normalize comparison views, never the immutable source snapshot.
    from .autofix import autofix_text
    # A rich-text run containing explicit TeX is a mathematical boundary, not
    # part of an adjacent prose word. Canonicalize only this comparison view;
    # never repair source wording or guess where ordinary prose becomes math.
    def explicit_math(m):
        body=m[1]
        if '$' in body or '&' in body or '://' in body:
            return m[0]
        return ' '+normalize_math('$@'+body+'$')+' '
    text=re.sub(r'(?<!\\)\*\*([^*\n]*\\[^*\n]+)\*\*',explicit_math,text)
    text, _ = autofix_text(normalize_math(text))
    visible = html.unescape(inline.plain_text(text, keep_math=True))
    visible = re.sub(r'^\(?([A-J])(?:\.\)|[.)])\s*(?:is\s+)?(in)?correct\.',
                     lambda m: m[1]+' is '+('in' if m[2] else '')+'correct.', visible, flags=re.I)
    def prose_tokens(value):
        # Raw source TeX can be escaped twice without being in $@...$ yet.
        # Only canonicalize known presentation commands and exact symbol
        # aliases. Unknown words, values and operators remain untouched.
        value=re.sub(r'\\+(?:left|right|displaystyle|quad|qquad)\b','',value)
        value=re.sub(r'\\+([A-Za-z]+)',lambda m:_REVERSE.get('\\'+m[1],m[0]),value)
        value=re.sub(r'\\+[,;! ]',' ',value)
        return TOKEN_RE.findall(_norm(value))
    pos = 0
    for m in MATH_SPAN_RE.finditer(visible):
        out += prose_tokens(visible[pos:m.start()])
        out += math_tokens(m.group(1))
        pos = m.end()
    out += prose_tokens(visible[pos:])
    merged: list[str] = []
    i = 0
    while i < len(out):
        tok = out[i]
        if tok.isdigit():
            while i + 2 < len(out) and out[i + 1] == "," and len(out[i + 2]) == 3 and out[i + 2].isdigit():
                tok += out[i + 2]
                i += 2
        merged.append(tok)
        i += 1
    return _parenthesized_divisions(merged)


def _rich_lines(block):
    """(line, text, kind) for question, stimulus, directions and FRQ text, including [image N] lines."""
    t = block["t"]
    if t == "question":
        for part in ("stem", "content"):
            for number, value in block[part]:
                yield number, value, "question"
        for number, value in block["explanation"]:
            yield number, value, "explanation"
        for choice in block.get('choices',[]):
            for offset,value in enumerate(choice['text'].splitlines()):
                yield choice['line']+offset,value,'question'
    elif t in {"stimulus", "directions"}:
        if "body" in block:
            yield from ((n, v, t) for n, v in block["body"])
        else:
            yield from ((block["line"] + 1 + i, v, t) for i, v in enumerate(block["text"].split("\n")))
    elif t == "frq":
        for number, value in block["stimulus"]:
            yield number, value, "frq"
        for part in block["parts"]:
            for number, value in part["prompt"]:
                yield number, value, "frq"
            for crit in part["criteria"]:
                for number, value in crit["text"]:
                    yield number, value, "frq"


def _pieces(doc: Document):
    """(line, inline_text, kind) for every visible piece of the draft."""
    for block in doc.blocks:
        t, line = block["t"], block["line"]
        if t in {"heading", "para"}:
            yield line, block["text"], t
        elif t == "list":
            stack = list(block["items"])[::-1]
            while stack:
                item = stack.pop()
                yield item["line"], item["text"], "list"
                stack.extend(item["items"][::-1])
        elif t == "table":
            for offset, row in enumerate(block["rows"]):
                for cell in row:
                    yield line + offset, cell.replace("<br>", " "), "table"
        elif t == "image":
            if block.get("caption"):
                yield block.get("caption_line", line), block["caption"], "caption"
        elif t in {"question", "stimulus", "directions", "frq"}:
            for number, value, kind in _rich_lines(block):
                if not IMAGE_LINE_RE.match(value.strip()):
                    yield number, value, kind
        elif t in {"quote", "alert"}:
            yield line, block.get("text", ""), t


def _comparison_streams(draft: Document, reference: Document):
    """Match intact paragraphs/explanations by presence, not their document order.

    Counts preserve duplicate omissions. Question stems/choices and table cells
    remain ordered so moving a choice cannot silently change an answer.
    """
    def units(doc, other):
        if doc.meta.get('type')==other.meta.get('type')=='mcq-set':
            # Compare the effective question view, expanding shared passages
            # into their explicit owners. Physical relocation is harmless;
            # losing a passage or attaching it to another question is not.
            from .assessments import mcq_stimuli
            stimuli=mcq_stimuli(doc)
            result=[];ordinal=0
            for block in doc.blocks:
                if block['t']=='stimulus':
                    continue
                if block['t']=='question':
                    ordinal+=1;owner=('assessment-question',ordinal)
                    body=stimuli[id(block)]
                    for n,value in body+block['stem']:
                        if not IMAGE_LINE_RE.match(value.strip()):result.append((n,tuple(text_tokens(value)),'assessment-text',owner))
                    for n,value in block['explanation']:
                        if not IMAGE_LINE_RE.match(value.strip()):result.append((n,tuple(text_tokens(value)),'explanation',(owner,'explanation')))
                    for choice in block['choices']:
                        value='\n'.join(v for v in choice['text'].splitlines() if not IMAGE_LINE_RE.match(v.strip()))
                        result.append((choice['line'],tuple(text_tokens(value)),'choice',owner))
                else:
                    for n,value,kind in _pieces(Document(blocks=[block])):
                        result.append((n,tuple(text_tokens(value)),kind,0))
            return result
        questions = [b for b in doc.blocks if b['t'] == 'question']
        other_questions = [b for b in other.blocks if b['t'] == 'question']
        def stem(q):
            return tuple(text_tokens(' '.join(v for _,v in q['stem'])))
        # A converter may have left an MCQ in ordinary prose. Its exact stem
        # anchors its explanation to the corresponding card, not to the whole
        # article. Duplicate/changed stems cannot establish this association.
        anchors=Counter(stem(q) for q in other_questions)
        occurrences=Counter(); owner_scopes={}
        for q in questions:
            key=stem(q); occurrences[key]+=1
            owner_scopes[id(q)]=('question',key,occurrences[key])
        pieces=list(_pieces(doc))
        authors=doc.meta.get('authors','').strip() or other.meta.get('authors','').strip()
        if pieces and pieces[0][2] in {'heading','para'} and is_author_byline(inline.plain_text(pieces[0][1],keep_math=False),authors):
            pieces=pieces[1:]
        if questions and any(b['t']=='question' for b in other.blocks):
            pieces=[(line,text,kind) for line,text,kind in pieces if not (
                kind in {'heading','para'} and re.fullmatch(
                    r'(?:Answer Key|Answers|Explanations|Solutions)(?: to (?:Practice Questions|Practice Problems))?:?',
                    inline.plain_text(text,keep_math=False).strip(),re.I))]
        result=[]; active=0
        for line,text,kind in pieces:
            tokens=tuple(text_tokens(text))
            if doc.meta.get('type')=='frq-set':
                part=next((p for q in doc.blocks if q['t']=='frq' for p in q['parts'] if p['prompt'] and p['prompt'][0][0]==line),None)
                if part and len(tokens)>=3 and tokens[0]=='(' and tokens[2]==')' and tokens[1].casefold()==part['label'].casefold():
                    tokens=tokens[3:]  # duplicate native part label, including old math-styled labels
            owner=next((q for q in questions if q['line']<=line<=q['end']),None)
            if owner is not None:
                scope=owner_scopes[id(owner)]; active=0
            else:
                if kind=='heading': active=0
                if kind=='para' and anchors[tokens]==1:
                    active=('question',tokens,1); kind='question'
                scope=active
                if active and kind in {'para','heading'} and re.fullmatch(
                        r'\\?(?:Explanation|Rationale|Reasoning):',text.strip(),re.I):
                    continue  # consumed field label; explanation text is required
            result.append((line,tokens,kind,scope))
        return result
    du, ru = units(draft,reference), units(reference,draft)
    movable = {'para', 'explanation', 'stimulus', 'directions', 'assessment-text'}
    rq=[q for q in reference.blocks if q['t']=='question']
    dq=[q for q in draft.blocks if q['t']=='question']
    splitting_written=(len(rq)!=len(dq) and rq and dq
                       and all(q['kind']=='frq' for q in rq+dq))
    def identity(tokens,kind,scope):
        if splitting_written and kind=='question':
            return ('written-stem',tokens)
        return (scope,tokens) if kind in movable else None
    common = (Counter(key for _,tokens,kind,scope in du if (key:=identity(tokens,kind,scope)) is not None)
              & Counter(key for _,tokens,kind,scope in ru if (key:=identity(tokens,kind,scope)) is not None))
    def remaining(items):
        left = common.copy()
        tokens, lines = [], []
        for line, value, kind, scope in items:
            key=identity(value,kind,scope)
            if key is not None and left[key]:
                left[key] -= 1
                continue
            tokens.extend(value)
            lines.extend([line] * len(value))
        return tokens, lines
    return remaining(du), remaining(ru)


# ---------------------------------------------------------------- alignment

_SKELETON_DROP = set("() ")


def _skeleton(tokens):
    return "".join(c for t in tokens for c in t if c not in _SKELETON_DROP)


def _quote(tokens, limit=70):
    text = " ".join(tokens)
    text = re.sub(r" ([.,;:!?)\]])", r"\1", text).replace("( ", "(")
    return text if len(text) <= limit else text[:limit] + "…"


def _chunks(lines):
    """Token index ranges [start, end) that share one draft line."""
    bounds, start = [], 0
    for i in range(1, len(lines) + 1):
        if i == len(lines) or lines[i] != lines[start]:
            bounds.append((start, i))
            start = i
    return bounds


def _opcodes(rt, rl, dt, dl):
    """Token opcodes from a line-level diff refined word by word inside changed lines.

    A flat word diff with autojunk off is quadratic when many lines change;
    lines are nearly unique, so matching them first keeps checks fast.
    """
    rc, dc = _chunks(rl), _chunks(dl)
    keys_r = [tuple(rt[a:b]) for a, b in rc]
    keys_d = [tuple(dt[a:b]) for a, b in dc]
    ops = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=keys_r, b=keys_d, autojunk=False).get_opcodes():
        a1 = rc[i1][0] if i1 < len(rc) else len(rt)
        a2 = rc[i2 - 1][1] if i2 > i1 else a1
        b1 = dc[j1][0] if j1 < len(dc) else len(dt)
        b2 = dc[j2 - 1][1] if j2 > j1 else b1
        if op == "equal":
            ops.append(("equal", a1, a2, b1, b2))
            continue
        if op == "replace" and i2 - i1 == j2 - j1:
            pairs = [(rc[i1 + k], dc[j1 + k]) for k in range(i2 - i1)]
        else:
            pairs = [((a1, a2), (b1, b2))]
        for (x0, x9), (y0, y9) in pairs:
            inner = difflib.SequenceMatcher(a=rt[x0:x9], b=dt[y0:y9], autojunk=False).get_opcodes()
            ops.extend((o, x0 + x1, x0 + x2, y0 + y1, y0 + y2) for o, x1, x2, y1, y2 in inner)
    return ops


def _changed_prose_prefix(source: str, draft: str) -> set[str]:
    """Compare aligned prose before math, independently of damaged TeX.

    A shared opening anchors the paragraphs. We do not infer prose from the
    contents of a malformed formula or require its tokens to match.
    """
    prefixes = [re.split(r'\$|\\', text, maxsplit=1)[0] for text in (source, draft)]
    if any('{' in text or '}' in text for text in prefixes):
        return set()
    before, after = [text_tokens(text) for text in prefixes]
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    matches = matcher.get_matching_blocks()
    if not matches or matches[0].a or matches[0].b or matches[0].size < 3:
        return set()
    return {token for op, a, z, b, y in matcher.get_opcodes() if op != 'equal'
            for token in before[a:z] + after[b:y] if token.isalpha()}


def align(draft: Document, reference: Document, source_math_error_lines=()) -> list[Finding]:
    """Compare the draft's visible text with the source-derived reference."""
    (dt, dl), (rt, rl) = _comparison_streams(draft, reference)
    removed_headings = {" ".join(text_tokens(b["text"])) for b in reference.blocks
                        if b["t"] == "heading" and TOPIC_HEADING_RE.match(inline.plain_text(b["text"], keep_math=False))}
    findings: list[Finding] = []
    source_pieces = list(_pieces(reference))
    source_math = {n: text for n, text, _ in source_pieces if '$' in text or '\\' in text}
    draft_pieces = {n: text for n, text, _ in _pieces(draft)}
    source_contexts = dict(source_math)
    for i, (n, text, _) in enumerate(source_pieces):
        if any(end is None for _, end, _ in iter_math_spans(text)):
            for _, following, _ in source_pieces[i + 1:]:
                if '$@' in following or '$ @' in following:
                    break
                source_contexts[n] += ' ' + following
                if '$' in following:
                    break
    broken_math = set(source_math_error_lines) | {f.line for f in latex_findings(reference)
        if f.kind == 'must_fix' or 'missing bracket' in f.message}
    for n, text in source_math.items():
        # A reference derived from damaged source math is not authoritative TeX.
        for _, _, tex in iter_math_spans(text):
            if tex.count('{') != tex.count('}'):
                broken_math.add(n)
    if reference.meta.get('authors', '').strip() and _norm(str(draft.meta.get('authors',''))) != _norm(str(reference.meta['authors'])):
        findings.append(Finding('must_fix', draft.meta_lines.get('authors',1), 'The supplied source author differs from authors:. Preserve the explicit byline.',code='SOURCE_AUTHOR_CHANGE'))
    rq = [b for b in reference.blocks if b['t'] == 'question']
    dq = [b for b in draft.blocks if b['t'] == 'question']
    for index, (r, d) in enumerate(zip(rq, dq), 1):
        if len(r.get('choices', [])) == len(d.get('choices', [])):
            expected = [c['correct'] for c in r.get('choices', [])]
            if any(expected) and expected != [c['correct'] for c in d.get('choices', [])]:
                findings.append(Finding('must_fix', d['line'], f'Question {index}: the marked answer differs from the supplied source key.',code='SOURCE_ANSWER_CHANGE'))
    hunks, current = [], None
    for op, a1, a2, b1, b2 in _opcodes(rt, rl, dt, dl):
        if op == "equal":
            if current is not None and a2 - a1 > 2:
                hunks.append(current)
                current = None
            continue
        current = [a1, a2, b1, b2] if current is None else [current[0], a2, current[2], b2]
    if current is not None:
        hunks.append(current)
    for a1, a2, b1, b2 in hunks:
        ref, got = rt[a1:a2], dt[b1:b2]
        if _skeleton(ref) == _skeleton(got):
            continue
        if not got and " ".join(ref) in removed_headings:
            continue
        # An opening line that is now the page's title is shown there, not lost.
        if not got and a1 == 0 and ref == text_tokens(str(draft.meta.get("title", ""))):
            continue
        line = dl[b1] if b1 < len(dl) else (dl[-1] if dl else 1)
        source_line = rl[a1] if a1 < len(rl) else (rl[-1] if rl else 1)
        source_lines = set(rl[a1:a2]) or {source_line}
        draft_lines = set(dl[b1:b2]) or {line}
        broken_hunk = bool(source_lines & broken_math)
        format_tokens = {'$', '@', '\\', 'left', 'right', 'displaystyle', '"', "'", '.', ',', '{', '}', '[', ']'}
        source_values=set().union(*(_numeric_values(source_contexts.get(n, '')) for n in source_lines))
        draft_values=set().union(*(_numeric_values(draft_pieces.get(n, '')) for n in draft_lines))
        numbers_changed = source_values != draft_values
        syntax_only = set(ref + got) <= {'$', '@', '\\', '"', "'", '.', ','}
        damaged_format = broken_hunk and set(ref + got) <= format_tokens
        decimal_change = bool(set(ref + got) & {'.', ','}) and (
            (a1 > 0 and a2 < len(rt) and rt[a1 - 1].isdigit() and rt[a2].isdigit())
            or (b1 > 0 and b2 < len(dt) and dt[b1 - 1].isdigit() and dt[b2].isdigit()))
        if (syntax_only and not decimal_change) or (not numbers_changed and damaged_format):
            # Syntax checks inspect the final draft. Never demand restoring a
            # source delimiter or a missing backslash as a fidelity correction.
            continue
        internal = {'groupstart', 'groupend', 'fraction', 'radical', 'rootindex'}
        ref_value = ''.join(t for t in ref if t not in {'groupstart','groupend'})
        got_value = ''.join(t for t in got if t not in {'groupstart','groupend'})
        code = None
        scalar = r'[+-]?\d+(?:\.\d+)?'
        if re.fullmatch(scalar, ref_value) and re.fullmatch(scalar, got_value):
            if Decimal(ref_value) == Decimal(got_value):
                continue
            code = 'SOURCE_VALUE_CHANGE'
        elif (re.search(r'\d',ref_value) and re.search(r'\d',got_value)
              and re.sub(r'\d+(?:\.\d+)?','#',ref_value)==re.sub(r'\d+(?:\.\d+)?','#',got_value)
              and re.findall(r'\d+(?:\.\d+)?',ref_value)!=re.findall(r'\d+(?:\.\d+)?',got_value)):
            # Coefficients such as 500e are one lexical token. A changed
            # coefficient is still a confirmed value change, even in raw TeX.
            code='SOURCE_VALUE_CHANGE'
        elif ref_value in {'+','-','<','>','≤','≥'} and got_value in {'+','-','<','>','≤','≥'} and ref_value != got_value:
            code = 'SOURCE_OPERATOR_CHANGE'
        elif not got and 'fraction' in ref and len(ref)>5:
            code = 'SOURCE_CONTENT_MISSING'
        # Broken source TeX cannot establish a confirmed formula mismatch.
        # Keep changes to ordinary prose and numeric values actionable.
        source_text = source_math.get(source_line, '')
        prose = re.split(r'\$|\\',source_text,maxsplit=1)[0]
        if '{' in prose:prose=''
        prose_words = {t for t in TOKEN_RE.findall(_norm(prose)) if t.isalpha() and len(t) > 1}
        prefix_changes = _changed_prose_prefix(source_text, draft_pieces.get(line, ''))
        prose_changed = bool((prose_words | prefix_changes) & set(ref + got))
        if not code and any(re.search(r'[A-Za-z]{2,}', t) for t in ref + got) and (
                source_line not in source_math or bool(prefix_changes & set(ref + got))
                or (source_text.lstrip().split('$',1)[-1].startswith('@') and prose_changed)):
            code = 'SOURCE_PROSE_CHANGE'
        if not code and source_line in source_math and not broken_hunk and not prose_changed:
            code = 'SOURCE_MATH_CHANGE'
        numeric_hunk = any(t.isdigit() for t in ref + got)
        uncertain_math = broken_hunk and not prose_changed and not code and (not numbers_changed or not numeric_hunk)
        words_changed = any(re.search(r"[A-Za-z]{2,}", t) for t in ref + got)
        if not got:
            message = f'Source text is missing here: "{_quote(ref)}". Restore it exactly as in the source.'
        elif not ref:
            message = f'This text is not in the source: "{_quote(got)}". Remove it unless the user asked for it.'
        else:
            message = f'Source says "{_quote(ref)}" but the draft says "{_quote(got)}". Copy the source wording.'
        if not words_changed:
            message = message.replace("Copy the source wording.", "Check the math against the source.")
        scope = hashlib.sha256(json.dumps([ref,got,rl[a1] if a1<len(rl) else None],ensure_ascii=False).encode()).hexdigest()
        if uncertain_math:
            message = 'The source contains malformed math here, so exact formula comparison is inconclusive. Compare the repaired expression with the original source; preserve its values and meaning.'
        elif broken_hunk and numbers_changed and not prose_changed:
            message = 'Numerical values differ from the malformed source math here. Check against the original source and disclose source errors rather than silently changing them.'
        elif set(ref + got) & internal:
            message = 'The mathematical expression differs from the source. Check its values, operators and grouping against the original expression.'
        if broken_hunk and not prose_changed:
            scope = hashlib.sha256(json.dumps([source_contexts.get(source_line), draft_pieces.get(line)], ensure_ascii=False).encode()).hexdigest()
        findings.append(Finding("optional" if uncertain_math else "must_fix", line, message, scope, code))
    return list({(f.kind, f.line, f.message, f.scope, f.code): f for f in findings}.values())


# ---------------------------------------------------------------- guideline checks

CHEM_RE = re.compile(r"(?<![\w$\\])((?:[A-Z][a-z]?\d*){1,5})([+-]?)(?![\w:])")


def _is_chem(token: str, charge: str) -> bool:
    parts = re.findall(r"([A-Z][a-z]?)(\d*)", token)
    if "".join(a + n for a, n in parts) != token or any(a not in ELEMENTS for a, _ in parts):
        return False
    digits = [int(n) for _, n in parts if n]
    if len(parts) == 1:
        return bool(digits) and digits[0] >= 2
    return bool(digits) or bool(charge)


def _text_outside_math(text: str) -> str:
    visible = inline.plain_text(text, keep_math=True)
    return MATH_SPAN_RE.sub(" ", visible)


def _link_texts(text: str) -> str:
    return " ".join(inline.plain_text(m.group(1), keep_math=False) for m in re.finditer(r"\[([^\]]*)\]\(https?://[^)]+\)", text))


def style_findings(doc: Document) -> list[Finding]:
    findings: list[Finding] = []
    # An article that goes through several topics uses their numbers as its sections.
    numbered = {m[1] for _, text, kind in _pieces(doc) if kind == "heading" for m in [re.search(r"(\d+\.\d+)", inline.plain_text(text, keep_math=False))] if m}
    for line, text, kind in _pieces(doc):
        if kind == "heading":
            if "$@" in text:
                findings.append(Finding("must_fix", line, "Headings cannot contain LaTeX. Write the symbols as plain Unicode text in the heading."))
            if len(numbered) < 3 and TOPIC_HEADING_RE.match(inline.plain_text(text, keep_math=False)):
                findings.append(Finding("must_fix", line, "Do not use the topic number or title as a section header. Delete this heading line."))
            continue
        prose=prose_regions(text)
        # Question references are labels, including both ends of a range.
        prose=re.sub(r'\b(?:Questions?|Problems?|Figures?|Tables?|Parts?)\s+(?:\$@)?\d+(?:\$)?(?:\s*(?:[-–—]|to|and|,)\s*(?:\$@)?\d+(?:\$)?)+', ' ',prose,flags=re.I)
        outside = _norm(_text_outside_math(CURRENCY.sub('', prose)))
        links = _norm(_link_texts(text))
        bad = sorted({c for c in outside if c in PROSE_MATH_CHARS})
        if bad:
            findings.append(Finding("must_fix", line, f"Math symbol {' '.join(bad)} is outside math. Put the expression in $@...$ using LaTeX commands."))
        if re.search(r'(?:lim|sin|cos|tan)\s*[(ₓₜ]|[₀-₉²³]', outside):
            findings.append(Finding('must_fix',line,'Source-style mathematical notation remains outside KaTeX. Convert the complete expression using the source.'))
        for m in re.finditer(r"(?<![\w.,\\])(\d+(?:\.\d+)?)(?![\w])", outside):
            if m.group(1) in links:
                continue
            before = outside[:m.start()].split()
            prev = before[-1].strip("(").lower() if before else ""
            if prev in NUMBER_EXEMPT_BEFORE or kind == "caption" and prev in {"figure", "fig.", "image"}:
                continue
            if kind == "explanation" and re.match(r"^[A-Z]\d", outside[max(0, m.start() - 1):m.end()]):
                continue
            findings.append(Finding("must_fix", line, f'The number {m.group(1)} is outside math. Write it as $@{m.group(1)}$.'))
        for m in CHEM_RE.finditer(outside):
            if _is_chem(m.group(1), m.group(2)):
                findings.append(Finding("must_fix", line, f"Chemical formula {m.group(0)} is plain text. Write it as $@\\ce{{{m.group(0)}}}$."))
        if kind == "caption" and re.search(r"(?<!\()https?://", text) and not re.search(r"\]\(https?://", text):
            findings.append(Finding("must_fix", line, 'Image citations use a link with the text "Image Source": caption: [Image Source](url).'))
    return findings


SINGLE_DOLLAR_RE = re.compile(r"(?<![\\$])\$(?=[^\s\d$@])([^$\n]*?[^\s$\\])\$(?!\d)")
STRAY_DOLLAR_RE = re.compile(r"(?<!\\)\$(?!\d)")
_ARG_MASK_RE = re.compile(r"\\(?:text|textbf|textit|textrm|mathrm|ce|pu|unit|operatorname)\s*\{[^{}]*\}")
SPACED_COMMAND_RE = re.compile(r"\\ +(ce|frac|dfrac|tfrac|text|textbf|mathrm|sqrt|left|right|unit|qty|times|cdot|infty|circ)\b")
BARE_SIZE_RE = re.compile(r"(?<![\\A-Za-z])(left|right)\s*(?=[\[\]()|.]|\\[{}])")
LONG_SUBSCRIPT_RE = re.compile(r"(?<![\\A-Za-z])([A-Za-z])_([A-Za-z]{2,})")
INTERVAL_RE = re.compile(r"[\[(][^\[\]()]*,[^\[\]()]*[\])]")
FORMULA_MARK = "\ue000"
PROSE_RELATION_RE = re.compile(r"(?<![\w\\])([A-Za-z]|\d+(?:\.\d+)?)\s*([=<>])\s*(?=[\w+\-−(\ue000])")
UNCLOSED = "never closed"
LEAK_MESSAGES = ("is outside math", "is plain text", "math written as plain text", "Single letter", "stray $")
LONE_VARIABLE_RE = re.compile(r"(?<![\w.'’\-/(])([b-hj-z])(?![\w.'’\-/)])")
GOOGLE_LINK_RE = re.compile(r"\[([^\]]*)\]\(https://(?:docs|drive)\.google\.com/[^)]*\)")
IMAGE_CREDIT_RE = re.compile(r"^(?:image|figure|graph|diagram|photo|picture|graphic)\s+(?:created|made|drawn|designed|by|source|courtesy|credit)", re.I)


def _short(tex: str, size: int = 40) -> str:
    return tex if len(tex) <= size else tex[:size - 3] + "..."


def _masked(tex: str) -> str:
    for _ in range(2):
        tex = _ARG_MASK_RE.sub(" ", tex)
    return tex


def formula_findings(tex: str, line: int) -> list[Finding]:
    """Typos KaTeX either rejects with an unclear message or silently renders wrong."""
    findings = []
    findings += [Finding('must_fix',line,m) for m in array_problems(tex)]
    if re.search(r'(?<![\\A-Za-z])ce\{',tex):
        findings.append(Finding('must_fix',line,'Chemistry ce{...} is missing its backslash. Use \\ce{...}.'))
    if re.search(r'(?<!\\)@$', tex):
        findings.append(Finding('must_fix', line, f'In $@{_short(tex)}$, remove the trailing @ before $.'))
    if re.search(r'</?(?:br|b|i|u|sup|sub|p|span|div|img|table)\b[^>]*>|&(?:[a-z]+|#\d+);',tex,re.I):
        findings.append(Finding('must_fix',line,'HTML or an escaped entity remains inside a formula; convert its formatting to TeX.'))
    for m in SPACED_COMMAND_RE.finditer(tex):
        findings.append(Finding("must_fix", line, f"In $@{_short(tex)}$, \"\\ {m.group(1)}\" has a space after the backslash. Write \\{m.group(1)}."))
    for m in re.finditer(r"\\(ce|frac|dfrac|tfrac|text|textbf|mathrm|unit|qty|sqrt)\s+\{", tex):
        findings.append(Finding("must_fix", line, f"In $@{_short(tex)}$, \\{m.group(1)} has a space before its opening brace."))
    if re.search(r"\\ce\{[^}]+\}\s*\\(?:to|rightarrow|longrightarrow)\s*\\ce\{", tex):
        findings.append(Finding("optional", line, "Put the whole reaction inside one \\ce{... -> ...} (or <=>), not an arrow between two \\ce{} blocks."))
    masked = _masked(tex)
    names = sorted(set(re.findall(r'(?<![\\A-Za-z])(?:pi|theta|alpha|beta|gamma|delta|lambda|sigma|omega)(?![A-Za-z])',masked)))
    if names:
        findings.append(Finding('optional',line,
            f'Unescaped math name(s) {", ".join(names)} render as separate variables. Check whether the source means a named symbol and use its command only when confirmed.',code='MATH_NAME_REVIEW'))
    for m in BARE_SIZE_RE.finditer(masked):
        findings.append(Finding("must_fix", line, f"In $@{_short(tex)}$, \"{m.group(1)}\" is missing its backslash. Write \\{m.group(1)}."))
    plain = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg)\b|\\[\[\]{}]|\\sqrt\[[^\]]*\]", " ", masked)
    if plain.count("[") != plain.count("]") and not INTERVAL_RE.search(plain):
        findings.append(Finding("optional", line, f"$@{_short(tex)}$ has {plain.count('[')} \"[\" but {plain.count(']')} \"]\". Check the source for a missing bracket."))
    for m in LONG_SUBSCRIPT_RE.finditer(masked):
        findings.append(Finding("optional", line, f"In $@{_short(tex)}$, {m.group(0)} lowers only \"{m.group(2)[0]}\". If the whole word is the subscript, write {m.group(1)}_\\text{{{m.group(2)}}}."))
    if "\\rightleftarrows" in tex:
        findings.append(Finding("optional", line, "Use \\rightleftharpoons for equilibrium arrows (or <=> inside \\ce{})."))
    return findings


def without_leaks(findings: list[Finding]) -> list[Finding]:
    """On a line with an unclosed formula, keep only that message; the rest is text leaking out of it."""
    unclosed = {f.line for f in findings if UNCLOSED in f.message}
    return [f for f in findings if f.line not in unclosed or UNCLOSED in f.message or not any(m in f.message for m in LEAK_MESSAGES)]


def latex_findings(doc: Document) -> list[Finding]:
    findings: list[Finding] = []
    previous = None
    for block in doc.blocks:
        if block["t"] == "para" and IMAGE_CREDIT_RE.match(inline.plain_text(block["text"], keep_math=False).strip()) \
                and (previous is None or previous["t"] != "image"):
            findings.append(Finding("ask_user", block["line"], "This looks like an image credit, but there is no image here. Check the source for a missing image; do not invent one."))
        previous = block
    for line, text, kind in _pieces(doc):
        remaining = residual(text)
        if '$' in remaining:
            findings.append(Finding('must_fix',line,'A dollar sign remains outside a valid math span or clear currency amount. Check the delimiters.'))
        if re.search(r'(?<![\\A-Za-z])ce\{', remaining):
            findings.append(Finding('must_fix', line, 'Chemistry ce{...} is missing its backslash and is outside $@...$. Use $@\\ce{...}$.'))
        if re.search(r'\\[A-Za-z]{2,}\b', remaining):
            findings.append(Finding('must_fix',line,'Raw LaTeX remains outside a math span; put the complete expression inside $@...$.'))
        if kind != "heading" and re.search(r'(?<![\\$])\$@[^$\n]+\$(?=[A-Za-z]{3,})', text):
            findings.append(Finding('optional', line, 'A word immediately follows a formula without a space. Check spacing around $@...$.'))
        if kind == "heading":
            continue
        for m in GOOGLE_LINK_RE.finditer(text):
            findings.append(Finding("ask_user", line, f"The link \"{m.group(1)}\" points to a Google Doc or Drive file. Ask the user what it should link to on FiveHive, or whether to remove it."))
        closed = []
        for start, end, tex in iter_math_spans(text):
            if end is None:
                findings.append(Finding("must_fix", line + text.count("\n", 0, start), f"The formula starting \"{_short('$@' + tex, 30)}\" is never closed. End it with $ on the same line."))
            else:
                closed.append((start, end))
                findings += formula_findings(tex, line + text.count("\n", 0, start))
        # Slice against the original offsets before masking protected text.
        rest = text
        for start, end in reversed(closed):
            rest = rest[:start] + " " + rest[end:]
        rest = CURRENCY.sub('', prose_regions(rest))
        for m in SINGLE_DOLLAR_RE.finditer(rest):
            findings.append(Finding("must_fix", line, f"${m.group(1)}$ uses a single $. Write it as $@{m.group(1)}$."))
        rest = SINGLE_DOLLAR_RE.sub(" ", rest)
        if STRAY_DOLLAR_RE.search(rest):
            findings.append(Finding("must_fix", line, "There is a stray $ on this line. A formula here is opened or closed incorrectly (for example $ @ or a missing $)."))
        marked = text
        for start, end in reversed(closed):
            marked = marked[:start] + FORMULA_MARK + marked[end:]
        outside = _norm(inline.plain_text(prose_regions(SINGLE_DOLLAR_RE.sub(FORMULA_MARK, marked)), keep_math=False))
        for m in PROSE_RELATION_RE.finditer(outside):
            findings.append(Finding("must_fix", line, f"\"{m.group(0).strip()}\" is math written as plain text. Put the whole expression in $@...$."))
        letters = sorted({m.group(1) for m in LONE_VARIABLE_RE.finditer(outside)})
        if letters:
            findings.append(Finding("optional", line, f"Single letter {', '.join(letters)} is outside math. If it is a variable, write it as $@{letters[0]}$."))
    return findings


def question_findings(doc: Document) -> list[Finding]:
    findings: list[Finding] = []
    number = 0
    for block in doc.blocks:
        if block["t"] != "question":
            continue
        number += 1
        line, kind = block["line"], block["kind"]
        label = f"Question {number}"
        if not any(v.strip() for _, v in block["stem"]):
            findings.append(Finding("must_fix", line, f"{label} has no question text."))
        if kind in {"mcq", "multi"}:
            choices = block["choices"]
            correct = [i for i, c in enumerate(choices) if c["correct"]]
            if len(choices) < 2:
                findings.append(Finding("must_fix", line, f"{label} needs at least two answer choices written as - [ ] / - [x] lines."))
            if kind == "mcq" and len(correct) != 1:
                findings.append(Finding("must_fix", line, f"{label} must mark exactly one correct choice with - [x] (found {len(correct)})."))
            if kind == "multi" and not correct:
                findings.append(Finding("must_fix", line, f"{label} must mark its correct choices with - [x]."))
            for choice in choices:
                if re.match(r"^\(?[A-Ea-e][).]\s", choice["text"]):
                    findings.append(Finding("optional", choice["line"], "Remove the letter prefix from this choice; letters are added automatically."))
            explanation = "\n".join(v for _, v in block["explanation"])
            if not explanation.strip():
                findings.append(Finding("ask_user", line, f"{label} has no explanation. Copy it from the source under an explanation: line. If the source has none, tell the user; do not write one."))
            else:
                labels = re.findall(r"(?m)^\(?([A-Z])(?:\)|\.)?\s+is (in)?correct\.", explanation)
                if labels:
                    letters = [l for l, _ in labels]
                    expected = [chr(65 + i) for i in range(len(choices))]
                    if sorted(set(letters)) != expected:
                        findings.append(Finding("optional", line, f"{label} explanation labels cover {', '.join(letters)}; the source may supply only a combined rationale. Preserve every supplied explanation, without inventing missing verdicts."))
                    for letter, negative in labels:
                        index = ord(letter) - 65
                        if index < len(choices) and choices[index]["correct"] == bool(negative):
                            findings.append(Finding("must_fix", line, f'{label}: the explanation says "{letter} is {"in" if negative else ""}correct." but the answer key disagrees. Check the source key.'))
    return findings


def image_findings(doc: Document, expected_images: list[int]) -> list[Finding]:
    findings: list[Finding] = []
    seen: list[tuple[int, int]] = []
    for block in doc.blocks:
        if block["t"] == "image":
            seen.append((block["n"], block["line"]))
        else:
            for number, value, _ in _rich_lines(block):
                m = IMAGE_LINE_RE.match(value.strip())
                if m:
                    seen.append((int(m.group(1)), number))
    numbers = [n for n, _ in seen]
    for n in expected_images:
        if n not in numbers:
            findings.append(Finding("must_fix", 1, f"Source image {n} is missing. Put an [image {n}] line where it appears in the source."))
    for n, line in seen:
        if n not in expected_images:
            findings.append(Finding("must_fix", line, f"[image {n}] does not exist in the source (images are 1-{max(expected_images) if expected_images else 0})."))
        elif doc.meta.get('type') not in {'mcq-set','frq-set'} and numbers.count(n) > 1 and line != next(l for k, l in seen if k == n):
            findings.append(Finding("must_fix", line, f"[image {n}] is used more than once."))
    # A solution moved to its question takes its pictures along, so only those between paragraphs have an order to keep.
    seen = [(b["n"], b["line"]) for b in doc.blocks if b["t"] == "image"]
    ordered = [n for n, _ in seen if n in expected_images]
    if doc.meta.get('type') not in {'mcq-set','frq-set'} and ordered != sorted(ordered):
        first = next(line for (n, line), nxt in zip(seen, seen[1:]) if nxt[0] < n)
        findings.append(Finding("must_fix", first, "Images are out of source order. Keep [image N] lines in increasing order."))
    return findings


def subheading_findings(doc: Document) -> list[Finding]:
    """Short standalone lines followed by prose usually title the next section."""
    candidates, fragments = [], []
    blocks = doc.blocks

    def math_only(block):
        return block["t"] == "para" and block["text"].lstrip().startswith("$@") and "\\begin{" not in block["text"]

    for index, block in enumerate(blocks[:-1]):
        if block["t"] != "para":
            continue
        nxt = blocks[index + 1]
        prev = blocks[index - 1] if index else None
        plain = inline.plain_text(block["text"], keep_math=False).strip()
        before = blocks[index - 2] if index >= 2 else None
        intro = before is not None and before["t"] == "para" and inline.plain_text(before["text"], keep_math=False).rstrip()[-1:] in ".!?:"
        if not math_only(block) and ((math_only(nxt) and plain[-1:] not in ".!?:")
                                     or (prev is not None and math_only(prev) and plain[:1].islower() and not intro)):
            fragments.append(block["line"])
            continue
        if "\n" in block["text"] or "$@" in block["text"] or block["text"].lstrip()[:1] in "*_=":
            continue
        words = plain.split()
        if not 1 <= len(words) <= 12 or plain[-1:] in ".,;:!" or not plain[:1].isupper() or re.match(r"^(written|authored|by)\b", plain, re.I):
            continue
        if nxt["t"] == "heading" or (prev is not None and math_only(prev)):
            continue
        candidates.append(block["line"])
    findings = []
    if fragments:
        shown = ", ".join(str(n) for n in fragments[:12])
        findings.append(Finding("optional", fragments[0], f"Lines {shown} are sentence pieces split around equations. Join each sentence and its inline equations into one paragraph without changing words."))
    if candidates:
        shown = ", ".join(str(n) for n in candidates[:12])
        findings.append(Finding("optional", candidates[0], f"Lines {shown} are short standalone lines. If a line titles the text after it, make it a ## heading."))
    return findings


def front_matter_findings(doc: Document) -> list[Finding]:
    findings = []
    if not doc.meta.get("title", "").strip():
        findings.append(Finding("must_fix", 1, "Front matter needs a title: line."))
    if not doc.meta.get('authors','').strip():
        findings.append(Finding('ask_user',1,'The source author is missing from authors:. Copy an explicit byline if supplied; do not infer a name from a heading.'))
        first_heading = next((b for b in doc.blocks if b["t"] == "heading"), None)
        if first_heading:
            htext = inline.plain_text(first_heading["text"], keep_math=False).strip()
            if htext and len(htext.split()) == 1 and re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", htext) and htext.lower() not in {"introduction", "overview", "summary", "practice", "answers", "solutions"}:
                findings.append(Finding('ask_user', first_heading["line"], f'Heading "{htext}" looks like an isolated author handle. Confirm with the user whether to move it to authors: or keep it as a heading.'))
    return findings


def lint(text: str, reference_text: str | None = None, expected_images: list[int] | None = None, *, source_math_error_lines=()) -> list[Finding]:
    doc = parse_document(text)
    findings = [Finding(p.kind if p.kind in {"must_fix", "ask_user", "optional"} else "must_fix", p.line, p.message) for p in doc.problems]
    findings += front_matter_findings(doc)
    findings += style_findings(doc)
    findings += latex_findings(doc)
    findings += question_findings(doc)
    findings += subheading_findings(doc)
    practice=False
    terminal_question=False
    trailing=[]
    for block in doc.blocks:
        if block['t']=='question' and practice:
            terminal_question=True
        elif terminal_question and block['t'] not in {'question','delimiter'}:
            trailing.append(block['line'])
        def list_text(items):
            return ' '.join(x.get('text','')+' '+list_text(x.get('items',[])) for x in items)
        raw=block.get('text','') or (list_text(block.get('items',[])) if block['t']=='list' else '')
        plain=inline.plain_text(raw,keep_math=False).strip('*_: ')
        if block['t']=='para' and re.fullmatch(r'(?:\*\*|__|\*)[^\n]+(?:\*\*|__|\*)',raw.strip()) and 1<=len(plain.split())<=10 and plain[-1:] not in '.!?':
            findings.append(Finding('optional',block['line'],'This fully emphasized standalone line may be a section heading. Use the source hierarchy to choose its heading level.'))
        # Only an explicit section label establishes a practice section.
        # "Let's do a practice problem" in explanatory prose does not.
        if block['t']=='heading':
            practice = bool(PRACTICE_HEADING_RE.fullmatch(plain))
        if practice and block['t'] in {'para','list'} and (re.search(r'\b(?:Which|Explain|Determine|Find|Convert|Justify|Identify)\b',plain) or '?' in plain):
            findings.append(Finding('must_fix',block['line'],'Practice content remains in ordinary article text. Compare its stems, choices, parts and supplied answers with the source and create question cards.'))
        if without_editor_controls(raw) != raw:
            findings.append(Finding('must_fix',block['line'],'Editor controls remain in the article. Remove only the recognized control text; preserve surrounding source content.'))
        if block['t']=='image' and not block.get('alt','').strip():
            findings.append(Finding('optional',block['line'],'The source image has no descriptive alt text. Reuse a source description if available; do not invent one.'))
    if trailing:
        findings.append(Finding('must_fix',trailing[0],
            f'Article content remains after a practice question card (lines {trailing[0]}–{trailing[-1]}). Attach supplied answers to their questions and preserve any independent sections; review this section once rather than each paragraph.'))
    if expected_images is not None:
        findings += image_findings(doc, expected_images)
    if reference_text is not None:
        findings += align(doc, parse_document(reference_text), source_math_error_lines)
    findings = without_leaks(findings)
    seen, unique = set(), []
    for f in sorted(findings, key=lambda f: ({"must_fix": 0, "ask_user": 1, "optional": 2}[f.kind], f.line)):
        key = (f.kind, f.line, f.message)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def report(findings: list[Finding], fixes: list[str] | None = None, header: str = "Draft check") -> str:
    must = [f for f in findings if f.kind == "must_fix"]
    warnings = [f for f in findings if f.kind == 'source_warning']
    ask = [f for f in findings if f.kind == "ask_user"]
    optional = [f for f in findings if f.kind == "optional"]
    if not must and not ask and not warnings:
        lines = [f"{header}: no problems found."]
    else:
        lines = [f"{header}: {len(must)} to fix" + (f", {len(warnings)} source-comparison warnings" if warnings else '') + (f", {len(ask)} to ask the user" if ask else "") + "."]
    sections = [("Fix these (line numbers refer to the draft file):", must),
                ('WARNING — source-comparison differences (non-blocking; review and disclose):',warnings),
                ("Ask the user (do not guess):", ask), ("Worth a look:", optional)]
    body: list[str] = []
    for title, items in sections:
        if items:
            body.append(title)
            grouped = {}
            for f in items:
                grouped.setdefault(f.message, []).append(f.line)
            body += [f"- {'Line' if len(set(ns)) == 1 else 'Lines'} {', '.join(map(str, sorted(set(ns))))}: {message}" for message, ns in grouped.items()]
    if fixes:
        body.append("Fixed automatically: " + "; ".join(fixes) + ".")
    text = "\n".join(lines)
    for entry in body:
        text += "\n" + entry
    return text
