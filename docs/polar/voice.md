# Korean voice for your assistant

`polar/voice/` lets you call your assistant by name and talk to it in Korean on your own computer. Listening and speaking run locally and offline once the models are downloaded; only the answer itself comes from a chat model or an agent session.

One turn:

1. The loop always listens. When an utterance opens with the wake word ("노바, 지금 몇 시야?", or the bare call "노바야" and then the request), it is yours; everything else is dropped without being logged. Recording stops after 0.8 s of quiet.
2. Whisper `small` (whisper.cpp, quantized `small-q5_1`, CPU) writes down what you said. When its text does not open with the wake word, a second ear, sherpa-onnx's Korean streaming zipformer (about 140 MB, downloaded once), hears the same utterance again: Whisper often turns a Korean name into a greeting ("언년아" as 안녕하), which the second ear hears as 언니나. `--no-ear` turns it off.
3. The brain answers (see [Who answers](#who-answers)).
4. If the answer takes longer than 0.7 s, one pre-recorded filler plays: "음..", "잠시만요", "아하.." or "그러니까..", picked at random, never the same one twice in a row.
5. Supertonic 3 reads the answer sentence by sentence: the first sentence plays as soon as it is synthesized, and the next one is synthesized while the previous one plays.
6. Talk over the answer and playback stops; what you said becomes the next turn, no wake word needed. The microphone's echo of the answer itself is learned in the first 0.5 s of each answer, so laptop speakers do not stop it.

## Set up

Needs [uv](https://docs.astral.sh/uv/), a microphone and a speaker.

```bash
cd polar/voice
uv sync                                   # Python packages into polar/voice/.venv
uv run python -m polar_voice run --wake 노바 --owner '민수 님'   # first run downloads Supertonic 3 (~400 MB) and Whisper (~190 MB)
```

Wait for `READY`, then call it. The log shows `HEARD <text>`, `SAY <text>` and a `TIMING` line per turn.

To keep it running from login on macOS, with the same options:

```bash
uv run python -m polar_voice probe   # once: time your connected models, pick the fastest for --brain api
polar/voice/launchd.sh install --wake 노바 --owner '민수 님' --brain api
polar/voice/launchd.sh status      # running or not, last log lines (~/.polar/voice/voice.log)
polar/voice/launchd.sh stop        # until the next login; start brings it back
polar/voice/launchd.sh uninstall
```

launchd restarts it if it stops. The first start asks once for microphone access: click Allow.

| Option | Default | Meaning |
|---|---|---|
| `--wake` | `노바` | wake word, also the name the assistant speaks as |
| `--owner` | none | how it addresses you |
| `--brain` | `session` | `api` or `session` |
| `--send` | `dori send lead --text` | session brain: command that types one message into the session |
| `--tasks` | `--send` | api brain: command that hands a hard task to the lead |
| `--reply-via` | none | prefix the agent needs to run `reply.sh` on this machine from another, e.g. `hc exec --on <this machine>` |
| `--lead` | `the lead agent` | api brain: the lead's name as it is spoken ("리드에게 넘겼어요") |
| `--persona` | none | api brain: a text file saying who it is and how it talks, added to its instructions |
| `--task-note` | none | api brain: a text file with what the lead does when a task is done (for example where to post the full result), added to every hand-off |
| `--no-hud` | off | no on-screen orb (macOS) |
| `--api-model` | the probe's pick | api brain: `provider/model` to use instead, with `--api-url` (its chat completions endpoint) and `--api-key` (login Keychain item holding its key, `service/account`) |
| `--input`, `--output` | system default | microphone and speaker, by name or index (`uv run python -m sounddevice` lists them) |
| `--voice` | `F3` | Supertonic voice, `M1`-`M5` or `F1`-`F5` |
| `--whisper` | `small-q5_1` | whisper.cpp model name |

If Supertonic cannot load, answers are spoken with macOS `say -v Yuna` and the loop prints why. `uv run python -m polar_voice fillers` re-makes the four filler clips in `polar/voice/fillers/` with the chosen voice.

## Who answers

**`api`**: a fast chat model answers small talk, the date and time, simple math, advice and facts that do not change, in one streamed request with reasoning off. Its answer is spoken sentence by sentence as it streams in, so the first sentence plays before the model has finished. It gets the current date and time, the last six turns of the conversation, and, with `--persona`, a short text file saying who it is and how it talks. It never guesses what needs fresh or exact facts (news, weather, prices, schedules, opening hours) and never does real work (code, research, booking, several steps, files, accounts, money, passwords, company matters, sending something to someone): it says the part it can answer now, says it is passing the rest on, and ends its answer with a `TASK <minutes> | <request>` line. That line is not spoken: the loop hands the request to the lead with `--tasks` and says the expected finish time ("오후 3시 10분쯤 끝날 것 같아요."). The lead gets:

```text
VOICE-TASK 3fa2c1: 다음 주 서울-오사카 항공권 최저가 조회
(민수 님 asked for this by voice and was told it would be done around 15:10. Start now and do it like any task. 민수 님 was also asked out loud: "직항편만 찾으실까요?". Do not wait for the answer: start with sensible defaults; if it comes, it arrives as 'VOICE-TASK <id> follow-up: ...' and you adjust. Leave a one-line progress note with hc exec --on my-laptop /path/to/polar/voice/reply.sh 3fa2c1 --status '<one short line>' at each step, so the voice can tell him how it is going. When it is done, answer in a few short spoken Korean sentences. Then run hc exec --on my-laptop /path/to/polar/voice/reply.sh 3fa2c1 '<your answer>' so it is read aloud.)
```

Asking back while the work starts: for a task-type request the fast brain answers within about two seconds with an echo and a start ("다음 주 오사카 항공권 말씀이시죠? 잠시만요, 지금 찾아볼게요."), then the finish time, then one question that narrows the work ("직항편만 찾으실까요?"). The brain runs in its own thread, so the hand-off leaves the moment the model's text is complete, before the echo has been spoken. Right after the question the loop listens without the wake word: the answer goes to the running task as `VOICE-TASK <id> follow-up: ...`; silence leaves it on its defaults. While it runs, the lead leaves progress notes with `reply.sh <id> --status '...'`, and "어떻게 돼 가?" is answered from them. A task still running after 10 minutes gets one spoken "좀 오래 걸리고 있어요".

When the answer comes back it is spoken at once ("아까 부탁하신 일 끝났어요. ..."), unless nobody has called for 10 minutes; then it waits and is spoken at the next call. A newer answer to the same task within 30 minutes (after a follow-up) is read as "추가로 확인한 결과예요".

**`session`**: every request goes to an agent session with `--send`, which answers in its own voice and judgement. The voice loop does not open a new channel; it uses the command the harness already has for messaging a session:

- `hc send <session>` for a session in an hc terminal on this machine,
- `dori send lead --text` (the default) for the Dori lead, which types it now or queues it until the agent is idle (`src/inbox.ts`),
- `polar/send.sh` for the hidden-terminal setup from [SETUP.md](../../SETUP.md).

Both brains get answers back the same way: the message carries a turn id and the exact command to run, `reply.sh` writes the answer to `~/.polar/voice/reply-<turn>.txt` (folder: `$POLAR_VOICE_DIR`), and the loop speaks it. Nothing is read off a screen. A session that does not answer in 180 s ends the turn silently.

On macOS a small orb (`hud.swift`, built once with `swiftc` into `.build/`) shows the turn at the bottom centre of the screen: blue while it listens (it grows with your voice), purple and pulsing while it thinks, green while it speaks (it follows the voice), with the newest words of the answer and, after a hand-off, the finish time. It ignores the mouse and never takes focus. It fades in over 200 ms (ease-out) when called and out over 150 ms (ease-in) 3 s after the turn; with Reduce Motion on it appears and leaves without movement. `--no-hud` turns it off; without a display or `swiftc` the voice runs without it.

## Measured

On a MacBook Pro M1 with 8 GB (CPU, load average about 6 from other work), through the real `run` command: BlackHole loopback as microphone and speaker, requests spoken by Supertonic voices `M1`, `M3` and `F1`, wake word `언년이`. All times run from the moment the end of speech is detected (0.8 s after you stop).

| Measure | `api` brain (DeepSeek ultrafast) | `session` brain (omo session, DeepSeek ultrafast, thinking off) |
|---|---|---|
| Answer text ready (Whisper + brain) | median 1.00 s (0.75-1.23, 4 turns) | median 3.35 s (3.12-4.96, 3 turns) |
| Filler starts | median 0.76 s (0.72-0.84) | median 1.31 s (1.15-1.47) |
| First answer sound | median 2.24 s (1.94-3.26) | median 7.49 s (6.94-7.87) |
| Cost per turn | about $0.0001 (usage cost $0.000095) | the session's own model use |

The first sentence is synthesized with 5 quality steps instead of 8 to start sooner; on this busy machine that synthesis still took 0.8-1.1 s. A hard task ("언년아, ... 오사카 가는 항공권 제일 싼 걸 찾아서 정리해 줘") reached the lead as `VOICE-TASK`, the finish time was spoken ("오후 12시 14분쯤 끝날 것 같아요."), and the lead's answer, sent back from another machine with `hc exec --on`, was spoken when it arrived.

Ten fixed requests (5 casual, 5 factual), spoken by Supertonic `M1` after the wake word, one run each, api brain on DeepSeek ultrafast. Before: one JSON answer, no persona. After: streamed sentences, a persona file, six turns of memory, fresh facts handed off. Score 1-5 for correct, natural, short and in character, judged by the Claude model that built this (not blind). Load average during the runs 4-10.

| Request | Before: first sound / score | After: first sound / score |
|---|---|---|
| 오늘 좀 피곤한데 뭐 하면 좋을까? | 3.26 s / 4 | 2.65 s / 5 |
| 점심 뭐 먹을지 하나 골라 줘 | 2.41 s / 4 | 2.36 s / 4 |
| 재밌는 얘기 하나 해 줘 | 3.61 s / 2 (no joke) | 2.47 s / 3 |
| 나 오늘 칭찬 좀 해 줘 | 3.38 s / 4 | 2.50 s / 3 |
| 주말에 뭐 하고 놀까? | 3.21 s / 4 | 1.77 s / 5 |
| 오늘 무슨 요일이야? | 1.82 s / 5 | 2.08 s / 5 |
| 십칠 곱하기 이십삼은? | 2.38 s / 5 | 2.03 s / 5 |
| 대한민국 수도가 어디야? | 2.64 s / 5 | wake word missed |
| 지금 서울 날씨 어때? (handed off) | 2.33 s / 5 | 3.35 s / 5 |
| 비트코인 지금 얼마야? (handed off) | 2.69 s / 5 | 2.03 s / 5 |
| **Median first sound / mean score** | **2.67 s / 4.3** | **2.36 s / 4.4** |

Wake word, on a fixed set of Supertonic voices: 30 bare calls (10 voices, "언년아.", "언년이.", "언년아!"), 10 calls with a request, 30 near words ("언니야", "안녕", "안녕하세요", "연년생", "어떤 거야?", 6 voices) and 14.4 minutes of synthetic background talk (TV news, cooking shows, family chat, full of 언니, 안녕, 연년생, 언제나; 112 utterances):

| | Whisper text only | Whisper or the second ear |
|---|---|---|
| Bare name | 12 of 30 | **26 of 30** |
| Name and request | 9 of 10 | **10 of 10** |
| Near words (false wakes) | 0 of 30 | **0 of 30** |
| Background talk (false wakes) | 0 of 112 | **0 of 112** |

Model probe (`uv run python -m polar_voice probe`) on the same machine, 3 runs each, median:

| Model | First token | Tokens/s | Korean |
|---|---|---|---|
| opengateway/deepseek/deepseek-v4.1-flash-ultrafast | 0.257 s | 355 | yes |
| opengateway/deepseek/deepseek-v4.1-flash-eco | 0.424 s | 74 | yes |
| google/gemini-4-argon | 3.258 s | 54 | yes |

Subscription logins (Anthropic, ChatGPT) are not callable from outside omo and were skipped.

Without `--api-model`, the api brain uses the probe's ranking from `~/.polar/voice/brain.json` (running the probe first when there is none) and falls back to the next model when one fails. The probe reads the models omo knows (`~/.omo/agent/models.json` and the models named in `~/.omo/omo.jsonc`) and their keys from `<PROVIDER>_API_KEY` or omo's `auth.json`; it never stores a key.

The first version (push-to-talk, a stand-in agent) measured: filler 0.725 s, first answer sound 0.529 s after the answer arrived, barge-in stop 0.287 s, 790 MB while speaking (peak 832 MB). With faster-whisper `small` instead of whisper.cpp that process peaked at 1,196 MB, which is why whisper.cpp is used.

Tried and not shipped (branch `voice-fast`): cutting the filler as soon as the answer is ready, splitting a long first sentence at a comma, and a stricter no-hand-off rule. Same ten requests, two interleaved pairs after the echo-and-ask change, 40 of 40 heard, load 4-7: median first sound 1.86 s before and 1.83 s after; casual requests 2.16 s to 1.87 s, factual ones 1.62 s to 1.77 s. Running the brain in its own thread had already taken most of the gain, so the result was too mixed to ship.

Tests: `cd polar/voice && uv run python -m unittest discover -s tests`.

## Limits

- The wake word is checked on what two recognizers wrote, not by a trained detector. Korean names come back in many spellings ("언년아" as 언니어나, 언리원이, 언니나 ...), so the check compares sounds, not letters, within one letter of the name or its calling form. The numbers above are synthetic voices; a real voice and room are still to be measured.
- Barge-in is a loudness check, not a speaker check: any voice louder than the answer's echo stops playback.
- Korean only, both ways.
