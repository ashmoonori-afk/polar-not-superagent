"""Microphone frames, end-of-utterance and barge-in detection, and an output stream that can be cut mid-word."""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Any, cast

import numpy as np
import sounddevice as sd

MIC_RATE = 16000
FRAME = 320  # 20 ms at 16 kHz
FRAME_S = FRAME / MIC_RATE


def level(block: np.ndarray) -> float:
    return float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))


class Endpointer:
    """Ends an utterance after speech followed by `end_s` of quiet; gives up when nothing is said within `wait_s`."""

    def __init__(self, threshold: float, end_s: float = 0.8, wait_s: float = 5.0, max_s: float = 30.0) -> None:
        self.threshold = threshold
        self.heard = False
        self._end, self._wait, self._max = round(end_s / FRAME_S), round(wait_s / FRAME_S), round(max_s / FRAME_S)
        self._quiet = 0
        self._frames = 0

    def feed(self, loudness: float) -> bool:
        """True once the utterance is over."""
        self._frames += 1
        if loudness > self.threshold:
            self.heard = True
            self._quiet = 0
        else:
            self._quiet += 1
        return self._frames >= self._max or self._quiet >= (self._end if self.heard else self._wait)


class BargeIn:
    """Fires when the owner talks over an answer: `hold_s` of sound (a click or a cough is shorter) above `threshold`
    plus the answer's own echo. The echo is learned per answer as the loudest microphone/speaker ratio over its first
    `learn_s` of sound, while the owner is still listening; with headphones it stays near 0."""

    def __init__(self, threshold: float, hold_s: float = 0.2, learn_s: float = 0.5) -> None:
        self.threshold = threshold
        self.onset: float | None = None
        self.echo = 0.0
        self._need = round(hold_s / FRAME_S)
        self._learn = round(learn_s / FRAME_S)
        self._run = 0

    def feed(self, loudness: float, stamp: float, speaker: float = 0.0) -> bool:
        if speaker > 1.0 and self._learn > 0:
            self._learn -= 1
            self.echo = max(self.echo, loudness / speaker)
            return False
        if loudness <= self.threshold + 2.0 * self.echo * speaker:
            self._run = 0
            return False
        if self._run == 0:
            self.onset = stamp
        self._run += 1
        return self._run >= self._need


class Mic:
    """The input device as a queue of (capture time, 20 ms int16 frame); times are time.monotonic() seconds."""

    def __init__(self, device: int | str | None = None) -> None:
        self.frames: queue.Queue[tuple[float, np.ndarray]] = queue.Queue()
        self._stream = sd.InputStream(
            samplerate=MIC_RATE, channels=1, dtype="int16", blocksize=FRAME, device=device, latency="low",
            callback=self._on_block,
        )
        self.latency = cast(float, self._stream.latency)

    def _on_block(self, data: np.ndarray, _n: int, _t: object, _status: object) -> None:
        # Stamped with when the sound reached the microphone, not when Python saw it.
        self.frames.put((time.monotonic() - self.latency, data[:, 0].copy()))

    def __enter__(self) -> Mic:
        self._stream.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stream.close()

    def read(self, timeout: float) -> tuple[float, np.ndarray]:
        return self.frames.get(timeout=timeout)

    def drain(self) -> None:
        while not self.frames.empty():
            self.frames.get_nowait()

    def calibrate(self, seconds: float = 0.6) -> float:
        """The room's loudness: the median level over `seconds` of whatever the microphone hears now."""
        levels = [level(self.read(timeout=2.0)[1]) for _ in range(round(seconds / FRAME_S))]
        return float(np.median(levels))


class Player:
    """One open output stream fed with clips in order. `clear()` drops everything queued: the barge-in stop."""

    def __init__(self, rate: int, device: int | str | None = None, block: int = 512) -> None:
        self.rate = rate
        self.idle = threading.Event()
        self.idle.set()
        self.started: dict[str, float] = {}  # clip label -> time its first sample reaches the speaker
        self.latency = 0.0
        self._block = block
        self._device = device
        self._clips: deque[list[Any]] = deque()
        self._levels: deque[float] = deque(maxlen=10)  # about the last 0.1 s, to cover the echo's round trip
        self._lock = threading.Lock()
        self._stream: sd.OutputStream | None = None

    @property
    def level(self) -> float:
        """How loud the speaker has just been, on the microphone's int16 scale."""
        return max(self._levels, default=0.0)

    def __enter__(self) -> Player:
        self._stream = sd.OutputStream(
            samplerate=self.rate, channels=1, dtype="float32", blocksize=self._block, device=self._device,
            latency="low", callback=self._fill,
        )
        self.latency = cast(float, self._stream.latency)
        self._stream.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._stream is not None:
            self._stream.close()

    def add(self, audio: np.ndarray, label: str | None = None) -> None:
        with self._lock:
            self._clips.append([audio, 0, label])
            self.idle.clear()

    def clear(self) -> float:
        """Drop every queued sample; returns when the speaker falls silent (the samples already sent still play)."""
        with self._lock:
            self._clips.clear()
            self.idle.set()
        return time.monotonic() + self._block / self.rate + self.latency

    def _fill(self, out: np.ndarray, frames: int, _t: object, _status: object) -> None:
        out.fill(0)
        done = 0
        with self._lock:
            while done < frames and self._clips:
                clip = self._clips[0]
                audio, pos, label = clip
                if pos == 0 and label is not None:
                    self.started[label] = time.monotonic() + self.latency + done / self.rate
                take = min(frames - done, len(audio) - pos)
                out[done : done + take, 0] = audio[pos : pos + take]
                done += take
                clip[1] = pos + take
                if clip[1] >= len(audio):
                    self._clips.popleft()
            if not self._clips:
                self.idle.set()
        self._levels.append(float(np.sqrt(np.mean(out**2))) * 32768.0)
