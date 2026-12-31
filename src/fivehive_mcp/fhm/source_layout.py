"""Shared source-layout patterns for controls, bylines, and practice headings."""
import re

CONTROLS = ('Add row above', 'Add row below', 'Delete row',
            'Add column to left', 'Add column to right', 'Delete column')

PRACTICE_HEADING_RE = re.compile(
    r'^(?:(?:free.response|multiple.choice)\s+)?'
    r'(?:practice(?:\s+(?:questions?|problems?))?|review\s+(?:questions?|problems?)|exercises?|check\s+your\s+understanding)'
    r'\s*:?$',
    re.I,
)


def is_author_byline(text: str, authors: str) -> bool:
    """Remove a duplicate only after the author is explicitly established."""
    author=authors.strip().casefold().rstrip('.')
    if not author:
        return False
    return text.strip().casefold().rstrip('.') in {author, 'written by '+author,
        'authored by '+author, 'by '+author}


def without_editor_controls(text: str) -> str:
    if re.fullmatch(r'\s*(?:(?:made|created|drawn|credit|source|image|photo|picture|by|from)\b.{0,80}\s)?Select an Image\s*', text, re.I):      # the button under a picture, copied along with its caption
        text = re.sub(r'\s*Select an Image\s*$', '', text)
    start = text.find(CONTROLS[0])
    if start < 0:
        return text
    tail = text[start:].strip()
    commands = 0
    while tail:
        command = next((c for c in CONTROLS if tail.startswith(c)), None)
        if command is None:
            return text
        commands += 1
        tail = tail[len(command):].lstrip()
    # A menu sequence is strong evidence; a sentence mentioning one command
    # is not. Remove only a fully recognized suffix, retaining preceding cells.
    return text[:start].rstrip() if commands >= 2 else text
