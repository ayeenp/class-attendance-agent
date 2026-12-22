# Class Attendance Agent

### About 30¢ of API per class.

A 1.5-hour class costs about 30 cents in model calls (under 20 cents with the live transcript off). No subscription, no server: your own key, any OpenAI-compatible endpoint.

![How it works](docs/architecture.gif)

Keeps you present in an online class while you're away. Every ~4 s two cheap models run in parallel: an audio model listens
to the last 8 seconds of class, and a text model reads the room's timeline (chat plus every participant's hands,
reactions and other statuses over the last ~30 s). When something may need you (your name, roll call,
"everyone type your student number", hands going up, a question to you), Gemini writes down the last ~12 s and a small
decider model picks what to do: answer the way your classmates do, or notify you. It sees, with times, what was said,
what was typed and what it already did, so it never answers the same request twice but does answer a new one later.
Chat already on screen when it joins (or rejoins) is history, never counted as its own. You choose what it may do by itself.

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
  just said and the decider's reason.
- **About 30¢ per 1.5-hour class** on any OpenAI-compatible endpoint (OpenRouter by default).
- Logs of everything, a live timeline page and an end-of-class report. Never touches mic or camera.

## Quick start
```
git clone https://github.com/ayeenp/class-attendance-agent && cd class-attendance-agent
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
export CLASS_ATTENDANCE_API_KEY=sk-or-...
caa setup --first-name Alex --last-name Morgan --first-name-en Alex --last-name-en Morgan --show latin \
  --called-by "Mr. Morgan" --student-id 40112345 --language English \
  --allow send_chat=auto --notify ntfy://my-secret-topic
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
Every class gets a folder in `~/.class-attendance-agent/logs/` (next to your config) with a live event log (`events.jsonl`: what was said, chat, hands and other states, every wake, decision and action, running cost) and, at the end, `report.md`: what was taught, announcements, when you were needed, what the agent did, and the cost. `caa view` serves a timeline of it at http://127.0.0.1:8787 (live while the class runs). The format is in [docs/LOGS.md](docs/LOGS.md), so your own agent can read it too.

## Models and cost
About **30¢ per 1.5-hour class** (measured: a real 47-minute class cost 10¢ on 0.3.0; the Gemini transcriber in 0.4.1
adds about 5¢ to such a class). About half is the audio listener, which hears every ~4 s of a class where the teacher talks; most of
the rest is the running transcript in the log (`transcript: wakes` in the config drops it, under 20¢ a class). The room
check is about 1¢ a class and each wake (transcript + decider) is a fraction of a cent.

| Step | Default model | When |
|---|---|---|
| Listener: does this need the student? (0–1) | MiMo v2.6 Flash, audio | every ~4 s, skipped when silent |
| Room check: timeline of chat and participants' hands, reactions, statuses (0–1) | Qwen 3.7 Flash | every ~4 s, in parallel with the listener |
| Transcript of the last ~12 s (and live log) | Gemini 3.8 Flash (`effort: minimal`), audio | on wake (and every ~8 s when `transcript: all`) |
| Decider with tools | DeepSeek v4.1 Flash (fallback GPT-6 Luna) | on wake |

Tested Dec 2026 on real Persian lectures and scripted roll calls: the listener caught 106 of 108 cues with 4 false
wakes in 150; the room check (Qwen 3.7 Flash) got 39 of 39 room situations right; the decider chose correctly in 36 of 36
cases (same as Claude Sonnet, at about 1/90 the cost). On 30 noisy Persian class clips the transcriber (Gemini 3.8
Flash) had a median error of 2.5% against 22.6% for MiMo, and caught the student's name 10 of 10 times against 2 of 10.
The decider handled all 30 runs of the trial's repeat cases (same request again: wait; new request later: answer) plus
the 45 older ones.

Use it within your course's rules.

MIT license.
