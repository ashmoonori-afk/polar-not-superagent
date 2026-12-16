"""Turn an agent's written reply into short sentences that can be spoken one at a time."""

from __future__ import annotations

import re

# A sentence ends at . ! ? or an ellipsis followed by space, or at a line break.
_END = re.compile(r"(?<=[.!?…])\s+|\n+")
# A fragment shorter than this ("네.") is joined to the next one: alone it adds a pause longer than itself.
MIN_CHARS = 8


def spoken(text: str) -> str:
    """Drop what is written but never said: markdown marks, list bullets, link targets and bare URLs."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"(?m)^\s*(#+|[-*•]|\d+\.)\s+", "", text)
    text = re.sub(r"[`*_>|]", "", text)
    return re.sub(r"[ \t]+", " ", text)


def sentences(text: str) -> list[str]:
    """The reply as speakable sentences, in order, none shorter than MIN_CHARS unless the whole reply is."""
    out: list[str] = []
    carry = ""
    for part in _END.split(spoken(text)):
        part = part.strip()
        if not part:
            continue
        carry = f"{carry} {part}" if carry else part
        if len(carry) >= MIN_CHARS:
            out.append(carry)
            carry = ""
    if carry:
        if out:
            out[-1] = f"{out[-1]} {carry}"
        else:
            out.append(carry)
    return out
