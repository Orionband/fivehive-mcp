"""The repair queue: what is left for judgement once conversion is done.

Conversion settles notation. Whatever it cannot settle becomes one short,
numbered item that shows only the damaged formula or sentence. A reply is
applied only when it renders and keeps the source's content, so the author
model never edits whole drafts, and cannot quietly change them either.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field

from .fhm.autofix import autofix_text, iter_math_spans
from .fhm.katex_check import render_errors
from .fhm.lint import Finding, lint
from .fhm.parse import parse_document
from .fhm.predraft import PASTED_TABLE, without_repeated_title
from .fhm.recover import _balance, balanced, bracket_problem, canonical

HEAD = "---\ntype: article\ntitle: Check\nauthors: Check\n---\n\n"
STYLE = re.compile(r"The number |Chemical formula ")
NESTED_CHEMISTRY = re.compile(r"\\ce\{(?:[^{}]|\{[^{}]*\})*\\ce\b")
STRUCTURE = {"left", "right", "displaystyle", "frac", "dfrac", "tfrac", "text", "textbf", "textit", "mathrm", "mathbf", "boldsymbol",
             "ce", "unit", "qty", "hline", "begin", "end", "array", "quad", "qquad", "limits", "operatorname", "big", "Big"}
SAME = {"rightarrow": "to", "longrightarrow": "to", "rightleftarrows": "rightleftharpoons", "leq": "le", "geq": "ge", "neq": "ne", "degree": "circ",
        "implies": "to", "Rightarrow": "to"}
SIGNS = {"−": "-", "–": "-", "×": "times", "·": "cdot", "→": "to", "≤": "le", "≥": "ge", "≠": "ne", "±": "pm", "π": "pi", "∞": "infty", "°": "circ",
         "θ": "theta", "μ": "mu", "µ": "mu", "Δ": "Delta", "⇌": "rightleftharpoons", "≈": "approx", "√": "sqrt", "’": "'", "′": "'"}


@dataclass
class Item:
    line: int
    kind: str            # formula | text | answer | lines | title
    problem: str
    current: str = ""
    start: int = 0       # character range in the draft, for formula and text items
    end: int = 0
    last_line: int = 0
    choices: list[str] = field(default_factory=list)
    hint: str = ""
    evident: str = ""        # the letter the explanation arrives at in so many words
    flagged: bool = False    # raised by a reader of the saved page, not by the checker


def atoms(text: str) -> list[str]:
    """What a passage says, without how it is typeset."""
    text = re.sub(r"\\begin\s*\{\w+\}(?:\{[^{}]*\})?|\\end\s*\{\w+\}|\\\\|&", " ", canonical(text))
    text = re.sub(r"<=>|<->", r"\\rightleftharpoons ", text)
    text = re.sub(r"-+>|=>", r"\\to ", text)
    out = []
    for m in re.finditer(r"\\([A-Za-z]+)|(\d+(?:\.\d+)?)|(\w)|([=<>+\-*/%′’'−–×·→≤≥≠±∞°⇌≈√])", text):
        if m[1]:
            if m[1] not in STRUCTURE:
                name = SAME.get(m[1], m[1])
                out += list(name) if name in {"sin", "cos", "tan", "ln", "log", "lim"} else [name]
        else:
            token = m[2] or m[3] or m[4]
            out.append(SIGNS.get(token, token))
    # A flattened fraction's slash and a stacked fraction say the same thing.
    return [t for t in out if t not in {"/", "_"}]


def content_change(old: str, new: str) -> str:
    """Describe values, signs or words that differ, or "" when only notation changed."""
    a, b = atoms(old), atoms(new)
    if a == b:
        return ""
    parts = []
    for tag, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            parts.append(f'"{" ".join(a[i:j]) or "nothing"}" became "{" ".join(b[k:l]) or "nothing"}"')
    return "; ".join(parts[:4])


def _offsets(text):
    starts = [0]
    for line in text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    return starts


def _sentences(line: str):
    """Sentence ranges that never cut a formula in two."""
    masked = re.sub(r"\$@[^$]*\$", lambda m: "x" * len(m[0]), line)
    start = 0
    for m in re.finditer(r"(?<=[.!?])\s+(?=[A-Z(“\"$x])", masked):
        yield start, m.start()
        start = m.end()
    yield start, len(line)


ACCENTED_WORD = re.compile(r"\\[bcdkrtuvH]\s*\{([^{}]{2,})\}")


def formula_problem(tex: str) -> str:
    accent = ACCENTED_WORD.search(tex)
    if accent:      # renders without an error, as a letter with a mark under it
        return f'"{accent[0]}" is an accent, which takes one letter; the command is damaged'
    if re.search(r"(?<!\\)(?<!\\[dt])(?:[dt]?frac|sqrt)(?!t|\w*ion)(?=[\w}({]|$)", tex):
        return "a command such as \\dfrac lost its backslash and braces"
    if NESTED_CHEMISTRY.search(tex):
        return r"one \ce{...} is nested inside another; a closing brace is misplaced"
    if not balanced(tex):
        extra = _balance(tex)
        return ("a closing brace is missing" if extra > 0 else "there is an extra closing brace" if extra < 0
                else r"\left and \right, or the braces, do not pair up")
    return bracket_problem(tex)


def answer_item(text: str, block: dict, problem: str = "the source marks no answer") -> Item:
    """A question whose correct choice has to be worked out, with everything the page says about it."""
    first = block["choices"][0]["line"]
    stem = " ".join(v for _, v in block["stem"]).strip()
    shared = " ".join(v for _, v in block["content"]).strip()
    if shared:
        stem = f"{shared[:300]} {stem}"        # "A solution has a pH of 6." belongs to every question on it
    # The reasoning about a choice often follows a repeat of the choice, so a long paragraph keeps its end.
    said = [v.strip() for _, v in block["explanation"] if v.strip()]
    room = max(160, 1400 // max(len(said), 1))
    why = "\n    ".join(v if len(v) <= room else v[:4] + "… " + v[-room:].split(" ", 1)[-1] for v in said[:10])
    item = (Item(block["line"], "answer", problem, stem if len(stem) <= 420 else stem[:120] + " … " + stem[-280:], first, block["choices"][-1]["line"],
                      choices=[c["text"][:160] for c in block["choices"]], hint=why))
    item.evident = _arrives_at(said, [c["text"] for c in block["choices"]])
    if not why:
        item.hint = TAUGHT + " / ".join(taught(text, stem + " " + " ".join(item.choices)))
    return item


def collect(text: str, findings: list[Finding], title_unknown: bool = False, settled=(), notes=()) -> list[Item]:
    """Turn checker findings into the fewest self-contained questions."""
    starts = _offsets(text)
    lines = text.split("\n")
    items: list[Item] = []
    covered: set[int] = set()
    code = [(m.start(), m.end()) for m in re.finditer(r"^```.*?^```", text, re.M | re.S)]
    spans = [(a, b, tex) for a, b, tex in iter_math_spans(text) if b is not None and not any(x <= a < y for x, y in code)]
    errors = render_errors([tex for _, _, tex in spans]) or {}
    for index, (a, b, tex) in enumerate(spans):
        message = formula_problem(tex) or errors.get(index, "")
        if not message:
            continue
        line = text.count("\n", 0, a) + 1
        before = text[starts[line - 1]:a].strip()[-60:]
        items.append(Item(line, "formula", message, text[a:b], a, b, hint=before))
        covered.add(line)
    for block in parse_document(text).blocks:
        if block["t"] == "question" and block["kind"] == "mcq" and sum(c["correct"] for c in block["choices"]) != 1 and len(block["choices"]) > 1:
            items.append(answer_item(text, block))
            covered.add(block["line"])
    for f in findings:
        if f.kind != "must_fix" or f.line in covered or f.message.startswith("Formula $@") or f.line < 1:
            continue
        # Style preferences and layout remarks are not damage.
        if re.search(r"Front matter needs a title|Article content remains after|must mark exactly one|Practice content remains|^The number |^Chemical formula ", f.message):
            continue
        last = max([int(n) for n in re.findall(r"\d+", (re.search(r"\(lines (\d+)–(\d+)\)", f.message) or [""])[0])] or [f.line])
        line = lines[f.line - 1] if f.line <= len(lines) else ""
        if f.line == 1 or line.startswith((":::", "#")) or not line.strip():
            items.append(Item(f.line, "lines", f.message, line, last_line=max(last, f.line)))
        else:
            for a, b in _sentences(line):
                left = [x for x in lint(HEAD + line[a:b] + "\n") if x.kind == "must_fix" and not STYLE.match(x.message)]
                if left:
                    items.append(Item(f.line, "text", left[0].message, line[a:b], starts[f.line - 1] + a, starts[f.line - 1] + b))
        covered.add(f.line)
    for note in notes:
        if note.startswith(PASTED_TABLE):
            opening = re.sub(r"\W", "", note[len(PASTED_TABLE):])[:24]
            at = next((n for n, l in enumerate(lines, 1) if opening and re.sub(r"\W", "", l).startswith(opening)), None)
            if at and not lines[at - 1].startswith("|"):
                stop = next((n for n in range(at, len(lines)) if lines[n].startswith(("#", ":::"))), len(lines))
                while stop > at and not lines[stop - 1].strip():
                    stop -= 1
                items = [i for i in items if not at <= i.line <= stop]
                items.append(Item(at, "lines", "a table was pasted here as running text; rewrite it as | cell | rows with a | --- | row under the header "
                                  "(<br> inside a cell), then any lines that follow the table. Everything you need is shown here", "\n".join(l for l in lines[at - 1:stop] if l.strip()), last_line=stop))
    if title_unknown:
        opening = [l for l in lines[lines.index("---", 1) + 1:] if l.strip() and not l.startswith(("[image", ":::", "topic:"))][:4]
        items.append(Item(0, "title", "the source has no title", hint=" / ".join(l[:90] for l in opening)))
    # Arrangement is asked about once the lines concerned are otherwise in order.
    from .recheck import doubts
    for doubt in doubts(text):
        if not any(i.line <= doubt.last and max(i.line, i.last_line) >= doubt.line for i in items):
            items.append(Item(doubt.line, "ask", doubt.question, "\n".join(lines[doubt.line - 1:doubt.last]), last_line=doubt.last, hint=doubt.fixed))
    pictures = pictured(text)
    if pictures:
        items.append(pictures)
    settled = set(settled)
    return [i for i in items if signature(i) not in settled]


def signature(item: Item) -> str:
    if item.problem.startswith("a table was pasted"):
        return "pasted table"
    return f"{item.kind}:{item.current}:{item.problem if item.kind == 'lines' else ''}"


def show(item: Item, name: str) -> str:
    if item.kind == "ask":
        return f"[{name}] yes or no: {item.problem}"
    if item.kind == "formula":
        lead = f'\n  after: "...{item.hint}"' if re.search(r"\w{2}", item.hint) else ""
        return f"[{name}] formula: {item.problem}{lead}\n  {item.current}"
    if item.kind == "text":
        return f"[{name}] sentence: {item.problem}\n  {item.current}"
    if item.kind == "answer":
        options = "\n".join(f"  {chr(65 + i)}. {c}" for i, c in enumerate(item.choices))
        passages = item.hint[len(TAUGHT):] if item.hint.startswith(TAUGHT) else ""
        why = (f"\n  explanation: {item.hint}" if item.hint and not item.hint.startswith(TAUGHT)
               else "\n  (no explanation supplied; answer from what the document teaches" + (f': "{passages}")' if passages else ")"))
        return f"[{name}] answer: {item.problem}\n  {item.current}\n{options}{why}"
    if item.kind == "pictures":
        return (f"[{name}] pictures: the {item.problem}. Open {item.hint} (each picture is labelled with its number) and type every question as it is shown, "
                "word for word, one card per picture in this order. Send all of them as one text:\n  ::: question mcq\n  topic:\n  the question, math as $@...$\n  - [ ] choice\n  - [x] the choice the picture marks as correct\n"
                "  explanation:\n  the explanation in the picture\n  :::\nPut [image N] into a question only if it has a drawing that must stay. If the pictures are not questions, keep.")
    if item.kind == "title":
        return f"[{name}] title: {item.problem}. Write a short one that says what the page is about. The document opens: {item.hint}"
    if item.line == 1:
        return f"[{name}] missing: {item.problem} Send as text only what is missing; it is added at the end of the page."
    span = f"{item.line}-{item.last_line}" if item.last_line > item.line else str(item.line)
    return f"[{name}] lines {span}: {item.problem}\n{item.current[:6000]}"


def tidy(value: str) -> str:
    value = value.strip()
    if value.startswith("$") and not value.startswith("$@"):
        value = "$@" + value.lstrip("$")
    return value


def _in_math(text: str) -> Counter:
    return Counter(a for _, end, tex in iter_math_spans(text) if end is not None for a in atoms(tex) if not (len(a) == 1 and a.isalpha()))


LABEL_WORDS = 8     # longer text is content, which a check may move but never delete


def _unmarked(text: str) -> str:
    """Lines without the marks that say what each one is, which a rearrangement may change."""
    text = re.sub(r"^(?::::.*|\s*(?:topic|content|stem|explanation|caption|stimulus|directions):|#{1,3} |\s*- (?:\[[ xX]\] )?|\d+\. )", "", text, flags=re.M)
    return re.sub(r"\*\*|__", "", text)


def _arrives_at(explanation: list[str], choices: list[str]) -> str:
    """The choice an explanation ends on: its last line is that choice, or names its letter."""
    if not explanation:
        return ""
    letters = "ABCDEFGHIJ"[:len(choices)]
    named = set(re.findall(r"\b(?:answer|which) is (?:\$@)?\(?([A-J])\)?(?![A-Za-z'’])", explanation[-1]))
    if len(named) == 1 and named <= set(letters):
        return named.pop()
    last = atoms(explanation[-1])
    same = [letter for letter, choice in zip(letters, choices) if last and atoms(choice) == last]
    return same[0] if len(same) == 1 else ""


def unsupported(item: Item, letter: str) -> str:
    """Why an inferred answer looks wrong: the explanation repeats what other choices say and this one does not."""
    if not item.hint or item.hint.startswith(TAUGHT) or ord(letter) - 65 >= len(item.choices):
        return ""
    words = lambda text: re.findall(r"[a-z0-9]+", text.lower())
    said = " " + " ".join(words(item.hint)) + " "

    def shared(choice: str) -> str:
        own = words(choice)
        runs = [" ".join(own[a:b]) for a in range(len(own)) for b in range(len(own), a, -1) if f" {' '.join(own[a:b])} " in said]
        return max(runs, key=lambda r: len(r.split()), default="")
    found = [shared(c) for c in item.choices]
    longest = max(found, key=lambda r: len(r.split()))
    if len(longest.split()) < 6 or len(longest.split()) - len(found[ord(letter) - 65].split()) < 3:
        return ""
    others = " and ".join(chr(65 + k) for k, r in enumerate(found) if r == longest)
    return (f'the explanation says "{longest}", as {others} {"do" if " and " in others else "does"} and {letter} does not. Read the question and these choices again, '
            f"then send the letter; {letter} once more only if the explanation calls the others wrong")


TAUGHT = "taught: "


def taught(text: str, question: str) -> list[str]:
    """The sentences of the page, outside its questions, that share the most telling words with a question."""
    words = lambda value: set(re.findall(r"[a-z]{4,}", value.lower()))
    said, inside = [], False
    for line in text.split("---", 2)[-1].split("\n"):
        if line.startswith(":::"):
            inside = line.strip() != ":::"
        elif not inside and not line.startswith(("#", "[", "|", "caption:")):
            said += [s.strip(" -*_") for s in re.split(r"(?<=[.!?])\s+", line) if len(s.split()) > 5]
    seen, asked = Counter(w for s in said for w in words(s)), words(question)
    score = lambda s: sum(1 / seen[w] for w in words(s) & asked)
    best = sorted((s for s in said if len(words(s) & asked) > 1), key=score, reverse=True)[:2]
    return [s if len(s) < 320 else s[:320] + "…" for s in best]


NO_TITLE = "a page cannot do without a title; write a short one that says what it is about"


def judge(item: Item, reply: dict) -> tuple[str | None, str]:
    """(replacement text, "") when acceptable, else (None, reason to try again)."""
    if item.kind == "answer":
        letter = (reply.get("answer") or reply.get("text") or "").strip().upper().rstrip(".")
        if re.fullmatch(r"[A-J]", letter) and ord(letter) - 65 < len(item.choices):
            return letter, ""
        return None, f"give one letter A-{chr(64 + len(item.choices))} as answer, or keep with the reason it cannot be determined"
    if item.kind == "ask":
        said = (reply.get("answer") or reply.get("text") or "").strip().lower().rstrip(".")
        return (item.hint, "") if said == "yes" else (None, "answer yes or no")
    text = reply.get("text")
    if item.kind == "pictures":
        return judge_pictures(item, text) if (text or "").strip() else (None, "no questions were given")
    if (reply.get("remove") or "").strip() and not text:
        if item.kind not in {"text", "lines"} or len(_unmarked(item.current).split()) > LABEL_WORDS:
            return None, f"only a stray label of up to {LABEL_WORDS} words can be removed; for anything longer send text with the lines rearranged"
        return "", ""
    if not text or not text.strip():
        return None, "no replacement text was given"
    if item.kind == "title":
        if not re.search(r"[^\W\d_]{3}", text):
            return None, NO_TITLE
        return re.sub(r"\s+", " ", text).strip(), ""
    if item.kind == "lines" and item.last_line > item.line:
        # Cells may move, so compare what is said rather than its order.
        old, new = Counter(atoms(_unmarked(item.current))), Counter(atoms(_unmarked(re.sub(r"\|[ :|-]+\||<br>", " ", text))))
        lost, added = old - new, Counter(t for t in new if t not in old)     # a label may be repeated per column
        if re.search(r"[‹›⟨⟩]", text) and not re.search(r"[‹›⟨⟩]", item.current):
            return None, "‹ and › only mark formulas in the checks; write formulas as $@...$ in LaTeX"
        if (lost or added) and not (reply.get("changed") or "").strip():
            return None, f"content changed: lost {' '.join(list(lost.elements())[:12]) or 'nothing'}; added {' '.join(list(added.elements())[:12]) or 'nothing'}"
    text = tidy(text) if item.kind == "formula" else text.strip("\n")
    if item.kind == "formula" and not text.startswith("$@"):
        text = "$@" + text
    if item.kind == "formula" and not text.endswith("$"):
        text += "$"
    if item.kind in {"formula", "text", "lines"} and any(tex.count("?") for _, _, tex in iter_math_spans(text)) and "?" not in item.current:
        return None, "a question mark is no value; keep every value the source shows and only arrange the braces around them"
    if item.kind in {"formula", "text"}:
        text = " ".join(text.split("\n"))
        text, _ = autofix_text(text)
        bodies = [tex for _, end, tex in iter_math_spans(text) if end is not None]
        for tex in bodies:
            if formula_problem(tex):
                return None, formula_problem(tex)
        failed = render_errors(bodies)
        if failed:
            return None, "does not render: " + next(iter(failed.values()))
        left = [f for f in lint(HEAD + text + "\n") if f.kind == "must_fix" and not STYLE.match(f.message)]
        if left:
            return None, left[0].message
        if re.search(r"[‹›⟨⟩]\??", text) and not re.search(r"[‹›⟨⟩]", item.current):
            return None, "‹ and › only mark formulas in the final read; write formulas as $@...$ in LaTeX"
        for mark, name in (("**", "bold"), ("__", "underline"), ("==", "highlight"), ("](", "links")):
            if text.count(mark) < item.current.count(mark):
                return None, f"the {name} formatting was lost; keep its {mark} marks"
        change = content_change(item.current, text)
        if change and not (reply.get("changed") or "").strip():
            return None, (f"content changed: {change}. Restore it, or if the damage itself lost those characters, "
                          "send the same text again with changed set to the reason")
        # Words may leave a formula. Its numbers, signs and symbols may not become plain text.
        demoted = _in_math(item.current) - _in_math(text)
        if demoted and not change:
            return None, f"{' '.join(list(demoted.elements())[:6])} was taken out of math; keep it inside $@...$"
    return text, ""


def apply(text: str, accepted: list[tuple[Item, str]]) -> str:
    """Apply accepted replies; positions all refer to the same draft."""
    from .recheck import AUTHOR
    edits, title = [], ""
    starts = _offsets(text)
    for item, value in accepted:
        if value == "" and item.kind == "text":
            edits.append((starts[item.line - 1], starts[item.line] - 1, ""))      # with its # or list mark
        elif item.kind in {"formula", "text"}:
            edits.append((item.start, item.end, value))
        elif item.kind == "lines" and item.line == 1:       # something missing from the page; line 1 only stands for the page
            text = text.rstrip("\n") + "\n\n" + value.strip("\n") + "\n"
        elif item.kind == "ask" and value.startswith(AUTHOR):
            edits.append((starts[item.line - 1], starts[item.line] - 1, ""))
            m = re.search(r"^authors:[ \t]*(.*)$", text, re.M)
            if m:
                edits.append((m.start(), m.end(), "authors: " + ", ".join(p for p in (m[1].strip(), value[len(AUTHOR):]) if p)))
        elif item.kind in {"lines", "ask", "pictures"}:
            edits.append((starts[item.line - 1], starts[max(item.line, item.last_line)] - 1, value))
        elif item.kind == "answer":
            seen = -1
            for n in range(item.start, item.end + 1):
                a, b = starts[n - 1], starts[n] - 1
                m = re.match(r"- \[[ xX]\]", text[a:b])
                if m:
                    seen += 1
                    edits.append((a, a + m.end(), "- [x]" if seen == ord(value) - 65 else "- [ ]"))
        elif item.kind == "title":
            m = re.search(r"^title:.*$", text, re.M)
            edits.append((m.start(), m.end(), "title: " + value))
            title = value
    for a, b, value in sorted(edits, reverse=True):
        text = text[:a] + value + text[b:]
    # A question whose only shared text was a removed label has no shared text.
    text = re.sub(r"^content:\n\s*stem:\n", "", text, flags=re.M)
    return without_repeated_title(text, title)


def unkey(text: str, item: Item) -> str:
    """A question whose answer nobody can tell keeps its card as an open question. Its choices are listed; none is marked."""
    lines = text.split("\n")
    end = next(n for n in range(item.line, len(lines)) if lines[n].strip() == ":::")
    out, letter, explained = ["::: question frq"], 0, False
    for line in lines[item.line:end]:
        choice = re.match(r"- \[[ xX]\]\s*(.*)", line)
        if choice:
            out.append(f"{chr(65 + letter)}. {choice[1]}")
            letter += 1
        elif not re.match(r"(?:stem|content):\s*$", line):
            explained = explained or line.startswith("explanation:")
            out.append(line)
    return "\n".join(lines[:item.line - 1] + out + [] + ([] if explained else ["explanation:"]) + lines[end:])


PICTURES = "practice questions exist only as pictures"


def pictured(text: str) -> Item | None:
    """Pictures without a word between them that make up a whole practice section are screenshots of its questions."""
    from .fhm.source_layout import PRACTICE_HEADING_RE
    blocks = parse_document(text).blocks
    if parse_document(text).meta.get("type") != "article":
        return None
    for k, head in enumerate(blocks):
        name = re.sub(r"\s+(?:section|time)$", "", str(head.get("text", "")).strip(" *_:#"), flags=re.I)
        if head["t"] not in {"heading", "para"} or not PRACTICE_HEADING_RE.match(name):
            continue
        run = []
        for b in blocks[k + 1:]:
            if b["t"] != "image" or b.get("caption"):
                break
            run.append(b)
        after = blocks[k + 1 + len(run)] if k + 1 + len(run) < len(blocks) else None
        if run and (after is None or after["t"] == "heading"):
            shown = "\n".join(f"[image {b['n']}]" for b in run)
            return Item(run[0]["line"], "pictures", PICTURES, shown, last_line=run[-1]["end"])
    return None


def judge_pictures(item: Item, value: str) -> tuple[str | None, str]:
    """Typed questions are cards with one key each, at most one per picture, and every formula displays."""
    value = value.strip("\n")
    value, _ = autofix_text(HEAD + value + "\n")
    doc = parse_document(value)
    cards = [b for b in doc.blocks if b["t"] == "question"]
    pictures = item.current.count("[image ")
    if not cards or len(cards) != len(doc.blocks) or doc.problems:
        return None, "send only question cards: ::: question mcq / topic: / the question / - [ ] or - [x] choices / explanation: / :::" + (f" ({doc.problems[0].message})" if doc.problems else "")
    if len(cards) != pictures:
        return None, f"{pictures} pictures but {len(cards)} questions; every picture is one question"
    for n, card in enumerate(cards, 1):
        if card["kind"] != "frq" and (len(card["choices"]) < 2 or sum(c["correct"] for c in card["choices"]) != 1):
            return None, f"question {n} needs its choices, exactly one of them marked [x]"
    bodies = [tex for _, end, tex in iter_math_spans(value) if end is not None]
    failed = render_errors(bodies)
    wrong = next((formula_problem(tex) for tex in bodies if formula_problem(tex)), "") or (next(iter(failed.values())) if failed else "")
    if wrong:
        return None, "a formula does not display: " + wrong
    return value[len(HEAD):].strip("\n"), ""
