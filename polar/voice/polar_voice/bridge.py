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
        self.pending: dict[str, tuple[str, float]] = {}  # turn -> (request, when it was sent)
        self._overdue: set[str] = set()
        self.answered: dict[str, float] = {}  # turn -> when its last answer came; a follow-up can bring a newer one

    def _deliver(self, message: str) -> None:
        subprocess.run([*self._send, message], check=True, capture_output=True, timeout=30)

    def send(self, kind: str, request: str, how: str) -> str:
        """Delivers `KIND <turn>: request` with the reply command; returns the turn id. `{status}` in `how` becomes the
        command that leaves a progress note."""
        turn = secrets.token_hex(3)
        reply = shlex.join([*self._reply_via, str(REPLY_SH), turn])
        how = how.replace("{status}", f"{reply} --status '<one short line>'")
        self._deliver(f"{kind} {turn}: {request}\n({how} Then run {reply} '<your answer>' so it is read aloud.)")
        self.pending[turn] = (request, time.monotonic())
        return turn

    def follow(self, turn: str, text: str) -> None:
        """Adds what the owner said next to a task that is already running."""
        self._deliver(f"VOICE-TASK {turn} follow-up: {text}")

    def status(self) -> list[str]:
        """One line per running task: the request, how long ago it started, and its last progress note."""
        lines = []
        for turn, (request, since) in self.pending.items():
            note = self._spool / f"status-{turn}.txt"
            progress = note.read_text(encoding="utf-8").strip() if note.exists() else "no progress note yet"
            lines.append(f"{request} - started {int((time.monotonic() - since) / 60)} min ago - {progress}")
        return lines

    def overdue(self, seconds: float) -> list[str]:
        """Requests of tasks that have run longer than `seconds`, each reported once."""
        late = [t for t, (_, since) in self.pending.items() if t not in self._overdue and time.monotonic() - since > seconds]
        self._overdue.update(late)
        return [self.pending[t][0] for t in late]

    def take(self, turn: str) -> str | None:
        answer = self._spool / f"reply-{turn}.txt"
        if not answer.exists():
            return None
        text = answer.read_text(encoding="utf-8").strip()
        answer.unlink()
        (self._spool / f"status-{turn}.txt").unlink(missing_ok=True)
        self.pending.pop(turn, None)
        self.answered[turn] = time.monotonic()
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

    def arrived(self, revise_s: float = 1800.0) -> list[tuple[str, bool]]:
        """Answers that came in for handed-off tasks, each with whether it revises one already given: a task that got a
        follow-up after its first answer may answer again within `revise_s`."""
        now = time.monotonic()
        recent = {t for t, at in self.answered.items() if now - at < revise_s}
        out = []
        for turn in sorted(set(self.pending) | recent):
            revised = turn in recent
            text = self.take(turn)
            if text is not None:
                out.append((text, revised))
        return out
