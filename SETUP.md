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
2. **Ask the user, in one message:** every name they may be recognised or called by: first and family name in the
   class's own script (e.g. Persian) and in English letters; **which of them the class should see** when the agent
   enters (the display name, 3-29 characters); their student number; any other name the teacher calls them by (a
   nickname, a different first name, "Mr./Ms. X", the family name alone, common mispronunciations); anything else it may
   need, in their own words, and which facts it may post when the teacher asks everyone; the class platform, language,
   link and end time; what it may do by itself vs only tell them about (default: only tell, except answering roll call in
   chat if they agree); where to notify them (desktop, the free ntfy phone app with a long random topic, or, for Mana
   users, their Mana's iMessage: integrations/mana/README.md).
3. **Write the config:** `caa setup --first-name ... --last-name ... --first-name-en ... --last-name-en ... --show native
   (or latin, or --display-name "...") --called-by ... --student-id ... --may-share student_id --language ...
   --allow send_chat=auto --notify ntfy://<topic> --rules "<their rules in their words>"` (every field is a flag; `caa setup -h`).
   "none" answers `--student-id` and `--called-by`. The output's `identity_missing` lists anything not asked yet, with
   the question to ask; ask it and run `caa setup` again until it is empty. `caa allow` lists the action names it accepts.
4. **Key.** Ask for an OpenRouter key (or their own OpenAI-compatible base URL + key: `caa setup --base-url ...`). It is
   read from the environment variable `CLASS_ATTENDANCE_API_KEY`, which must be set for `caa doctor` and `caa join`
   (the background session inherits it): add `export CLASS_ATTENDANCE_API_KEY=...` to their shell profile, or pass it
   in the environment of each command. Never write it into the repo or the config.
   Then `caa asr install`: free speech-to-text on this machine (TinyASR; needs git, a C compiler and Rust once, about a minute; run it after step 3, it reads the language from the config). Without it
   the deciding model is sent the sound every few seconds instead, and the student is told. Languages: Persian, English, Arabic, Turkish, French, German.
5. **Check:** `caa --json doctor --send-test --url "<class link>"` until `"ok": true`. Each failed check has a `fix`. It
   checks the identity (every name asked), the key with one cheap call (an endpoint it cannot reach, or a proxy problem,
   fails with a network fix), tests each model and its fallback (speech to text, the deciding model, the gate if it is on), the
   browser it will use, that the link answers and which adapter handles it, and sends one test notification (ask the
   user whether it arrived).
6. **Platform.** `caa adapter list`. Skyroom, Adobe Connect and BigBlueButton are built in: the class link is all they need. They enter
   as a guest under the display name (that is the name the class will see), check what the room shows for the student's
   own participant (by the platform's own "this is me" marker, never by name) and fix or report a difference. To see the
   room as the agent will, with the user's OK (they appear in the participant list):
   `caa --json adapter test --url "<link>" --join` (shows `me_as_shown`, `name_ok`, `namesakes` and the participants).
   Without `--join` it never clicks and only shows the login page. Otherwise:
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
