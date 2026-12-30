# Logs

Each class run writes one folder: `<log.dir>/<YYYY-MM-DD_HHMMSS>_<class>/`. `log.dir` is set in config.yaml (default
`logs`, relative to the config file, so `~/.class-attendance-agent/logs/` with the default config). The time stamp is the
session id from `caa join` (`20261215-075918` → `2026-12-15_075918_<class>`); `<class>` is a slug of `--class-name`, else
of the link's host and room.

| File | What |
|---|---|
| `events.jsonl` | Every event, one JSON object per line, in order. Written live. |
| `run.log` | Most events as readable lines (`HH:MM:SS TEXT`). |
| `report.json` | Final numbers and the summary (written when the run ends). |
| `report.md` | Final report in plain words: what was taught, announcements, when you were needed, what the agent did, cost. |

`caa view` shows them as a timeline at http://127.0.0.1:8787 (live while a class runs). `caa events` prints
`events.jsonl` without the `check` events unless `--checks` is given (or `check` is named in `--kinds`).

## For agents
To answer "what happened in class": read `report.md` first, then filter `events.jsonl` by `kind`. Transcripts are
machine-made and can mishear names. Whether the teacher actually recorded attendance is never in the log (only what the
agent did). No audio is stored. The student number and other profile facts are masked (`*******42`).

## Common fields
Every event has:

| field | type | meaning |
|---|---|---|
| `seq` | int | 1, 2, 3, ... without gaps |
| `t` | float | Unix time in seconds (3 decimals) |
| `time` | string | local time `HH:MM:SS` |
| `kind` | string | one of the kinds below |

Times in other fields (`until`, `start`, `end`) are Unix seconds too; money is US dollars (`*_usd`); scores are 0-1.

## Kinds

| kind | fields (type) | meaning |
|---|---|---|
| `session_start` | `class_` (object: the class config: `url`, `until` as given, e.g. `"90m"`, `adapter`, `browser`, `headless`, `language`, `name`, ...; `cdp_url` left out), `me` (string: the name it joins under), `profile` (object: names kept, other facts masked; or a masked string), `permissions` (object action → `auto`/`tell`/`off`), `models` (object role → model id), `until` (float Unix time or null), `log_dir` (string) | run started |
| `join` | `state` (`opening`, `joining`, `queued`, `needs_sign_in`, `in_room`, `rejoining` (dropped out of the room; `detail` says why), `error`), `platform` (string or null), `class_name` (string or null), `detail` (string, optional), `error` + `fix` (strings, on `error`) | getting into the room; `caa status` reads the last one |
| `note` | `text` (string); optional `platform`, `browser` (`launch`/`attach`) on the "class tab:" note, `me` and `by` (`marker`: the platform marks the student's own participant; `name`: an adapter without markers) on the "I am ... in this room" note (again when the shown name changes) | housekeeping: which browser was used, the class tab reloaded for audio, injected, `out of the room: ...` and `rejoin: ...` around a rejoin, skipped a repeated action, `retry: ...` (a model call that failed once and was retried or went to the fallback), stopped by the user... |
| `speech` | `text` (string), `start`, `end` (float Unix seconds of the stretch of sound), `level` (float peak 0-1) | what was said, one event per stretch (`log.transcript: all`) |
| `chat` | `from` (string), `text` (string), `mine` (bool: the student's own message from the platform's own marker, never from the name alone, so a namesake's message is `false`), optional `history` (`true` when the message was already on screen at join or rejoin, so caa did not see it being sent), optional `edited` (`true`: a line already seen, with new words), optional `sent` (float Unix seconds: when the platform says it was sent, the start of the shown minute; absent where the page shows no time) | a public chat message (live, or history present at join/rejoin). For history, the event's own `t`/`time` is when caa saw it, `sent` is when it was written |
| `status` | `name`, `status` (strings), `change` (`on`/`off`), `mine` (bool: the student's own participant, by the platform's marker) | a participant's visible state changed (hand raised, reaction...) |
| `presence` | `name` (string), `change` (`joined`/`left`), `mine` (bool) | someone joined or left |
| `screen` | `text` (string) | something on screen asking for a response (poll, attendance popup) |
| `check` | `level` (float peak), `silent` (bool: nothing above `min_audio_level`, so nothing was sent), `cost_usd` (float running total), `participants` (int count) | one listen cycle, every ~4 s |
| `gate` | `check` (bool), `text` (string: the speech it judged; empty unless `transcript: all`) | only with `agent.gate: true`: the cheap gate read the class log after new speech: should the deciding model look? |
| `wake` | `by` (string: why the deciding model was asked, one or more of `speech`, `name`, `chat`, `status`, `screen`, `joined`, `continue`, `recheck`, `retry`, `degraded`, joined with `+`), `heard` (string: the last ~25 s of transcript; absent with `transcript: off`), `name_heard` (bool), `sound` (bool: audio was attached) | the deciding model was asked |
| `decision` | `calls` (list of `{tool, args}`; `no_action` when it chose nothing), `reason` (string: why nothing; null when it did something), `why` (its one line), `wait` (bool: the request was cut off), `reasoning` (string or null), `model` (the model that answered), `role` (`actor` / `actor_fallback`), `seconds` (float: how long it took), `ctx` (object: privacy-safe summary of `time`, `by`, `name_heard`, `heard`, `on_screen`, `facts` counted from the chat, last 4 `already_done`) | what the deciding model chose and why |
| `action` | `action` (string), `args` (object), `result` (string or object from the adapter, e.g. `"typed"`, `"clicked"`, `"already up"`, `{"ok": false, "error": "empty text"}`), `outcome` (`done` / `noop` = nothing to do, already so / `failed`), `summary` (string: `did ...`, `no-op: ...`, `failed: ...`), `heard` (string), optional `why` (string: one-line `Why:` with what the teacher just said and the model's reason) | an action tried in class (permission `auto`); only `done` counts in `actions` |
| `suggestion` | `action`, `args`, `summary`, `heard`, optional `why` (one-line `Why:`) | would have done it; told the student instead (permission `tell`) |
| `notify` | `title`, `body` (strings; action, suggestion and model `you` notices include a one-line `Why:` with what the teacher said and the model's reason), `about` (`you` = the model or the agent told the student something: a call, a poll, could not get in, needs a sign-in, no audio, a model that is down or back; `action` / `suggestion` = the notice after one; `report` = end-of-class report), `delivered` (bool), `summary` (string) | a notification. Logged for every one actually sent; `about: you` is logged even without a channel (`delivered: false`). The same thing still on screen (an open poll) is told once (a `note` says when one was skipped) |
| `identity` | `change`: `same_name` (someone else is shown with the same or a similar name: `name`, `like`, `by`; once per person, the student is notified), `name_prompt` (the room asked for the name and the agent answered: `wanted`, `result`), `name_mismatch` (the room shows the student as `shown`, not the display name `wanted`; after 8 s), `rename` (tried to fix it: `result`, e.g. `renamed`, `cannot: ...`), `name_ok` (it now shows `wanted`) | who the student is in the room. When the name cannot be fixed (Adobe Connect and BigBlueButton guests cannot rename after entering) the student is notified once |
| `error` | `where` (`model` (after its retry failed), `notify`, `loop`, `adapter`, `identity`, `decider`, `audio` (no audio tap), `run`, `browser`, `finish`), `message` (string); `trace` (string) on `where: run` | something failed (`where: run` ended the session) |
| `session_end` | `ended_by` (`until`, `user`, `tab_closed`, `no_adapter`, `join_timeout`, `error`), `joined` (bool: it got into the room), `ended` (string `HH:MM:SS` the class run stopped; the event's own `time` is a little later, after the report), `minutes` (float), `checks`, `wakes`, `actions` (done), `actions_noop`, `actions_failed`, `suggestions`, `notifications` (ints; notifications delivered including the report), `cost_usd` (float), `cost_by_role_usd` (object role → float), `model_calls` (object role → int) | run ended |

## report.json
`class`, `platform`, `joined` (bool), `ended_by`, `date` (`YYYY-MM-DD`), `started`, `ended` (`HH:MM:SS`), `minutes`,
`checks`, `gates`, `gates_yes`, `wakes`, `wakes_no_action` (times the deciding model chose nothing), `actions` (done), `actions_noop`, `actions_failed`, `suggestions`,
`notifications` (delivered during class, the report itself not counted), `chat_messages`, `speech_segments`, `errors`,
`student`, `model_calls`, `cost_usd`, `cost_by_role_usd`, `what_the_agent_did` (list of `{time, kind, what, outcome?}` for
actions, suggestions and `notify about: you`), `summary` (Markdown string, may be empty).
