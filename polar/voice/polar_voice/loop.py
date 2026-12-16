"""Always listening: the wake word opens a turn, the brain answers it, hard tasks go to the lead with a spoken finish
time, fillers cover the wait, and talking over an answer stops it."""

from __future__ import annotations

import queue
import resource
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta

import numpy as np

from .audio import FRAME_S, BargeIn, Endpointer, Mic, Player, level
from .brain import eta_phrase
from .bridge import Bridge
from .fillers import FillerPicker
from .hud import Hud
from .text import sentences
from .wake import wake_command

FILLER_AFTER_S = 0.7
PREROLL_S = 0.5
LONG_TASK_S = 600.0  # a task still running after this gets one spoken 'taking longer'
AWAY_S = 600.0  # no call for this long: a finished task waits for the next call instead of talking to an empty room
TASK_HOW = (
    "{owner} asked for this by voice and was told it would be done around {at}. Start now and do it like any task. "
    "{asked}Leave a one-line progress note with {{status}} at each step, so the voice can tell him how it is going. "
    "When it is done, {note}answer in a few short spoken Korean sentences."
)
ASKED = (
    '{owner} was also asked out loud: "{question}". Do not wait for the answer: start with sensible defaults; if it '
    "comes, it arrives as 'VOICE-TASK <id> follow-up: ...' and you adjust. "
)


@dataclass
class Handoff:
    """What one answer handed to the lead: the task's turn id, the question asked out loud, and when it left."""

    turn: str = ""
    question: str = ""
    sent_at: float = 0.0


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


def record(
    mic: Mic, endpointer: Endpointer, frames: list[np.ndarray], meter: Callable[[float], None] | None = None
) -> list[np.ndarray]:
    """Frames of one utterance; `frames` may already hold its start (the words that interrupted an answer)."""
    for block in frames:
        endpointer.feed(level(block))
    while True:
        block = mic.read(timeout=2.0)[1]
        frames.append(block)
        if meter:
            meter(level(block))
        if endpointer.feed(level(block)):
            return frames


def speak(
    lines: Iterable[str],
    synthesize: Callable[..., np.ndarray],
    player: Player,
    mic: Mic,
    barge: BargeIn,
    meter: Callable[[float], None] | None = None,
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
        if meter:
            meter(player.level)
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
    brain: Callable[[str], Iterator[str]],
    command: str,
    tasks: Bridge | None,
    owner: str,
    arrived: Callable[[], None],
    handoff: Handoff,
    note: str = "",
    noted: Callable[[str], None] = lambda _note: None,
) -> Iterator[str]:
    """The brain's sentences, then, when it handed the request to the lead, the finish time and its one question.
    The brain runs in its own thread, so the task leaves the moment the text is complete, not after it is spoken."""
    lines: queue.Queue[str | None] = queue.Queue()

    def think() -> None:
        try:
            for line in brain(command):
                lines.put(line)
            task = getattr(brain, "task", None)
            if task and tasks is not None:
                question = getattr(brain, "question", "")
                at = datetime.now() + timedelta(minutes=max(1, int(getattr(brain, "minutes", 0))))
                who = owner or "The owner"
                asked = ASKED.format(owner=who, question=question) if question else ""
                try:
                    how = TASK_HOW.format(owner=who, at=at.strftime("%H:%M"), asked=asked, note=note)
                    handoff.turn = tasks.send("VOICE-TASK", task, how)
                except Exception as e:  # the lead is unreachable: tell him rather than promise a time
                    print(f"ERROR task: {e}", file=sys.stderr, flush=True)
                    lines.put("그 일은 지금 넘기지 못했어요. 잠시 뒤에 다시 말씀해 주세요.")
                    return
                handoff.sent_at, handoff.question = time.monotonic(), question
                print(f"TASK sent {handoff.turn}, eta {at:%H:%M}, question: {question or '-'}", flush=True)
                noted(f"넘김 · {at:%H:%M} 완료 예정")
                lines.put(f"{eta_phrase(at)} 끝날 것 같아요.")
                if question:
                    lines.put(question)
        except Exception as e:  # network, quota, a bad answer: say so instead of going silent
            print(f"ERROR brain: {e}", file=sys.stderr, flush=True)
            lines.put("지금은 답을 가져오지 못했어요. 잠시 뒤에 다시 불러 주세요.")
        finally:
            lines.put(None)

    threading.Thread(target=think, name="voice-brain", daemon=True).start()
    while (line := lines.get()) is not None:
        arrived()
        yield line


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
    hud: Hud,
    task_note: str = "",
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
                    hud.show("speaking", line)
                    yield line

            interrupted = speak(logged(), synthesize, player, mic, BargeIn(talk * 2.0), hud.level)
            print(f"SAY {' '.join(spoken)}", flush=True)
            if interrupted:
                hud.show("listening", "")
            else:
                hud.show("idle")
            return interrupted

        frames: list[np.ndarray] | None = None  # not None: the next words are for us without the wake word
        last_call = -AWAY_S
        later: list[str] = []
        asking = ""  # the task whose question was just asked: his next words are its follow-up
        while True:
            for text, revised in tasks.arrived() if tasks else []:
                lead_in = "아까 부탁하신 일, 추가로 확인한 결과예요." if revised else "아까 부탁하신 일 끝났어요."
                if frames is None and time.monotonic() - last_call < AWAY_S:
                    frames = say(sentences(f"{hey}{lead_in} {text}"))
                else:
                    later.append(text)
            for _request in tasks.overdue(LONG_TASK_S) if tasks else []:
                if frames is None and time.monotonic() - last_call < AWAY_S:
                    frames = say([f"{hey}아까 부탁하신 일이 좀 오래 걸리고 있어요. 끝나는 대로 알려 드릴게요."])
            awake = frames is not None
            endpointer = Endpointer(talk)
            frames = record(mic, endpointer, frames or [], hud.level if awake else None)
            ended = time.monotonic()
            heard = stt(frames) if endpointer.heard else ""
            command = addressed(heard, frames, awake, wake, ear)
            frames = None
            question_for, asking = asking, ""  # silence after the question: the task goes on with its defaults
            if not heard or command is None:
                continue
            last_call = ended
            print(f"HEARD {heard}", flush=True)
            if question_for and tasks is not None and wake_command(heard, wake) is None:
                tasks.follow(question_for, heard)
                print(f"FOLLOW-UP {question_for}: {heard}", flush=True)
                frames = say(["알겠어요, 그렇게 전할게요."])
                continue
            while later and frames is None:
                frames = say(sentences(f"아까 부탁하신 일 결과예요. {later.pop(0)}"))
            if frames is not None:
                continue
            if not command:
                frames = say([f"네, {owner}?" if owner else "네?"]) or []
                hud.show("listening", "")
                continue
            hud.show("thinking", f"“{command}”")
            player.started.clear()
            delay = max(0.0, FILLER_AFTER_S - (time.monotonic() - ended))
            filler = threading.Timer(delay, lambda: player.add(clips[pick.next()], "filler"))
            filler.start()
            first: list[float] = []

            def arrived() -> None:
                if not first:
                    first.append(time.monotonic())
                    filler.cancel()

            handoff = Handoff()
            frames = say(
                answer(brain, command, tasks, owner, arrived, handoff, task_note, lambda n: hud.show("speaking", note=n))
            )
            if handoff.question and frames is None:
                frames, asking = [], handoff.turn  # listen for his answer without the wake word
            if asking:
                hud.show("listening", "")
            answered = first[0] if first else time.monotonic()
            cost = float(getattr(brain, "last_cost", 0.0))
            values: dict[str, float | str] = {"answer_wait": answered - ended, "cost_usd": f"{cost:.6f}"}
            if handoff.sent_at:
                values["task_start"] = handoff.sent_at - ended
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
