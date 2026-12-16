"""Who answers a heard command: a fast chat model over an OpenAI-style API, or an agent session through the Bridge.
A brain is called with the command and yields the answer sentence by sentence; a hand-off is left in `task`."""

from __future__ import annotations

import re
import subprocess
import sys
from collections import deque
from collections.abc import Callable, Iterator
from datetime import datetime

from .bridge import Bridge
from .probe import Model, events
from .text import sentences

SESSION_HOW = "Voice turn: answer in a few short spoken Korean sentences, no markdown, lists or links."

PROMPT = """You are {name}, talking out loud with {owner}. It is {now}.
{persona}
Everything you write is read aloud: plain spoken Korean, no markdown, lists, links, emoji or kaomoji. Usually one to
three short sentences, the answer first.
Answer small talk, the date and time, simple math, advice and facts that do not change yourself.
Never guess what needs fresh or exact facts (news, weather, prices, rates, schedules, opening hours, scores) or real
work (code, research, booking, several steps, files, accounts, money, passwords, company matters, sending anything to
anyone). For those, say in one or two short sentences that you understood (repeat the request briefly) and that
{lead} starts on it now, like "다음 주 오사카 항공권 말씀이시죠? 잠시만요, 지금 찾아볼게요.", then end with one line:
TASK <minutes> | <the whole request, restated so {lead} can act on it> | <one short question, or ->
<minutes> is an honest estimate for a capable agent. The question is asked out loud after the finish time: ask about
exactly one thing, the one that most changes what {lead} looks for (dates, budget, direct flights only, which one),
answerable in a word or two, never a pleasantry;
write - when nothing is unclear. You never do those things yourself and never claim you did.
Hand off only what {owner} actually asked for. Do not offer extra work or hand off an offer he has not accepted;
if a casual question has a good general answer, just give it.{running}"""

RUNNING = """
Tasks {lead} is doing for {owner} now, with their last progress note; answer "how is it going" from these only:
{lines}"""

# The model is asked for its own line, but also writes it mid-line and without the bar: TASK anywhere ends the speech.
_TASK = re.compile(r"TASK\b")
_TASK_LINE = re.compile(r"TASK\s+(\d+)\s*\|?\s*(.+?)\s*(?:\|\s*(.*?)\s*)?$", re.S)


def keychain(item: str) -> str:
    """A secret from the macOS login Keychain, named `service/account`."""
    service, account = item.split("/", 1)
    found = subprocess.run(
        ["security", "find-generic-password", "-s", service, "-a", account, "-w"], capture_output=True, text=True
    )
    if found.returncode != 0 or not found.stdout.strip():
        raise SystemExit(f"no Keychain item {item}")
    return found.stdout.strip()


def split_task(text: str) -> tuple[str, str | None, int, str]:
    """The spoken part, and the hand-off from a closing `TASK <minutes> | <request> | <question>` line if there is one
    (the question is "" when the model wrote - or nothing)."""
    found = _TASK_LINE.search(text)
    if not found:
        return _TASK.split(text, 1)[0].strip(), None, 0, ""
    question = (found.group(3) or "").strip()
    return text[: found.start()].strip(), found.group(2).strip(), int(found.group(1)), "" if question == "-" else question


def clock(at: datetime) -> str:
    """A time as spoken Korean, 오후 3시 10분: the model misread a bare 11:53 as 오후."""
    hour = at.hour % 12 or 12
    return f"{'오전' if at.hour < 12 else '오후'} {hour}시" + (f" {at.minute}분" if at.minute else "")


def eta_phrase(at: datetime) -> str:
    return f"{clock(at)}쯤"


class ApiBrain:
    """One streamed chat completion per command with reasoning off; each sentence is passed on as soon as it is
    complete, so speech starts before the answer ends. `models` are tried in order: the next one answers when one
    fails before saying anything. The last six turns ride along as memory."""

    def __init__(
        self,
        models: list[tuple[Model, str]],
        name: str,
        owner: str,
        lead: str,
        persona: str = "",
        running: Callable[[], list[str]] = lambda: [],
    ) -> None:
        self._models = models
        self._name, self._owner, self._lead, self._persona = name, owner or "the owner", lead, persona
        self._running = running
        self.question = ""
        self._history: deque[dict[str, str]] = deque(maxlen=12)
        self.task: str | None = None
        self.minutes = 0
        self.last_cost = 0.0

    def __call__(self, heard: str) -> Iterator[str]:
        self.task, self.minutes, self.last_cost, self.question = None, 0, 0.0, ""
        at = datetime.now().astimezone()
        now = f"{at:%Y-%m-%d %A}, {clock(at)} ({at:%H:%M %Z})"
        lines = self._running()
        running = RUNNING.format(lead=self._lead, owner=self._owner, lines="\n".join(lines)) if lines else ""
        system = PROMPT.format(
            name=self._name, owner=self._owner, lead=self._lead, now=now, persona=self._persona, running=running
        )
        body = {
            "messages": [{"role": "system", "content": system}, *self._history, {"role": "user", "content": heard}],
            "max_tokens": 400,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        text, done = "", 0
        for i, (model, key) in enumerate(self._models):
            try:
                for event in events(model.url, key, {**body, "model": model.model}):
                    self.last_cost = float((event.get("usage") or {}).get("cost") or self.last_cost)
                    text += ((event.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                    ready = sentences(_TASK.split(text, 1)[0])
                    while done < len(ready) - 1:  # the last one may still be growing
                        yield ready[done]
                        done += 1
                break
            except Exception as e:  # a model that fails before speaking is replaced by the next one
                print(f"ERROR brain {model.provider}/{model.model}: {e}", file=sys.stderr, flush=True)
                if text or i == len(self._models) - 1:
                    raise
        speech, self.task, self.minutes, self.question = split_task(text)
        yield from sentences(speech)[done:]
        self._history.extend([{"role": "user", "content": heard}, {"role": "assistant", "content": text}])


class SessionBrain:
    """Every command goes to an agent session (e.g. `hc send <session>`) and its reply.sh answer is spoken."""

    def __init__(self, bridge: Bridge, timeout_s: float = 180.0) -> None:
        self._bridge = bridge
        self._timeout_s = timeout_s
        self.task: str | None = None
        self.minutes = 0
        self.last_cost = 0.0
        self.question = ""

    def __call__(self, heard: str) -> Iterator[str]:
        turn = self._bridge.send("VOICE", heard, SESSION_HOW)
        yield from sentences(self._bridge.wait(turn, self._timeout_s) or "")
