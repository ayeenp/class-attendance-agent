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
| `session_start` | `class_` (object: the class config: `url`, `until` as given, e.g. `"90m"`, `adapter`, `browser`, `headless`, `language`, `name`, ...; `cdp_url` left out), `me` (string: the name it joins under), `profile` (object: names kept, other facts masked; or a masked string), `permissions` (object action → `auto`/`tell`/`off`), `models` (object role → model id), `threshold` (float), `until` (float Unix time or null), `log_dir` (string) | run started |
| `join` | `state` (`opening`, `joining`, `queued`, `needs_sign_in`, `in_room`, `rejoining` (dropped out of the room; `detail` says why), `error`), `platform` (string or null), `class_name` (string or null), `detail` (string, optional), `error` + `fix` (strings, on `error`) | getting into the room; `caa status` reads the last one |
| `note` | `text` (string); optional `platform`, `browser` (`launch`/`attach`) on the "class tab:" note, `me` and `by` (`marker`: the platform marks the student's own participant; `name`: an adapter without markers) on the "I am ... in this room" note (again when the shown name changes) | housekeeping: which browser was used, the class tab reloaded for audio, injected, `out of the room: ...` and `rejoin: ...` around a rejoin, skipped a repeated action, `retry: ...` (a model call retried after a rate limit, timeout or missing tool call), stopped by the user... |
| `speech` | `text` (string), `start`, `end` (float Unix seconds of the 8 s window), `level` (float peak 0-1) | what was said (every other window; `log.transcript: all`) |
| `chat` | `from` (string), `text` (string), `mine` (bool: the student's own message from the platform's own marker, never from the name alone, so a namesake's message is `false`), optional `history` (`true` when the message was already on screen at join or rejoin, not sent during this session) | a public chat message (live, or history present at join/rejoin) |
| `status` | `name`, `status` (strings), `change` (`on`/`off`), `mine` (bool: the student's own participant, by the platform's marker) | a participant's visible state changed (hand raised, reaction...) |
| `presence` | `name` (string), `change` (`joined`/`left`), `mine` (bool) | someone joined or left |
| `screen` | `text` (string) | something on screen asking for a response (poll, attendance popup) |
| `check` | `audio` (float 0-1; 0.0 when silent), `room` (float 0-1, runs every cycle), `silent` (bool: no audio above `min_audio_level`, listener not called), `level` (float peak), `cost_usd` (float running total), `participants` (int count) | one listen/look cycle, every ~4 s |
| `wake` | `score` (float), `by` (`audio`/`room`: which check was higher), `heard` (string: transcript of the last ~12 s), `name_heard` (bool: one of the student's names is in `heard`, allowing for transcription spelling), `timeline` (string: the room timeline the decider saw) | the decider was asked |
| `skip` | `reason` (`cooldown` = right after a wake, `wait_s` (float) until the next one is allowed; `already_handled` = same cue as an earlier wake that the decider said no_action to or was asked about twice: what is heard now was heard then and nothing new is in chat or statuses; then also `heard` (string) and `same_as` (string `HH:MM:SS` of that wake)), `score` (float), `by` (`audio`/`room`) | a check reached the threshold but the decider was **not** asked. With `wake`, every high check is accounted for. Hearing the student's own name, not heard in that earlier cue, is never skipped as `already_handled` |
| `decision` | `calls` (list of `{tool, args}`), `reason` (string: the `no_action` reason; null when it called a real tool), `reasoning` (string or null: the decider's reasoning from `message.reasoning` / `reasoning_content`, up to 2000 chars), `model` (string or null: model id that answered), `role` (`decider` / `decider_fallback`), `ctx` (object: short privacy-safe summary of `time`, `score`, `by`, `name_heard`, `heard`, last 5 `chat_last`, `on_screen`, last 4 `already_done`; no `student_profile`) | what the decider chose and why |
| `action` | `action` (string), `args` (object), `result` (string or object from the adapter, e.g. `"typed"`, `"clicked"`, `"already up"`, `{"ok": false, "error": "empty text"}`), `outcome` (`done` / `noop` = nothing to do, already so / `failed`), `summary` (string: `did ...`, `no-op: ...`, `failed: ...`), `heard` (string), optional `why` (string: one-line `Why:` with what the teacher just said and the decider's reason) | an action tried in class (permission `auto`); only `done` counts in `actions` |
| `suggestion` | `action`, `args`, `summary`, `heard`, optional `why` (one-line `Why:`) | would have done it; told the student instead (permission `tell`) |
| `notify` | `title`, `body` (strings; action, suggestion and decider `you` notices include a one-line `Why:` with what the teacher said and the decider's reason), `about` (`you` = the decider or the agent told the student something: a call, a poll, could not get in, needs a sign-in, no audio; `action` / `suggestion` = the notice after one; `report` = end-of-class report), `delivered` (bool), `summary` (string) | a notification. Logged for every one actually sent; `about: you` is logged even without a channel (`delivered: false`). The same thing still on screen (an open poll) is told once (a `note` says when one was skipped) |
| `identity` | `change`: `same_name` (someone else is shown with the same or a similar name: `name`, `like`, `by`; once per person, the student is notified), `name_prompt` (the room asked for the name and the agent answered: `wanted`, `result`), `name_mismatch` (the room shows the student as `shown`, not the display name `wanted`; after 8 s), `rename` (tried to fix it: `result`, e.g. `renamed`, `cannot: ...`), `name_ok` (it now shows `wanted`) | who the student is in the room. When the name cannot be fixed (Adobe Connect and BigBlueButton guests cannot rename after entering) the student is notified once |
| `error` | `where` (`model` (after its retry failed), `notify`, `loop`, `adapter`, `identity`, `decider`, `audio` (no audio tap), `run`, `browser`, `finish`), `message` (string); `trace` (string) on `where: run` | something failed (`where: run` ended the session) |
| `session_end` | `ended_by` (`until`, `user`, `tab_closed`, `no_adapter`, `join_timeout`, `error`), `joined` (bool: it got into the room), `ended` (string `HH:MM:SS` the class run stopped; the event's own `time` is a little later, after the report), `minutes` (float), `checks`, `wakes`, `skips`, `actions` (done), `actions_noop`, `actions_failed`, `suggestions`, `notifications` (ints; notifications delivered including the report), `cost_usd` (float), `cost_by_role_usd` (object role → float), `model_calls` (object role → int) | run ended |

## report.json
`class`, `platform`, `joined` (bool), `ended_by`, `date` (`YYYY-MM-DD`), `started`, `ended` (`HH:MM:SS`), `minutes`,
`checks`, `wakes`, `wakes_no_action` (wakes where the decider chose nothing), `skips`, `skips_by_reason` (object reason →
int), `actions` (done), `actions_noop`, `actions_failed`, `suggestions`,
`notifications` (delivered during class, the report itself not counted), `chat_messages`, `speech_segments`, `errors`,
`student`, `model_calls`, `cost_usd`, `cost_by_role_usd`, `what_the_agent_did` (list of `{time, kind, what, outcome?}` for
actions, suggestions and `notify about: you`), `summary` (Markdown string, may be empty).
