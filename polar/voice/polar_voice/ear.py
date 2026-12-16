"""A second ear for the wake word: sherpa-onnx's Korean streaming zipformer (k2-fsa, 2024-06-16) hears Korean names
that Whisper turns into greetings (언년아 -> 언니나 here, 안녕하 in Whisper). On 30 synthetic bare calls Whisper alone
woke 12 times, Whisper or this ear 24, and neither woke on 30 near words or 14 minutes of background talk."""

from __future__ import annotations

import urllib.request
from pathlib import Path

import numpy as np

SOURCE = "https://huggingface.co/k2-fsa/sherpa-onnx-streaming-zipformer-korean-2024-06-16/resolve/main"
FILES = {
    "encoder": "encoder-epoch-99-avg-1.int8.onnx",
    "decoder": "decoder-epoch-99-avg-1.onnx",
    "joiner": "joiner-epoch-99-avg-1.int8.onnx",
    "tokens": "tokens.txt",
}
FOLDER = Path.home() / ".cache" / "polar-voice" / "zipformer-ko-2024-06-16"


class KoreanEar:
    def __init__(self, folder: Path = FOLDER) -> None:
        import sherpa_onnx

        folder.mkdir(parents=True, exist_ok=True)
        for name in FILES.values():  # about 140 MB, downloaded once, then offline
            if not (folder / name).exists():
                urllib.request.urlretrieve(f"{SOURCE}/{name}", folder / f"{name}.part")
                (folder / f"{name}.part").rename(folder / name)
        path = {key: str(folder / name) for key, name in FILES.items()}
        self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=path["tokens"], encoder=path["encoder"], decoder=path["decoder"], joiner=path["joiner"], num_threads=2
        )

    def __call__(self, frames: list[np.ndarray]) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(16000, np.concatenate(frames).astype(np.float32) / 32768.0)
        stream.accept_waveform(16000, np.zeros(8000, np.float32))  # half a second of quiet flushes the last word
        stream.input_finished()
        while self._recognizer.is_ready(stream):
            self._recognizer.decode_stream(stream)
        return self._recognizer.get_result(stream).strip()
