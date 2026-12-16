import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from polar_voice.hud import Hud


class HudProtocol(unittest.TestCase):
    def test_states_and_levels_go_out_as_json_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "lines.jsonl"
            hud = Hud(False)
            # A stand-in for the Swift window: it only records what it is sent.
            hud._proc = subprocess.Popen(
                [sys.executable, "-c", f"import sys; open({str(out)!r}, 'w').write(sys.stdin.read())"],
                stdin=subprocess.PIPE, text=True,
            )
            hud.show("thinking", "“지금 몇 시야”")
            hud.level(6000.0)
            hud.show("speaking", note="넘김 · 15:10 완료 예정")
            hud._proc.stdin.close()
            hud._proc.wait(timeout=10)
            self.assertEqual(
                [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()],
                [
                    {"state": "thinking", "note": "", "text": "“지금 몇 시야”"},
                    {"level": 1.0},
                    {"state": "speaking", "note": "넘김 · 15:10 완료 예정"},
                ],
            )

    def test_off_or_closed_never_stops_the_voice(self) -> None:
        hud = Hud(False)
        hud.show("listening", "")
        hud.level(100.0)
        hud._proc = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.PIPE, text=True)
        hud._proc.wait(timeout=10)
        for _ in range(3):
            hud.show("idle")  # writing to a window that is gone must not raise
        self.assertIsNone(hud._proc)


if __name__ == "__main__":
    unittest.main()
