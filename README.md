# class-presence

Keeps you present in an online class while you're away. Every few seconds a cheap audio model listens to the last
8 seconds of class and a text model looks at the chat and participant list. When something may need you (your name,
roll call, "everyone type your student number", hands going up, a question to you), a small decider model picks what
to do: answer the way your classmates do, or notify you. You choose what it may do by itself.

- Any OpenAI-compatible endpoint (OpenRouter by default). About 2–5 cents per class hour.
- Your own Chromium-based browser, over the DevTools protocol. Never touches mic or camera.
- One small JavaScript **adapter** per classroom platform. A Skyroom adapter is included; for any other platform your
  own coding agent writes one during setup (see `adapters/INTERFACE.md`).
- Notifications through [Apprise](https://github.com/caronc/apprise): desktop (Linux, macOS, Windows), ntfy, Telegram
  and more.

## Setup
Give [SETUP.md](SETUP.md) to your coding agent (Claude Code, Codex, ...) and ask it to set things up. It asks for your
name, student number and anything else you want the agent to know, your permissions, and where to notify you.

Manual: `pip install -r requirements.txt`, copy `config.example.yaml` to `config.yaml`, set the API key variable,
start your browser with `--remote-debugging-port=9222`, open the class, then:

```
python -m class_presence check      # what it sees, no actions
python -m class_presence run
python -m class_presence view       # timeline at http://127.0.0.1:8787
```

## Logs and report
Every class gets a folder in `logs/` with a live event log (`events.jsonl`: what was said, chat, hands and other states, every wake, decision and action, running cost) and, at the end, `report.md`: what was taught, announcements, when you were needed, what the agent did, and the cost. `python -m class_presence view` opens a timeline of it in your browser (live while the class runs). The format is in [docs/LOGS.md](docs/LOGS.md), so your own agent can read it too.

## How it works
| Step | Default model | When |
|---|---|---|
| Listener: does this need the student? (0–1) | MiMo v2.6 Flash, audio | every ~4 s, skipped when silent |
| Room check: are classmates responding to something? | GPT-6 Luna | when chat or statuses change |
| Transcript of the last ~12 s | MiMo v2.6 Flash | on wake |
| Decider with tools | DeepSeek v4.1 Flash (fallback GPT-6 Luna) | on wake |

Tested Dec 2026 on real Persian lectures and scripted roll calls: the listener caught 106 of 108 cues with 4 false
wakes in 150; the decider chose correctly in 36 of 36 cases (same as Claude Sonnet, at about 1/90 the cost).

Use it within your course's rules.

MIT license.
