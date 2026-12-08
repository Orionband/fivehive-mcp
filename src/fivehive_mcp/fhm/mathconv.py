"""Rule-based conversion of source text math to $@...$ LaTeX.

The source text arrives with sub/superscript runs encoded by private-use
markers (SUP_O ... SUP_C, SUB_O ... SUB_C). ``convert_prose`` finds math in
ordinary prose and wraps it; ``formula`` converts a string already known to
be math. Rules only fire on unambiguous patterns; anything else is left as
text for the agent (and the linter flags leftover Unicode math).
"""

from __future__ import annotations

import re

from .inline import escape_text
from .syntax import PROTECTED, SPAN, residual, normalize_math

SUP_O, SUP_C, SUB_O, SUB_C = "\ue000", "\ue001", "\ue002", "\ue003"
MARK_SPACE = "\ue004"
PH = "\ue010"  # placeholder prefix; followed by one char from U+E100 upward

ELEMENTS = set("""H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr
Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re
Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu""".split())
FUNCTIONS = ("arcsin", "arccos", "arctan", "sin", "cos", "tan", "sec", "csc", "cot", "ln", "log", "det", "lim", "max", "min", "exp")
GREEK = {"α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "ε": r"\varepsilon", "θ": r"\theta", "λ": r"\lambda",
         "μ": r"\mu", "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma", "τ": r"\tau", "φ": r"\phi", "ω": r"\omega",
         "Δ": r"\Delta", "Σ": r"\Sigma", "Ω": r"\Omega", "Θ": r"\Theta", "Φ": r"\Phi", "Π": r"\Pi"}
SYMBOLS = {"−": "-", "–": "-", "±": r"\pm", "≤": r"\leq", "≥": r"\geq", "≠": r"\neq", "×": r"\times", "·": r"\cdot",
           "÷": r"\div", "∞": r"\infty", "→": r"\to", "⟨": r"\langle ", "⟩": r"\rangle", "‖": r"\|", "≈": r"\approx",
           "∝": r"\propto", "∴": r"\therefore", "⊥": r"\perp", "∥": r"\parallel", "∩": r"\cap", "∪": r"\cup",
           "°": r"^{\circ}", "′": r"^{\prime}", "…": r"\ldots", "%": r"\%", "#": r"\#", "&": r"\&",
           "↔": r"\leftrightarrow", "←": r"\leftarrow", "⇌": r"\rightleftharpoons", "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow"}
SUPERSCRIPTS = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-", "ⁿ": "n"}
SUBSCRIPTS = {"₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9", "ₓ": "x", "ᵧ": "y", "₊": "+", "₋": "-", "ₙ": "n", "ᵢ": "i"}
UNICODE_MATH = set(GREEK) | set(SUPERSCRIPTS) | set(SUBSCRIPTS) | set("±≤≥≠×·÷∞→↔←⇌⇒⇔⟨⟩‖≈∝∴⊥∥∩∪√⁄\u20d7")
UNITS = {"μm": r"\mu m", "nm": "nm", "mm": "mm", "cm": "cm", "km": "km", "kg": "kg", "mg": "mg", "mL": "mL", "kJ": "kJ",
         "kPa": "kPa", "atm": "atm", "mol": "mol", "Hz": "Hz", "°C": r"^{\circ}C", "g": "g", "L": "L", "J": "J"}
UNITS.update({'µm':r'\mu m','m':'m','s':'s','mV':'mV','V':'V','N':'N','Pa':'Pa','bar':'bar','bars':'bars'})
NUMBER_EXEMPT_BEFORE = {"unit", "topic", "question", "questions", "chapter", "section", "figure", "table", "part",
                        "page", "step", "problem", "lesson", "module", "week", "day", "grade", "ap", "frq", "mcq", "no.", "number",
                        "pages", "grades", "p.", "pp.", "fig.", "ch.", "vol.", "art."}
YEAR = r"(?:1[89]|20)\d\d"


def _exempt_number(prev_word: str) -> bool:
    word = prev_word.lower()
    return word in NUMBER_EXEMPT_BEFORE or word.rstrip(".:") in NUMBER_EXEMPT_BEFORE


class Placeholders:
    def __init__(self):
        self.values: list[str] = []

    def add(self, latex: str) -> str:
        self.values.append(latex)
        return PH + chr(0xE100 + len(self.values) - 1)

    def restore(self, text: str) -> str:
        def sub(m):
            return self.values[ord(m.group(1)) - 0xE100]
        previous = None
        while previous != text:
            previous = text
            text = re.sub(PH + "(.)", sub, text)
        return text


# ---------------------------------------------------------------- helpers

def _balanced_end(s: str, i: int) -> int:
    """Index just past the group opened at s[i] ('(' or '['), or -1."""
    pairs = {"(": ")", "[": "]", "⟨": "⟩"}
    opener = s[i]
    closer = pairs[opener]
    depth = 0
    for j in range(i, len(s)):
        if s[j] == opener:
            depth += 1
        elif s[j] == closer:
            depth -= 1
            if depth == 0:
                return j + 1
    return -1


def _balanced_start(s: str, j: int) -> int:
    """Index of the opener matching the closer at s[j-1], or -1."""
    pairs = {")": "(", "]": "["}
    closer = s[j - 1]
    opener = pairs[closer]
    depth = 0
    for i in range(j - 1, -1, -1):
        if s[i] == closer:
            depth += 1
        elif s[i] == opener:
            depth -= 1
            if depth == 0:
                return i
    return -1


def _strip_outer_parens(s: str) -> str:
    s = s.strip()
    if s.startswith("(") and _balanced_end(s, 0) == len(s):
        return s[1:-1]
    return s


def _unicode_scripts(s: str) -> str:
    out = []
    i = 0
    while i < len(s):
        if s[i] in SUPERSCRIPTS:
            j = i
            while j < len(s) and s[j] in SUPERSCRIPTS:
                j += 1
            out.append("^{" + "".join(SUPERSCRIPTS[c] for c in s[i:j]) + "}")
            i = j
        elif s[i] in SUBSCRIPTS:
            j = i
            while j < len(s) and s[j] in SUBSCRIPTS:
                j += 1
            out.append("_{" + "".join(SUBSCRIPTS[c] for c in s[i:j]) + "}")
            i = j
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _marker_groups(s: str, fn) -> str:
    """Replace SUP/SUB marker groups (innermost first) using fn(kind, inner)."""
    pattern = re.compile(f"([{SUP_O}{SUB_O}])([^{SUP_O}{SUB_O}{SUP_C}{SUB_C}]*)([{SUP_C}{SUB_C}])")
    previous = None
    while previous != s:
        previous = s
        s = pattern.sub(lambda m: fn("sup" if m.group(1) == SUP_O else "sub", m.group(2)), s)
    return s


# ---------------------------------------------------------------- chemistry

_CHEM_ATOM = r"(?:[A-Z][a-z]?)"
_SUBDIGITS = "₀₁₂₃₄₅₆₇₈₉"
_CHEM_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:" + _CHEM_ATOM + r"(?:\d+|[" + _SUBDIGITS + r"]+|" + SUB_O + r"\d+" + SUB_C + r")?)+)"
    r"((?:[⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻])|(?:" + SUP_O + r"\d*[+\-−]" + SUP_C + r"))?(?![A-Za-z0-9" + SUB_O + SUP_O + r"])")
_BOND_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][a-z]?)([–=≡−-])([A-Z][a-z]?)(?![A-Za-z0-9])")


def _chem_parts(formula: str):
    parts = re.findall(r"([A-Z][a-z]?)(\d+|[" + _SUBDIGITS + r"]+|" + SUB_O + r"\d+" + SUB_C + r")?", formula)
    return parts


def chem_latex(formula: str, charge: str) -> str | None:
    parts = _chem_parts(formula)
    if not parts or "".join(a + (n or "") for a, n in parts) != formula:
        return None
    if any(atom not in ELEMENTS for atom, _ in parts):
        return None
    has_marked_sub = any(n and not n.isdigit() for _, n in parts)
    plain_digits = [n for _, n in parts if n and n.isdigit()]
    if not charge and not has_marked_sub:
        if not plain_digits or any(n == "1" for n in plain_digits):
            return None
        if len(parts) == 1 and parts[0][0] not in {"O", "N", "H", "Cl", "F", "Br", "I"}:
            return None
    body = ""
    for atom, count in parts:
        digits = (count or "").translate(str.maketrans(_SUBDIGITS, "0123456789")).replace(SUB_O, "").replace(SUB_C, "")
        body += atom + digits
    if charge:
        c = charge.replace(SUP_O, "").replace(SUP_C, "").translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻−", "0123456789+--"))
        number, sign = c[:-1], c[-1]
        if number:
            body += f"^{{{number}{sign}}}"
        else:
            body += sign
    return r"\ce{" + body + "}"


def replace_chemistry(s: str, ph: Placeholders) -> str:
    def bond(m):
        if m.group(1) in ELEMENTS and m.group(3) in ELEMENTS and not (len(m.group(1)) == 1 and len(m.group(3)) == 1 and m.group(1) in "AI"):
            symbol = {"–": "-", "−": "-", "-": "-", "=": "=", "≡": "#"}[m.group(2)]
            if symbol == "-" and m.group(2) == "-":
                return m.group(0)
            return ph.add(r"\ce{" + m.group(1) + symbol + m.group(3) + "}")
        return m.group(0)
    s = _BOND_RE.sub(bond, s)

    def chem(m):
        if m.end() < len(s) and s[m.end()] == ":":
            return m.group(0)
        latex = chem_latex(m.group(1), m.group(2) or "")
        return ph.add(latex) if latex else m.group(0)
    return _CHEM_RE.sub(chem, s)


# ---------------------------------------------------------------- formula

_WORD_RE = re.compile(r"(?:[A-Za-z][a-z]{2,}|[A-Z]{2,}[a-z]*)(?:[’'-][A-Za-z]{2,})*(?:[’'][a-z])?")
_SHORT_WORDS = {"of", "to", "in", "is", "or", "on", "at", "by", "an", "as", "be", "if", "it", "no", "so", "up", "we", "do", "Is", "If", "No", "In", "At", "On"}


def _is_word(token: str) -> bool:
    return (bool(_WORD_RE.fullmatch(token)) or token in _SHORT_WORDS) and token not in FUNCTIONS


def _protect_words(s: str, ph: Placeholders) -> str:
    """Wrap runs of ordinary words (2+ letters, not functions) in \\text{}."""
    tokens = [t for t in re.split(r"([ ()\[\],])", s) if t != ""]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if not _is_word(tokens[i]):
            out.append(tokens[i])
            i += 1
            continue
        j = i
        words = [tokens[i]]
        j = i + 1
        while j < len(tokens):
            if tokens[j:j + 3] == ["(", "s", ")"]:
                words.append("(s)")
                j += 3
                continue
            if tokens[j] == " " and j + 1 < len(tokens) and (_is_word(tokens[j + 1]) or
                    (re.fullmatch(r"[A-Za-z]", tokens[j + 1]) and j + 3 < len(tokens) and tokens[j + 2] == " " and _is_word(tokens[j + 3]))):
                words.append(" ")
                words.append(tokens[j + 1])
                j += 2
                continue
            break
        lead = " " if out and out[-1] == " " else ""
        if lead:
            out.pop()
        trail = " " if j < len(tokens) and tokens[j] == " " and j + 1 < len(tokens) else ""
        if trail:
            j += 1
        out.append(ph.add(r"\text{" + lead + "".join(words) + trail + "}"))
        i = j
    return "".join(out)


def formula(s: str, ph: Placeholders | None = None, words: bool = True) -> str:
    """Convert a string known to be math into LaTeX (no $@ delimiters)."""
    ph = ph or Placeholders()
    s = s.replace(MARK_SPACE, " ").strip()
    s = replace_chemistry(s, ph)
    s = _replace_fractions(s, ph)
    s = _replace_roots(s, ph)

    def marker(kind, inner):
        latex = formula(inner, ph, words)
        if kind == "sub" and r"\to" in latex:
            latex = re.sub(r"([0-9A-Za-z}])\s*([+-])$", r"\1^{\2}", latex)
        return ph.add(("^" if kind == "sup" else "_") + "{" + latex + "}")
    s = _marker_groups(s, marker)
    s = _unicode_scripts(s)
    s = re.sub(r"(\w)\u20d7", lambda m: ph.add(r"\vec{" + m.group(1) + "}"), s)
    s = re.sub(r"(?<![A-Za-z\\])([A-Za-z]?)(" + "|".join(FUNCTIONS) + r")(?![a-z])",
               lambda m: m.group(1) + ph.add("\\" + m.group(2) + " "), s)
    if words:
        s = _protect_words(s, ph)
    out = []
    for index, ch in enumerate(s):
        nxt = s[index + 1] if index + 1 < len(s) else ""
        if ch in GREEK:
            out.append(GREEK[ch] + (" " if nxt.isalpha() else ""))
        elif ch in SYMBOLS:
            value = SYMBOLS[ch]
            out.append(value + (" " if value[-1].isalpha() and nxt.isalpha() else ""))
        else:
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"(\d) ?x ?(?=\d)", r"\1\\times ", s)
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "{,}", s)
    s = ph.restore(s)
    s = re.sub(r"\\(alpha|beta|gamma|delta|varepsilon|theta|lambda|mu|pi|rho|sigma|tau|phi|omega|Delta|Sigma|Omega|Theta|Phi|Pi|sin|cos|tan|sec|csc|cot|ln|log|det|lim|max|min|exp|arcsin|arccos|arctan|langle) (?=[^A-Za-z]|$)", r"\\\1", s)
    s = re.sub(r" {2,}", " ", s)
    return s.strip()


def _operand_left(s: str, j: int) -> int:
    """Start index of the operand ending at s[j-1]."""
    if j > 0 and s[j - 1] in ")]":
        start = _balanced_start(s, j)
        if start > 0 and re.match(r"[A-Za-z]", s[start - 1]):
            k = start - 1
            while k > 0 and re.match(r"[A-Za-z]", s[k - 1]):
                k -= 1
            return k
        return start
    k = j
    while k > 0 and (s[k - 1].isalnum() or s[k - 1] in ".\u20d7" or s[k - 1] in SUPERSCRIPTS or s[k - 1] in SUBSCRIPTS or s[k - 1] in (SUP_O, SUP_C, SUB_O, SUB_C, MARK_SPACE) or s[k - 1] == PH or (k >= 2 and s[k - 2] == PH)):
        k -= 1
    return k


def _operand_right(s: str, i: int) -> int:
    if i < len(s) and s[i] in "([":
        return _balanced_end(s, i)
    k = i
    if k < len(s) and s[k] in "-−":
        k += 1
    while k < len(s) and (s[k].isalnum() or s[k] in "." or s[k] in SUPERSCRIPTS or s[k] in SUBSCRIPTS or s[k] in (SUP_O, SUP_C, SUB_O, SUB_C) or s[k] == PH or (k > 0 and s[k - 1] == PH)):
        k += 1
    if k > i and s[k - 1] == ".":
        k -= 1
    return k


def _replace_fractions(s: str, ph: Placeholders) -> str:
    while "⁄" in s:
        j = s.index("⁄")
        left = _operand_left(s, j)
        right = _operand_right(s, j + 1)
        if left < 0 or right <= j + 1 or left == j:
            s = s[:j] + "/" + s[j + 1:]
            continue
        num = _strip_outer_parens(s[left:j])
        den = _strip_outer_parens(s[j + 1:right])
        s = s[:left] + ph.add(r"\dfrac{" + formula(num, ph) + "}{" + formula(den, ph) + "}") + s[right:]
    return s


def _replace_roots(s: str, ph: Placeholders) -> str:
    while "√" in s:
        i = s.index("√")
        if i + 1 < len(s) and s[i + 1] == "(":
            end = _balanced_end(s, i + 1)
            if end < 0:
                break
            inner = s[i + 2:end - 1]
        else:
            end = i + 1
            while end < len(s) and (s[end].isalnum() or s[end] == PH or (end > 0 and s[end - 1] == PH)):
                end += 1
            inner = s[i + 1:end]
            if not inner:
                s = s[:i] + ph.add(r"\sqrt{}") + s[i + 1:]
                continue
        s = s[:i] + ph.add(r"\sqrt{" + formula(inner, ph) + "}") + s[end:]
    return s


# ---------------------------------------------------------------- prose

_NUMBER_RE = re.compile(r"[+\-−–]?\d+(?:\.\d+)?(?:,\d{3})*(?:\.\d+)?%?")
_COORD_RE = re.compile(r"[(\[]\s*[+\-−–]?[\w.]+(?:\s*,\s*[+\-−–]?[\w.]+)+\s*[)\]]")
_FUNC_CALL_RE = re.compile(r"(?:[A-Za-z]|" + "|".join(FUNCTIONS) + r")(?:" + SUB_O + r"[^" + SUB_C + r"]*" + SUB_C + r"|[₀-₉ₓᵧ]+)?(?:" + SUP_O + r"[^" + SUP_C + r"]*" + SUP_C + r")?\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*\)")
_STRONG_CHARS = set("=<>^|−°") | UNICODE_MATH | {SUP_O, SUB_O, PH}
_OPERATORS = {"+", "-", "−", "=", "×", "·", "≤", "≥", "≠", "±", "<", ">", "→", "≈"}
_HYPHEN_VAR = re.compile(r"^([a-z]{1,2})-(values?|value|axis|axes|plane|coordinates?|intercepts?|components?|direction)$")


def _is_strong(core: str) -> bool:
    if any(c in _STRONG_CHARS for c in core):
        return True
    if _FUNC_CALL_RE.fullmatch(core) or _COORD_RE.fullmatch(core):
        return True
    if re.fullmatch(r"\d+[a-z]", core) or re.fullmatch(r"[+\-−]?\d+(?:\.\d+)?[+\-−][\w.]+(?:[+\-−][\w.]+)*", core):
        return True
    if re.fullmatch(r"[A-Za-z]+\d*[+\-−][A-Za-z\d]+", core) and re.search(r"\d|^[a-z][+\-−][a-z]$", core):
        return True
    return False


def _peel(token: str):
    lead, trail = "", ""
    while token and token[0] in "‘“\"'":
        lead += token[0]
        token = token[1:]
    while token and token[-1] in ".,;:!?’”\"'":
        trail = token[-1] + trail
        token = token[:-1]
    while token.endswith((")", "]")) and token.count("(") + token.count("[") < token.count(")") + token.count("]"):
        trail = token[-1] + trail
        token = token[:-1]
        while token and token[-1] in ".,;:!?’”":
            trail = token[-1] + trail
            token = token[:-1]
    while token.startswith(("(", "[")) and token.count("(") + token.count("[") > token.count(")") + token.count("]"):
        lead += token[0]
        token = token[1:]
    while token and token[0] in "‘“\"'":
        lead += token[0]
        token = token[1:]
    return lead, token, trail


def _classify(core: str, prev_word: str, next_word: str, quoted: bool, bold: bool, line_start: bool, trail: str = ""):
    """Return list of (kind, text) pieces for a token core. kind: math|text|op."""
    if not core:
        return []
    if "://" in core or core.startswith("www."):
        return [("text", core)]
    if core.startswith("(") and core.endswith(")") and len(core) > 2 and _balanced_end(core, 0) == len(core) \
            and not _COORD_RE.fullmatch(core) and not _is_strong(core[1:-1]):
        return [("text", "(")] + _classify(core[1:-1], prev_word, next_word, False, bold, False) + [("text", ")")]
    chem_word = re.fullmatch(f"((?:{PH}.)(?:/{PH}.)*)(-[A-Za-z]{{2,}})?", core)
    if chem_word and (chem_word.group(1).count(PH) > 1 or chem_word.group(2)):
        pieces = []
        for index, part in enumerate(chem_word.group(1).split("/")):
            if index:
                pieces.append(("text", "/"))
            pieces.append(("math", part))
        if chem_word.group(2):
            pieces.append(("text", chem_word.group(2)))
        return pieces
    if core in FUNCTIONS:
        return [("math", core)]
    if re.fullmatch(r"[+\-−][A-Za-z]", core):
        return [("math", core)]
    m = _HYPHEN_VAR.match(core)
    if m:
        return [("math", m.group(1)), ("text", "-" + m.group(2))]
    if core in _OPERATORS:
        return [("op", core)]
    if re.fullmatch(rf"{YEAR}[-–]{YEAR}|(?:1[89]|20)\d0s", core) or (_exempt_number(prev_word) and re.fullmatch(r"\d+[-–]\d+", core)):
        return [("text", core)]
    if _NUMBER_RE.fullmatch(core):
        if _exempt_number(prev_word) or re.fullmatch(YEAR, core):
            return [("text", core)]
        return [("math", core)]
    if re.fullmatch(r"[A-Za-z]", core):
        if prev_word.lower().strip(':') in {'answer', 'choice', 'option', 'diagram', 'figure'}:
            return [('text', core)]
        if core == 'a' and next_word != '=':
            return [('text',core)]
        if core in "aAI":
            nxt = next_word.lower()
            if quoted or (core == "a" and (nxt in {"", "by", "is", "and", "or", "to", "gets", "has", "=", "the"} or trail[:1] in {".", ",", ";", ")"})) \
               or (core == "A" and nxt in {"is", "by", "gets", "has", "and", "=", "would"} and not line_start):
                return [("math", core)]
            return [("text", core)]
        return [("math", core)]
    if re.fullmatch(r"(?:[A-Za-z],)+[A-Za-z]?", core):
        pieces = []
        for part in core.split(","):
            if part:
                pieces.append(("math", part))
            pieces.append(("text", ","))
        if not core.endswith(","):
            pieces.pop()
        return pieces
    if _is_strong(core):
        if re.match(r"^\(.*\)$", core) and _balanced_end(core, 0) == len(core) and not _COORD_RE.fullmatch(core) and not _FUNC_CALL_RE.fullmatch(core):
            inner = core[1:-1]
            if re.search(r"[=<>≤≥≠]|[π θΔ]|" + PH, inner):
                return [("text", "(")] + [("math", inner)] + [("text", ")")]
        lead = re.match(r"^([A-Za-z]{2,})(?=[=<>≤≥≠‖√" + PH + "])", core)
        if lead and lead.group(1) not in FUNCTIONS:
            return [("text", lead.group(1)), ("math", core[lead.end():])]
        trail = re.search(r"(?<=[=<>≤≥≠])([A-Za-z]{3,}(?:\s[A-Za-z]+)*)$", core)
        if trail:
            return [("math", core[:trail.start()]), ("text", trail.group(1))]
        return [("math", core)]
    return [("text", core)]


def _prepass(s: str, ph: Placeholders) -> str:
    s = re.sub(f"[{SUP_O}{SUB_O}][^{SUP_C}{SUB_C}]*[{SUP_C}{SUB_C}]", lambda m: m.group(0).replace(" ", MARK_SPACE), s)
    s = replace_chemistry(s, ph)
    s = re.sub(r"(?<![\w.])(\d+) ?x ?(\d+)(?: ?x ?(\d+))?(?![\w])",
               lambda m: ph.add(r"\times ".join(g for g in m.groups() if g)), s)
    s = re.sub(r"(?<![\w/.])(\d+)/(\d+)(?![0-9/A-Za-z])", lambda m: ph.add(r"\dfrac{" + m.group(1) + "}{" + m.group(2) + "}"), s)
    s = _replace_fractions(s, ph)
    s = _replace_roots(s, ph)
    s = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?(?:[-–]\d+(?:\.\d+)?)?) (" + "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True)) + r")(?![\w])",
               lambda m: ph.add(r"\qty{" + m.group(1).replace("–", r"\text{–}").replace("-", r"\text{–}") + "}{" + UNITS[m.group(2)] + "}"), s)
    return s


def _ends_with_operator(text: str) -> bool:
    return (bool(re.search(r"[=+\-−<>≤≥≠±×·→⟨(]$", text)) or bool(re.search(r"lim" + SUB_O + "[^" + SUB_C + "]*" + SUB_C + "$", text))
            or bool(re.search(r"(?:^|[^A-Za-z])(?:" + "|".join(FUNCTIONS) + r")$", text)))


def _starts_with_operator(text: str) -> bool:
    return bool(re.match(r"^[=+\-−<>≤≥≠±×·→⟩)]", text))


def convert_prose(s: str, bold: bool = False) -> str:
    """Prose with markers -> escaped FHM inline text with $@...$ math."""
    s = normalize_math(s)
    protected = list(PROTECTED.finditer(s)) + list(SPAN.finditer(s))
    # Currency is source prose; never turn its amount into a second math span.
    from .syntax import CURRENCY
    protected += list(CURRENCY.finditer(s))
    if protected:
        out, pos = [], 0
        for m in sorted(protected, key=lambda m: (m.start(), -m.end())):
            if m.start() < pos: continue
            out.extend((convert_prose(s[pos:m.start()], bold), m[0]))
            pos = m.end()
        out.append(convert_prose(s[pos:], bold))
        return ''.join(out)
    if '$' in s:
        return s  # unresolved source math: preserve it for the checker
    # Emoji presentation selector after a math symbol (as in "↔️") is not math.
    s = re.sub("([" + re.escape("".join(UNICODE_MATH)) + "])\ufe0f", r"\1", s)
    out = []
    for kind, text in prose_pieces(s, bold):
        if kind == "math":
            out.append("$@" + text + "$")
            continue
        for sign_kind, part in _signs(text):
            out.append("$@" + part + "$" if sign_kind == "math" else escape_text(part))
    return "".join(out)


def join_measurements(text):
    """Join an already numeric math span with an explicit adjacent unit.

    Formatting runs often split the source number from its unit. This only
    changes typesetting, never units/values or arbitrary letter expressions.
    """
    protected=[(m.start(),m.end()) for m in PROTECTED.finditer(text)]
    units='|'.join(re.escape(u) for u in sorted(UNITS,key=len,reverse=True))
    pattern=re.compile(r'\$@([+-]?\d+(?:\.\d+)?)\$[ \t]+('+units+r')(?![\w])')
    def apply(m):
        if any(a<=m.start()<b for a,b in protected):return m[0]
        return '$@\\qty{'+m[1]+'}{'+UNITS[m[2]]+'}$'
    return pattern.sub(apply,text)


def _signs(text: str) -> list[tuple[str, str]]:
    """Standalone + signs are math; a standalone minus is math only beside one (as in "+ and - signs")."""
    if not re.search(r"(?<!\S)\+(?!\S)", text):
        return [("text", text)]
    parts = re.split(r"(?<!\S)([+\-−])(?!\S)", text)
    return [("math" if k % 2 else "text", "-" if part == "−" else part) for k, part in enumerate(parts) if part]


def prose_pieces(s: str, bold: bool = False) -> list[tuple[str, str]]:
    """Prose with markers -> [("text", raw text) | ("math", latex)]."""
    ph = Placeholders()
    s = re.sub(r"[ \t]{2,}", " ", s)
    whole = _whole_formula(s, ph)
    if whole is not None:
        return whole
    s = _prepass(s, ph)
    tokens = re.split(r"( +)", s)
    items: list[list] = []  # [kind, text]
    words = [t for t in tokens if t.strip()]
    word_index = 0
    for token in tokens:
        if not token:
            continue
        if token.isspace():
            items.append(["space", token])
            continue
        prev_word = words[word_index - 1] if word_index > 0 else ""
        next_word = words[word_index + 1] if word_index + 1 < len(words) else ""
        lead, core, trail = _peel(token)
        quoted = bool(lead and lead[-1] in "‘“\"'" and trail and trail[0] in "’”\"'")
        prev_clean = re.sub(r"[^\w.]", "", prev_word)
        next_clean = re.sub(r"[^\w=]", "", _peel(next_word)[1]) if next_word else ""
        line_start = word_index == 0
        if lead:
            items.append(["text", lead])
        for kind, text in _classify(core, prev_clean, next_clean, quoted, bold, line_start, trail):
            items.append([kind, text])
        if trail:
            items.append(["text", trail])
        word_index += 1
    # Explanation labels ("A is correct.") stay text.
    if re.match(r"^[A-J] is (?:in)?correct\.", s):
        for item in items:
            if item[1] in "ABCDEFGHIJ" and item[0] == "math":
                item[0] = "text"
                break
    merged = _merge_math(items)
    out: list[tuple[str, str]] = []
    for kind, text in merged:
        if kind == "math":
            latex = formula(text, ph)
            if bold and re.fullmatch(r"[A-Za-z]", latex):
                latex = r"\boldsymbol{" + latex + "}"
            out.append(("math", latex))
        else:
            out.append(("text", _plain(ph.restore(text), ph)))
    return out


def _plain(text: str, ph: Placeholders) -> str:
    text = text.replace(MARK_SPACE, " ")
    text = _marker_groups(text, lambda kind, inner: inner)
    return text


def _last_math(result) -> int | None:
    k = len(result) - 1
    while k >= 0 and result[k][0] == "space":
        k -= 1
    return k if k >= 0 and result[k][0] == "math" else None


def _merge_math(items):
    result: list[list] = []
    for index, (kind, text) in enumerate(items):
        if kind in {"op", "math"}:
            k = _last_math(result)
            if kind == "op":
                j = index + 1
                while j < len(items) and items[j][0] == "space":
                    j += 1
                linked = k is not None and j < len(items) and items[j][0] == "math"
            else:
                linked = k is not None and (_ends_with_operator(result[k][1]) or _starts_with_operator(text))
            if linked:
                gap = "".join(t for _, t in result[k + 1:])
                del result[k + 1:]
                result[k][1] += gap + text
                continue
            result.append(["text" if kind == "op" else "math", text])
            continue
        result.append([kind, text])
    flat = []
    for kind, text in result:
        if kind == "space":
            kind = "text"
        if flat and flat[-1][0] == kind:
            flat[-1][1] += text
        else:
            flat.append([kind, text])
    return flat


def _whole_formula(s: str, ph: Placeholders) -> str | None:
    """A paragraph that is entirely an equation becomes a single math span."""
    body = s.strip()
    trail = ""
    while body and body[-1] in ".,;:":
        trail = body[-1] + trail
        body = body[:-1].rstrip()
    if not body or "://" in body:
        return None
    definition = re.match(r"^([A-Z][A-Za-z]*(?: [a-z][A-Za-z]*){0,4}) ?= ?(.+)$", body)
    tail = [("text", trail)] if trail else []
    if definition and not re.search(r"\. |, the |\bthen\b|\bif\b", body) and re.search(r"[(‖√⁄=" + SUP_O + SUB_O + r"]", definition.group(2)):
        return [("math", r"\text{" + definition.group(1) + "}=" + formula(definition.group(2), ph))] + tail
    probe = body.replace(MARK_SPACE, " ")
    probe = re.sub(f"[{SUP_O}{SUB_O}][^{SUP_C}{SUB_C}]*[{SUP_C}{SUB_C}]", "", probe)
    probe = re.sub(r"\([^()]*\)⁄\([^()]*\)", "F", probe)
    probe = re.sub(r"[a-z]?(?:" + "|".join(FUNCTIONS) + r")(?![a-z])", "", probe)
    has_math = any(c in probe for c in "=<>≤≥≠⁄√‖") or "⁄" in body
    if has_math and not re.search(r"[A-Za-z]{2,}", probe) and len(body) <= 200:
        return [("math", formula(body, ph))] + tail
    return None
