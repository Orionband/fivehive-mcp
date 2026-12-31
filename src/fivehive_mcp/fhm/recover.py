"""Find the math in a damaged paragraph by least-cost parsing.

A paragraph is a sequence of words and possible delimiters. Every word is
cheap in prose or cheap in math, every delimiter is cheap when used for its
purpose, and ignoring or inventing a delimiter costs something. The cheapest
reading of the whole paragraph (Viterbi over two states) decides where math
starts and ends, so one stray dollar sign cannot spoil its neighbours and no
rule has to anticipate a particular kind of damage.

Only notation is repaired here. A formula whose braces do not balance is left
as it is: where the missing brace belongs is a question of meaning, and the
checker hands it to the author.
"""
from __future__ import annotations

import html
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files

INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad"))
# Letters of other alphabets that are drawn like Latin ones.
LOOKALIKES = str.maketrans("АВЕКМНОРСТХаеорсухіјѕԁΑΒΕΖΗΙΚΜΝΟΡΤΥΧο", "ABEKMHOPCTXaeopcyxijsdABEZHIKMNOPTYXo")
FUNCTIONS = set("sin cos tan sec csc cot arcsin arccos arctan sinh cosh tanh ln log exp lim max min det dx dy dt dr du dv DNE".split())
BARE_COMMAND = re.compile(r"(?<![\\A-Za-z])(?=(?:ce|[dt]?frac|sqrt|text|unit|qty|begin|end|boxed|mathrm|mathbf|overline|underline)\{)")
TEXT_ARG = re.compile(r"\\(?:text\w*|ce|pu|unit|mathrm|mathbf|mathit|mathbb|operatorname|begin|end|qty)\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}(?:\s*\{[^{}]*\})?")
UNIT_WORDS = set("mol atm nm mm cm km kg mg mL kJ kPa Hz mV min Pa".split())
COMMAND = re.compile(r"\\[A-Za-z]+")
WEBSITE_MACROS = {"unit", "qty", "Integer", "Natural", "Real", "mathdollar", "ce", "pu"}
COMMON = set("""alpha beta gamma delta Delta theta lambda mu pi rho sigma Sigma tau phi omega Omega psi Psi epsilon varepsilon
frac dfrac tfrac sqrt text textbf textit mathrm mathbf mathbb boldsymbol ce unit qty left right begin end hline array
times cdot div pm mp leq geq neq approx equiv sim propto infty to rightarrow leftarrow longrightarrow Rightarrow
rightleftharpoons rightleftarrows leftrightarrow sum int lim prod partial nabla sin cos tan sec csc cot arcsin arccos arctan
ln log exp vec hat bar overline underline circ degree prime ldots cdots dots quad qquad displaystyle therefore because
cap cup in notin subset forall exists angle perp parallel langle rangle lbrace rbrace overset underset stackrel boxed""".split())

DELIMITER = re.compile(r"""
    (?P<row>\\\\(?=\s*(?:\\hline|\[\d))|\\\\\s)            # array row breaks are not delimiters
  | (?P<A>\\?\$[ \t]*@)                                   # the website's opening delimiter
  | (?P<D>\$\$) | (?P<E>\\\$) | (?P<M>\$(?=\d)) | (?P<S>\$)
  | (?P<O>\\{1,2}[(\[](?!\d+(?:pt|ex|em))) | (?P<C>\\{1,2}[)\]])
  | (?P<N>(?<![\w.@])@(?=[\\\d({+\-]|[A-Za-z](?![A-Za-z])))   # its dollar sign is lost: "@f(x)", "@2x"; a name has more letters
  | (?P<T>(?<![\w.@])@(?=[A-Za-z])|(?<=[\w})\]])@(?=\$))
  | (?P<B>`{1,3}(?:latex|math|tex)?(?![\w]))
""", re.X)
#          open  ignore-in-prose  close  ignore-in-math
USE = {"A": (0.0, 4.0, 2.0, 2.0), "D": (0.2, 2.0, 0.2, 1.5), "S": (0.5, 1.5, 0.0, 2.5), "E": (2.0, 0.0, 0.6, 1.0),
       "M": (0.8, 0.0, 0.0, 2.5),      # before a digit: money unless what follows reads as math
       "O": (0.0, 4.0, 9.0, 3.0), "C": (9.0, 4.0, 0.0, 3.0), "T": (0.8, 1.0, 2.5, 0.5), "N": (0.0, 4.0, 9.0, 0.5), "B": (9.0, 0.0, 9.0, 0.0)}
INVENT = 1.7      # start or end math where the source has no delimiter
STRAY = 0.9       # a dollar sign stuck to the front of an ordinary word: it opens nothing, so it goes
UNPAIRED = 2.4    # a dollar sign after a symbol ("x$ is"): more likely the end of a formula that lost its start
UNFINISHED = 0.8  # the paragraph ends inside math


@lru_cache
def commands() -> frozenset:
    names = (files("fivehive_mcp") / "resources" / "katex" / "commands.txt").read_text(encoding="utf-8").split()
    return frozenset(names) | COMMON | WEBSITE_MACROS


def canonical(text: str) -> str:
    """One spelling per character: no invisible characters, entities, full-width forms or lookalike letters."""
    text = stripped_environments(text)
    if text.isascii() and "&" not in text:
        return text
    if re.search(r"&#?\w{2,8};", text):
        for _ in range(2):
            text = html.unescape(text)
    text = text.translate(INVISIBLE).replace("\u00a0", " ")
    text = "".join(unicodedata.normalize("NFKC", c) if "\uff00" <= c <= "\uffef" or "\ufe50" <= c <= "\ufe6f" else c for c in text)

    foreign = re.search(r"[\u0370-\u03ff\u0400-\u04ff]{3,}", text)

    def fold(m):
        word = m[0]
        folded = word.translate(LOOKALIKES)
        if len(word) == 1 and not foreign:
            return folded if folded.isascii() else word
        # A word wholly in another alphabet is that language, not damage.
        return folded if folded != word and folded.isascii() and re.search(r"[A-Za-z\\]", word) else word
    return re.sub(r"\\?[^\W\d_]+", fold, text)


@lru_cache(4096)
def nearest_command(name: str) -> str | None:
    """The one well-known command within a single typing slip of an unknown one."""
    if name in commands():
        return name
    same_case = [c for c in COMMON if c.lower() == name.lower()]
    if len(same_case) == 1:
        return same_case[0]
    if len(name) < 3:
        return None

    def slip(a, b):
        if abs(len(a) - len(b)) > 1:
            return False
        i = 0
        while i < min(len(a), len(b)) and a[i] == b[i]:
            i += 1
        # A surplus letter is a slip only when it repeats its neighbour; any other letter may be content.
        doubled = a[i + 1:] == b[i:] and i and a[i:i + 1] == a[i - 1]
        return (len(a) == len(b) and a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or doubled
                or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]))
    found = [c for c in COMMON if len(c) > 3 and slip(name, c)]
    if set(found) <= {"frac", "dfrac", "tfrac"} and found:
        return "dfrac"      # three sizes of the same thing
    return found[0] if len(found) == 1 else None


TAKES_ARGUMENT = set("frac dfrac tfrac sqrt text textbf textit mathrm mathbf mathbb boldsymbol ce unit qty vec hat bar overline underline overset underset stackrel boxed left right begin end".split())
STOPWORDS = set("and or the is are was for from where when if then than that this which with has have between because means into not but over its given gives".split())


def _balance(tex: str) -> int:
    return len(re.findall(r"(?<!\\)\{", tex)) - len(re.findall(r"(?<!\\)\}", tex))


def balanced(tex: str) -> bool:
    depth = 0
    for m in re.finditer(r"\\.|[{}]", tex, re.S):
        depth += {"{": 1, "}": -1}.get(m[0], 0)
        if depth < 0:
            return False
    return depth == 0 and len(re.findall(r"\\left(?![a-z])", tex)) == len(re.findall(r"\\right(?![a-z])", tex))


def bracket_problem(tex: str) -> str:
    """Brackets that do not pair up. "[0, 5)" is an interval; "(2x]" is damage."""
    plain = re.sub(r"\\sqrt\[[^\]]*\]|\\\\\[[^\]]*\]", " ", TEXT_ARG.sub(" ", tex))
    stack = []
    for c in re.findall(r"[()\[\],]", plain):
        if c in "([":
            stack.append([c, False])
        elif c == ",":
            if stack:
                stack[-1][1] = True
        elif not stack:
            if c == "]":
                return "a square bracket has no partner"
        else:
            opened, comma = stack.pop()
            if opened + c not in {"()", "[]"} and not comma:
                return f"a bracket opens with {opened} but closes with {c}"
    return "a square bracket has no partner" if any(o == "[" for o, _ in stack) else ""


# "(2, \\infty)", "[0, 5)": a pair is one word. Its members hold no ordinary words.
_PAIR = re.compile(r"[(\[](?:[^()\[\]\s,$@A-Za-z\\]|\\[A-Za-z]+|(?<![A-Za-z])[a-z](?![A-Za-z]))+,\s+(?:[^()\[\]\s,$@A-Za-z\\]|\\[A-Za-z]+|(?<![A-Za-z])[a-z](?![A-Za-z]))+[)\]]")


def _words(text: str, start: int, end: int):
    """Whitespace-separated words, keeping a balanced {...} group, a pair or an environment in one piece."""
    out, i = [], start
    while i < end:
        if text[i].isspace():
            i += 1
            continue
        pair = _PAIR.match(text, i, end)
        j, depth, last = pair.end() if pair else i, 0, None
        while j < end:
            c = text[j]
            if c == "\\" and j + 1 < end:
                j += 2
                continue
            depth += (c == "{") - (c == "}")
            if c.isspace():
                if depth <= 0:
                    break
                last = last or j
            j += 1
        if depth > 0 and last:      # the group never closes: fall back to plain words
            j = last
        out.append((i, j))
        i = j
    return out


@lru_cache(8192)
def _word_cost(word: str) -> tuple[float, float]:
    """(cost as prose, cost as math)"""
    word = re.sub(r"</?\w+\s*/?>", " ", word)
    word = BARE_COMMAND.sub(r"\\", word)       # "ce{H2O" can only be a command that lost its backslash
    known = COMMAND.findall(word)
    prose = 4.0 * min(len(known), 3) + 1.5 * bool(re.search(r"[_^]\S|[{}]", word)) + 0.3 * bool(re.fullmatch(r"[=<>+*/&-]+", word))
    bare = COMMAND.sub(" ", TEXT_ARG.sub(" ", word))
    if re.fullmatch(r"[B-HJ-Zb-z][.,;:]?", word):
        prose += 0.1        # a lone letter leans towards being a variable
    math = 0.02
    for run in re.findall(r"[^\W\d_]+(?:['’][a-z]+)?", bare):
        letters = run.rstrip("'’")
        if len(letters) == 1:
            math += 0.6 if letters in "aI" and bare.strip() == letters else 0
        elif letters in FUNCTIONS or nearest_command(letters) in COMMON and "\\" in word:
            math += 0.1
        elif letters.lower() in STOPWORDS:
            math += 4
        elif len(letters) == 2:
            math += 1.6 if letters.islower() and bare.strip(".,;:()") == letters else 0.3
        else:
            math += 1.5 * bare.rstrip().endswith(letters + ":")     # "Range:" introduces what follows
            math += 0.8 if letters.isupper() or not letters.islower() and len(letters) == 3 else 2.5
    if re.search(r"[.,;:!?]$", word) and not known:
        math += 0.15
    return prose, math


def segment(text: str, opaque=()) -> tuple[list[tuple[str, int, int]], float]:
    """Split text into ("text"|"math", start, end) pieces; also return the damage cost."""
    marks = []
    for m in DELIMITER.finditer(text):
        if m.lastgroup != "row" and not any(a <= m.start() < b for a, b in opaque):
            marks.append((m.start(), m.end(), m.lastgroup))
    items, pos = [], 0
    for a, b, kind in marks + [(len(text), len(text), None)]:
        cursor = pos
        for x, y in [r for r in sorted(opaque) if pos <= r[0] and r[1] <= a] + [(a, a)]:
            items += [(s, e, "w") for s, e in _words(text, cursor, x)]
            if y > x:
                items.append((x, y, "opaque"))
            cursor = y
        if kind:
            items.append((a, b, kind))
        pos = b
    PROSE, MATH = 0, 1
    best = [(0.0, None), (INVENT, None)]
    trail = []
    for a, b, kind in items:
        p, m = best[PROSE][0], best[MATH][0]
        if kind == "opaque":
            step = [(min(p, m + INVENT), PROSE if p <= m + INVENT else MATH, "-"), (m + 9, MATH, "-")]
        elif kind == "w":
            prose, math = _word_cost(text[a:b])
            step = [min((p + prose, PROSE, "-"), (m + INVENT + prose, MATH, "-")),
                    min((m + math, MATH, "-"), (p + INVENT + math, PROSE, "-"))]
        else:
            opened, unused, closed, ignored = USE[kind]
            alone = "keep"
            if kind == "S" and text[:a].endswith("(") and text[b:].startswith(")"):
                unused, opened = 0.0, 9.0       # "($)": the currency itself
            elif kind == "S":
                word = re.match(r"[A-Za-z][A-Za-z'’-]*(?![\w\\^{(=])", text[b:])
                if word and len(word[0]) > 1 and _word_cost(word[0])[1] > 1.5:
                    unused, alone = STRAY, "strip"
                elif re.search(r"[A-Za-z0-9)}\]]$", text[:a]) and not re.match(r"[\w(\\]", text[b:]):
                    unused = UNPAIRED
            step = [min((p + unused, PROSE, alone), (m + closed, MATH, "close")),
                    min((m + ignored, MATH, "drop"), (p + opened, PROSE, "open"))]
            if kind in "AD":    # one span ends here without a mark and the next one opens
                again = (m + INVENT + opened, MATH, "reopen")
                step[1] = min(step[1], again)
        trail.append(step)
        best = [(s[0], None) for s in step]
    state = PROSE if best[PROSE][0] <= best[MATH][0] + UNFINISHED else MATH
    cost = min(best[PROSE][0], best[MATH][0] + UNFINISHED)
    states, actions = [], []
    for step in reversed(trail):
        states.append(state)
        actions.append(step[state][2])
        state = step[state][1]
    states.reverse()
    actions.reverse()
    first = state
    pieces: list[list] = []
    current = first
    begin = 0
    for (a, b, kind), after, action in zip(items, states, actions):
        if action in {"open", "close", "reopen", "strip"}:
            pieces.append(["math" if current else "text", begin, a])
            begin = b
        elif after != current:
            pieces.append(["math" if current else "text", begin, a])
            begin = a
        current = after
    pieces.append(["math" if current else "text", begin, len(text)])
    return [tuple(x) for x in pieces if x[1] < x[2]], cost


def _upright(tex: str) -> str:
    """Words and function names typed bare inside math are not products of variables."""
    masked = TEXT_ARG.sub(lambda m: "\\" * len(m[0]), tex)
    out, pos = [], 0
    for m in re.finditer(r"(?<![\\A-Za-z])[A-Za-z]{2,}(?![A-Za-z{])", masked):
        word = m[0]
        # A command's own letters are preceded by its backslash.
        if re.search(r"\\[A-Za-z]*$", masked[:m.start()]):
            continue
        before = masked[:m.start()].rstrip()
        if word in FUNCTIONS and word in COMMON:
            new = "\\" + word
        elif before.endswith(("_", "^")) and word.islower() or word == "DNE":
            new = r"\text{" + word + "}"
        elif re.search(r"\d$", before) and word in UNIT_WORDS:
            out.append(tex[pos:m.start()].rstrip())
            pos = m.end()
            out.append(r"\unit{" + word + "}")
            continue
        elif len(word) >= 3 and (word.lower() in STOPWORDS or len(word) >= 4 and word.islower()):
            left = " " if tex[m.start() - 1:m.start()].isspace() and m.start() else ""
            right = " " if tex[m.end():m.end() + 1].isspace() else ""
            new = r"\text{" + left + word + right + "}"
        else:
            continue
        out += [tex[pos:m.start()], new]
        pos = m.end()
    return "".join(out) + tex[pos:]


ENVIRONMENT = re.compile(r"(?<![\\{A-Za-z])begin\s*(array|cases|aligned|[bpv]?matrix)\b(.*?)(?<![\\{A-Za-z])end\s*\1\b", re.S)


def stripped_environments(text: str) -> str:
    """"beginarray|c|c| hline x & 2 \\\\ hline endarray": a table whose commands lost their backslashes and braces."""
    def restore(m):
        body = re.sub(r"\$@?", "", m[2])
        spec = re.match(r"\s*(\|?\s*(?:[lcr]\s*\|?\s*)+)(?=\s|hline|\\)", body) if m[1] == "array" else None
        body = body[spec.end():] if spec else body
        body = re.sub(r"\\*(?<![A-Za-z])hline\b", lambda _: r"\hline", re.sub(r"\\\\\s*\\?hline\b", lambda _: r"\\ \hline", body))
        return "$@\\begin{" + m[1] + "}" + ("{" + re.sub(r"\s", "", spec[1]) + "}" if spec else "") + " " + body.strip() + " \\end{" + m[1] + "}$"
    return ENVIRONMENT.sub(restore, text) if "begin" in text else text


# Command names that are no English word and no product of variables, wherever they stand in a formula.
_UNMISTAKABLE = "displaystyle|rightarrow|leftarrow|longrightarrow|leftrightarrow|rightleftharpoons|rightleftarrows|boldsymbol|infty|hline"
_BARE_NAME = re.compile(r"\\text\{\s*(" + _UNMISTAKABLE + r")\s*\}|(?<![\\A-Za-z])(" + _UNMISTAKABLE + r")(?![A-Za-z])")

# Operators typed by their command's name. Next to a number they cannot be variables.
_NAMED = re.compile(r"(?:(?<=\d)|(?<=\d )|(?<=[)}\]])|(?<=[=(,]))(?<!\\)(leq?|geq?|neq|pm|times|cdot|approx|lt|gt)(?=\s*-?\\?[\d(a-zA-Z{])(?![a-z]{2})")


def clean_math(tex: str) -> str:
    """Repair notation inside one formula. Values, operators and order never change."""
    tex = re.sub(r"\\?\$[ \t]*@|(?<!\\)\$|`+|(?<![A-Za-z])@|@(?=\s*$)", "", tex)
    tex = re.sub(r"(?<![\\A-Za-z])(?=(?:begin|end)\{[a-z]+\*?\})", lambda _: "\\", tex)
    tex = _BARE_NAME.sub(lambda m: "\\" + (m[1] or m[2]) + " ", tex)
    tex = re.sub(r"(?<!\\)\\(?=\d)", "", tex) if r"\begin" not in tex else tex      # a backslash that names nothing
    tex = _NAMED.sub(lambda m: "\\" + m[1] + " ", tex)
    in_table = r"\begin" in tex
    tex = re.sub(r"(\\begin\{array\}\s*)\{([^{}]*)\}", lambda m: m[1] + "{" + m[2].replace("\\|", "|") + "}", tex)
    tex = re.sub(r"<br\s*/?>", lambda m: r"\\" if in_table else " ", tex, flags=re.I)
    tex = re.sub(r"<(su[bp])>(.*?)</\1>", lambda m: ("_" if m[1].lower() == "sub" else "^") + "{" + m[2] + "}", tex, flags=re.I)
    tex = re.sub(r"(?<!\\)\\n(?![A-Za-z])", " ", tex)                       # an escaped newline
    tex = re.sub(r"([_^])\1+", r"\1", tex)
    tex = re.sub(r"(?<=[A-Za-z})])[’‘′]", "'", tex)                  # a typographic apostrophe is a prime
    tex = re.sub(r"(?<=[\d)}])\s*\*\s*(?=-?\s*[\d(\\]|[a-z]\b)", lambda _: r"\times ", tex)
    if in_table:
        # Two backslashes end a row, except directly before a command's name.
        tex = re.sub(r"(?<!\\)\\\\(?=([A-Za-z]+))", lambda m: "\\" if m[1] in COMMON and len(m[1]) > 2 or m[1] == "ce" else m[0], tex)
        tex = re.sub(r"(?<!\\)\\{4}(?!\\)", lambda _: r"\\", tex)
        tex = re.sub(r"(?<!\\)\\[ \t]+(?=\\hline)", lambda _: r"\\ ", tex)
    else:
        tex = re.sub(r"\\{2,}(?=[A-Za-z{}()\[\],;!% ])", lambda _: "\\", tex)
        tex = re.sub(r"(?<!\\)&(?=\s*=)", "", tex)

    def command(m):
        name = m[1]
        if name in commands():
            return m[0]
        # "\ceCl2}": a known command run together with its argument.
        for size in range(len(name) - 1, 1, -1):
            if name[:size] in TAKES_ARGUMENT - {"left", "right", "begin", "end"} and _balance(tex) == -1 and name[size:] != name[size - 1]:
                return "\\" + name[:size] + "{" + name[size:]
        # "\\cdotx": a symbol run together with what follows it. The letters are content, not a typing slip.
        if not tex[m.end():].lstrip().startswith("{"):
            for size in range(len(name) - 1, 1, -1):
                if name[:size] in COMMON - TAKES_ARGUMENT and name[size:] != name[size - 1]:
                    return "\\" + name[:size] + " " + name[size:]
        fixed = nearest_command(name)
        return "\\" + fixed if fixed else m[0]
    # "\\te xt{mol}": a known command broken by a space.
    tex = re.sub(r"\\([A-Za-z]{1,10})\s+([A-Za-z]{1,10})(?=\s*\{)",
                 lambda m: "\\" + m[1] + m[2] if m[1] not in commands() and m[1] + m[2] in COMMON else m[0], tex)
    tex = re.sub(r"\\([A-Za-z]+)", command, tex)
    tex = re.sub(r"(?<!\\)\\\s+(?=([A-Za-z]+)\s*\{)", lambda m: "\\" if m[1] in COMMON else m[0], tex)
    tex = re.sub(r"(\\(?:" + "|".join(["ce", "unit", "qty", "text", "frac", "dfrac", "sqrt"]) + r"))\s+(?=\{)", r"\1", tex)
    # "Lleft(x\\right)": a name run together with a bracket command that lost its backslash.
    if len(re.findall(r"\\left(?![a-z])", tex)) < len(re.findall(r"\\right(?![a-z])", tex)):
        tex = re.sub(r"(?<![\\A-Za-z])([A-Za-z]{1,2})left(?=[\[(|])", r"\1\\left", tex)
    # A command that lost its backslash, recognised by the argument or bracket that follows it.
    tex = re.sub(r"(?<![\\A-Za-z])/?(ce|frac|dfrac|sqrt|text|unit|begin|end|boxed|mathrm|mathbf|overline|underline)(?=\{)|(?<![\\A-Za-z])(left|right)(?=[\[\](|).])",
                 lambda m: "\\" + (m[1] or m[2]), tex)
    # An argument cut off at the end: \ce{H2O or M_{\text{base
    cut = re.search(r"([_^]\{)?\\(?:ce|text|unit)\{[^{}=<>]*$", tex)
    if cut and _balance(tex) == (2 if cut[1] else 1):
        tex = tex.rstrip() + "}" * _balance(tex)
    # "\\text{0.100\\unit{M}}": a unit needs math around it, and a number needs no text.
    tex = re.sub(r"\\text\{\s*([\d.,]+)\s*(\\unit\{[^{}]*\})\s*\}", r"\1\2", tex)
    outside = TEXT_ARG.sub(lambda m: " " * len(m[0]), tex)
    for m in reversed(list(re.finditer(r"(?<![\\A-Za-z])(?:pi|theta|infty)(?![A-Za-z])", outside))):
        tex = tex[:m.start()] + "\\" + tex[m.start():]
    tex = _upright(tex)
    stack = []
    for m in re.finditer(r"\\(begin|end)\s*\{([a-zA-Z*]+)\}", tex):
        if m[1] == "begin":
            stack.append(m[2])
        elif stack:
            opened = stack.pop()
            if opened != m[2]:
                tex = tex[:m.start(2)] + opened + tex[m.end(2):]
                return clean_math(tex)
    tex = tex.strip()
    for name in reversed(stack):
        tex += r"\end{" + name + "}"
    # No brace closes where a command still waits for its argument. With all braces accounted for, it slipped there from the end.
    slipped = re.search(r"\\(?:" + "|".join(sorted(TAKES_ARGUMENT - {"left", "right", "begin", "end"})) + r")(?=\s*\}\s*\{)", tex)
    if slipped and _balance(tex) == 0:
        moved = tex[:slipped.end()] + tex[slipped.end():].lstrip().removeprefix("}") + "}"
        tex = moved if balanced(moved) else tex
    # Surplus closing braces at the very end belong to nothing.
    while tex.endswith("}") and not tex.endswith(r"\}") and _balance(tex) < 0:
        tex = tex[:-1].rstrip()
    return re.sub(r"\s*\n\s*", " ", tex)


def recover(text: str, opaque=()) -> list[tuple[str, str]]:
    """[("text", raw prose) | ("math", clean LaTeX)] for one paragraph of canonical text."""
    # "$@\\$50$@" and "@\\$$30": an amount of money with delimiters heaped around its dollar sign.
    text = re.sub(r"(?:\$?@\\\$\$?@?|\\\$\$@?)(\d[\d,]*(?:\.\d+)?)(\$@|\$(?=[\s.,;]))?", lambda m: ("$@\\mathdollar " if re.match(r"\s*[*+=/^×]", text[m.end():]) else "$") + m[1], text)
    # A delimiter that landed inside a group ("{PO_4$}^{3-}") closes nothing.
    text = re.sub(r"(\{[^{}$\s]+)\$@?(?=\})", r"\1", text) if not opaque else text
    pieces, _ = segment(text, opaque)
    out: list[list[str]] = []

    def add(kind, value):
        if value and out and out[-1][0] == kind == "text":
            out[-1][1] += value
        elif value:
            out.append([kind, value])
    for index, (kind, a, b) in enumerate(pieces):
        raw = text[a:b]
        # "(\\ce{I}$)": the bracket belongs to the sentence when its partner is outside.
        if kind == "math" and raw.lstrip().startswith("(") and "," not in raw and raw.count("(") == raw.count(")") + 1 and text[b:].lstrip("$@}").startswith(")"):
            add("text", raw[:raw.index("(") + 1])
            raw = raw[raw.index("(") + 1:]
        after = ""
        if kind == "math" and raw.rstrip().endswith(")") and raw.count(")") == raw.count("(") + 1 and not re.search(r"[\[,]", raw) and "".join(v for k, v in out if k == "text").count("(") > "".join(v for k, v in out if k == "text").count(")"):
            raw, after = raw.rstrip()[:-1], ")"
        if kind == "text":
            add("text", re.sub(r"\\\$(?=\d)", "$", raw))
            continue
        tex = raw.strip()
        tail = ""
        while tex and tex[-1] in ".,;:!?" and not tex.endswith((r"\,", r"\;", r"\:", r"\!")) and not re.search(r"\d\.$", tex):
            tail = tex[-1] + tail
            tex = tex[:-1].rstrip()
        cleaned = clean_math(tex)
        if raw[:1].isspace():
            add("text", " ")
        if cleaned and not re.fullmatch(r"[\s.,;:!?`]*", cleaned):
            add("math", cleaned)
        else:
            tail = cleaned + tail
        add("text", tail + after + (" " if raw[-1:].isspace() else ""))
    if any(k == "math" for k, _ in out):
        fences = sum(v.count("```") for k, v in out if k == "text")
        for item in out:
            if item[0] == "text" and fences % 2:     # half of a code fence cannot be code
                item[1] = re.sub(r"```(?:latex|math|tex)?", "", item[1])
    # Code marks hugging a formula were wrapping it, not marking code.
    for i, (kind, value) in enumerate(out):
        if kind == "text":
            if i + 1 < len(out):
                value = re.sub(r"`{1,3}(?:latex|math|tex)?\s*$", "", value)
            if i:
                value = re.sub(r"^\s*`{1,3}", "", value) if value.lstrip().startswith("`") else value
            out[i][1] = value
    return [(k, v) for k, v in out if v]


def suspicious(text: str) -> bool:
    """Whether the paragraph holds anything a parser must decide."""
    return bool(re.search(r"\$|\\[A-Za-z(\[{]|(?<![\w.])@(?:[\\\d({-]|[A-Za-z](?![A-Za-z]))", text))


def split_formula(first: str, second: str) -> bool:
    """Whether a formula was cut in two by a paragraph break."""
    if not re.search(r"\$[ \t]*@|\$\$", first) or "$" not in second:
        return False
    pieces, cost = segment(first)
    if not pieces or pieces[-1][0] != "math" or pieces[-1][2] != len(first):
        return False
    tail = first[pieces[-1][1]:]
    last = re.search(r"\\([A-Za-z]+)$", tail.rstrip())
    if _balance(tail) <= 0 and not (last and last[1] not in commands()):
        return False
    return segment(first + second)[1] < cost + segment(second)[1]
