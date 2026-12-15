# Logs

Each class run writes one folder: `logs/<YYYY-MM-DD_HHMMSS>_<class>/` (the base folder is `log.dir` in config.yaml).

| File | What |
|---|---|
| `events.jsonl` | Every event, one JSON object per line, in order. Written live. |
| `run.log` | The same as readable lines. |
| `report.json` | Final numbers and the summary (written when the run ends). |
| `report.md` | Final report in plain words: what was taught, announcements, when you were needed, what the agent did, cost. |

`python -m class_attendance_agent view` shows them as a timeline at http://127.0.0.1:8787 (live while a class runs).

## For agents
To answer "what happened in class": read `report.md` first, then grep `events.jsonl` by `kind`. All times are local;
`t` is a Unix timestamp in seconds. Transcripts are machine-made and can mishear names.

Every event has `seq` (1, 2, ...), `t`, `time` (`HH:MM:SS`) and `kind`. Kinds and their fields:

| kind | fields | meaning |
|---|---|---|
| `session_start` | `class_`, `me`, `profile`, `permissions`, `models`, `threshold`, `until`, `log_dir` | run started |
| `speech` | `text`, `start`, `end`, `level` | what was said in an 8 s window (every other window; `log.transcript: all`) |
| `chat` | `from`, `text`, `mine` | a new public chat message |
| `status` | `name`, `status`, `change` (`on`/`off`), `mine` | a participant's visible state changed (hand raised, reaction...) |
| `presence` | `name`, `change` (`joined`/`left`) | someone joined or left |
| `screen` | `text` | something on screen asking for a response (poll, attendance popup) |
| `check` | `audio`, `room` (runs every tick), `silent`, `level`, `cost_usd` (running total), `participants` | one listen/look cycle, every ~4 s |
| `wake` | `score`, `by` (`audio`/`room`), `heard`, `timeline` | the decider was woken |
| `decision` | `calls` (`[{tool, args}]`), `reason` | what the decider chose |
| `action` | `action`, `args`, `result`, `summary`, `heard` | done in class (permission `auto`) |
| `suggestion` | `action`, `args`, `summary`, `heard` | would have done it; told the student instead (permission `tell`) |
| `notify` | `title`, `body`, `summary` | told the student something they must do themselves |
| `note` | `text` | housekeeping (injected, skipped a repeat...) |
| `error` | `where`, `message` | something failed |
| `session_end` | `minutes`, `checks`, `wakes`, `actions`, `suggestions`, `notifications`, `cost_usd`, `cost_by_role_usd`, `model_calls` | run ended |

No audio is stored.
