"""Hand one heard sentence to the agent session and wait for the answer it sends back through reply.sh."""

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
    """`send` is the command that types a message into the agent session, e.g. `dori send lead --text`."""

    def __init__(self, send: list[str], spool: Path, timeout_s: float = 180.0) -> None:
        self._send = send
        self._spool = spool
        self._timeout_s = timeout_s

    def ask(self, heard: str) -> str | None:
        """The agent's spoken answer to `heard`, or None when it does not answer within the timeout."""
        turn = secrets.token_hex(3)
        answer = self._spool / f"reply-{turn}.txt"
        message = (
            f"[voice {turn}] {heard}\n"
            "(Voice turn: answer in a few short spoken Korean sentences, no markdown, lists or links, "
            f"then run {shlex.quote(str(REPLY_SH))} {turn} '<your answer>' so it is read aloud.)"
        )
        subprocess.run([*self._send, message], check=True, capture_output=True, timeout=30)
        deadline = time.monotonic() + self._timeout_s
        while time.monotonic() < deadline:
            if answer.exists():
                text = answer.read_text(encoding="utf-8").strip()
                answer.unlink()
                return text
            time.sleep(0.05)
        return None
