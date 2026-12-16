"""Always listening: the wake word opens a turn, the brain answers it, hard tasks go to the lead with a spoken finish
time, fillers cover the wait, and talking over an answer stops it."""

from __future__ import annotations

import queue
import resource
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta

import numpy as np

from .audio import FRAME_S, BargeIn, Endpointer, Mic, Player, level
from .brain import eta_phrase
from .bridge import Bridge
from .fillers import FillerPicker
from .text import sentences
from .wake import wake_command

FILLER_AFTER_S = 0.7
PREROLL_S = 0.5
AWAY_S = 600.0  # no call for this long: a finished task waits for the next call instead of talking to an empty room
TASK_HOW = (
    "{owner} asked for this by voice and was told it would be done around {at}. Do it like any task; when it is done, "
    "answer in a few short spoken Korean sentences."
)


class Whisper:
    """whisper.cpp: the quantized small model stays near 350 MB, where faster-whisper small took 840 MB."""

    def __init__(self, model: str) -> None:
        from pywhispercpp.model import Model

        # Downloaded once into pywhispercpp's models folder, then offline; whisper.cpp's own log goes to /dev/null.
        self._model = Model(model, redirect_whispercpp_logs_to=None, print_progress=False, print_realtime=False)

    def __call__(self, frames: list[np.ndarray]) -> str:
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        return "".join(s.text for s in self._model.transcribe(audio, language="ko")).strip()


def timing(**values: float | str) -> None:
    print("TIMING " + " ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in values.items()),
          flush=True)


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
    lines: Iterable[str], synthesize: Callable[..., np.ndarray], player: Player, mic: Mic, barge: BargeIn
) -> list[np.ndarray] | None:
    """Plays sentences as they come (from a list, or from a brain still answering) while the next one is synthesized.
    Returns the interrupting frames when the owner talks over it (playback is already cut), or None at the end."""
    cancel = threading.Event()
    produced = threading.Event()

    def produce() -> None:
        try:
            for i, sentence in enumerate(lines):
                audio = synthesize(sentence, fast=i == 0)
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
        if barge.feed(level(block), stamp, player.level):
            cancel.set()
            quiet_at = player.clear()
            timing(bargein_stop=quiet_at - (barge.onset or stamp))
            return list(preroll)
    return None


def addressed(
    heard: str, frames: list[np.ndarray], awake: bool, wake: str, ear: Callable[[list[np.ndarray]], str] | None
) -> str | None:
    """The command in this utterance, or None when it is not for us. When Whisper's text does not open with the wake
    word, the second ear hears the same frames again."""
    if awake:
        return heard
    command = wake_command(heard, wake)
    if command is None and heard and ear is not None:
        command = wake_command(ear(frames), wake)
    return command


def answer(
    brain: Callable[[str], Iterator[str]], command: str, tasks: Bridge | None, owner: str, arrived: Callable[[], None]
) -> Iterator[str]:
    """The brain's sentences, then the spoken finish time when it handed the request to the lead."""
    try:
        for line in brain(command):
            arrived()
            yield line
    except Exception as e:  # network, quota, a bad answer: say so instead of going silent
        print(f"ERROR brain: {e}", file=sys.stderr, flush=True)
        arrived()
        yield "지금은 답을 가져오지 못했어요. 잠시 뒤에 다시 불러 주세요."
        return
    task = getattr(brain, "task", None)
    if not task or tasks is None:
        return
    at = datetime.now() + timedelta(minutes=max(1, int(getattr(brain, "minutes", 0))))
    try:
        tasks.send("VOICE-TASK", task, TASK_HOW.format(owner=owner or "The owner", at=at.strftime("%H:%M")))
    except Exception as e:  # the lead is unreachable: tell him rather than promise a time
        print(f"ERROR task: {e}", file=sys.stderr, flush=True)
        yield "그 일은 지금 넘기지 못했어요. 잠시 뒤에 다시 말씀해 주세요."
        return
    print(f"TASK sent, eta {at:%H:%M}", flush=True)
    yield f"{eta_phrase(at)} 끝날 것 같아요."


def run(
    synthesize: Callable[..., np.ndarray],
    rate: int,
    clips: dict[str, np.ndarray],
    stt: Whisper,
    ear: Callable[[list[np.ndarray]], str] | None,
    brain: Callable[[str], Iterator[str]],
    tasks: Bridge | None,
    names: tuple[str, str],
    devices: tuple[str | None, str | None],
) -> None:
    wake, owner = names
    hey = f"{owner}, " if owner else ""
    pick = FillerPicker(clips)
    with Mic(devices[0]) as mic, Player(rate, devices[1]) as player:
        room = mic.calibrate()
        talk = max(room * 3.0, 200.0)
        print(f"READY room={room:.0f} talk>{talk:.0f}: say {wake}", flush=True)

        def say(lines: Iterable[str]) -> list[np.ndarray] | None:
            spoken: list[str] = []

            def logged() -> Iterator[str]:
                for line in lines:
                    spoken.append(line)
                    yield line

            interrupted = speak(logged(), synthesize, player, mic, BargeIn(talk * 2.0))
            print(f"SAY {' '.join(spoken)}", flush=True)
            return interrupted

        frames: list[np.ndarray] | None = None  # not None: the next words are for us without the wake word
        last_call = -AWAY_S
        later: list[str] = []
        while True:
            for text in tasks.arrived() if tasks else []:
                if frames is None and time.monotonic() - last_call < AWAY_S:
                    frames = say(sentences(f"{hey}아까 부탁하신 일 끝났어요. {text}"))
                else:
                    later.append(text)
            awake = frames is not None
            endpointer = Endpointer(talk)
            frames = record(mic, endpointer, frames or [])
            ended = time.monotonic()
            heard = stt(frames) if endpointer.heard else ""
            command = addressed(heard, frames, awake, wake, ear)
            frames = None
            if not heard or command is None:
                continue
            last_call = ended
            print(f"HEARD {heard}", flush=True)
            while later and frames is None:
                frames = say(sentences(f"아까 부탁하신 일 결과예요. {later.pop(0)}"))
            if frames is not None:
                continue
            if not command:
                frames = say([f"네, {owner}?" if owner else "네?"]) or []
                continue
            player.started.clear()
            delay = max(0.0, FILLER_AFTER_S - (time.monotonic() - ended))
            filler = threading.Timer(delay, lambda: player.add(clips[pick.next()], "filler"))
            filler.start()
            first: list[float] = []

            def arrived() -> None:
                if not first:
                    first.append(time.monotonic())
                    filler.cancel()

            frames = say(answer(brain, command, tasks, owner, arrived))
            answered = first[0] if first else time.monotonic()
            cost = float(getattr(brain, "last_cost", 0.0))
            values: dict[str, float | str] = {"answer_wait": answered - ended, "cost_usd": f"{cost:.6f}"}
            if "filler" in player.started:
                values["filler_delay"] = player.started["filler"] - ended
            if "s0" in player.started:
                values["first_audio"] = player.started["s0"] - answered
                values["reply_audio"] = player.started["s0"] - ended
            # ru_maxrss is bytes on macOS and KiB on Linux.
            values["rss_peak_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
                1e6 if sys.platform == "darwin" else 1e3
            )
            timing(**values)
