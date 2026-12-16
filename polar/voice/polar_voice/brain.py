"""Who answers a heard command: a fast chat model over an OpenAI-style API, or an agent session through the Bridge."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .bridge import Bridge
from .probe import Model, open_chat

SESSION_HOW = "Voice turn: answer in a few short spoken Korean sentences, no markdown, lists or links."

PROMPT = """You are {name}, a voice assistant talking out loud with {owner}. It is {now}.
Answer with JSON only: {{"say": "...", "task": null}} or {{"say": "...", "task": "...", "minutes": 20}}.
"say" is what you speak: one to three short, plain, friendly Korean sentences, no markdown, lists, links or emoji.
Answer small talk, the time, quick facts you are sure of, simple math and advice yourself.
Hand anything else to {lead} as "task": code, research or current information, booking, several steps,
files, accounts, money, passwords, company matters, or sending anything to anyone. Then restate the whole request
in "task", give "minutes" as an honest estimate for a capable agent, and in "say" tell {owner} you passed it to {lead}.
You never do those things yourself and never claim you did."""


@dataclass(frozen=True)
class Reply:
    say: str
    task: str | None = None
    minutes: int = 0


def keychain(item: str) -> str:
    """A secret from the macOS login Keychain, named `service/account`."""
    service, account = item.split("/", 1)
    found = subprocess.run(
        ["security", "find-generic-password", "-s", service, "-a", account, "-w"], capture_output=True, text=True
    )
    if found.returncode != 0 or not found.stdout.strip():
        raise SystemExit(f"no Keychain item {item}")
    return found.stdout.strip()


def parse_reply(content: str) -> Reply:
    """The model's JSON; plain text that is not JSON is spoken as it is."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return Reply(content.strip())
    task = data.get("task") or None
    minutes = data.get("minutes")
    return Reply(str(data.get("say") or ""), str(task) if task else None, int(minutes) if task and minutes else 0)


def clock(at: datetime) -> str:
    """A time as spoken Korean, 오후 3시 10분: the model misread a bare 11:53 as 오후."""
    hour = at.hour % 12 or 12
    return f"{'오전' if at.hour < 12 else '오후'} {hour}시" + (f" {at.minute}분" if at.minute else "")


def eta_phrase(at: datetime) -> str:
    return f"{clock(at)}쯤"


class ApiBrain:
    """One chat completion per command, reasoning off and JSON out (about 0.2 s on DeepSeek ultrafast). `models` are
    tried in order with their keys: the next one answers when one fails."""

    def __init__(self, models: list[tuple[Model, str]], name: str, owner: str, lead: str) -> None:
        self._models = models
        self._name, self._owner, self._lead = name, owner or "the owner", lead
        self._history: deque[dict[str, str]] = deque(maxlen=6)
        self.last_cost = 0.0

    def __call__(self, heard: str) -> Reply:
        at = datetime.now().astimezone()
        now = f"{at:%Y-%m-%d %A}, {clock(at)} ({at:%H:%M %Z})"
        system = PROMPT.format(name=self._name, owner=self._owner, lead=self._lead, now=now)
        body = {
            "messages": [{"role": "system", "content": system}, *self._history, {"role": "user", "content": heard}],
            "max_tokens": 400,
            "response_format": {"type": "json_object"},
        }
        data: dict[str, Any] = {}
        for i, (model, key) in enumerate(self._models):
            try:
                with open_chat(model.url, key, {**body, "model": model.model}, timeout=20) as response:
                    data = json.load(response)
                break
            except Exception as e:  # the next model answers; only the last failure reaches the loop
                print(f"ERROR brain {model.provider}/{model.model}: {e}", file=sys.stderr, flush=True)
                if i == len(self._models) - 1:
                    raise
        content = data["choices"][0]["message"]["content"] or ""
        self.last_cost = float((data.get("usage") or {}).get("cost") or 0.0)
        self._history.extend([{"role": "user", "content": heard}, {"role": "assistant", "content": content}])
        return parse_reply(content)


class SessionBrain:
    """Every command goes to an agent session (e.g. `hc send <session>`) and its reply.sh answer is spoken."""

    def __init__(self, bridge: Bridge, timeout_s: float = 180.0) -> None:
        self._bridge = bridge
        self._timeout_s = timeout_s
        self.last_cost = 0.0

    def __call__(self, heard: str) -> Reply:
        turn = self._bridge.send("VOICE", heard, SESSION_HOW)
        return Reply(self._bridge.wait(turn, self._timeout_s) or "")
