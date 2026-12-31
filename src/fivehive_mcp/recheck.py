"""What looks out of place on a finished page, put as short questions.

A page is compared with itself and with its source: a question with its sister
questions, a choice with the other choices, an explanation with the choices it
covers, a line with the headings around it. Whatever breaks the page's own pattern
becomes one yes-or-no question. The edit a "yes" stands for is prepared here, out of
the page's own lines, so the reader judges and never rewrites. What fits is not asked.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .fhm.parse import parse_document, unescape_line
from .fhm.people import BYLINE as BYLINE_RE, CREDIT as CREDIT_RE, HANDLE
from .reading import _as_read
from .repairs import _sentences
from .survival import _said

LABEL = re.compile(r"(?:sample |correct )?(?:explanation|solution|rationale|answer)s?\s*(?:key)?\s*(?::|$)", re.I)
SHORT = 6           # words; a shorter line that is no sentence is a label, credit or heading
FIELDS = ("topic:", "content:", "stem:", "explanation:")


def _opening(text: str, words: int = 9) -> str:
    parts = text.split()
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


AUTHOR = "author of the page: "
EDITOR_NOTE = re.compile(r"[(\[](?!image)[^()\[\]]*\b(?:(?:when|before|while) (?:porting|publishing|uploading)|remove (?:this|when|before)|to[- ]?do|placeholder)\b[^()\[\]]*[)\]]", re.I)


ONE_PERSON = re.compile(r"(?<![\w'’])I(?:['’](?:m|d|ve|ll)\b| (?!and\b|or\b|is\b|has\b|was\b)[a-z]{2,})")


def _one_speaks(said: str) -> bool:
    """Whether somebody says "I". After a name it is a number: "Group I metals"."""
    return any(not re.search(r"[A-Z]\w*\s$", said[:m.start()]) for m in ONE_PERSON.finditer(said))


def _to_someone(sentence: str) -> bool:
    """One person speaking to another. An author does that too, so it is only a reason to ask."""
    said = re.sub(r"‹[^›]*›", "", _as_read(unescape_line(sentence)))
    return bool(_one_speaks(said) and re.search(r"\byou(?:r|['’]\w+)?\b", said, re.I))


def _subject(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{4,}", re.sub(r"‹[^›]*›", "", text).lower())}


def asides(text: str) -> list[tuple[int, str]]:
    """Lines that may be a note to whoever wrote the page: they stand alone and either speak as "I" or share no word with the subject
    of the page. Which of them really are one takes a reader."""
    blocks = parse_document(text).blocks
    alone = [(b["line"], _as_read(unescape_line(b["text"]))) for b, after in zip(blocks, blocks[1:] + [{"t": "end"}])
             if b["t"] == "para" and not (b["text"].rstrip().endswith(":") or after["t"] in {"list", "math"})]
    alone += [(i["line"], _as_read(unescape_line(i["text"]))) for b in blocks if b["t"] == "list" for i in b["items"] if i.get("line")]
    common = Counter(w for _, said in alone for w in _subject(said))
    return [(line, said) for line, said in sorted(alone)
            if _one_speaks(re.sub(r"‹[^›]*›", "", said)) and not re.search(r"\byou", said, re.I)
            or "‹" not in said and 1 < len(said.split()) <= 25 and re.search(r"[a-z]{3}", said) and sum(common[w] > 2 for w in _subject(said)) < 1]


def _is_label(text: str) -> bool:
    """A few words that name something rather than say it."""
    # "Sine, Cosine, and Tangent" is a name; a comma between other words is the comma of a sentence.
    names = all(w[0].isupper() or w in {"and", "or", "of", "the", "in", "to", "for", "with"} for w in re.findall(r"[A-Za-z][\w’'-]*", text))
    return bool(0 < len(text.split()) <= SHORT and re.match(r"[A-Z]", text) and not re.search(r"[.?!;=‹\[|…]|[:\d,]$" if names else r"[.?!;,=‹\[|…]|[:\d]$", text))


def _named(text: str) -> set[str]:
    return set(re.findall(r"\(‹?([A-J])›?\)", text))


@dataclass
class Doubt:
    line: int           # the draft lines a "yes" replaces
    last: int
    question: str
    fixed: str          # what replaces them


class Card:
    """One question taken apart: (draft line, text) for each of its parts."""

    def __init__(self, lines: list[str], start: int, end: int):
        self.start, self.end, self.above, self.stem, self.choices, self.why = start, end, [], [], [], []
        self.field: dict[str, int] = {}
        field = "stem"
        for number in range(start + 1, end):
            raw = lines[number - 1]
            head = next((f for f in FIELDS if raw.startswith(f)), None)
            if head:
                field, raw = head[:-1], raw[len(head):].strip()
                self.field[field] = number
            if field == "topic":
                field = "stem"
                continue
            choice = re.match(r"- \[[ xX]\]\s*(.*)", raw)
            text = _as_read(unescape_line(choice[1] if choice else raw))
            if choice:
                self.choices.append((number, text))
            elif text:
                {"content": self.above, "explanation": self.why}.get(field, self.stem).append((number, text))

    def owners(self) -> dict[int, str]:
        """Which choice each explanation paragraph opens on."""
        found = {n: re.match(r"(?:\(([A-J])\)|([A-J])(?= (?:is|was|has|does|would|could|can)\b)) ", t) for n, t in self.why}
        return {n: m[1] or m[2] for n, m in found.items() if m}


def _cards(lines: list[str]) -> list[Card]:
    out, start = [], None
    for number, line in enumerate(lines, 1):
        if line.startswith("::: question"):
            start = number
        elif line.strip() == ":::" and start:
            out.append(Card(lines, start, number))
            start = None
    return out


def _bare(raw: str) -> str:
    return re.sub(r"(?<!\\)\*+|(?<!\\)__", "", raw.strip())


def _rebuilt(lines: list[str], card: Card, first: int, usual: int) -> str | None:
    """The question an explanation swallowed, as a card again, when its parts can be told apart."""
    rest = [(n, lines[n - 1]) for n in range(card.why[first][0], card.end) if lines[n - 1].strip()]
    label = next((k for k, (_, raw) in enumerate(rest) if LABEL.match(_as_read(raw)) and len(raw.split()) < 3), None)
    if label is None or not usual or label <= usual:
        return None
    stem, choices, why = rest[:label - usual], rest[label - usual:label], rest[label + 1:]
    return "\n".join([":::", "", "::: question mcq", "topic:", *(raw for _, raw in stem), *(f"- [ ] {raw}" for _, raw in choices), "explanation:"]
                     + [part for _, raw in why for part in (raw, "")][:-1])


def _about_card(lines: list[str], card: Card, count: int, usual: int, siblings_above: Counter) -> list[Doubt]:
    out = []
    raw = lambda number: lines[number - 1]
    if card.choices and usual > 2 and len(card.choices) == usual - 1 and len(card.why) > 1 and card.field.get("explanation", 0) < card.why[0][0]:
        at, text = card.why[0]
        out.append(Doubt(card.choices[-1][0] + 1, at, f'question {count} has {len(card.choices)} choices while the others have {usual}, and its explanation begins: "{_opening(text)}". Is that the missing choice?',
                         f"- [ ] {raw(at)}\nexplanation:"))
    for number, text in card.above[:1] + (card.stem[:1] if len(card.stem) > 1 else []):
        if _is_label(text) and siblings_above[text] < 2:
            alone = len(card.above) == 1 and number == card.above[0][0] and "content" in card.field and "stem" in card.field
            span = (card.field["content"], card.field["stem"]) if alone else (number, number)
            asks = _opening((card.stem[1:] if number == card.stem[0][0] else card.stem)[0][1]) if card.stem else ""
            out.append(Doubt(*span, f'"{text}" is shown inside question {count} ("{asks}"). Is it only a section label, not needed to answer the question? (yes removes it)', ""))
    asked = {t for _, t in card.stem}
    # An explanation that starts asking, or has a label of its own, may hold the next question.
    label = next((k for k, (_, t) in enumerate(card.why) if k and LABEL.match(t) and len(t.split()) < 3), None)
    turn = next((k for k, (_, t) in enumerate(card.why) if k and t not in asked and t.endswith("?")), None)
    if label is not None and turn is None and label > usual > 0:
        turn = label - usual - 1 or 1
    if turn is not None:
        fixed = _rebuilt(lines, card, turn, usual)
        if fixed:
            shown = " / ".join(f'"{_opening(t, 7)}"' for _, t in card.why[turn:turn + usual + 2])
            out.append(Doubt(card.why[turn][0], card.end - 1, f"the explanation of question {count} continues with {shown}. Is this a separate question that lost its own card?", fixed))
    math = [text.startswith("‹") and text.rstrip(".").endswith("›") for _, text in card.choices]
    for (number, text), alone in zip(card.choices, math):
        if alone and re.fullmatch(r"‹[A-Za-z ]*[A-Za-z]{4}[A-Za-z ]*›\.?", text):
            words = " ".join(text.replace("‹", "").replace("›", "").split())
            mark = re.match(r"- \[.\] ", raw(number))[0]
            spaced = re.sub(r"\\[ ,;]|~", " ", re.sub(r"\$@|\$|\\text\{|\}", "", raw(number)[len(mark):]))
            out.append(Doubt(number, number, f'the choice "{words}" of question {count} is set as a formula. Is it just words?', mark + " ".join(spaced.split())))
    owners = card.owners()
    # "The process shown by (D) ..." is D's paragraph too.
    for number, text in card.why:
        first = _named(text[slice(*next(iter(_sentences(text)), (0, 0)))]) if owners and number not in owners else set()
        if len(first) == 1:
            owners[number] = min(first)
    for number, text in card.why if owners else []:
        for a, b in _sentences(raw(number)):
            sentence = _as_read(raw(number)[a:b])
            other = _named(sentence) - set(owners.values())
            if a and len(other) == 1 and len(_named(sentence)) == 1 and ord(min(other)) - 65 < len(card.choices):
                letter = min(other)
                rest = re.sub(rf"^\({letter}\) ", f"{letter} ", raw(number)[a:].strip())
                out.append(Doubt(number, number, f'in question {count}, the paragraph{f" about {owners[number]}" if number in owners else ""} goes on to {letter}, which has no paragraph of its own: '
                                 f'"{_opening(sentence)}". Should {letter} start a new paragraph there?', f"{raw(number)[:a].strip()}\n\n{rest}"))
                break
    return out


def _unplaced(source: list[str], text: str) -> list[str]:
    """Short source lines found nowhere on the page. Longer ones are compared sentence by sentence elsewhere."""
    page, out = _said(text), []
    for line in source:
        if len(line.split()) > SHORT or "$" in line or "|" in line or line.startswith(("[image", "http")) or LABEL.match(line) or BYLINE_RE.match(line) or CREDIT_RE.match(line):
            continue
        if _said(line) not in page and _said(re.sub(r"^(?:\(?[A-J][.)]+|\d+[.)]+|[-•])\s*", "", line)) not in page:
            out.append(line)
    families: dict[str, list[str]] = {}
    for line in dict.fromkeys(out):
        families.setdefault(re.sub(r"\(?\b[A-Z]\)|[\d.,]+", "0", re.sub(r"^\W?\d+", "", line)), []).append(line)
    return [f'"{f[0]}"' + (f" (and {len(f) - 1} like it)" if len(f) > 1 else "") for f in families.values()]


def _body(lines: list[str]) -> int:
    return next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), 0) + 1


def doubts(text: str) -> list[Doubt]:
    """A question for everything on the page that breaks its own pattern."""
    lines = text.split("\n")
    cards, out = _cards(lines), []
    counts = Counter(len(c.choices) for c in cards if c.choices)
    usual = counts.most_common(1)[0][0] if counts else 0
    above = Counter(t for c in cards for _, t in c.above[:1])
    for count, card in enumerate(cards, 1):
        out += _about_card(lines, card, count, usual, above)
    inside, level, body = False, 1, _body(lines)
    unsigned = not re.search(r"^authors:[ \t]*\S", "\n".join(lines[:body]), re.M)
    opening = next((n for n, l in enumerate(lines[body:], body + 1) if l.strip()), 0)      # may be the title
    for number, raw in enumerate(lines[body:], body + 1):
        if raw.startswith(":::"):
            inside = raw.strip() != ":::"
        if raw.startswith("#"):
            level = len(raw) - len(raw.lstrip("#"))
        words = _as_read(unescape_line(raw))
        note = EDITOR_NOTE.search(raw)
        if note:
            kept = "".join(m for m in ("**", "__", "==") if note[0].count(m) % 2)       # emphasis that ends inside the note
            rest = " ".join((raw[:note.start()].rstrip() + kept + raw[note.end():]).split())
            out.append(Doubt(number, number, f'"{_opening(note[0], 14)}" reads like a note to whoever puts the page online, not to its readers. Is it? (yes removes it)', rest))
            continue
        spoken = None if inside or raw.startswith(("#", "|", "caption:", ":::")) else next(((a, b) for a, b in _sentences(raw) if _to_someone(raw[a:b])), None)
        if spoken:
            rest = " ".join((raw[:spoken[0]] + raw[spoken[1]:]).split())
            out.append(Doubt(number, number, f'"{_opening(_as_read(unescape_line(raw[slice(*spoken)])), 30)}" Is this a comment left for the writer of the page, by a reviewer for example? '
                             '(yes removes it; no if the author says it to the students)', "" if re.fullmatch(r"(?:[-*]|\d+\.)?", rest) else rest))
            continue
        plain = re.sub(r"^#+ ", "", _bare(raw)).strip()
        below = next((l for l in lines[number:] if l.strip()), "")
        if number == opening and unsigned and HANDLE.fullmatch(plain) and below.startswith("#"):
            out.append(Doubt(number, number, f'the page opens with "{plain}" above its first heading. Is it the name of the author, not a word of the lesson? (yes moves it to the authors)', AUTHOR + plain))
            continue
        if not inside and BYLINE_RE.perhaps(plain):
            name = BYLINE_RE.pattern.match(plain)["names"].strip(" .")
            out.append(Doubt(number, number, f'"{_opening(plain, 14)}": does this say who wrote the page? (yes moves the name to the authors; no if it is part of the lesson)', AUTHOR + name))
            continue
        if not raw.startswith(":::") and CREDIT_RE.perhaps(plain):
            out.append(Doubt(number, number, f'"{_opening(plain, 14)}": does this only say who checked or edited the page? (yes removes it; no if it is part of the lesson)', ""))
            continue
        if number != opening and not re.match(r"\w+ \d+:", words) and not inside and not raw.startswith(("#", "caption:", "- ", "|", ":::")) and _is_label(words) and len(words.split()) > 1:
            below = next((l for l in lines[number:] if l.strip()), "")
            if re.fullmatch(r"(?:\$@[^$]*\$[\s.,;]*(?:and|or|for|,)?\s*)+", below.strip()):
                continue        # the formula completes the sentence
            following = _as_read(unescape_line(below))
            above = next((l for l in reversed(lines[body:number - 1]) if l.strip()), "")
            place = ", right under a picture (a credit or caption is no heading)" if above.startswith(("[image", "caption:")) else ""
            out.append(Doubt(number, number, f'"{words}" stands alone as plain text{place}, before "{_opening(following, 7)}". Is it a heading?', "#" * level + " " + _bare(raw)))
    kept: list[Doubt] = []
    for doubt in sorted(out, key=lambda d: d.line):
        if not kept or doubt.line > kept[-1].last:
            kept.append(doubt)          # overlapping ones are asked again once this one is settled
    return kept


def sheet(name: str, text: str, source_text: str) -> list[str]:
    """What only a reader of the whole page can judge: its headings, and what was left out."""
    lines = text.split("\n")
    headings = [f"{n} {l}" for n, l in enumerate(lines, 1) if re.match(r"#{1,3} ", l)]
    lost = _unplaced([" ".join(l.split()) for l in source_text.split("\n") if l.strip()], text)
    notes = [f"{name}:{n} {said[:160]}" for n, said in asides(text)]
    return (["Asides:", *notes] if notes else []) + (["Headings: " + "; ".join(headings)] if headings else []) + (["Source lines not on the page: " + ", ".join(lost[:20])] if lost else [])
