from __future__ import annotations

import argparse
import shlex

from . import fillers, tts


def device(value: str) -> int | str:
    return int(value) if value.isdigit() else value


def main() -> None:
    p = argparse.ArgumentParser(prog="polar_voice")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="talk to the agent session: Enter, then speak")
    run.add_argument("--send", default="dori send lead --text", help="command that types a message into the session")
    run.add_argument("--input", type=device, help="microphone (name or index from python -m sounddevice)")
    run.add_argument("--output", type=device, help="speaker (name or index)")
    run.add_argument("--voice", default="F3", help="Supertonic voice, M1-M5 or F1-F5")
    run.add_argument("--whisper", default="small-q5_1", help="whisper.cpp model name")
    gen = sub.add_parser("fillers", help="re-make the filler clips with Supertonic")
    gen.add_argument("--voice", default="F3")
    args = p.parse_args()

    if args.cmd == "fillers":
        voice = tts.Supertonic(args.voice)
        for path in fillers.generate(voice, voice.rate):
            print(f"WROTE {path}")
        return

    from .bridge import Bridge, spool_dir
    from .loop import Whisper, run as run_loop

    voice = tts.load(args.voice)
    run_loop(
        voice,
        voice.rate,
        fillers.load(voice.rate),
        Whisper(args.whisper),
        Bridge(shlex.split(args.send), spool_dir()),
        (args.input, args.output),
    )


if __name__ == "__main__":
    main()
