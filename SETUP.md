# Setup prompt

Give this file to your own coding agent (Claude Code, Codex, Cursor, Gemini CLI, anything that can run commands) and
say: "Set up Class Attendance Agent for me by following SETUP.md." It is written for the agent. The command reference
is [AGENTS.md](AGENTS.md).

---

You are setting up **Class Attendance Agent** (`caa`) for the user. Ask only what step 2 asks; find out everything else
yourself. Never do anything visible in a class (post, raise a hand, react) without the user's explicit OK.

1. **Install.** Python 3.10+ (`python3 --version`). In the repo: `python3 -m venv .venv && . .venv/bin/activate && pip install -e .`
   (`caa` works while that venv is active; in a new shell activate it again or call `.venv/bin/caa`.)
   You need Chrome, Edge or another Chromium browser; if none is installed: `python -m playwright install chromium`.
   On a machine without a display (a server, a container) the browser must run headless: add `--headless true` in step 3.
2. **Ask the user, in one message:** their name as the teacher says it and exactly as it shows in the participant list
   (plus nicknames / common mispronunciations); student number; anything else it may need, in their own words, and which
   facts it may post when the teacher asks everyone; the class platform, language, link and end time; what it may do by
   itself vs only tell them about (default: only tell, except answering roll call in chat if they agree); where to notify
   them (desktop, or the free ntfy phone app with a long random topic).
3. **Write the config:** `caa setup --name ... --display-name ... --student-id ... --may-share student_id --language ...
   --allow send_chat=auto --notify ntfy://<topic> --rules "<their rules in their words>"` (every field is a flag; `caa setup -h`).
   `caa allow` lists the action names it accepts.
4. **Key.** Ask for an OpenRouter key (or their own OpenAI-compatible base URL + key: `caa setup --base-url ...`). It is
   read from the environment variable `CLASS_ATTENDANCE_API_KEY`, which must be set for `caa doctor` and `caa join`
   (the background session inherits it): add `export CLASS_ATTENDANCE_API_KEY=...` to their shell profile, or pass it
   in the environment of each command. Never write it into the repo or the config.
5. **Check:** `caa --json doctor --send-test --url "<class link>"` until `"ok": true`. Each failed check has a `fix`. It
   checks the key with one cheap call, tests the models (the listener accepts audio, the decider calls tools), the
   browser it will use, that the link answers and which adapter handles it, and sends one test notification (ask the
   user whether it arrived).
6. **Platform.** `caa adapter list`. Skyroom, Adobe Connect and BigBlueButton are built in: the class link is all they need. They enter
   as a guest under `--display-name` (that is the name the class will see). To see the room as the agent will, with
   the user's OK (they appear in the participant list): `caa --json adapter test --url "<link>" --join` (shows
   `me_as_shown` and the participants). Otherwise:
   - Start their browser for attaching, with a separate profile, and have them open the class once:
     Linux `google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.caa-browser"`,
     macOS `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="$HOME/.caa-browser"`,
     Windows `"C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%USERPROFILE%\.caa-browser"`.
     Then `caa setup --browser attach --cdp-url http://127.0.0.1:9222` (use the port you chose). caa only attaches when
     told to; it touches only the class tab and closes that tab at the end if it opened it.
   - `caa adapter new <platform> --match "<regex for its class URLs>"` writes a template to
     `~/.class-attendance-agent/adapters/<platform>.js` (outside the repo, so updates never touch it). Fill it in from the
     live tab (read-only, follow adapters/INTERFACE.md), delete its `caa-template` line, and run
     `caa --json adapter test --url "<link>"` until `ok` is true (participants found, `me_found`; `hints` says what is
     missing; audio is reported separately in `audio_ok` / `audio_hints`).
   - A page that looks like a built-in platform but is not recognised: `caa setup --adapter skyroom` (or `bigbluebutton`, e.g. for a
     provider's own BigBlueButton join page, or `--adapter <path>`).
   - Test each action only after telling the user exactly what will appear in class and getting their OK.
7. **Run:** `caa join "<link>" --until 14:30 --class-name "<course>"`, then `caa status`, `caa events --follow`, and after
   class `caa report`. Logs: `~/.class-attendance-agent/logs/` (docs/LOGS.md).
   Tell the user the one command for next time and that mic and camera are never touched.
