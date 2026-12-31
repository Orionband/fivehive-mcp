"""What different AI clients do to a tool call, and how the port survives it.

Many clients give up on a call after about a minute and cut long results out of the middle, without telling the model.
So work goes on in the background when it takes longer than a client waits, asking again joins it instead of starting it twice,
and the final read carries words that show which parts of it arrived. A client known to do neither is spared all of this.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as NotYet

ROOMY = {"claude-code"}         # waits for hours and shows long results whole
REPLY_SECONDS = 45              # the shortest usual limit is a minute
PART = 4_000                    # characters under one word; a cut worth noticing is longer
WORDS = ("amber apple arrow bacon badge basil beach berry birch blade bread brick brush cabin camel candy canoe cedar chalk cherry cliff cloud clover coral "
         "cotton crane daisy delta eagle ember fern flute forest frost garden ginger grape harbor hazel honey ivory jacket jade kettle lemon lilac linen "
         "maple marble meadow melon mint olive onion orchid paper peach pearl pepper piano pine plum pocket quartz raven ribbon river saddle sage "
         "salmon silver spruce tiger tulip velvet violet walnut willow window").split()

tight = False       # whether this process serves a client whose limits are not known; it serves one at a time

_queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fivehive-port")      # one piece of work at a time, as when the client waits
_guard = threading.Lock()
_running: dict[str, Future] = {}


def name_of(ctx) -> str:
    """The client's own name for itself, or "" when it does not say."""
    forced = os.getenv("FIVEHIVE_MCP_CLIENT")
    if forced is not None:
        return forced
    try:
        return ctx.session.client_params.client_info.name or ""
    except AttributeError:
        return ""


def roomy(ctx) -> bool:
    return name_of(ctx).lower() in ROOMY


def meet(ctx) -> None:
    global tight
    if ctx is not None:
        tight = not roomy(ctx)


def _seconds() -> float:
    try:
        return max(0.0, float(os.environ["FIVEHIVE_MCP_REPLY_SECONDS"]))
    except (KeyError, ValueError):
        return REPLY_SECONDS


def _wait(key: str, future: Future, waiting):
    limit = _seconds()
    try:
        result = future.result(timeout=limit or None)
    except NotYet:
        return waiting()
    except BaseException:
        _forget(key, future)
        raise
    _forget(key, future)
    return result


def _forget(key: str, future: Future) -> None:
    with _guard:
        if _running.get(key) is future:
            del _running[key]


def run(ctx, tool: str, arguments, work, waiting):
    """Do the work, or say that it goes on when the client would stop waiting. The same call again waits for the same work."""
    meet(ctx)
    if ctx is None or not tight:
        return work()
    key = hashlib.sha256(json.dumps([tool, arguments], sort_keys=True, default=str).encode()).hexdigest()
    with _guard:
        future = _running.get(key)
        if future is None:
            future = _running[key] = _queue.submit(work)
    return _wait(key, future, waiting)


def pending(waiting):
    """The reply that was still to come, or None when nothing is running."""
    with _guard:
        first = next(iter(_running.items()), None)
    return _wait(*first, waiting) if first else None


def parts(page: str) -> list[str]:
    """A page cut at line ends into pieces a client could lose."""
    out, piece = [], ""
    for line in page.split("\n"):
        if piece and len(piece) + len(line) > PART:
            out.append(piece)
            piece = ""
        piece += line + "\n"
    return out + [piece] if piece.strip() else out


def word(part: str, taken) -> str:
    """A word for this part that no other part has."""
    first = int(hashlib.sha256(part.encode()).hexdigest(), 16)
    free = [w for w in WORDS if w not in taken] or WORDS
    return free[first % len(free)]
