import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from collections.abc import Iterator
from pathlib import Path

from polar_voice.brain import split_task
from polar_voice.bridge import REPLY_SH, Bridge
from polar_voice.loop import Handoff, answer


class SlowBrain:
    """Says the echo, then leaves the hand-off as the real brain does once its text is complete."""

    def __init__(self) -> None:
        self.task: str | None = None
        self.minutes = 0
        self.question = ""

    def __call__(self, command: str) -> Iterator[str]:
        yield "다음 주 오사카 항공권 말씀이시죠?"
        yield "잠시만요, 지금 찾아볼게요."
        self.task, self.minutes, self.question = "다음 주 서울-오사카 항공권 최저가 조회", 20, "직항편만 찾으실까요?"


class Lead:
    def __init__(self) -> None:
        self.sent = threading.Event()
        self.messages: list[tuple[str, str, str]] = []

    def send(self, kind: str, request: str, how: str) -> str:
        self.messages.append((kind, request, how))
        self.sent.set()
        return "abc123"


class Asking(unittest.TestCase):
    def test_the_task_line_carries_one_question(self) -> None:
        text = "다음 주 오사카 항공권 말씀이시죠? 잠시만요, 지금 찾아볼게요.\nTASK 20 | 다음 주 서울-오사카 항공권 최저가 조회 | 직항편만 찾으실까요?"
        self.assertEqual(
            split_task(text),
            ("다음 주 오사카 항공권 말씀이시죠? 잠시만요, 지금 찾아볼게요.", "다음 주 서울-오사카 항공권 최저가 조회", 20, "직항편만 찾으실까요?"),
        )
        self.assertEqual(split_task("찾아볼게요.\nTASK 5 | 날씨 확인 | -")[3], "")

    def test_the_task_leaves_before_the_echo_is_spoken_and_the_question_comes_last(self) -> None:
        lead, handoff = Lead(), Handoff()
        lines = answer(SlowBrain(), "다음 주 오사카 항공권", lead, "민수 님", lambda: None, handoff)  # type: ignore[arg-type]
        first = next(lines)  # the speaker has taken only the first sentence
        self.assertTrue(lead.sent.wait(5))
        rest = list(lines)
        self.assertEqual(first, "다음 주 오사카 항공권 말씀이시죠?")
        self.assertEqual(rest[0], "잠시만요, 지금 찾아볼게요.")
        self.assertTrue(rest[1].endswith("끝날 것 같아요."))
        self.assertEqual(rest[2], "직항편만 찾으실까요?")
        self.assertEqual((handoff.turn, handoff.question), ("abc123", "직항편만 찾으실까요?"))
        self.assertIn("직항편만 찾으실까요?", lead.messages[0][2])  # the lead knows what was asked


class Progress(unittest.TestCase):
    def test_status_notes_feed_how_is_it_going_and_go_away_with_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spool = Path(tmp)
            bridge = Bridge(["true"], spool)
            turn = bridge.send("VOICE-TASK", "오사카 항공권 조회", "Note it with {status}.")
            env = {"POLAR_VOICE_DIR": tmp, "PATH": "/usr/bin:/bin"}
            subprocess.run([str(REPLY_SH), turn, "--status", "항공사 세 곳 비교 중"], env=env, check=True)
            self.assertEqual(len(bridge.status()), 1)
            self.assertIn("항공사 세 곳 비교 중", bridge.status()[0])
            subprocess.run([str(REPLY_SH), turn, "제일 싼 건 29만 원이에요."], env=env, check=True)
            self.assertEqual(bridge.arrived(), [("제일 싼 건 29만 원이에요.", False)])
            self.assertEqual((bridge.status(), sorted(p.name for p in spool.iterdir())), ([], []))
            subprocess.run([str(REPLY_SH), turn, "직항만 보면 31만 원이에요."], env=env, check=True)  # after a follow-up
            self.assertEqual(bridge.arrived(), [("직항만 보면 31만 원이에요.", True)])
            self.assertEqual(bridge.arrived(revise_s=0), [])

    def test_a_long_task_is_reported_late_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Bridge(["true"], Path(tmp))
            bridge.send("VOICE-TASK", "오사카 항공권 조회", "Note it with {status}.")
            self.assertEqual(bridge.overdue(600), [])
            self.assertEqual(bridge.overdue(-1), ["오사카 항공권 조회"])
            self.assertEqual(bridge.overdue(-1), [])

    def test_his_answer_goes_to_the_running_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "messages.txt"
            # A stand-in lead: appends every message it is sent to a file.
            send = [sys.executable, "-c", f"import sys; open({str(out)!r}, 'a').write(sys.argv[1] + '\\n---\\n')"]
            bridge = Bridge(send, Path(tmp))
            turn = bridge.send("VOICE-TASK", "오사카 항공권 조회", "Note it with {status}.")
            bridge.follow(turn, "응, 직항만 찾아 줘")
            messages = out.read_text(encoding="utf-8").split("\n---\n")
            self.assertIn(f"{REPLY_SH} {turn} --status", messages[0])
            self.assertEqual(messages[1], f"VOICE-TASK {turn} follow-up: 응, 직항만 찾아 줘")


if __name__ == "__main__":
    unittest.main()
