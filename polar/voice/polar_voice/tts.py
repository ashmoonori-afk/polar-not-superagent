"""Korean speech: Supertonic 3 on the CPU, or macOS `say -v Yuna` when Supertonic cannot load."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from .fillers import read_wav

SUPERTONIC_RATE = 44100  # the rate the fillers are recorded at, so a fallback voice plays at it too


class Supertonic:
    def __init__(self, voice: str = "F3") -> None:
        from supertonic import TTS

        self._tts = TTS(auto_download=True)  # first run downloads ~400 MB into ~/.cache/supertonic3, then offline
        self._style = self._tts.get_voice_style(voice_name=voice)
        self.rate = int(self._tts.sample_rate)

    def __call__(self, text: str, fast: bool = False) -> np.ndarray:
        # 5 steps instead of 8 nearly halves the time (1.13 s -> 0.63 s for a 3.9 s sentence): used for the first sentence.
        wav, _duration = self._tts.synthesize(text, voice_style=self._style, lang="ko", total_steps=5 if fast else 8)
        return np.asarray(wav, dtype=np.float32).reshape(-1)


class Say:
    """macOS `say` with the Korean system voice; lower quality, no download."""

    rate = SUPERTONIC_RATE

    def __call__(self, text: str, fast: bool = False) -> np.ndarray:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "say.wav"
            subprocess.run(
                ["say", "-v", "Yuna", "--file-format=WAVE", f"--data-format=LEI16@{self.rate}", "-o", str(out), text],
                check=True,
            )
            return read_wav(out)[0]


def load(voice: str) -> Supertonic | Say:
    try:
        return Supertonic(voice)
    except Exception as e:  # missing package, failed download, broken model: fall back, but say why
        if shutil.which("say") is None:
            raise
        print(f"VOICE fallback to macOS say -v Yuna: Supertonic did not load ({e})", file=sys.stderr)
        return Say()
