# Setup prompt

Give this file to your own coding agent (Claude Code, Codex, Cursor, Gemini CLI, anything that can run commands on
your machine) and say: "Set up Class Attendance Agent for me by following SETUP.md." It is written for the agent.

---

You are setting up **Class Attendance Agent** for the user: a small program that sits in their online class while they are
away, listens with cheap models, and answers roll call or tells them when they're needed. Work through the steps in
order. Ask the user only what the steps say to ask; everything else, find out yourself. Never do anything visible in
the class (post, raise a hand) without the user's explicit OK.

## 1. Install
- Python 3.10+. In this folder: `python -m venv .venv`, activate it, `pip install -r requirements.txt`.
  No `playwright install` is needed: it connects to the user's own browser.
- If the user's endpoint does not accept webm audio, install `ffmpeg` too (step 3).

## 2. Ask the user (one message, plain questions)
1. Their name as the teacher says it, and exactly as it shows in the participant list (plus nicknames or how the
   name gets mispronounced).
2. Their student number.
3. Anything else the agent may need, in their own words (they can answer in a sentence), and which of these facts
   it may post in chat when the teacher asks everyone (for example the student number).
4. The class: platform (Skyroom, BigBlueButton, Google Meet, Zoom, Adobe Connect, Moodle...), language, link, end time.
5. What it may do by itself vs. only tell them about: posting in chat, raising a hand, anything else the platform has.
   Default: everything is "tell" until they say otherwise.
6. Where to be notified: desktop notification, phone (ntfy app or a Telegram bot), or both.

Write `config.yaml` from `config.example.yaml`. The profile can be a structured block or one paragraph of their words.
Rules they state go into `rules` in their own words.

## 3. AI endpoint
- Any OpenAI-compatible `/chat/completions` endpoint works. The default models are on OpenRouter; ask the user for an
  OpenRouter key (or their own provider's base URL and key) and have them put it in the environment variable named in
  `llm.api_key_env` (shell profile or a `.env` they source). Never write the key into a file in this folder.
- The `listener` and `transcriber` must accept audio input (`input_audio`). If their provider has no such model,
  say so and suggest OpenRouter.
- Run `python -m class_attendance_agent test-llm`. The room score should be high and the decider should call `send_chat`.
  Cost at defaults: about 2–5 cents per class hour.

## 4. Browser
- It must be a Chromium-based browser (Chrome, Brave, Edge, Arc, Vivaldi, Opera). Firefox and Safari can't be used.
- Start it with remote debugging on a **separate profile** (recent Chrome refuses it on the default profile):
  - Linux: `google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.class-attendance-agent-browser"`
  - macOS: `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir="$HOME/.class-attendance-agent-browser"`
  - Windows: `"C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="%USERPROFILE%\.class-attendance-agent-browser"`
  (use the user's own browser's path). Offer to make a shortcut for it.
- Ask the user to sign in to their class platform in that window once and open the class. Check
  `curl -s http://127.0.0.1:9222/json/version` answers.

## 5. Adapter (the part that differs per classroom)
- If `adapters/<platform>.js` exists, use it. Otherwise write one following `adapters/INTERFACE.md`, and check
  whether a maintained open-source library already exposes this platform's chat and participants before writing your
  own selectors.
- To write it, inspect the live class tab read-only (connect with Playwright over CDP and read the DOM; don't click).
  Find: the participant list and each person's visible states, the chat messages, anything on screen that asks for a
  response, the chat input, and the controls the user allowed in step 2.
- Run `python -m class_attendance_agent check`. It prints the tabs, the state (participants, chat, notes), the actions and
  whether audio is being captured. Fix the adapter until the state matches what the user sees.
- Before testing any action, tell the user exactly what will appear in class and wait for their OK (best before class
  starts, or in a test room).
- If it works and the platform isn't in `adapters/` yet, offer to open a pull request with it.

## 6. Notifications
- Put Apprise URLs in `notify.urls`: `dbus://` (Linux desktop), `macosx://` (macOS, may need
  `brew install terminal-notifier`), `windows://` (Windows), `ntfy://<long-random-topic>` (free ntfy phone app,
  subscribe to the same topic), `tgram://<bot token>/<chat id>` (Telegram bot).
- Send a test: `python -c "import apprise; a=apprise.Apprise(); a.add('<url>'); print(a.notify(title='class-attendance-agent', body='test'))"`.

## 7. Run
- `python -m class_attendance_agent run` with the class open. It stops at `class.until`, or when the tab closes. Logs go to
  `logs/`; the last line has the number of checks, wakes, actions and the cost.
- Tell the user how to start it next time (one command), and that mic and camera are never touched.
