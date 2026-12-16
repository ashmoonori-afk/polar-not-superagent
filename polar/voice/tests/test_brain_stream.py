import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from polar_voice.brain import ApiBrain
from polar_voice.probe import Model

GATE = threading.Event()
CHUNKS_BEFORE = ["날씨는 제가 ", "확실히 몰라요. 리드에게 ", "넘길게요."]
CHUNKS_AFTER = ["\nTA", "SK 15 | 오늘 서울 날씨 알려 주기"]


class Server(BaseHTTPRequestHandler):
    """A chat completions endpoint that streams the answer and holds the rest until the test opens GATE."""

    def do_POST(self) -> None:  # noqa: N802 - the http.server name
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/broken/chat/completions":
            self.send_error(500)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(event: dict[str, object]) -> None:
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        for chunk in CHUNKS_BEFORE:
            send({"choices": [{"delta": {"content": chunk}}]})
        GATE.wait(5)
        for chunk in CHUNKS_AFTER:
            send({"choices": [{"delta": {"content": chunk}}]})
        send({"choices": [], "usage": {"completion_tokens": 30, "cost": 0.0001}})
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *_args: object) -> None:
        pass


class Streaming(unittest.TestCase):
    def test_first_sentence_is_spoken_before_the_answer_ends_and_the_task_is_kept(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        models = [(Model("x", "broken", f"{base}/broken/chat/completions"), "k"),
                  (Model("x", "good", f"{base}/v1/chat/completions"), "k")]
        brain = ApiBrain(models, "노바", "민수 님", "리드")
        try:
            lines = brain("오늘 서울 날씨 어때?")
            first = next(lines)
            self.assertFalse(GATE.is_set())  # it arrived while the server was still holding the rest
            GATE.set()
            self.assertEqual([first, *lines], ["날씨는 제가 확실히 몰라요.", "리드에게 넘길게요."])
            self.assertEqual((brain.task, brain.minutes, brain.last_cost), ("오늘 서울 날씨 알려 주기", 15, 0.0001))
        finally:
            GATE.set()
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
