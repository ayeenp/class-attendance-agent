# AGENTS.md: using Class Attendance Agent for your user

You are the user's own agent. Use the `caa` command. Every command takes `--json` (before or after the command name)
and prints one JSON object; `events` prints one JSON object per line. Exit codes: 0 ok, 1 failed (the JSON has `error`
and usually `fix`, which you should act on), 2 the command line was wrong (still one JSON object with `error` and `fix`
under `--json`). `caa <command> -h` lists every option; `caa --version` prints the version. Never ask the user something
the config or a command can tell you.

## Install (once)
```
git clone https://github.com/ayeenp/class-attendance-agent && cd class-attendance-agent
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
```
`caa` is on PATH only while that venv is active. In a new shell run `. <repo>/.venv/bin/activate` first, or call
`<repo>/.venv/bin/caa` directly.

**The key.** Ask the user for an OpenRouter key (or any OpenAI-compatible endpoint + key; other endpoint:
`caa setup --base-url <url>`). It is read from the environment variable `CLASS_ATTENDANCE_API_KEY` (another name:
`caa setup --api-key-env NAME`), never from a file in the repo. It must be in the environment of **every** `caa`
command that talks to the models: `doctor` and `join` (the background session inherits it from `join`). If you have no
shell profile, prefix the commands: `CLASS_ATTENDANCE_API_KEY=... caa --json join ...`. `join` refuses to start
without it.

## Set up (once)
```
caa setup --name "<as the teacher says it>" --display-name "<exactly as in the participant list>" \
  --name-variant "<nickname or how it gets mispronounced>" --student-id "<number>" --may-share student_id \
  --language Persian --allow send_chat=auto --allow set_hand=tell --notify ntfy://<long-random-topic> \
  --rules "<the user's own rules in their words>"
caa --json doctor --send-test --url "<class link>"   # repeat until "ok": true; each failed check has a "fix"
```
`--display-name` is used twice: it is **the name the agent types when it enters as a guest** (Skyroom, Adobe Connect, BigBlueButton),
so it is what the class will see in the participant list, and it is how the agent finds the student there. Use the
name exactly as the user wants it shown (usually as the teacher knows it, in the class's script). `--name` is how the
teacher says it; add other spellings with `--name-variant` (e.g. the Latin spelling).

Ask the user (one message): name as said and as shown, student number, what it may post by itself vs only tell them
about, where to notify them (desktop or the free ntfy phone app), and any rules. Facts can also go in as plain words:
`--profile-text "..."` plus `--display-name` (the display name is needed to recognise them in the room).
Config lives in `~/.class-attendance-agent/config.yaml` (or `./config.yaml` in the current folder); `-c` picks another.

`doctor` checks: the config, the key (one cheap call; a refused key fails here and the model checks are skipped), the
three models (audio accepted, tools called), the browser it will use, notifications (`--send-test` really sends one, ask
the user whether it arrived) and, with `--url <class link>` (or `class.url`), that the link answers (404 / 5xx fail) and
which adapter handles it. Without a link the platform check is skipped, so pass `--url` once you have it.

**Browser.** By default caa launches its own Chrome/Edge (or Playwright Chromium) with its own profile
(`~/.class-attendance-agent/browser`, kept between runs, so a sign-in survives). On a server or any machine without a
display: `caa setup --browser launch --headless true`. To use the user's own browser instead (a class they are already
signed into, or a platform without guest entry): start it with `--remote-debugging-port=<port>` and a separate
`--user-data-dir` (SETUP.md step 6), then `caa setup --browser attach --cdp-url http://127.0.0.1:<port>`. caa never
attaches to a browser unless you set `attach`; in attach mode it touches only the class tab and closes that tab at the
end if it opened it. The log's first `note` says which browser was used. If the class tab is already open in that
browser, the agent reloads it once at join (audio capture must be in place before the page loads; the join helper then
enters the room again if needed): a `note` says so. `class.reload_for_audio: false` turns that off; then it logs an
`error` (`where: audio`) and notifies the student to reload the tab themselves.

## Every class
```
caa --json join "<class link>" --until 14:30 --class-name "Calculus 2"
caa --json status                                  # state, joined, wakes, actions, cost, last errors
caa events --kinds action,suggestion,notify,error --follow   # what it does, live
caa --json stop                                    # stops early; the report is still written
caa --json report                                  # after class: taught, announcements, when they were needed, cost
```
- `join` checks the link (http/https with a host), the config, the key and the adapter first, refuses a second session
  for the same link (`--force` overrides) and a second launched-browser session, then starts in the background and
  waits (up to `--wait`, default 30 s) until it is `queued`, `needs_sign_in` or `in_room`. `--until-joined` waits
  through the queue until it is in the room. `--wait 0` returns at once (`state: starting`). A session that cannot get in
  returns `ok: false`, exit 1, with `error` and `fix`.
- **Waiting room.** While the host has not opened the room or not let guests in, `state` is `queued`. It waits up to
  `class.join_timeout_min` (default 30); then the session ends with `state: error`, `ended_by: join_timeout`, and the
  student is notified. A room without guest entry gives `state: needs_sign_in` (student notified once): they sign in
  once in the agent's browser window (needs `--headless false`, or attach mode with their own browser); the agent keeps
  waiting and enters after that, and the sign-in is kept in the profile for next time.
- `--class-name` names the logs and the report. Without it the page title is used (else the link's host and room).
- `--adapter <name or path>` forces an adapter (e.g. a look-alike Skyroom page, or your own file); also `caa setup --adapter`.
- `--until` accepts `14:30`, `2:30pm` (today), `90m`, `1.5h`, `2 hours`; a bare number is minutes (`90` = 90m). A time
  already passed today and a zero duration (`0m`) are errors. Without `--until` (and no `class.until`) it stays until
  the class tab closes.
- `status`, `stop`, `events`, `report` take a session id (or a prefix of it) as `caa status <id>` or
  `caa status --session <id>`. Without one they use the newest **running** session, else the newest session; `status`
  then lists `newer_sessions` (newer ones that are not running) and `other_running_sessions`. `caa status --all` lists
  every session.

`status` / `join` JSON:

| field | meaning |
|---|---|
| `state` | `starting` (opening the class) · `queued` (waiting for the teacher / host) · `needs_sign_in` (no guest entry) · `in_room` · `rejoining` (dropped out of the room, entering again) · `ended` · `error` (could not join, or the run crashed) |
| `ok` | false only when `state` is `error`; then `error` and `fix` say why (exit code 1) |
| `joined` | `{ok, state, platform, me, me_found, detail}`: `ok` = it got into the room; `me` = the user's name as found in the participant list |
| `platform`, `class` | adapter name; class name (from `--class-name`, the page title, or the link) |
| `checks`, `wakes` | listen/look cycles (~every 4 s); times the decider was asked |
| `skips`, `skips_by_reason` | a check reached the threshold but the decider was not asked: `cooldown` (right after a wake) or `already_handled` (same cue as one handled, nothing new; the student's own name is never skipped this way) |
| `actions`, `actions_noop`, `actions_failed` | adapter actions that did something; that had nothing to do ("already up", "already answered"); that failed ("not found", bad params) |
| `suggestions`, `notifications` | would have done (permission `tell`); notifications actually delivered |
| `rejoins` | times it dropped out of the room and entered again |
| `cost_usd`, `errors`, `last_errors`, `ended_by`, `report` | running cost; error count and the last 3; why it ended (`until`, `user`, `tab_closed`, `no_adapter`, `join_timeout`, `error`); report.md path |

## Events
`caa events` prints every event kind except `check` (the every-4-s cycle; add `--checks`, or name it in `--kinds`).
`--kinds a,b` filters first, then `--limit N` keeps the last N of those. An unknown kind is an error that lists the
valid ones: `session_start, join, speech, chat, status, presence, screen, check, wake, skip, decision, action,
suggestion, notify, note, error, session_end`. To tell "handled" from "missed": every high check is either a `wake`
(followed by a `decision`) or a `skip` with its `reason`. Fields of each: [docs/LOGS.md](docs/LOGS.md).
`--follow` keeps printing until the session ends, then exits 0; while nothing happens it prints a
`{"kind": "heartbeat", "state": ...}` line every `--heartbeat` seconds (default 30, 0 = off); `--timeout N` stops
following after N seconds (last line `{"kind": "follow_end", "reason": "timeout"}`).

What the user sees:
- Permission `auto`: an `action` event with `outcome` `done` / `noop` / `failed`; for `done` and `failed` a `notify`
  event with `about: "action"` follows (the phone message "I did ..." / "I tried ... but it failed").
- Permission `tell`: a `suggestion` event, then a `notify` event with `about: "suggestion"` ("I would ...").
- The decider telling them something: `notify` with `about: "you"`. End of class: `notify` with `about: "report"`
  (only for a class it really got into). The same thing still on screen (an open poll) is told once.
- Every `notify` has `delivered` (true/false), so you can confirm delivery from the log. Without a notification
  channel only `about: "you"` events are logged (with `delivered: false`).

## Platforms
`caa adapter list` shows the installed ones and their actions. **Skyroom** is fully built in: the class link is enough;
it enters as a guest under `--display-name` (typed into Skyroom's hidden nickname field), waits in the queue and starts
when the teacher opens the room. Skyroom does not always let guests who were already waiting in, so after
`class.queue_recheck_s` (default 300, 0 = never) in the queue it opens the room again. When the student drops out of the
room ("reload the page", back on the login page, or no word from the server for 180 s) it enters again by itself
(`state: rejoining`, then `in_room`), until `--until`; without an end time, a rejoin that cannot get in within
`class.join_timeout_min` ends the session (`ended_by: join_timeout`). **Adobe Connect** is built in too
(any `*.adobeconnect.com` room, and university servers like `vc.<uni>/<room>/`, recognised from the page): it enters as a
guest with `--display-name`, always picks the browser (HTML client) over the desktop app, waits until the host lets
guests in, and offers `send_chat`, `set_hand`, `react` (agree, disagree, applause, laughter, speak_louder, speak_softer,
speed_up, slow_down, step_away, clear) and `answer_poll`. Rooms without guest entry: the user signs in once in the
opened window. Details: docs/ADOBE_CONNECT.md. **BigBlueButton** is built in as well (Greenlight v3/v2 room links,
`/html5client/` and API join links, `bbb.*` hosts, Iranian servers and their Persian UI; a provider's own join page that
does not look like BigBlueButton needs `--adapter bigbluebutton`): it enters as a guest with `--display-name`, ticks a
room's required recording notice, waits while the meeting has not started or a moderator must admit guests, picks
**Listen only** (never the microphone; a microphone-only room is entered without audio and the student is told), and
offers `send_chat`, `set_hand`, `react` (thumbs_up, thumbs_down, applause, happy, neutral, sad, clear), `answer_poll`
(typed-answer polls too) and `confirm_attendance` (BigBlueButton's activity check, which removes inactive users; with the
user's OK set it to `auto`). A refused entry (guest denied, removed, session ended) ends the session at once with
`state: error`. Details: docs/BIGBLUEBUTTON.md.

**Any other platform needs an adapter** (`join` fails with a `fix` saying so). Write one:
```
caa adapter new <platform> --match "<regex for its class URLs>"   # writes ~/.class-attendance-agent/adapters/<platform>.js
caa --json adapter test --url "<class link>"                       # read-only: state, actions, audio, me_found, hints
```
Your adapters live in `~/.class-attendance-agent/adapters/` (outside the git checkout, so `git pull` never touches them;
a file there with a built-in's name replaces it). Contract: `adapters/INTERFACE.md`. `adapter test` is `ok: true` only
(`adapter_ok`) when the template marker is gone, participants are found, the student is found (`me_found`,
`me_as_shown` = their name as the room shows it) and state() does not throw; otherwise `hints` says what is missing.
Audio is reported separately (`audio_ok`, `audio_hints`: "click once in the tab" when the browser blocks sound,
"reload the tab once" when it was open before caa attached): silence alone does not fail the test. It loads the
adapter and the recorder into the page's JavaScript but never clicks or runs an action; test actions only with the
user's OK. Skyroom, Adobe Connect and BigBlueButton tabs are not in the room until they join: add `--join` (with the user's OK, since
the display name then appears in the participant list, exactly like a real join; `--join-timeout` seconds, default 120)
to see the in-room state. Platforms that do not join by themselves need the user (or you, with their OK) to be in the
room in that tab: use attach mode.

## Permissions
`caa allow` (no arguments) lists the permissions, the valid action names (from the installed adapters) and the levels.
`caa allow <action> auto|tell|off` sets one (`default` for every action not listed); `caa allow <action> --remove`
drops it. Unknown action names are refused. `auto` does it, `tell` only notifies the user what it would do, `off`
hides the action. Applies from the next join.

## Needs the user's OK first
Turning an action to `auto`, testing any action in a real class, `adapter test --join` on a real class (they appear in
it), and sharing their student number.

## Exit codes
| code | when |
|---|---|
| 0 | ok (`status` of a session in any state but `error`; `adapter test` with `adapter_ok`; `doctor` with every check ok) |
| 1 | failed: `error` + `fix` in the JSON (`join` that could not start or get in, `status` of a session in `error`, a failed doctor check, ...) |
| 2 | the command line was wrong (unknown option, missing argument); with `--json` still `{ok: false, error, fix}` |
| 130 | interrupted (Ctrl+C) |

## Logs
One place: `<folder of config.yaml>/logs/` (`log.dir` in the config; relative to the config file). With the default
config that is `~/.class-attendance-agent/logs/<YYYY-MM-DD_HHMMSS>_<class>/` with `events.jsonl` (schema in
`docs/LOGS.md`), `run.log`, `report.md`, `report.json`; `status` and `join` print the exact `log_dir`. The folder's time
stamp equals the session id (`20261215-075918` ↔ `2026-12-15_075918_...`). Student number and other facts are masked in
the logs.

`caa view` serves a timeline page for the user (live while a class runs) at `http://127.0.0.1:8787` (`--port` picks the
first port to try; the next free one is used). With `--json` (or `--background`) it starts in the background and prints
`{"ok": true, "url": ...}` at once; `caa view --stop` stops it. Without them it runs in the foreground until Ctrl+C.
