"""Check that every source sentence reached the draft, whatever its typesetting became."""
from __future__ import annotations

import re
import unicodedata

from .fhm.mathconv import GREEK, SUBSCRIPTS, SYMBOLS
from .fhm.people import BYLINE as BYLINE_RE, CREDIT as CREDIT_RE
from .fhm.recover import canonical, clean_math
from .fhm.source_layout import without_editor_controls
from .repairs import _sentences, atoms

SYMBOL_NAMES = {k: v if len(v) < 3 else v + " " for k, v in {**GREEK, **SYMBOLS}.items() if v.strip("\\ ").isalpha()}
WORDS = 6           # shorter pieces are labels and headings, which are moved or dropped on purpose
LABEL_WORDS = 3     # "Rationale:", "Choice", "Answer B" may be dropped from the front


RAISED = "\u028c"      # stands for "what follows is an exponent", so losing one shows


def _said(text: str) -> str:
    text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ]+", lambda m: "<sup>" + unicodedata.normalize("NFKC", m[0]) + "</sup>", text)
    text = re.sub(r"[₀-₉ₐ-ₜᵢ-ᵪ₊₋]", lambda m: SUBSCRIPTS.get(m[0]) or unicodedata.normalize("NFKC", m[0]), text).replace("\u20d7", "").replace(r"\vec", "")
    text = re.sub(r"(?:<sup>|\^\s*\{?)\s*(?=[-−]?\d)", RAISED, text)
    text = re.sub(r"(?<=[\d)}]) ?[x*](?= ?[\d(])", "×", text)
    text = re.sub(r"</?su[bp]>|<br>|\]\([^)\s]*\)|\[image \d+\]|`+(?:latex|tex|math)?", " ", canonical(text))
    text = "".join(SYMBOL_NAMES.get(c, c) for c in text)
    # Repaired commands must compare equal to their damaged spelling.
    text = re.sub(r"[\\/]+\s?([A-Za-z]+)", lambda m: clean_math("\\" + m[1]) + " ", text)
    return "".join(t for t in atoms(text) if t.isalnum() or t in "+-=<>")


def missing(source: str, draft: str) -> list[str]:
    """Source sentences whose words, values and signs are not all in the draft, in order."""
    stream = _said(draft)
    out = []
    for paragraph in source.split("\n"):
        for cell in paragraph.strip().split(" | "):
            if BYLINE_RE.match(cell) or CREDIT_RE.match(cell) or without_editor_controls(cell) != cell:
                continue
            for a, b in _sentences(cell):
                sentence = cell[a:b]
                words = sentence.split()
                if sum(w.isalpha() or w[:-1].isalpha() for w in words) < WORDS:
                    continue
                if not any(_said(" ".join(words[skip:])) in stream for skip in range(LABEL_WORDS + 1)):
                    out.append(sentence)
    return out


def glued(source: str, draft: str) -> list[str]:
    """Words of the draft that are two neighbouring source words run together."""
    words = re.findall(r"[^\W\d_]+", re.sub(r"</?su[bp]>", "", source))
    known, pairs = set(words), {a + b for a, b in zip(words, words[1:]) if len(a) > 2 and len(b) > 2}
    prose = re.sub(r"\$@[^$]*\$|\]\([^)\s]*\)|https?://\S+", " ", draft)
    return sorted({w for w in re.findall(r"[^\W\d_]+", prose.replace("**", "").replace("*", "").replace("__", "")) if w not in known and w in pairs})
