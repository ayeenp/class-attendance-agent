# AGENTS.md: using Class Attendance Agent for your user

You are the user's own agent. Use the `caa` command. Every command takes `--json` and prints one JSON object
(`events` prints one JSON object per line). Exit code 0 = ok, 1 = failed: the JSON has `error` and usually `fix`, which
you should act on. Never ask the user something the config or a command can tell you.

## Install (once)
```
git clone https://github.com/ayeenp/class-attendance-agent && cd class-attendance-agent
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
```
The key: ask the user for an OpenRouter key (or any OpenAI-compatible endpoint + key) and put it in their shell profile as
`CLASS_ATTENDANCE_API_KEY` (never into a file in the repo). Other endpoint: `caa setup --base-url <url>`.

## Set up (once)
```
caa setup --name "<as the teacher says it>" --display-name "<exactly as in the participant list>" \
  --name-variant "<nickname or how it gets mispronounced>" --student-id "<number>" --may-share student_id \
  --language Persian --allow send_chat=auto --allow set_hand=tell --notify ntfy://<long-random-topic> \
  --rules "<the user's own rules in their words>"
caa --json doctor          # repeat until "ok": true; each failed check has a "fix"
```
Ask the user (one message): name as said and as shown, student number, what it may post by itself vs only tell them
about, where to notify them (desktop or the free ntfy phone app), and any rules. Facts can also go in as plain words:
`--profile-text "..."` plus `--display-name` (the display name is needed to recognise them in the room).
Config lives in `~/.class-attendance-agent/config.yaml` (or `./config.yaml`); `-c` picks another.

## Every class
```
caa --json join "<class link>" --until 14:30      # returns at once with a session id; runs in the background
caa --json status                                  # state, wakes, actions, cost, last errors
caa events --kinds action,suggestion,notify,error --follow   # what it does, live
caa --json stop                                    # stops early; the report is still written
caa report                                         # after class: what was taught, announcements, when they were needed, cost
```
`--until` accepts 14:30, 2:30pm, 90m, 1.5h. A time already passed is an error.

## Platforms
`caa adapter list` shows the built-in ones. **Adobe Connect** is built in too (any `*.adobeconnect.com` room, and university
servers like `vc.<uni>/<room>/`, recognised from the page): it enters as a guest with `--display-name`, always picks the
browser (HTML client) over the desktop app, waits until the host lets guests in, and offers `send_chat`, `set_hand`,
`react` (agree, disagree, applause, laughter, speak_louder, speak_softer, speed_up, slow_down, step_away, clear) and
`answer_poll`. Rooms without guest entry: the user signs in once in the opened window. Details: docs/ADOBE_CONNECT.md.
**Skyroom** is fully built in: the class link is enough; it opens its own
browser window, enters as a guest, waits in the queue and starts when the teacher opens the room.
For any other platform the user's class must be open in their Chromium browser (started with
`--remote-debugging-port=9222`, see SETUP.md) or you write an adapter:
```
caa adapter new <platform> --match "<regex for its class URLs>"   # template in adapters/<platform>.js
caa --json adapter test --url "<class link>"                       # read-only: state, actions, audio, me_found, hints
```
Contract: `adapters/INTERFACE.md`. `adapter test` never clicks; test actions only with the user's OK.

## Permissions
`caa allow <action> auto|tell|off` (`send_chat`, `set_hand`, `react`, ...; `default` for the rest). `auto` does it,
`tell` only notifies the user what it would do, `off` hides the action. Applies from the next join.

## Needs the user's OK first
Turning an action to `auto`, testing any action in a real class, and sharing their student number.

## Logs
`~/.class-attendance-agent/logs/<date>_<class>/`: `events.jsonl` (schema in `docs/LOGS.md`), `run.log`,
`report.md`, `report.json`. `caa view` opens a timeline page for the user.
