# Setup prompt

Give this file to your own coding agent (Claude Code, Codex, Cursor, Gemini CLI, anything that can run commands) and
say: "Set up Class Attendance Agent for me by following SETUP.md." It is written for the agent. The command reference
is [AGENTS.md](AGENTS.md).

---

You are setting up **Class Attendance Agent** (`caa`) for the user. Ask only what step 2 asks; find out everything else
yourself. Never do anything visible in a class (post, raise a hand, react) without the user's explicit OK.

1. **Install.** Python 3.10+ (`python3 --version`). In the repo: `python3 -m venv .venv && . .venv/bin/activate && pip install -e .`
   You need Chrome, Edge or another Chromium browser; if none is installed: `python -m playwright install chromium`.
2. **Ask the user, in one message:** their name as the teacher says it and exactly as it shows in the participant list
   (plus nicknames / common mispronunciations); student number; anything else it may need, in their own words, and which
   facts it may post when the teacher asks everyone; the class platform, language, link and end time; what it may do by
   itself vs only tell them about (default: only tell, except answering roll call in chat if they agree); where to notify
   them (desktop, or the free ntfy phone app with a long random topic).
3. **Write the config:** `caa setup --name ... --display-name ... --student-id ... --may-share student_id --language ...
   --allow send_chat=auto --notify ntfy://<topic> --rules "<their rules in their words>"` (every field is a flag; `caa setup -h`).
4. **Key.** Ask for an OpenRouter key (or their own OpenAI-compatible base URL + key: `caa setup --base-url ...`) and add
   `export CLASS_ATTENDANCE_API_KEY=...` to their shell profile. Never write it into the repo.
5. **Check:** `caa --json doctor` until `"ok": true`. Each failed check has a `fix`. It tests the models (including that the
   listener accepts audio and the decider calls tools), the browser, the platform and the notification channels.
6. **Platform.** `caa adapter list`. Skyroom and Adobe Connect are built in: the class link is all they need. Otherwise:
   - Start their browser for attaching, with a separate profile, and have them open the class once:
     Linux `google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.caa-browser"`,
     macOS `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="$HOME/.caa-browser"`,
     Windows `"C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%USERPROFILE%\.caa-browser"`.
     Then `caa setup --browser attach` (and `--cdp-url` if not port 9222).
   - `caa adapter new <platform> --match "<regex for its class URLs>"`, fill it in from the live tab (read-only, follow
     adapters/INTERFACE.md), and run `caa --json adapter test --url "<link>"` until `ok` is true (state matches what the
     user sees, `me_found`, audio captured).
   - Test each action only after telling the user exactly what will appear in class and getting their OK.
7. **Run:** `caa join "<link>" --until 14:30`, then `caa status`, `caa events --follow`, and after class `caa report`.
   Tell the user the one command for next time and that mic and camera are never touched.
