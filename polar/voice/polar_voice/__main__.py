from __future__ import annotations

import argparse
import shlex
from pathlib import Path

from . import fillers, tts


def device(value: str) -> int | str:
    return int(value) if value.isdigit() else value


def main() -> None:
    p = argparse.ArgumentParser(prog="polar_voice")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="listen for the wake word and answer out loud")
    run.add_argument("--wake", default="노바", help="wake word, also the assistant's spoken name")
    run.add_argument("--owner", default="", help="how the assistant addresses you, e.g. '민수 님'")
    run.add_argument("--brain", choices=["api", "session"], default="session", help="who answers (see docs)")
    run.add_argument("--send", default="dori send lead --text", help="session brain: command that messages it")
    run.add_argument("--tasks", help="api brain: command that hands a hard task to the lead (default: --send)")
    run.add_argument("--lead", default="the lead agent", help="api brain: the lead's name, as it is spoken")
    run.add_argument("--persona", help="api brain: a text file describing who it is and how it talks")
    run.add_argument("--task-note", help="api brain: a text file with what the lead does when a task is done")
    run.add_argument("--reply-via", default="", help="prefix the agent needs to run reply.sh here from elsewhere")
    run.add_argument("--api-model", help="api brain: provider/model to use instead of the probe's pick")
    run.add_argument("--api-url", help="with --api-model: its chat completions endpoint")
    run.add_argument("--api-key", help="with --api-model: login Keychain item holding its key, service/account")
    run.add_argument("--input", type=device, help="microphone (name or index from python -m sounddevice)")
    run.add_argument("--output", type=device, help="speaker (name or index)")
    run.add_argument("--voice", default="F3", help="Supertonic voice, M1-M5 or F1-F5")
    run.add_argument("--whisper", default="small-q5_1", help="whisper.cpp model name")
    run.add_argument("--no-ear", action="store_true", help="wake on Whisper's text only (no Korean second ear)")
    run.add_argument("--no-hud", action="store_true", help="no on-screen orb (macOS)")
    gen = sub.add_parser("fillers", help="re-make the filler clips with Supertonic")
    gen.add_argument("--voice", default="F3")
    sub.add_parser("probe", help="time the connected chat models and pick the fastest for the api brain")
    args = p.parse_args()

    if args.cmd == "probe":
        from .probe import probe

        result = probe()
        for row in result["rows"]:
            got = row.get("error") or f"ttft {row['ttft']:.3f} s  {row['tok_s']:.0f} tok/s  korean {row['korean']}"
            print(f"{row['provider']}/{row['model']}: {got}")
        print("PICK " + (", ".join(f"{r['provider']}/{r['model']}" for r in result["pick"]) or "none"))
        print("SKIPPED " + "; ".join(result["skipped"]))
        return

    if args.cmd == "fillers":
        voice = tts.Supertonic(args.voice)
        for path in fillers.generate(voice, voice.rate):
            print(f"WROTE {path}")
        return

    from .brain import ApiBrain, SessionBrain, keychain
    from .bridge import Bridge, spool_dir
    from .ear import KoreanEar
    from .hud import Hud
    from .loop import Whisper, run as run_loop
    from .probe import Model, key_for, picked

    reply_via = shlex.split(args.reply_via)
    owner = args.owner
    if args.brain == "api":
        if args.api_model:
            provider, model = args.api_model.split("/", 1)
            models = [(Model(provider, model, args.api_url), keychain(args.api_key))]
        else:
            models = [(m, key) for m in picked() if (key := key_for(m.provider))]
        persona = Path(args.persona).expanduser().read_text(encoding="utf-8").strip() if args.persona else ""
        tasks = Bridge(shlex.split(args.tasks or args.send), spool_dir(), reply_via)
        brain = ApiBrain(models, args.wake, owner, args.lead, persona, tasks.status)
    else:
        brain = SessionBrain(Bridge(shlex.split(args.send), spool_dir(), reply_via))
        tasks = None
    voice = tts.load(args.voice)
    run_loop(
        voice,
        voice.rate,
        fillers.load(voice.rate),
        Whisper(args.whisper),
        None if args.no_ear else KoreanEar(),
        brain,
        tasks,
        (args.wake, owner),
        (args.input, args.output),
        Hud(not args.no_hud),
        Path(args.task_note).expanduser().read_text(encoding="utf-8").strip() + " " if args.task_note else "",
    )


if __name__ == "__main__":
    main()
