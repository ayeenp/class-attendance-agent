# Class Attendance Agent

### About 5¢ of API per class.

A 1.5-hour class costs about 3¢ to 5¢ in model calls. No subscription, no server: your own key, any OpenAI-compatible endpoint.

![How it works](docs/architecture.gif)

Keeps you present in an online class while you're away. Everything goes into one class log: what is said (written down
on your own machine by [TinyASR](https://github.com/dkaraush/tinyasr), free, for the whole class), the chat, every
participant's hands and statuses, what is on screen and what caa already did. After every sentence and every change in the
room, **one cheap text model reads the log** and decides: do nothing, answer the way
your classmates do, or notify you. It sees, with times, what was said, typed and already done, so it does not answer the
same request twice but does answer a new one later. Chat already on screen when it joins (or rejoins) is history, never
counted as its own; where the page shows send times, an attendance check sent in the last two minutes or so is still
answered. You choose what it may do by itself.

- **A CLI made for your own agent** (Claude Code, Codex, ...): `caa setup`, `caa doctor`, `caa join <link>`,
  `caa status`, `caa events`, `caa report`. JSON output, every error has a fix. See [AGENTS.md](AGENTS.md).
- **Skyroom built in:** give it the class link; it opens a browser, joins as a guest under your name, waits for the
  teacher, and enters again by itself if it drops out of the room.
- **Adobe Connect built in** (hosted and university servers): joins as a guest in the browser (HTML client, never the app); chat, attendees, hand, statuses, polls. See [docs/ADOBE_CONNECT.md](docs/ADOBE_CONNECT.md).
- **BigBlueButton built in** (Greenlight and self-hosted servers, Iranian ones in Persian included): joins as a guest, waits in the lobby, picks Listen only (never the microphone); chat, participants, hand, reactions, polls, the activity check. See [docs/BIGBLUEBUTTON.md](docs/BIGBLUEBUTTON.md).
  Other platforms: one small adapter your agent writes ([adapters/INTERFACE.md](adapters/INTERFACE.md)).
- **Knows who you are, and who you are not:** setup asks every name you may be called by (both scripts, nicknames,
  "Ms. X", mispronunciations) and which one the class sees. It enters under that name, checks the room shows it, and
  finds itself by the platform's own "this is me" marker, never by name, so a classmate (or you on another device) with
  the same name is never mistaken for you; it warns you when that happens.
- **Notifications** through Apprise (desktop, ntfy, Telegram, email, ...), or as an iMessage from your Mana
  ([integrations/mana](integrations/mana/README.md), optional), each with a one-line `Why:` quoting what the teacher
  just said and the model's reason.
- **Keeps going when a provider does not:** every model has a deadline, one retry and a named fallback; a late answer is
  checked again before anything is posted; if it can no longer hear or decide, it tells you.
- **About 5¢ per 1.5-hour class** on OpenRouter with the default models.
- Logs of everything, a live timeline page and an end-of-class report. Never touches mic or camera.

## Quick start
```
git clone https://github.com/ayeenp/class-attendance-agent && cd class-attendance-agent
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
export CLASS_ATTENDANCE_API_KEY=sk-or-...
caa setup --first-name Alex --last-name Morgan --first-name-en Alex --last-name-en Morgan --show latin \
  --called-by "Mr. Morgan" --student-id 40112345 --language English \
  --allow send_chat=auto --notify ntfy://my-secret-topic
caa asr install            # free speech-to-text on this machine; needs git and Rust (https://rustup.rs) once
caa doctor --send-test --url https://vc.example.edu/ch/my-class
caa join https://vc.example.edu/ch/my-class --until 14:30
caa report
```
The display name (`--show latin|native`, or `--display-name "..."`) is the one name the agent types, so it is what the
class sees; the other names are only for recognising when you are called. Skyroom,
Adobe Connect and BigBlueButton links (including ambiguous `vc.<university>/<room>` links, detected from the page
signature) work as they are; **other platforms need a small adapter first** (`caa adapter new`, see
[SETUP.md](SETUP.md) step 6). No display (a server)? Add `--headless true` to `caa setup`. `caa` is available while the
venv is active (`. .venv/bin/activate`).

Or give [SETUP.md](SETUP.md) to your coding agent and ask it to set things up.

## Logs and report
Every class gets a folder in `~/.class-attendance-agent/logs/` (next to your config) with a live event log (`events.jsonl`: what was said, chat, hands and other states, every decision and action, running cost) and, at the end, `report.md`: what was taught, announcements, when you were needed, what the agent did, and the cost. `caa view` serves a timeline of it at http://127.0.0.1:8787 (live while the class runs). The format is in [docs/LOGS.md](docs/LOGS.md), so your own agent can read it too.

## Models and cost
Measured by replaying three recorded Persian classes (6, 27 and 50 minutes) through caa with the default models, scaled to 90 minutes:
3¢ to 5¢, all of it for the one model that decides; it answers in about a second. No sound leaves your machine. 0.4 cost 33¢ to
41¢ on the same recordings. Want it cheaper? `agent.gate: true` lets a cheaper model say first which
sentences need a look: about half the cost, one more model that can be wrong.

| Job | Default | Fallback | When |
|---|---|---|---|
| Speech to text | TinyASR on your machine (free) | the deciding model listens by itself | all speech |
| Decide | Muse Ember 1.1 | DeepSeek v4.1 Flash | after every sentence, new chat, hands, polls, joining |
| Summary at the end | DeepSeek v4.1 Flash | | once |

Without TinyASR the deciding model is sent the sound every few seconds instead (you are told). Change any of them under `llm.models` in
your config.

`ffmpeg` is used to cut the sound at pauses; the `imageio-ffmpeg` package brings one, so there is nothing to install.

Use it within your course's rules.

MIT license.
