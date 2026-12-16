"""Short pre-recorded Korean fillers that cover the wait between the owner's question and the agent's answer."""

from __future__ import annotations

import random
import wave
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np

# File stem -> what the clip says. The clips are made once with `python -m polar_voice fillers` and committed.
FILLERS = {"eum": "음..", "jamsiman": "잠시만요.", "aha": "아하..", "geureonikka": "그러니까.."}
DIR = Path(__file__).resolve().parent.parent / "fillers"


class FillerPicker:
    """Picks a filler at random, never the same one twice in a row."""

    def __init__(self, names: Iterable[str], rng: random.Random | None = None) -> None:
        self._names = list(names)
        self._rng = rng or random.Random()
        self._last: str | None = None

    def next(self) -> str:
        name = self._rng.choice([n for n in self._names if n != self._last] or self._names)
        self._last = name
        return name


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """A 16-bit mono WAV file as float32 samples in [-1, 1] and its sample rate."""
    with wave.open(str(path), "rb") as f:
        if f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise ValueError(f"{path}: expected 16-bit mono WAV")
        data = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")
        return data.astype(np.float32) / 32768.0, f.getframerate()


def write_wav(path: Path, audio: np.ndarray, rate: int) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm.tobytes())


def trim(audio: np.ndarray, rate: int, floor: float = 0.01, pad_s: float = 0.03) -> np.ndarray:
    """Cut the silence the synthesizer leaves around a clip, keeping a short pad so the edges do not click."""
    loud = np.flatnonzero(np.abs(audio) > floor)
    if loud.size == 0:
        return audio
    pad = int(pad_s * rate)
    return audio[max(0, loud[0] - pad) : loud[-1] + pad]


def load(rate: int) -> dict[str, np.ndarray]:
    clips: dict[str, np.ndarray] = {}
    for name in FILLERS:
        audio, clip_rate = read_wav(DIR / f"{name}.wav")
        if clip_rate != rate:
            raise ValueError(f"filler {name} is {clip_rate} Hz but the voice plays at {rate} Hz")
        clips[name] = audio
    return clips


def generate(synthesize: Callable[[str], np.ndarray], rate: int) -> list[Path]:
    DIR.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in FILLERS.items():
        path = DIR / f"{name}.wav"
        write_wav(path, trim(synthesize(text), rate), rate)
        written.append(path)
    return written
