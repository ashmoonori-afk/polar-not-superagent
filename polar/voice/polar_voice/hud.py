"""The on-screen orb (hud.swift): built once with swiftc, then fed one JSON line per change. Off where it cannot run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "hud.swift"
BINARY = SOURCE.parent / ".build" / "hud"
LOUD = 3000.0  # an int16 RMS this loud fills the orb's swing


class Hud:
    def __init__(self, enabled: bool) -> None:
        self._proc: subprocess.Popen[str] | None = None
        if not enabled or sys.platform != "darwin":
            return
        try:
            if not BINARY.exists() or BINARY.stat().st_mtime < SOURCE.stat().st_mtime:
                BINARY.parent.mkdir(exist_ok=True)
                subprocess.run(["swiftc", "-O", str(SOURCE), "-o", str(BINARY)], check=True, capture_output=True)
            self._proc = subprocess.Popen([str(BINARY)], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except (OSError, subprocess.CalledProcessError) as e:
            print(f"HUD off: {e}", file=sys.stderr, flush=True)

    def show(self, state: str, text: str | None = None, note: str = "") -> None:
        """listening, thinking, speaking, or idle (it fades out a few seconds later)."""
        self._send({"state": state, "note": note, **({"text": text} if text is not None else {})})

    def level(self, loudness: float) -> None:
        self._send({"level": round(min(loudness / LOUD, 1.0), 3)})

    def _send(self, message: dict[str, object]) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        try:
            self._proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except OSError:  # the orb is optional: a closed window never stops the voice
            self._proc = None
