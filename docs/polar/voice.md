# Korean voice for your assistant

`polar/voice/` lets you talk to the assistant's running session in Korean and hear its answer, on your own computer. It is free (no paid API) and works offline once the two models are downloaded.

One turn:

1. Press Enter in the voice terminal and talk. Recording stops after 0.8 s of quiet.
2. Whisper `small` (whisper.cpp, quantized `small-q5_1`, CPU) writes down what you said.
3. The text goes to the assistant's session as a normal message (see [How it plugs into the session](#how-it-plugs-into-the-session)).
4. If the answer takes longer than 0.7 s, one pre-recorded filler plays: "음..", "잠시만요", "아하.." or "그러니까..", picked at random, never the same one twice in a row.
5. Supertonic 3 reads the answer sentence by sentence: the first sentence plays as soon as it is synthesized, and the next one is synthesized while the previous one plays.
6. Talk over the answer and playback stops; what you said becomes the next turn, no Enter needed.

## Set up

Needs [uv](https://docs.astral.sh/uv/), a microphone and a speaker. On macOS the terminal app asks once for microphone access.

```bash
cd polar/voice
uv sync                                   # Python packages into polar/voice/.venv
uv run python -m polar_voice run          # first run downloads Supertonic 3 (~400 MB) and Whisper small-q5_1 (~190 MB)
```

Wait for `READY`, press Enter and talk. Each turn prints `HEARD <text>` and a `TIMING` line. Use headphones: through laptop speakers the microphone can hear the answer and stop it.

| Option | Default | Meaning |
|---|---|---|
| `--send` | `dori send lead --text` | command that types one message into the session; the message is added as its last argument |
| `--input`, `--output` | system default | microphone and speaker, by name or index (`uv run python -m sounddevice` lists them) |
| `--voice` | `F3` | Supertonic voice, `M1`-`M5` or `F1`-`F5` |
| `--whisper` | `small-q5_1` | whisper.cpp model name (`base`, `medium-q5_0`, ...) |

If Supertonic cannot load, answers are spoken with macOS `say -v Yuna` and the loop prints why. `uv run python -m polar_voice fillers` re-makes the four filler clips in `polar/voice/fillers/` with the chosen voice.

## How it plugs into the session

The voice loop does not open a new channel. It sends each heard sentence with the command the harness already uses to message a running session:

- With Dori (herdr or hc lanes): `dori send lead --text "<message>"`, the default. Dori types it into the lead's session now, or queues it until the agent is idle (`src/inbox.ts`).
- With the hidden-terminal setup from [SETUP.md](../../SETUP.md): `--send polar/send.sh`, which types into the `polar` tmux or screen session.

The message carries a turn id and asks for a short spoken Korean answer, then for one command:

```text
[voice 3fa2c1] 오늘 오후 일정 좀 알려 줄래?
(Voice turn: answer in a few short spoken Korean sentences, no markdown, lists or links, then run /path/to/polar/voice/reply.sh 3fa2c1 '<your answer>' so it is read aloud.)
```

`reply.sh` writes the answer to `~/.polar/voice/reply-<turn>.txt` (folder: `$POLAR_VOICE_DIR`) and the loop speaks it. The agent keeps working in its own session as usual; only the answer comes back, and nothing is read off the screen. No answer in 180 s ends the turn with `NO ANSWER`.

## Measured

On a MacBook Pro M1 with 8 GB (CPU only), 9 turns through the real `run` command: microphone and speaker were the BlackHole loopback devices, the spoken questions were Supertonic voice `M1`, and a stand-in agent answered after 2.5 s with four sentences. All 12 utterances were transcribed word for word.

| Measure | Median | Range | From - to |
|---|---|---|---|
| Filler starts | 0.725 s | 0.718-0.833 s | end of speech detected - first filler sample at the speaker |
| First answer audio | 0.529 s | 0.497-0.574 s | answer received - first sample of sentence 1 at the speaker (includes synthesizing it) |
| Barge-in stop | 0.287 s | 0.287-0.288 s (3 turns) | first loud input frame - speaker silent; 0.2 s of it is the deliberate hold that ignores clicks and coughs |
| Memory | 790 MB | peak 832 MB | resident size of the voice process while speaking |

The end of your speech is detected 0.8 s after you stop. The speaker times add the stream's reported output latency, so they are what the sound card says, not an acoustic recording. With faster-whisper `small` instead of whisper.cpp the same process peaked at 1,196 MB, which is why whisper.cpp is used.

Tests: `cd polar/voice && uv run python -m unittest discover -s tests`.

## Limits

- Push-to-talk only: there is no wake word.
- Barge-in is a loudness check, not a speaker check: any voice, or the answer itself through loud speakers, stops playback. OpenUltron's speaker check (`voice_id.py`) is left out.
- Korean only, both ways.
