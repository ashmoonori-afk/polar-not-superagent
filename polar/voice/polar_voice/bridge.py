"""Send a request to an agent session and pick up the answer it hands back through reply.sh."""

from __future__ import annotations

import os
import secrets
import shlex
import subprocess
import time
from pathlib import Path

REPLY_SH = Path(__file__).resolve().parent.parent / "reply.sh"


def spool_dir() -> Path:
    return Path(os.environ.get("POLAR_VOICE_DIR", Path.home() / ".polar" / "voice"))


class Bridge:
    """`send` types a message into the session (`dori send lead --text`, `hc send <session>`). The agent answers by
    running reply.sh on this machine; `reply_via` is the prefix it needs from another one (`hc exec --on <machine>`)."""

    def __init__(self, send: list[str], spool: Path, reply_via: list[str] | None = None) -> None:
        self._send = send
        self._spool = spool
        self._reply_via = reply_via or []
        self.pending: set[str] = set()

    def send(self, kind: str, request: str, how: str) -> str:
        """Delivers `KIND <turn>: request` with the reply command; returns the turn id."""
        turn = secrets.token_hex(3)
        reply = shlex.join([*self._reply_via, str(REPLY_SH), turn])
        message = f"{kind} {turn}: {request}\n({how} Then run {reply} '<your answer>' so it is read aloud.)"
        subprocess.run([*self._send, message], check=True, capture_output=True, timeout=30)
        self.pending.add(turn)
        return turn

    def take(self, turn: str) -> str | None:
        answer = self._spool / f"reply-{turn}.txt"
        if not answer.exists():
            return None
        text = answer.read_text(encoding="utf-8").strip()
        answer.unlink()
        self.pending.discard(turn)
        return text

    def wait(self, turn: str, timeout_s: float) -> str | None:
        """The answer to `turn`, or None when none comes within `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            text = self.take(turn)
            if text is not None:
                return text
            time.sleep(0.05)
        return None

    def arrived(self) -> list[str]:
        """Answers that came in for turns nobody is waiting on (handed-off tasks)."""
        return [text for turn in sorted(self.pending) if (text := self.take(turn)) is not None]
