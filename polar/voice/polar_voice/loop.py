"""One voice conversation with one agent session: listen, transcribe, ask, fill the wait, answer, stop when talked over."""

from __future__ import annotations

import queue
import resource
import sys
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

from .audio import FRAME_S, BargeIn, Endpointer, Mic, Player, level
from .bridge import Bridge
from .fillers import FillerPicker
from .text import sentences

FILLER_AFTER_S = 0.7
PREROLL_S = 0.5


class Whisper:
    """whisper.cpp: the quantized small model stays near 350 MB, where faster-whisper small took 840 MB."""

    def __init__(self, model: str) -> None:
        from pywhispercpp.model import Model

        # Downloaded once into pywhispercpp's models folder, then offline; whisper.cpp's own log goes to /dev/null.
        self._model = Model(model, redirect_whispercpp_logs_to=None, print_progress=False, print_realtime=False)

    def __call__(self, frames: list[np.ndarray]) -> str:
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        return "".join(s.text for s in self._model.transcribe(audio, language="ko")).strip()


def timing(**values: float) -> None:
    print("TIMING " + " ".join(f"{k}={v:.3f}" for k, v in values.items()), flush=True)


def record(mic: Mic, endpointer: Endpointer, frames: list[np.ndarray]) -> list[np.ndarray]:
    """Frames of one utterance; `frames` may already hold its start (the words that interrupted an answer)."""
    for block in frames:
        endpointer.feed(level(block))
    while True:
        block = mic.read(timeout=2.0)[1]
        frames.append(block)
        if endpointer.feed(level(block)):
            return frames


def speak(
    text: str, synthesize: Callable[[str], np.ndarray], player: Player, mic: Mic, barge: BargeIn
) -> list[np.ndarray] | None:
    """Plays the answer sentence by sentence while the next one is synthesized. Returns the interrupting frames
    when the owner talks over it (playback is already cut), or None when the answer played to the end."""
    cancel = threading.Event()
    produced = threading.Event()

    def produce() -> None:
        try:
            for i, sentence in enumerate(sentences(text)):
                audio = synthesize(sentence)
                if cancel.is_set():
                    return
                player.add(audio, f"s{i}")
        finally:
            produced.set()

    threading.Thread(target=produce, name="voice-synth", daemon=True).start()
    preroll: deque[np.ndarray] = deque(maxlen=round(PREROLL_S / FRAME_S))
    mic.drain()
    while not (produced.is_set() and player.idle.is_set()):
        try:
            stamp, block = mic.read(timeout=0.05)
        except queue.Empty:
            continue
        preroll.append(block)
        if barge.feed(level(block), stamp):
            cancel.set()
            quiet_at = player.clear()
            timing(bargein_stop=quiet_at - (barge.onset or stamp))
            return list(preroll)
    return None


def run(
    synthesize: Callable[[str], np.ndarray],
    rate: int,
    clips: dict[str, np.ndarray],
    stt: Whisper,
    bridge: Bridge,
    devices: tuple[str | None, str | None],
) -> None:
    pick = FillerPicker(clips)
    enter = threading.Event()

    def read_enter() -> None:
        for _line in sys.stdin:
            enter.set()

    threading.Thread(target=read_enter, name="voice-enter", daemon=True).start()
    with Mic(devices[0]) as mic, Player(rate, devices[1]) as player:
        room = mic.calibrate()
        talk = max(room * 3.0, 200.0)
        print(f"READY room={room:.0f} talk>{talk:.0f}: press Enter, then talk", flush=True)
        frames: list[np.ndarray] | None = None
        while True:
            if frames is None:
                enter.wait()
                enter.clear()
                mic.drain()
                frames = []
            endpointer = Endpointer(talk)
            frames = record(mic, endpointer, frames)
            ended = time.monotonic()
            if not endpointer.heard:
                frames = None
                continue
            player.started.clear()
            filler = threading.Timer(FILLER_AFTER_S, lambda: player.add(clips[pick.next()], "filler"))
            filler.start()
            heard = stt(frames)
            frames = None
            print(f"HEARD {heard}", flush=True)
            answer = bridge.ask(heard) if heard else None
            answered = time.monotonic()
            filler.cancel()
            if not answer:
                print("NO ANSWER", flush=True)
                continue
            frames = speak(answer, synthesize, player, mic, BargeIn(talk * 2.0))
            values = {"agent_wait": answered - ended}
            if "filler" in player.started:
                values["filler_delay"] = player.started["filler"] - ended
            if "s0" in player.started:
                values["first_audio"] = player.started["s0"] - answered
            # ru_maxrss is bytes on macOS and KiB on Linux.
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
            timing(**values, rss_peak_mb=peak)
