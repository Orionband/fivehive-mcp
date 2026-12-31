"""Formatting-only fixes applied inside every $@...$ span.

Fixes never change wording or add/remove lines, so draft line numbers stay
valid. Each fix is counted by name for the report.
"""

from __future__ import annotations

import re
from .syntax import normalize_math

from .mathconv import GREEK, SUBSCRIPTS, SUPERSCRIPTS, SYMBOLS, UNITS, chem_latex

UNIT_VALUES = set(UNITS.values()) | {"s", "m", "K", "N", "W", "V", "A", "Pa", "ms", "min", "h"}
SPACED_UNITS = sorted((UNIT_VALUES | {"M", "torr", "mmHg"}) - {r"\mu m", r"^{\circ}C"}, key=len, reverse=True)

FIX_NAMES = {
    "syntax": "Unambiguous math delimiters and command syntax repaired",
    "author-body": "Duplicate leading author byline removed from the body; author metadata retained",
    "space-before-math": "Space added between a word and the math right after it",
    "unicode": "Unicode symbols inside math changed to LaTeX commands",
    "mathrm-ce": "\\mathrm{formula} changed to \\ce{}",
    "mathrm-text": "\\mathrm{word} changed to \\text{} (or \\unit{} for units)",
    "dfrac": "\\frac changed to \\dfrac",
    "displaystyle": "\\displaystyle added before limits, integrals and sums",
    "left-right": "\\left/\\right added to paired delimiters",
    "thousands": "Thousands separators added (10{,}000)",
    "relations": "Relation commands normalized to guideline notation outside protected arguments",
    "units": "Units after a number changed to \\unit{}",
    "dollar-space": "$ @ changed to $@",
    "sign-into-math": "A + or - sign just before a formula moved inside it",
}

MATH_SPAN_RE = re.compile(r"(?<!\\)\$@([^$]+)\$")


def iter_math_spans(text: str):
    """Complete $@...$ spans. A `$` that opens the next `$@` does not close the previous one."""
    i = 0
    while True:
        start = text.find("$@", i)
        if start < 0:
            return
        if start and text[start - 1] == "\\":
            i = start + 2
            continue
        close = text.find("$", start + 2)
        if close < 0:
            yield start, None, text[start + 2:]
            return
        if text[close:close + 2] == "$@":
            yield start, None, text[start + 2:close]
            i = close
            continue
        yield start, close + 1, text[start + 2:close]
        i = close + 1
SKIP_ARG_COMMANDS = {r"\text", r"\textbf", r"\textit", r"\textrm", r"\ce", r"\unit", r"\operatorname", r"\begin", r"\end",
                     r"\mathrm", r"\textcolor", r"\color", r"\href", r"\pu"}
BIG_OPERATORS = {r"\lim", r"\int", r"\sum", r"\iint", r"\iiint", r"\oint", r"\prod", r"\limsup", r"\liminf"}
SIZE_PREFIXES = {r"\left", r"\right", r"\big", r"\Big", r"\bigg", r"\Bigg", r"\bigl", r"\bigr", r"\Bigl", r"\Bigr", r"\middle"}
OPEN = {"(": ")", "[": "]", r"\{": r"\}", r"\langle": r"\rangle", r"\lvert": r"\rvert"}
CLOSE = {v: k for k, v in OPEN.items()}

_TOKEN_RE = re.compile(r"\\[A-Za-z]+|\\.|\s+|.", re.S)


def tokenize(tex: str) -> list[str]:
    return _TOKEN_RE.findall(tex)


def _unicode(tex: str) -> tuple[str, int]:
    out, count, i = [], 0, 0
    while i < len(tex):
        ch = tex[i]
        if ch in SUPERSCRIPTS:
            j = i
            while j < len(tex) and tex[j] in SUPERSCRIPTS:
                j += 1
            out.append("^{" + "".join(SUPERSCRIPTS[c] for c in tex[i:j]) + "}")
            count += 1
            i = j
            continue
        if ch in SUBSCRIPTS:
            j = i
            while j < len(tex) and tex[j] in SUBSCRIPTS:
                j += 1
            out.append("_{" + "".join(SUBSCRIPTS[c] for c in tex[i:j]) + "}")
            count += 1
            i = j
            continue
        nxt = tex[i + 1] if i + 1 < len(tex) else ""
        if ch in GREEK:
            out.append(GREEK[ch] + (" " if nxt.isalpha() else ""))
            count += 1
        elif ch in SYMBOLS and ch not in "%#&…":
            value = SYMBOLS[ch]
            out.append(value + (" " if value[-1].isalpha() and nxt.isalpha() else ""))
            count += 1
        elif ch == "√":
            radicand, end = _radicand(tex, i + 1)
            out.append(r"\sqrt" + radicand)
            count += 1
            i = end
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out), count


def _radicand(tex: str, start: int) -> tuple[str, int]:
    """Braced radicand after a √ at tex[start-1], and the index just past it."""
    i = start
    while i < len(tex) and tex[i] == " ":
        i += 1
    if i < len(tex) and tex[i] in "{[":
        return "", i
    if i < len(tex) and tex[i] == "(":
        depth, j = 0, i
        while j < len(tex):
            depth += {"(": 1, ")": -1}.get(tex[j], 0)
            if depth == 0:
                return "{" + tex[i + 1:j] + "}", j + 1
            j += 1
        return "", i
    m = re.match(r"\d+(?:\.\d+)?|\\[A-Za-z]+|[A-Za-z]", tex[i:])
    if m:
        return "{" + m.group(0) + "}", i + m.end()
    return " ", i


def _group_end(tokens: list[str], start: int) -> int:
    """tokens[start] == '{'; return index of the matching '}' (or len)."""
    depth = 0
    for k in range(start, len(tokens)):
        if tokens[k] == "{":
            depth += 1
        elif tokens[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return len(tokens)


ARG_PLAN = {
    # command: list of argument roles; True = skip (text-like), False = math
    r"\text": [True], r"\textbf": [True], r"\textit": [True], r"\textrm": [True], r"\ce": [True], r"\pu": [True],
    r"\unit": [True], r"\operatorname": [True], r"\mathrm": [True], r"\end": [True], r"\color": [True],
    r"\textcolor": [True, False], r"\href": [True, True], r"\qty": [False, True], r"\rule": [True, True],
}


def _mask_bracket(tokens, j, mask) -> int:
    """Mask an optional [...] argument starting at j; return the index after it."""
    if j < len(tokens) and tokens[j] == "[":
        while j < len(tokens) and tokens[j] != "]":
            mask[j] = True
            j += 1
        if j < len(tokens):
            mask[j] = True
        return j + 1
    return j


def _skip_mask(tokens: list[str]) -> list[bool]:
    """True for tokens inside arguments that are text, chemistry, units or environment specs."""
    mask = [False] * len(tokens)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        plan = ARG_PLAN.get(tok)
        if tok == r"\begin":
            j = i + 1
            env = ""
            if j < len(tokens) and tokens[j] == "{":
                end = _group_end(tokens, j)
                env = "".join(tokens[j + 1:end])
                for k in range(j, min(end + 1, len(tokens))):
                    mask[k] = True
                j = end + 1
                if env in {"array", "tabular"} and j < len(tokens) and tokens[j] == "{":
                    end = _group_end(tokens, j)
                    for k in range(j, min(end + 1, len(tokens))):
                        mask[k] = True
                    j = end + 1
            i = j
            continue
        if plan:
            j = _mask_bracket(tokens, i + 1, mask)
            for skip in plan:
                while j < len(tokens) and tokens[j].isspace():
                    j += 1
                if j >= len(tokens) or tokens[j] != "{":
                    break
                end = _group_end(tokens, j)
                if skip:
                    for k in range(j, min(end + 1, len(tokens))):
                        mask[k] = True
                    j = end + 1
                else:
                    break
            i = max(i + 1, j if plan[0] else i + 1)
            continue
        if tok in (r"\sqrt", r"\\"):
            _mask_bracket(tokens, i + 1, mask)
        i += 1
    return mask


def _prev_sig(tokens, i):
    k = i - 1
    while k >= 0 and tokens[k].isspace():
        k -= 1
    return tokens[k] if k >= 0 else ""


def _left_right(tex: str) -> tuple[str, int]:
    tokens = tokenize(tex)
    mask = _skip_mask(tokens)
    depth = 0
    stack: list[tuple[int, str, int]] = []
    pairs: list[tuple[int, int]] = []
    for i, tok in enumerate(tokens):
        if mask[i]:
            continue
        if tok == "{":
            depth += 1
            continue
        if tok == "}":
            stack = [s for s in stack if s[2] < depth]
            depth = max(0, depth - 1)
            continue
        if tok in {"&", r"\\"}:
            stack = [s for s in stack if s[2] < depth]
            continue
        if _prev_sig(tokens, i) in SIZE_PREFIXES:
            continue
        if tok in ("|", r"\|"):
            if stack and stack[-1][1] == tok and stack[-1][2] == depth:
                pairs.append((stack.pop()[0], i))
            else:
                stack.append((i, tok, depth))
            continue
        if tok in OPEN:
            stack.append((i, tok, depth))
            continue
        if tok in CLOSE:
            if stack and stack[-1][1] == CLOSE[tok] and stack[-1][2] == depth:
                pairs.append((stack.pop()[0], i))
            elif stack and stack[-1][1] in "([" and tok in ")]" and stack[-1][2] == depth and "," in tokens[stack[-1][0]:i]:
                pairs.append((stack.pop()[0], i))       # a half-open interval
            else:
                # mismatched: drop openers at this depth
                stack = [s for s in stack if s[2] < depth]
    if not pairs:
        return tex, 0
    insert = {}
    for a, b in pairs:
        insert[a] = r"\left"
        insert[b] = r"\right"
    out = []
    for i, tok in enumerate(tokens):
        if i in insert:
            out.append(insert[i])
        out.append(tok)
    return "".join(out), len(pairs)


def _frac_and_display(tex: str) -> tuple[str, int, int]:
    tokens = tokenize(tex)
    mask = _skip_mask(tokens)
    out: list[str] = []
    frac = display = 0
    group_kinds: list[str] = []      # 'script' | 'normal'
    display_at: list[bool] = [False]
    pending_script = False
    for i, tok in enumerate(tokens):
        if mask[i]:
            out.append(tok)
            continue
        if tok in ("^", "_"):
            pending_script = True
            out.append(tok)
            continue
        if tok == "{":
            group_kinds.append("script" if pending_script else "normal")
            display_at.append(display_at[-1])
            pending_script = False
            out.append(tok)
            continue
        if not tok.isspace():
            was_script = pending_script
            pending_script = False
        else:
            out.append(tok)
            continue
        if tok == "}":
            if group_kinds:
                group_kinds.pop()
            if len(display_at) > 1:
                display_at.pop()
            out.append(tok)
            continue
        if tok == r"\displaystyle":
            display_at[-1] = True
            out.append(tok)
            continue
        in_script = "script" in group_kinds or was_script
        if tok == r"\frac" and not in_script:
            out.append(r"\dfrac")
            frac += 1
            continue
        if tok in BIG_OPERATORS and not in_script and not display_at[-1]:
            out.append(r"\displaystyle")
            display += 1
            display_at[-1] = True
        out.append(tok)
    return "".join(out), frac, display


def _mathrm(tex: str) -> tuple[str, int, int]:
    ce = text = 0

    def sub(m):
        nonlocal ce, text
        inner = m.group(1)
        candidate = re.sub(r"[_{}]", "", inner)
        charge = ""
        cm = re.match(r"^(.*?)\^(\d*[+\-])$", candidate)
        if cm:
            candidate, charge = cm.group(1), cm.group(2)
        latex = chem_latex(candidate, charge) if re.fullmatch(r"(?:[A-Z][a-z]?\d*)+", candidate) else None
        if latex and (re.search(r"\d", candidate) or charge):
            ce += 1
            return latex
        text += 1
        if inner.strip() in UNIT_VALUES:
            return r"\unit{" + inner.strip() + "}"
        return r"\text{" + inner + "}"
    tex = re.sub(r"\\mathrm\{([^{}]*)\}", sub, tex)
    return tex, ce, text


_UNIT_ALT = "|".join(re.escape(u) for u in SPACED_UNITS)
_SPACED_UNIT_RE = re.compile(r"(?:(?<=[\d}])|(?<=[\dA-Za-z}] )|(?<=\b[A-Za-z]))\s*\\[,;\ ]\s*(?:\\(?:text|mathrm)\{(" + _UNIT_ALT + r")\}|(" + _UNIT_ALT + r")(?![A-Za-z{]))")
_PLAIN_UNIT_RE = re.compile(r'(?<=[\d}])[ \t]+('+'|'.join(re.escape(u) for u in SPACED_UNITS if len(u)>1)+r')(?![A-Za-z{])')


def _units(tex: str) -> tuple[str, int]:
    tex,count=_SPACED_UNIT_RE.subn(lambda m: r"\unit{" + (m.group(1) or m.group(2)) + "}", tex)
    tokens=tokenize(tex);mask=_skip_mask(tokens);out=[];run=[]
    def flush():
        nonlocal count
        fixed,n=_PLAIN_UNIT_RE.subn(lambda m:r'\unit{'+m[1]+'}', ''.join(run))
        out.append(fixed);count+=n;run.clear()
    for token,skip in zip(tokens,mask):
        if skip:
            flush();out.append(token)
        else:run.append(token)
    flush()
    return ''.join(out),count


def _thousands(tex: str) -> tuple[str, int]:
    tokens = tokenize(tex)
    mask = _skip_mask(tokens)
    count = 0
    out = []
    i = 0
    while i < len(tokens):
        if not mask[i] and tokens[i].isdigit():
            j = i
            while j < len(tokens) and tokens[j].isdigit() and not mask[j]:
                j += 1
            run = "".join(tokens[i:j])
            prev = tokens[i - 1] if i > 0 else ""
            if len(run) >= 5 and prev not in {".", ","}:
                groups = []
                while len(run) > 3:
                    groups.insert(0, run[-3:])
                    run = run[:-3]
                groups.insert(0, run)
                out.append("{,}".join(groups))
                count += 1
            else:
                out.append(run)
            i = j
            continue
        out.append(tokens[i])
        i += 1
    return "".join(out), count


def _relations(tex: str) -> tuple[str, int]:
    aliases = {r"\le": r"\leq", r"\ge": r"\geq", r"\ne": r"\neq",
               r"\rightleftarrows": r"\rightleftharpoons"}
    tokens = tokenize(tex)
    mask = _skip_mask(tokens)
    count = sum(not skip and token in aliases for token, skip in zip(tokens, mask))
    return ''.join(aliases.get(token, token) if not skip else token
                   for token, skip in zip(tokens, mask)), count


# Names that mean nothing as a row of letters. Two-letter ones may be two variables, so they need the spaces of an operator.
_NAMES = "alpha|beta|gamma|delta|epsilon|theta|lambda|sigma|omega|leq|geq|neq|approx|equiv|infty|cdot|times|implies"
_BARE_COMMAND = re.compile(rf"(?<![\\A-Za-z])(?:({_NAMES})(?![A-Za-z])|(?<=[\s|)\]}}])(lt|gt|le|ge|ne)(?=\s*[-\d(\\]|\s+[a-zA-Z](?![a-zA-Z]))|(?<=[\w)}}] )(to)(?= [-\d(\\]| [a-zA-Z](?![a-zA-Z])))")
_SLASHED = re.compile(rf"(^\s*|[({{=,]\s*)/\\?({_NAMES})(?![A-Za-z])")


def _bare_commands(tex: str) -> tuple[str, int]:
    tex, slashed = _SLASHED.subn(lambda m: m[1] + "\\" + m[2], tex)
    tex, bare = _BARE_COMMAND.subn(lambda m: "\\" + (m[1] or m[2] or m[3]), tex)
    return tex, slashed + bare


def _outside_text(tex: str, change) -> tuple[str, int]:
    """Apply a change to the parts of a formula that are math."""
    tokens = tokenize(tex)
    out, count, run = [], 0, []
    for tok, skip in [*zip(tokens, _skip_mask(tokens)), ("", True)]:
        if not skip:
            run.append(tok)
            continue
        if run:
            fixed, n = change("".join(run))
            out.append(fixed)
            count, run = count + n, []
        out.append(tok)
    return "".join(out), count


def _unicode_outside_text(tex: str) -> tuple[str, int]:
    tokens = tokenize(tex)
    mask = _skip_mask(tokens)
    out, count, run = [], 0, []
    for tok, skip in zip(tokens, mask):
        if skip:
            if run:
                fixed, n = _unicode("".join(run))
                out.append(fixed)
                count += n
                run = []
            out.append(tok)
        else:
            run.append(tok)
    if run:
        fixed, n = _unicode("".join(run))
        out.append(fixed)
        count += n
    return "".join(out), count


# "meters/min": after a unit and a slash, min and sec are minutes and seconds, not functions.
_RATE = re.compile(r"(?<=\d)(?:\\[ ,;])?\s*\\text\{\s*([a-z]+)\s*\}\s*/\s*\\(min|sec)(?![A-Za-z])(?!\s*(?:\\left)?[(_^])")


_DEGREES = re.compile(r"(?<=[\d}])\s*\^\s*(?:\{\s*\\circ\s*\}|\\circ)\s*([CF])(?![A-Za-z'_^(])")


def fix_math(tex: str) -> tuple[str, dict]:
    counts: dict[str, int] = {}
    tex, counts["degrees"] = _DEGREES.subn(lambda m: r"^{\circ}\text{" + m[1] + "}", tex)
    tex, counts["rates"] = _RATE.subn(lambda m: r"\text{ " + m[1] + "/" + m[2] + "}", tex)
    tex, n = _unicode_outside_text(tex)
    counts["unicode"] = n
    tex, n = _outside_text(tex, _bare_commands)
    counts["commands"] = n
    tex, n = _units(tex)
    counts["units"] = n
    tex, ce, text = _mathrm(tex)
    counts["mathrm-ce"], counts["mathrm-text"] = ce, text
    tex, n = _relations(tex)
    counts["relations"] = n
    tex, frac, display = _frac_and_display(tex)
    counts["dfrac"], counts["displaystyle"] = frac, display
    tex, n = _left_right(tex)
    counts["left-right"] = n
    tex, n = _thousands(tex)
    counts["thousands"] = n
    return tex, {k: v for k, v in counts.items() if v}


def _code_ranges(text: str) -> list[tuple[int, int]]:
    ranges = []
    for m in re.finditer(r"^```.*?^```", text, re.M | re.S):
        ranges.append((m.start(), m.end()))
    return ranges


def _autofix_leaf(text: str) -> tuple[str, dict]:
    """Apply math fixes to every $@...$ span in FHM text. Line count is preserved."""
    totals: dict[str, int] = {}
    from .parse import parse_document
    from .inline import plain_text
    from .source_layout import is_author_byline
    doc=parse_document(text) if text.startswith('---\n') and 'authors:' in text.split('---',2)[1] else None
    if doc and doc.blocks:
        first=doc.blocks[0]
        if first['t'] in {'heading','para'} and is_author_byline(plain_text(first['text'],keep_math=False),doc.meta.get('authors','')):
            lines=text.splitlines(keepends=True)
            for index in range(first['line']-1,first['end']):
                lines[index]='\n' if lines[index].endswith('\n') else ''
            text=''.join(lines)
            totals['author-body']=1
    dollar_spaces = len(re.findall(r'(?<!\\)\$[ \t]+@(?=\S)',text))
    normalized = normalize_math(text)
    if normalized != text:
        totals['syntax'] = 1
        if dollar_spaces: totals['dollar-space'] = dollar_spaces
        text = normalized
    code = _code_ranges(text)

    def outside_code(fix: str, pattern: str, replacement: str, source: str) -> str:
        def apply(m):
            if any(a <= m.start() < b for a, b in code):
                return m.group(0)
            totals[fix] = totals.get(fix, 0) + 1
            return m.expand(replacement)
        return re.sub(pattern, apply, source, flags=re.M)

    text = outside_code("dollar-space", r"(?<!\\)\$[ \t]+@(?=\S)", "$@", text)
    code = _code_ranges(text)
    text = outside_code("sign-into-math", r"(?:(?<=[\s(])|^)([+\-\u2212])\$@", r"$@\1", text)
    code = _code_ranges(text)

    def sub(m):
        if any(a <= m.start() < b for a, b in code):
            return m.group(0)
        fixed, counts = fix_math(m.group(1))
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
        space = ""
        if m.start() and re.match(r"[A-Za-z]", m.string[m.start() - 1]) and not fixed.startswith(("^", "_")):
            space = " "
            totals["space-before-math"] = totals.get("space-before-math", 0) + 1
        return space + "$@" + fixed + "$"
    fixed = MATH_SPAN_RE.sub(sub, text)
    assert fixed.count("\n") == text.count("\n")
    return fixed, totals


def describe(totals: dict) -> list[str]:
    return [f"{FIX_NAMES[k]}: {v}" for k, v in sorted(totals.items(), key=lambda kv: -kv[1]) if k in FIX_NAMES]


def autofix_text(text: str) -> tuple[str, dict]:
    """Repair rich-text leaves, never assessment markers or adjacent fields."""
    from .parse import _math_open, _split_cells
    if not text.startswith('---\n') and '\n' not in text:
        return _autofix_leaf(text)
    totals={};out=[];lines=text.splitlines(keepends=True);i=0;code=False
    def fix(value):
        fixed,counts=_autofix_leaf(value)
        for k,n in counts.items():totals[k]=totals.get(k,0)+n
        return fixed
    if text.startswith('---\n'):
        from .parse import parse_document
        from .inline import plain_text
        from .source_layout import is_author_byline
        doc=parse_document(text)
        if doc.blocks and doc.blocks[0]['t'] in {'heading','para'}:
            b=doc.blocks[0]
            if is_author_byline(plain_text(b['text'],keep_math=False),doc.meta.get('authors','')):
                for n in range(b['line']-1,b['end']):lines[n]='\n' if lines[n].endswith('\n') else ''
                totals['author-body']=1
        end=next((n for n in range(1,len(lines)) if lines[n].strip()=='---'),0)
        out.extend(lines[:end+1]);i=end+1
    barrier=re.compile(r'^(?:\s*- \[[ xX]\]|\[image \d+\]|:::|(?:topic|content|explanation|stem|stimulus|directions):|part [A-Z]:|criterion\s*\()')
    while i<len(lines):
        line=lines[i];raw=line.rstrip('\r\n');newline=line[len(raw):]
        if raw.startswith('```'):code=not code;out.append(line);i+=1;continue
        if code or re.fullmatch(r'\s*(?::::.*|\[image \d+\]|(?:topic|content|explanation|stem|stimulus|directions):.*)',raw):
            out.append(line);i+=1;continue
        prefix=re.match(r'^(\s*(?:- \[[ xX]\]|[-*]|\d+[.)]|part [A-Z]:|criterion\s*\([^)]*\):)\s+)',raw,re.I)
        lead=prefix[0] if prefix else '';body=raw[len(lead):]
        if body.startswith('|') and body.endswith('|'):
            if re.fullmatch(r'[| :\-]+',body):out.append(line)
            else:out.append(lead+'| '+' | '.join(fix(c) for c in _split_cells(body))+' |'+newline)
            i+=1;continue
        # A multiline formula is one leaf only within its own field. Never
        # search past the next choice, image or block for a closing delimiter.
        j=i+1
        while _math_open(body) and j<len(lines) and not barrier.match(lines[j]):
            body+=newline+lines[j].rstrip('\r\n');newline='\n' if lines[j].endswith('\n') else '';j+=1
        out.append(lead+fix(body)+newline);i=j
    return ''.join(out),totals
