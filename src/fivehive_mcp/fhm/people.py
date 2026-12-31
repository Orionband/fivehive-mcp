"""Who wrote or checked a page.

"Edited by Marc Mao" is about the document, "Edited genes are inherited by offspring" is
about its subject. The words in front are the same, so what decides is whether names follow.
Only a line that is certain is taken off the page, and the user is told. A line that may be
either stays where it is and is asked about.
"""
from __future__ import annotations

import re

WROTE = re.compile(r"^(?:(?P<sure>written|authored)\s+by|(?P<label>authors?)\s*:|(?:created|made|compiled)\s+by)\s+(?P<names>.+)$", re.I | re.S)
CHECKED = re.compile(r"^(?P<verb>(?:(?:peer|edit|review|check|proofread)(?:ed|ers?|ors?)?\b[\s/&,-]*(?:and\s+)?)+)(?:(?:lvl|level|round)?\s*\d+)?\s*(?:by\b|:)\s*:?\s*(?P<names>.+)$", re.I | re.S)
SPLIT = re.compile(r"\s*[,;&/]\s*|\s+and\s+|\s+(?=(?:peer[- ]?)?(?:review|check|edit|proofread)(?:ed|er|or)\b)", re.I)
LEAD = re.compile(r"^(?:and\s+)?(?:(?:peer|edit|review|check|proofread)(?:ed|ers?|ors?)?[\s/-]*)+(?:(?:lvl|level|round)?\s*\d+)?\s*(?:by\b|:)?\s*:?\s*", re.I)
EDGE = " .!?*~()[]\"'“”‘’:"
PARTICLES = {"de", "da", "del", "der", "di", "du", "la", "le", "van", "von", "bin", "al", "el"}
HANDLE = re.compile(r"(?=\S{5,}$)(?:[a-z][\w.-]*|[\w.-]*\d[\w.-]*)")


def _name(part: str) -> int:
    """2: written like a name (Marc Mao, J. Doe, hub34); 1: one plain word, which may be a handle; 0: other words."""
    words = part.strip(EDGE).split()
    if not 0 < len(words) <= 4:
        return 0
    like = [bool(re.fullmatch(r"[A-Z][\w.'’-]*", w) or re.search(r"[A-Za-z][\w.-]*\d|_", w)) or w.lower() in PARTICLES for w in words]
    return 2 if all(like) and words[0].lower() not in PARTICLES else int(len(words) == 1 and words[0].isascii() and words[0].isalnum())


def _names(text: str) -> int:
    parts = [LEAD.sub("", p) for p in SPLIT.split(re.sub(r"(?:\s+and|[,&])\s*$", "", " ".join(text.split()))) if p and p.strip(EDGE)]
    parts = [p for p in parts if p.strip(EDGE)]
    marks = [_name(p) for p in parts]
    return 0 if not marks or 0 in marks else 2 if 2 in marks else 1


class Credit:
    """Matches a line like a pattern does, but only when it surely names people. `perhaps` tells the rest."""

    def __init__(self, pattern: re.Pattern):
        self.pattern = pattern

    def _sureness(self, text: str) -> int:
        found = self.pattern.match(text.strip())
        if not found:
            return 0
        names, groups = _names(found["names"]), found.groupdict()
        # "Written by" and "Author:" speak of a text, "peer review" of nothing else. "Review: Limits" may be a heading.
        about_text = groups.get("sure") or groups.get("label") or re.match(r"peer", groups.get("verb") or "", re.I)
        titled = groups.get("verb") and not re.search(r"\bby\b", found[0][:found.start("names")], re.I) and not re.search(r"(?:ed|ers?|ors?)[\s\d]*$", groups["verb"].strip(), re.I)
        if names == 2 and (titled or "sure" in groups) and not about_text:
            return 1        # "Created by" goes with erosion as well as with Erika
        return 2 if names == 2 or names and about_text else names

    def match(self, text: str):
        return self.pattern.match(text.strip()) if self._sureness(text) == 2 else None

    def perhaps(self, text: str) -> bool:
        return self._sureness(text) == 1


BYLINE = Credit(WROTE)
CREDIT = Credit(CHECKED)
