import queue
import random
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

from polar_voice.audio import FRAME, FRAME_S, BargeIn, Endpointer, Player
from polar_voice.bridge import REPLY_SH, Bridge
from polar_voice.fillers import FILLERS, FillerPicker, load
from polar_voice.loop import speak
from polar_voice.text import sentences


class Text(unittest.TestCase):
    def test_splits_korean_sentences_and_joins_short_fragments(self) -> None:
        self.assertEqual(
            sentences("네. 오늘 일정은 세 가지예요! 첫째는 회의예요.\n둘째는 점심이에요?"),
            ["네. 오늘 일정은 세 가지예요!", "첫째는 회의예요.", "둘째는 점심이에요?"],
        )

    def test_drops_markdown_links_and_bullets(self) -> None:
        self.assertEqual(
            sentences("## 요약\n- **회의**는 [여기](https://x.example) 있어요. 링크는 https://y.example 빼고 읽어요."),
            ["요약 회의는 여기 있어요.", "링크는 빼고 읽어요."],
        )


class Fillers(unittest.TestCase):
    def test_never_the_same_filler_twice_in_a_row(self) -> None:
        pick = FillerPicker(FILLERS, random.Random(7))
        names = [pick.next() for _ in range(500)]
        self.assertTrue(all(a != b for a, b in zip(names, names[1:])))
        self.assertEqual(set(names), set(FILLERS))

    def test_shipped_clips_are_short_and_audible(self) -> None:
        for name, clip in load(44100).items():
            self.assertLess(len(clip) / 44100, 1.5, name)
            self.assertGreater(float(np.abs(clip).max()), 0.05, name)


class Detectors(unittest.TestCase):
    def test_endpointer_ends_after_speech_then_quiet(self) -> None:
        ep = Endpointer(100, end_s=0.2)
        quiet_needed = round(0.2 / FRAME_S)
        self.assertFalse(any(ep.feed(500) for _ in range(10)))
        results = [ep.feed(10) for _ in range(quiet_needed)]
        self.assertEqual(results, [False] * (quiet_needed - 1) + [True])
        self.assertTrue(ep.heard)

    def test_endpointer_gives_up_when_nothing_is_said(self) -> None:
        ep = Endpointer(100, wait_s=0.4)
        results = [ep.feed(10) for _ in range(round(0.4 / FRAME_S))]
        self.assertTrue(results[-1])
        self.assertFalse(ep.heard)

    def test_barge_in_ignores_a_click_and_stamps_the_onset_of_real_speech(self) -> None:
        barge = BargeIn(100, hold_s=0.1)
        need = round(0.1 / FRAME_S)
        self.assertFalse(any(barge.feed(500, t) for t in range(need - 1)))
        self.assertFalse(barge.feed(10, 99))
        fired = [barge.feed(500, 1000 + t) for t in range(need)]
        self.assertEqual(fired[-1], True)
        self.assertEqual(barge.onset, 1000)


class PlayerBuffer(unittest.TestCase):
    def test_clips_play_back_to_back_and_clear_silences_the_next_block(self) -> None:
        player = Player(rate=1000, block=4)
        player.add(np.ones(3, np.float32), "a")
        player.add(np.full(3, 2.0, np.float32), "b")
        out = np.zeros((4, 1), np.float32)
        player._fill(out, 4, None, None)
        self.assertEqual(out[:, 0].tolist(), [1, 1, 1, 2])
        self.assertEqual(set(player.started), {"a", "b"})
        player.clear()
        player._fill(out, 4, None, None)
        self.assertEqual(out[:, 0].tolist(), [0, 0, 0, 0])
        self.assertTrue(player.idle.is_set())


class FakeMic:
    """Hands out scripted frames; each read also lets the player consume one block, as the sound card would."""

    def __init__(self, loudness: list[int], player: Player) -> None:
        self._frames = [np.full(FRAME, v, np.int16) for v in loudness]
        self._player = player

    def drain(self) -> None:
        pass

    def read(self, timeout: float) -> tuple[float, np.ndarray]:
        out = np.zeros((441, 1), np.float32)
        self._player._fill(out, 441, None, None)
        if not self._frames:
            raise queue.Empty
        return 0.0, self._frames.pop(0)


class Speaking(unittest.TestCase):
    def test_talking_over_the_answer_cuts_playback_and_returns_the_new_words(self) -> None:
        player = Player(rate=44100)
        gate = threading.Event()
        synthesized: list[str] = []

        def synthesize(s: str, fast: bool = False) -> np.ndarray:
            synthesized.append(s)
            if len(synthesized) > 1:
                gate.wait(5)  # the second sentence is still being made when the owner talks
            return np.ones(44100, np.float32)

        mic = FakeMic([0] * 5 + [3000] * 15, player)
        barge = BargeIn(500, hold_s=0.2, learn_s=0.0)
        interrupted = speak(["첫 번째 문장입니다.", "두 번째 문장입니다."], synthesize, player, mic, barge)
        gate.set()
        self.assertIsNotNone(interrupted)
        self.assertEqual(len(interrupted or []), 15)
        self.assertTrue(player.idle.is_set())
        self.assertNotIn("s1", player.started)

    def test_answer_plays_to_the_end_without_interruption(self) -> None:
        player = Player(rate=44100)
        mic = FakeMic([0] * 400, player)
        result = speak(["짧은 답이에요.", "두 번째 문장이에요."], lambda s, fast=False: np.ones(4410, np.float32), player, mic, BargeIn(500))
        self.assertIsNone(result)
        self.assertEqual(set(player.started), {"s0", "s1"})


class BridgeRoundTrip(unittest.TestCase):
    def test_agent_runs_the_reply_command_it_was_given_and_the_answer_comes_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent = Path(tmp) / "agent.py"
            # A stand-in agent: runs the reply command the message gives it, as an agent on another machine would.
            agent.write_text(
                "import re, shlex, subprocess, sys\n"
                "cmd = re.search(r\"Then run (.+) '<your answer>'\", sys.argv[1]).group(1)\n"
                "subprocess.run([*shlex.split(cmd), '네, 들었어요.'], check=True)\n"
            )
            spool = Path(tmp) / "spool"
            bridge = Bridge([sys.executable, str(agent)], spool, reply_via=["env"])
            with unittest.mock.patch.dict("os.environ", {"POLAR_VOICE_DIR": str(spool)}):
                turn = bridge.send("VOICE", "안녕", "Voice turn.")
                self.assertEqual(bridge.wait(turn, 10), "네, 들었어요.")
            self.assertEqual(list(spool.iterdir()), [])

    def test_no_reply_times_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Bridge(["true"], Path(tmp))
            self.assertIsNone(bridge.wait(bridge.send("VOICE", "안녕", "Voice turn."), 0.1))

    def test_handed_off_answers_are_picked_up_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Bridge(["true"], Path(tmp))
            first = bridge.send("VOICE-TASK", "항공권 찾기", "Task.")
            second = bridge.send("VOICE-TASK", "파일 정리", "Task.")
            (Path(tmp) / f"reply-{second}.txt").write_text("정리 끝났어요.\n", encoding="utf-8")
            self.assertEqual(bridge.arrived(), [("정리 끝났어요.", False)])
            self.assertEqual(bridge.arrived(), [])
            self.assertEqual(set(bridge.pending), {first})

    def test_reply_sh_refuses_a_turn_id_that_is_a_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run(
                [str(REPLY_SH), "../x", "hi"], env={"POLAR_VOICE_DIR": tmp, "PATH": "/usr/bin:/bin"},
                capture_output=True, text=True,
            )
            self.assertEqual(done.returncode, 2)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
