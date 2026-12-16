import json
import tempfile
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

from polar_voice.audio import FRAME_S, BargeIn
import numpy as np

from polar_voice.brain import eta_phrase, split_task
from polar_voice.loop import addressed
from polar_voice.probe import Model, connected, key_for, rank
from polar_voice.wake import wake_command

# What whisper.cpp small-q5_1 wrote for "언년아/언년이, 지금 몇 시야?" and "언년아 내일 날씨 어때?" spoken by four
# Supertonic voices (M1, F1, M3, F4), with the command left after the wake word.
CALLS = [
    ("언년아 지금 몇시야?", "지금 몇시야"),
    ("언니어나 지금 몇시야?", "지금 몇시야"),
    ("언리원이 지금 몇시야?", "지금 몇시야"),
    ("언리언이 지금 몇시야?", "지금 몇시야"),
    ("언리오니 지금 몇시야?", "지금 몇시야"),
    ("언니 언니 지금 몇시야?", "지금 몇시야"),
    ("언니어나 내일 날씨 어때?", "내일 날씨 어때"),
    ("언년아 내일 날씨 어때?", "내일 날씨 어때"),
    ("언연아 내일 날씨 어때?", "내일 날씨 어때"),
]
# The same voices saying near words.
NEAR = ["언니야 지금 몇 시야?", "안녕 지금 몇시야?", "연년생이라서 그래", "안녕히 가세요!", "연연생이라서 그래"]


class Wake(unittest.TestCase):
    def test_whisper_spellings_of_the_wake_word_open_a_turn(self) -> None:
        for heard, command in CALLS:
            self.assertEqual(wake_command(heard, "언년이"), command, heard)

    def test_near_words_do_not(self) -> None:
        for heard in NEAR:
            self.assertIsNone(wake_command(heard, "언년이"), heard)

    def test_bare_call_and_the_calling_form_of_another_name(self) -> None:
        self.assertEqual(wake_command("언년아.", "언년이"), "")
        self.assertEqual(wake_command("노바야, 불 꺼 줘", "노바"), "불 꺼 줘")
        self.assertIsNone(wake_command("오늘 언년아 뭐 해?", "언년이"))


class Addressed(unittest.TestCase):
    def test_the_second_ear_hears_the_same_frames_when_whisper_missed_the_name(self) -> None:
        frames = [np.zeros(320, np.int16)]
        heard_by_ear: list[object] = []

        def ear(f: list[np.ndarray]) -> str:
            heard_by_ear.append(f)
            return "언니나 지금 몇 시야"

        self.assertEqual(addressed("안녕하. 지금 몇 시야?", frames, False, "언년이", ear), "지금 몇 시야")
        self.assertEqual(heard_by_ear, [frames])

    def test_whisper_hit_awake_and_no_ear_skip_the_second_ear(self) -> None:
        def ear(_f: list[np.ndarray]) -> str:
            raise AssertionError("the second ear should not run")

        self.assertEqual(addressed("언년아 불 꺼 줘", [], False, "언년이", ear), "불 꺼 줘")
        self.assertEqual(addressed("불 꺼 줘", [], True, "언년이", ear), "불 꺼 줘")
        self.assertIsNone(addressed("안녕하세요", [], False, "언년이", None))


class BrainReply(unittest.TestCase):
    def test_a_closing_task_line_is_the_hand_off(self) -> None:
        self.assertEqual(
            split_task("리드에게 넘길게요.\nTASK 30 | 다음 주 오사카 항공권 찾기\n"),
            ("리드에게 넘길게요.", "다음 주 오사카 항공권 찾기", 30, ""),
        )

    def test_an_answer_without_one_and_a_broken_one_are_only_spoken(self) -> None:
        self.assertEqual(split_task("세 시예요."), ("세 시예요.", None, 0, ""))
        self.assertEqual(split_task("넘길게요.\nTASK soon"), ("넘길게요.", None, 0, ""))

    def test_a_task_written_mid_line_without_the_bar_is_still_the_hand_off(self) -> None:
        self.assertEqual(
            split_task("날씨는 제가 몰라요. 폴라한테 넘길게요. TASK 2 지금 서울 날씨를 확인해서 알려 주세요"),
            ("날씨는 제가 몰라요. 폴라한테 넘길게요.", "지금 서울 날씨를 확인해서 알려 주세요", 2, ""),
        )

    def test_finish_time_in_spoken_korean(self) -> None:
        self.assertEqual(eta_phrase(datetime(2026, 12, 16, 14, 5)), "오후 2시 5분쯤")
        self.assertEqual(eta_phrase(datetime(2026, 12, 16, 9, 0)), "오전 9시쯤")
        self.assertEqual(eta_phrase(datetime(2026, 12, 17, 0, 30)), "오전 12시 30분쯤")


class EchoBargeIn(unittest.TestCase):
    def test_the_answers_own_echo_does_not_stop_it_but_a_louder_voice_does(self) -> None:
        barge = BargeIn(300, hold_s=0.1, learn_s=0.1)
        for i in range(round(0.1 / FRAME_S)):
            self.assertFalse(barge.feed(1000, i, speaker=2000))  # learning: the echo is half the speaker level
        self.assertFalse(any(barge.feed(1200, 100 + i, speaker=2000) for i in range(25)))
        fired = [barge.feed(4000, 200 + i, speaker=2000) for i in range(round(0.1 / FRAME_S))]
        self.assertTrue(fired[-1])
        self.assertEqual(barge.onset, 200)


class Probe(unittest.TestCase):
    def omo(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "agent").mkdir()
        models = {"providers": {
            "gw": {"models": [{"id": "fast-1", "api": "openai-completions", "baseUrl": "https://gw.example/v1/"}]},
            "google": {"models": [{"id": "g-1", "api": "google-generative-ai", "baseUrl": "https://g.example/v1beta"}]},
            "sub": {"models": [{"id": "s-1", "api": "openai-codex-responses"}]},
        }}
        (root / "agent" / "models.json").write_text(json.dumps(models))
        auth = {"google": {"type": "api_key", "key": "g-key"}, "sub": {"type": "oauth", "access": "x"}}
        (root / "agent" / "auth.json").write_text(json.dumps(auth))
        (root / "omo.jsonc").write_text('// models\n{"a": {"model": "gw/vendor/fast-2"}, "b": "src/not-a-model"}')
        return root

    def test_connected_models_come_from_omo_config_and_logins_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models, skipped = connected(self.omo(tmp))
        self.assertEqual(set(models), {
            Model("gw", "fast-1", "https://gw.example/v1/chat/completions"),
            Model("gw", "vendor/fast-2", "https://gw.example/v1/chat/completions"),
            Model("google", "g-1", "https://g.example/v1beta/openai/chat/completions"),
        })
        self.assertEqual(skipped, ["sub (subscription login)"])

    def test_keys_come_from_the_environment_then_auth_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.omo(tmp)
            with unittest.mock.patch.dict("os.environ", {"GW_API_KEY": "env-key"}):
                self.assertEqual(key_for("gw", root), "env-key")
                self.assertEqual(key_for("google", root), "g-key")
                self.assertIsNone(key_for("sub", root))

    def test_rank_puts_the_first_token_first_then_speed_and_drops_failures(self) -> None:
        rows = [
            {"model": "slow-start", "ttft": 0.9, "tok_s": 900.0, "korean": True},
            {"model": "tie-slower", "ttft": 0.26, "tok_s": 80.0, "korean": True},
            {"model": "tie-faster", "ttft": 0.27, "tok_s": 350.0, "korean": True},
            {"model": "english", "ttft": 0.1, "tok_s": 999.0, "korean": False},
            {"model": "broken", "error": "HTTP Error 401"},
        ]
        self.assertEqual([r["model"] for r in rank(rows)], ["tie-faster", "tie-slower", "slow-start"])


if __name__ == "__main__":
    unittest.main()
