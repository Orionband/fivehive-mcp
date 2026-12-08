"""Shared boundaries for source repair and residual-text checks.

Protected regions are preserved byte for byte. Unresolved math is deliberately
not passed through prose conversion, which would otherwise create nested spans.
"""
import html
import re

PROTECTED = re.compile(r'```[^\n]*\n[\s\S]*?```|`[^`\n]+`|\[[^\]\n]*\]\([^\n]*?\)|(?:https?://|www\.)[^\s<>]+|(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\)[^\s<>]+')
CURRENCY = re.compile(r'(?<![\w$\\])\$(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?(?![\w$]|[.,]\d|[+*/^_=<>])(?=$|\s|[;:!?)]|[.,](?:\s|$))')
SPAN = re.compile(r'(?<!\\)\$@([^$\n]+)\$')
NORMALIZE_PROTECTED = re.compile(f'(?:{PROTECTED.pattern})|(?:{CURRENCY.pattern})')

def residual(text):
    return CURRENCY.sub('', PROTECTED.sub('', SPAN.sub('', text)))

def prose_regions(text):
    """Hide destinations/code/paths while retaining visible hyperlink labels."""
    def mask(m):
        label = re.match(r'\[([^\]\n]*)\]\(', m[0])
        # A visible label can itself be a raw URL. Keep ordinary labels for
        # linting, but don't interpret percent escapes as formulas/numbers.
        return PROTECTED.sub(' ', label[1]) if label else ' '
    return PROTECTED.sub(mask, text)


def _array_layout(tex):
    """Repair only consistent column counts and clearly escaped separators."""
    def table(m):
        spec, body = m[1], m[2]
        if r'\begin{' in body or r'\multicolumn' in body:
            return m[0]
        rows = re.split(r'\\\\', body)
        counts, escaped = [], []
        for row in rows:
            depth, cells, positions, i = 0, 1, [], 0
            while i < len(row):
                c = row[i]
                if c == '\\':
                    if not depth and row[i:i+2] == r'\&': positions.append(i)
                    i += 2; continue
                if c == '{': depth += 1
                elif c == '}': depth -= 1
                elif c == '&' and not depth: cells += 1
                i += 1
            counts.append(cells if row.strip() else 0); escaped.append(positions)
        columns = len(re.findall('[lcr]', spec))
        used = [n for n in counts if n]
        if used and len(set(used)) == 1 and used[0] > columns:
            spec += re.findall('[lcr]', spec)[-1] * (used[0]-columns)
            columns = used[0]
        for i, positions in enumerate(escaped):
            if positions and counts[i]+len(positions) == columns and all(n in (0, columns) for j,n in enumerate(counts) if j!=i):
                for pos in reversed(positions):rows[i] = rows[i][:pos]+rows[i][pos+1:]
        return r'\begin{array}{'+spec+'}'+r'\\'.join(rows)+r'\end{array}'
    return re.sub(r'\\begin\{array\}\{([lcr| ]+)\}([\s\S]*?)\\end\{array\}', table, tex)

def normalize_math(text):
    """Recover unambiguous syntax only; leave ambiguous delimiters for review."""
    def repair(s):
        def joined(x):
            command=x[1]+x[2]
            return '\\'+command if command in {'frac','dfrac','sqrt','text','mathrm','boldsymbol','ce','unit'} else x[0]
        s=re.sub(r'\\([A-Za-z]{1,10})[ \t]*\n[ \t\r\n]*([A-Za-z]{1,10})(?=\{)',joined,s)
        def single(m):
            tex = m[1]
            return '$@' + tex + '$' if re.fullmatch(r'[A-Za-z]', tex) or re.search(r'[=<>^_\\]', tex) else m[0]
        s = re.sub(r'\$[ \t\u200b-\u200d\ufeff]*[@＠]', '$@', s)
        s = re.sub(r'(\$@[A-Za-z](?:_\{?[A-Za-z0-9]+\}?)?)([.,;:!?])(?=\s|$)', r'\1$\2', s)
        s = re.sub(r'(?<![\\$])\$@([^$\n@]+)@\$(?![$@])', lambda m: '$@' + m[1] + '$', s)
        s = re.sub(r'\\\$@([^$\n]+)\\?\$', lambda m:'$@'+m[1]+'$', s)
        s = re.sub(r'(?<!\$)\$\$([^$\n]*[A-Za-z\\^_=][^$\n]*)\$\$(?!\$)',lambda m:'$@'+m[1]+'$',s)
        previous = None
        while previous != s:
            previous = s
            s = re.sub(r'\$@\$@([^$\n]+)\$\$',lambda m:'$@'+m[1]+'$',s)
        s = re.sub(r'(?:\$@){2,}', '$@', s)
        s = re.sub(r'(?<![\\$])\$(?![@$])([^$\n]{1,200})\$(?![@$])', single, s)
        def formula(m):
            t=m[1].translate(str.maketrans({'｛':'{','｝':'}','＼':'\\'}))
            t=t.replace('\\сe{', r'\ce{').replace('\\cе{', r'\ce{')
            t=re.sub(r'(?<!\\)/\\?ce(?=\{)', lambda _:r'\ce', t)
            t=re.sub(r'\\text[“"]([^”"]+)[”"]', r'\\text{\1}', t)
            depth=0; i=0
            while i<len(t):
                if t[i]=='\\':i+=2;continue
                if t[i]=='{':depth+=1
                elif t[i]=='}':depth-=1
                if depth<0:
                    if not t[i:].strip('} \t'):t=t[:i]
                    break
                i+=1
            t=re.sub(r'(?<!\\)\\n(?=\d)', ' ', t)
            t=re.sub(r'(?<!\\)\\[ \t]+(?=\\hline)', lambda _:r'\\ ', t)
            t=re.sub(r'([_^])\1(?=\{|\\text\b)', r'\1', t)
            t=re.sub(r'\\\s+([A-Za-z]+)\s*(?=\{)', r'\\\1', t)
            t=re.sub(r'\\(ce|unit|text|frac|dfrac|sqrt)\s+\{', r'\\\1{', t)
            t=re.sub(r'(?<![\\A-Za-z])(left|right)(?=[\[(|.])', lambda x:'\\'+x[1], t)
            t=re.sub(r'(?<!\\)\\\\(?=(?:dfrac|tfrac|frac|sqrt|ce|unit|qty)\b)', lambda _:'\\', t)
            t=re.sub(r'\\[A-Za-z]+(?:[\u00a0\u200b-\u200d\ufeff]+[A-Za-z]+)+',lambda x:re.sub('[\u00a0\u200b-\u200d\ufeff]','',x[0]),t)
            t=re.sub(r'\\(CE|timse|dfracc)\b',lambda x:{'CE':r'\ce','timse':r'\times','dfracc':r'\dfrac'}[x[1]],t)
            t=re.sub(r'(?<![\\A-Za-z])ce\{',r'\\ce{',t)
            t=re.sub(r'<(sub|sup)>([^<>]+)</\1>',lambda x:('_' if x[1]=='sub' else '^')+'{'+x[2]+'}',t,flags=re.I)
            t=re.sub(r'<br\s*/?>',' ',t,flags=re.I)
            t=t.replace('&middot;',r'\cdot ').replace('&#183;',r'\cdot ')
            t=html.unescape(t)
            t=re.sub(r'(\\left[([ ])pi\b',r'\1\\pi',t)
            if r'\begin{' not in t:
                t=re.sub(r'(?<!\\)&(?==)', '', t)
            stack=[]
            def environment(x):
                action, name=x[1],x[2]
                known={'array','matrix','bmatrix','pmatrix','aligned','cases'}
                if action=='begin': stack.append(name)
                elif stack:
                    expected=stack.pop()
                    if name!=expected and name in known and expected in known:
                        return r'\end{'+expected+'}'
                return x[0]
            t=re.sub(r'\\(begin|end)\{([^{}]+)\}', environment, t)
            if stack and all(name in {'array','matrix','bmatrix','pmatrix','aligned','cases'} for name in stack):
                t+=''.join(r'\end{'+name+'}' for name in reversed(stack))
            t=_array_layout(t)
            return '$@'+t+'$'
        s=SPAN.sub(formula,s)
        # Close only complete, math-only tails. Never invent missing groups or
        # swallow ordinary prose after an unfinished expression.
        def close_tail(x):
            tex=x[1]
            visible=re.sub(r'\\(?:text|ce|unit|mathrm)\{[^{}]*\}', '', tex)
            visible=re.sub(r'\\[A-Za-z]+', '', visible)
            if tex.count('{')!=tex.count('}') or re.search(r'[A-Za-z]{3,}|`', visible) or re.search(r'\\[A-Za-z]+$', tex):
                return x[0]
            return '$@'+tex+'$'
        return re.sub(r'\$@([^$\n]+)$', close_tail, s)
    out=[]; pos=0
    math_ranges = [(m.start(),m.end()) for m in re.finditer(r'\$[ \t]*[@＠][^$\n]+\$|\$\$[^$\n]+\$\$', text)]
    for m in NORMALIZE_PROTECTED.finditer(text):
        # TeX row breaks such as \\x\hline are not UNC file paths.
        if any(a <= m.start() < b for a,b in math_ranges):
            continue
        out.extend((repair(text[pos:m.start()]),m[0]));pos=m.end()
    out.append(repair(text[pos:]))
    return ''.join(out)

def array_problems(tex):
    """Validate simple array rows without splitting nested groups/environments."""
    errors=[]
    for m in re.finditer(r'\\begin\{array\}\{([^{}]+)\}',tex):
        spec=m[1];columns=len(re.findall('[lcr]',spec))
        if not columns or re.search(r'[^lcr|\s]',spec):continue
        depth=0; nested=0; cells=1; i=m.end()
        while i<len(tex):
            if tex.startswith(r'\end{array}',i) and not nested:
                if cells>columns:errors.append(f'Array row has {cells} cells but declares {columns} columns.')
                break
            env=re.match(r'\\(begin|end)\{[^}]+\}',tex[i:])
            if env:
                nested+=1 if env[1]=='begin' else -1;i+=len(env[0]);continue
            multi=re.match(r'\\multicolumn\{(\d+)\}',tex[i:])
            if multi and not depth and not nested:cells+=int(multi[1])-1
            if tex.startswith('\\\\',i):
                if not depth and not nested:
                    if cells>columns:errors.append(f'Array row has {cells} cells but declares {columns} columns.')
                    cells=1
                i+=2;continue
            ch=tex[i]
            if ch=='\\':i+=2;continue
            if ch=='{':depth+=1
            elif ch=='}':depth-=1
            elif ch=='&' and not depth and not nested:cells+=1
            i+=1
    return list(dict.fromkeys(errors))
