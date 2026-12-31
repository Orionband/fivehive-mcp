"""Shared boundaries for source repair and residual-text checks.

Protected regions are preserved byte for byte; recover.py decides where math is.
"""
import re

from .recover import canonical, clean_math, recover, split_formula, suspicious

PROTECTED = re.compile(r'```[^\n]*\n[\s\S]*?```|`[^`\n]+`|\[[^\]\n]*\]\([^\n]*?\)|(?:https?://|www\.)[^\s<>]+|(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\)[^\s<>]+')
CURRENCY = re.compile(r'(?<![\w$\\])\$(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?(?![\w$]|[.,]\d|[+*/^_=<>])(?=$|\s|[;:!?)]|[.,](?:\s|$))')
SPAN = re.compile(r'(?<!\\)\$@([^$\n]+)\$')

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

def opaque_ranges(text):
    """Code, links and paths: never read as math."""
    math_ranges = [(m.start(), m.end()) for m in re.finditer(r'\$[ \t]*@[^$\n]+\$|\$\$[^$\n]+\$\$|\\begin\{[^\n]*?\\end\{\w+\}', text)]
    # "[equation]" is what an export leaves where it lost a formula. It is never part of the one beside it.
    return [(m.start(), m.end()) for m in re.finditer(r'\\?\[equation\\?\]', text)] + [(m.start(), m.end()) for m in PROTECTED.finditer(text)
            if not any(a <= m.start() < b for a, b in math_ranges)
            # `$@x$` is a formula somebody marked as code, not code.
            and not re.fullmatch(r'`\$@[^`$]*\$`', m[0])]


def recovered(text, draft=False):
    """[("text", prose) | ("math", LaTeX)] for one paragraph. In a draft, \\[ is an escaped bracket, not a delimiter."""
    text = canonical(text)
    if not suspicious(text):
        return [('text', text)] if text else []
    return [(k, _array_layout(v) if k == 'math' else v) for k, v in
            recover(text, opaque_ranges(text) + ([(m.start(), m.end()) for m in re.finditer(r'\\[\[\]]', text)] if draft else []))]


def normalize_math(text):
    """Rewrite every paragraph with its math recovered and correctly delimited."""
    out = []
    # A formula may run over several lines; a paragraph break ends it unless it was cut in two there.
    for index, part in enumerate(re.split(r'(```[\s\S]*?```|\$@[^$\n]*\n(?:[^$\n]+\n)*[^$\n]*\$)', text)):
        if part.startswith('```'):
            out.append(part)
        elif index % 2:
            lead = canonical(part)
            out.append('$@' + _array_layout(_keep_lines(lead[2:-1])) + '$')
        else:
            lines = part.split('\n')
            i = 0
            while i < len(lines):
                line = lines[i]
                following = next((k for k in range(i + 1, len(lines)) if lines[k].strip()), None)
                if following and following - i > 1 and split_formula(canonical(line), canonical(lines[following])):
                    line += lines[following]
                    del lines[i + 1:following + 1]
                if re.match(r'#{1,3} ', line):
                    line = heading_text(line)
                elif suspicious(line):
                    mark = _line_mark(line)
                    line = mark + ''.join('$@' + v + '$' if k == 'math' else v for k, v in recovered(line[len(mark):], draft=True))
                lines[i] = line
                i += 1
            out.append('\n'.join(lines))
    return ''.join(out)


def heading_text(line):
    """Headings cannot hold LaTeX, so their math is written in plain Unicode."""
    if not suspicious(line):
        return line
    return ''.join(unicode_math(v) if k == 'math' else v for k, v in recovered(line))


def unicode_math(tex):
    """LaTeX as plain Unicode text, by reading its tokens rather than rewriting them."""
    from .mathconv import GREEK, SUBSCRIPTS, SUPERSCRIPTS, SYMBOLS
    symbols = {v.strip().lstrip('\\'): k for k, v in [*SYMBOLS.items(), *GREEK.items()] if v.startswith('\\') and v.strip('\\ ').isalpha()}
    symbols |= {'rightarrow': '→', 'longrightarrow': '→', 'implies': '⇒', 'circ': '°', 'degree': '°', 'prime': '′', 'ge': '≥', 'le': '≤', 'lt': '<', 'gt': '>', 'neq': '≠', 'leq': '≤', 'geq': '≥', 'infin': '∞', 'rarr': '→', 'ne': '≠', 'rightleftarrows': '⇌',
                'quad': '  ', 'qquad': '  ', 'epsilon': 'ε', 'mathdollar': '$', 'dots': '…', 'cdots': '…', 'lbrace': '{', 'rbrace': '}'}
    hidden = {'left', 'right', 'displaystyle', 'limits', 'big', 'Big', 'bigg', 'Bigg', 'hline'}
    letters = {'Z': 'ℤ', 'R': 'ℝ', 'N': 'ℕ', 'Q': 'ℚ', 'C': 'ℂ'}
    small = {'^': {v: k for k, v in SUPERSCRIPTS.items()}, '_': {v: k for k, v in SUBSCRIPTS.items()}}
    tokens = [t if t.isspace() or not re.match(r'\\[A-Za-z]', t) else t.strip() for t in re.findall(r'\\[A-Za-z]+\s*|\\.|\s+|.', tex, re.S)]
    at = 0

    def argument():
        nonlocal at
        while at < len(tokens) and tokens[at].isspace():
            at += 1
        if at < len(tokens) and tokens[at] == '{':
            at += 1
            return sequence()
        return item() if at < len(tokens) else ''

    def grouped(value):
        return value if re.fullmatch(r'\w*|[^\w\s]|√?\([^()]*\)', value) else f'({value})'

    def item():
        nonlocal at
        token = tokens[at]
        at += 1
        if token in '^_':
            value = argument().replace('−', '-')
            table = small[token]
            return ''.join(table[c] for c in value) if value and all(c in table for c in value) else '°' if value == '°' else token + grouped(value)
        if token == '{':
            return sequence()
        if token.isspace():
            return ' '
        name = token[1:]
        if token[0] != '\\' or not name:
            return token
        if not name.isalpha():
            return name if name in '{}%$&#_|' else ' '
        if name in {'frac', 'dfrac', 'tfrac'}:
            top = argument()
            return grouped(top) + '/' + grouped(argument())
        if name == 'sqrt':
            return '√(' + argument() + ')'
        if name == 'qty':
            return argument() + ' ' + argument()
        if name == 'unit':
            return ' ' + argument()
        if name == 'vec':
            return argument() + '\u20d7'
        if name == 'mathbb':
            value = argument()
            return letters.get(value, value)
        if name in {'text', 'textbf', 'textit', 'mathrm', 'mathbf', 'boldsymbol', 'ce', 'operatorname'}:
            return argument()
        return '' if name in hidden else symbols[name] if name in symbols else f' {name} '

    def sequence():
        nonlocal at
        out = []
        while at < len(tokens):
            if tokens[at] == '}':
                at += 1
                break
            out.append(item())
        return ''.join(out)
    result = []
    while at < len(tokens):
        result.append(sequence())
    return re.sub(r'(?<=[(\[]) | (?=[()\[\]^_⁻⁰¹²³⁴-⁹₀-₉])', '', re.sub(r' {2,}', ' ', ''.join(result))).strip()


def _line_mark(line):
    """The backslash that keeps a draft line such as "\\Part A: ..." from being read as structure."""
    from .parse import unescape_line
    plain = unescape_line(line)
    return line[:len(line) - len(plain) + len(plain) - len(plain.lstrip())] if plain != line else ''


def _keep_lines(tex):
    return '\n'.join(clean_math(line) if r'\begin' not in tex else line for line in tex.split('\n'))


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
