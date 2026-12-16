"""The wake word, checked on what Whisper wrote: it must open the utterance and sound within one letter of it."""

from __future__ import annotations

_PUNCT = set(" \t,.!?~…'\"-")
_INITIAL = "ㄱㄲㄴㄷㄸㄴㅁㅂㅃㅅㅆ ㅈㅉㅊㅋㅌㅍㅎ"  # ㄹ heard as ㄴ, a silent ㅇ dropped
_MEDIAL = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_FINAL = ["", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"]
# A glide is its two vowels (ㅕ = ㅣ + ㅓ), so 언년아 and Whisper's 언니어나 sound the same; ㅔ and ㅐ merged.
_GLIDES = {"ㅑ": "ㅣㅏ", "ㅕ": "ㅣㅓ", "ㅛ": "ㅣㅗ", "ㅠ": "ㅣㅜ", "ㅒ": "ㅣㅐ", "ㅖ": "ㅣㅐ", "ㅔ": "ㅐ", "ㅘ": "ㅗㅏ",
           "ㅙ": "ㅗㅐ", "ㅚ": "ㅗㅐ", "ㅝ": "ㅜㅓ", "ㅞ": "ㅜㅐ", "ㅟ": "ㅜㅣ", "ㅢ": "ㅡㅣ"}


def sounds(text: str) -> str:
    """Hangul as the letters you hear: syllables split into consonants and plain vowels, other characters kept."""
    out = []
    for ch in text:
        code = ord(ch) - 0xAC00
        if not 0 <= code < 11172:
            out.append(ch)
            continue
        vowel = _MEDIAL[code % 588 // 28]
        out.append(_INITIAL[code // 588].strip() + _GLIDES.get(vowel, vowel) + _FINAL[code % 28])
    return "".join(out)


def edits(a: str, b: str) -> int:
    """Levenshtein distance."""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def wake_command(text: str, wake: str, max_edits: int = 1) -> str | None:
    """What follows the wake word when `text` opens with it ("" for the bare word), or None when it does not.

    The opening, without spaces, is compared over one syllable fewer to one more than the wake word, against the word
    and its calling form (언년이 -> 언년아, 노바 -> 노바야), so Whisper's splits and spellings still count."""
    chars = [(i, c) for i, c in enumerate(text) if c not in _PUNCT]
    targets = {sounds(wake), sounds(wake[:-1] + "아" if wake.endswith("이") else wake + "야")}
    best: tuple[int, int] | None = None
    for n in range(max(1, len(wake) - 1), len(wake) + 2):
        if n > len(chars):
            break
        heard = sounds("".join(c for _, c in chars[:n]))
        d = min(edits(heard, t) for t in targets)
        if d <= max_edits and (best is None or d <= best[0]):
            best = (d, n)
    if best is None:
        return None
    end = chars[best[1] - 1][0] + 1
    return text[end:].strip("".join(_PUNCT))
