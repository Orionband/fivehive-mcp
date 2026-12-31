"""Where a list that lost its bullets starts and ends.

A line ending in ":" may introduce a list, a formula, or the next paragraph. Which one it is
shows in how alike the following lines are: items resemble each other in length, ending and
opening more than they resemble the text after them. The weights below say how much each
resemblance counts. They were fitted by logistic regression on the 2,500 passages after a colon in
four open textbooks (OpenStax biology, chemistry, calculus, physics), where the real lists are
known, so they describe how lists are written rather than any one document.
"""
from __future__ import annotations

import math
import re

MATH = re.compile(r"\$@?[^$]*\$")
LIMIT = 16
#        1, words, formula, ends in . ? : , | next line: length apart, same ending, opening, first word, both or neither formula, none
OPENS = (-1.43, -0.10, -3.09, 0.06, 2.04, 0.52, 1.20, -0.65, 0.66, 1.19, 0.81, 1.54, -1.95)
#        the same, then compared with the items so far, then: only one so far, how many (of 8), the last one ends in a comma
GOES_ON = (-0.86, 0.15, 0.08, -0.38, 1.49, 0.17, 0.60, -0.56, 1.17, -1.13, 1.04, 1.18, -2.45,
           -0.46, 1.92, 1.86, 1.76, -0.26, 1.43, -1.98, 1.31)


def _shape(text: str) -> tuple:
    """(length, ending, opening, first word, whether it is only a formula)"""
    words = MATH.sub(" $ ", text).split()
    end = text.rstrip()[-1:]
    return (math.log2(1 + len(words)), "." if end in {".", "!"} else end if end in "?:;," else "",
            "$" if words[:1] == ["$"] else "A" if text[:1].isupper() else "a", (words or [""])[0].lower(),
            not any(re.search("[A-Za-z]{2}", w) for w in words))


def _likeness(a: tuple, b: tuple, length: float) -> list:
    return [abs(a[0] - length), a[1] == b[1], a[2] == b[2], a[3] == b[3] != "$", a[4] == b[4]]


def _chance(items: list[tuple], line: tuple, following: tuple | None) -> float:
    """How likely this line is the next item."""
    seen = [1, line[0], line[4], line[1] == ".", line[1] == "?", line[1] == ":", line[1] in {",", ";"}]
    seen += _likeness(line, following, following[0]) + [0] if following else [0, 1, 1, 0, 1, 1]
    if items:
        seen += _likeness(line, items[-1], sum(i[0] for i in items) / len(items))
        seen += [len(items) == 1, min(len(items), 8) / 8, items[-1][1] in {",", ";"}]
    return 1 / (1 + math.exp(-sum(w * x for w, x in zip(GOES_ON if items else OPENS, seen))))


def items_after(texts: list[str]) -> int:
    """How many of the lines after a colon are items of one list: the likeliest number, 0 for none."""
    shapes = [_shape(t) for t in texts[:LIMIT + 1]]
    best, count, reached = 0.0, 0, 1.0
    for n in range(min(LIMIT, len(shapes)) + 1):
        more = 0.0 if n in {LIMIT, len(shapes)} else _chance(shapes[:n], shapes[n], shapes[n + 1] if n + 1 < len(shapes) else None)
        if reached * (1 - more) > best:
            best, count = reached * (1 - more), n
        reached *= more
    # Formulas alone are as often the steps of one calculation as a list.
    return count if count > 1 and not all(s[4] for s in shapes[:count]) else 0
