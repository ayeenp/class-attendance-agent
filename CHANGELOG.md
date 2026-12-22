# Changelog

## 0.4.1 (2026-12-22)

Fixes from the live Kargah Electrical Skyroom trial:

- **Decider-owned repeat handling with timestamps:** Removed the code-level `skipped, already in chat` guard that
  blocked a second identical attendance reply later in the same class. Kept only a 15 s anti-double-post guard for
  racing wakes. Stamped `heard_last_seconds`, `chat_last`, and `already_done_by_me` (with clock time, relative age, and
  the cue answered) so the decider distinguishes repeating the same request from a new request later, without singling
  out any reply word.
- **Join/rejoin chat history isolation:** Chat messages already on screen when entering or re-entering a room are
  snapshotted immediately at `in_room` and marked `history: true`, never added to `already_done_by_me`, and excluded
  from the report summary and "What the agent did" section.
- **Transcriber reliability and accuracy:** Retry once with `ffmpeg` `ogg/opus` conversion whenever an audio endpoint
  refuses `webm` (400 format error) in both `transcribe` and `listen`. Switched the default `transcriber` in
  `config.example.yaml` to `google/gemini-3.8-flash` (`reasoning.effort: minimal`), keeping `xiaomi/mimo-v2.6-flash` as
  the listener; `caa doctor` now checks transcriber audio too when it differs from the listener.
- **Built-in reasoning log and one-line "Why":** Every `decision` event in `events.jsonl` now stores `reasoning`
  (`message.reasoning` / `reasoning_content`), `model`, `role`, tool `calls`, and a privacy-safe `ctx` summary. Every
  action, suggestion, and decider `notify_student` notification includes a one-line `Why:` with what the teacher just
  said and the decider's reason (works with Apprise and the Mana iMessage relay).
- **Clean platform detection:** Pick by URL hint (`@match`) only when the match is unique across installed adapters;
  otherwise load the page and pick by cheap DOM/script (`@detect`) or HTML (`@detect-html`) signatures (`--adapter`
  still overrides). Clear errors now list every URL hint and signature probed, and `adapters/INTERFACE.md` documents how
  third-party adapters declare signatures.
- **README and its GIF for 0.4.1:** the GIF shows the new Gemini transcript step, the decider that sees what it already
  did, the `Why:` line on phone notifications, and two new scenes (the same request again: it waits; a new request
  later: it answers again). Its source is now in the repo (`docs/gif/architecture.html`, rebuilt by `docs/gif/render.py`).
  README cost line corrected to about 30¢ per 1.5-hour class with the defaults (Gemini running transcript included).

## 0.4.0 (2026-12-21)

- Identity overhaul: setup asks every name the student may be called by; rooms find self strictly by platform markers
  (`my-user` / `my-chat-msg`, Adobe Connect "You" row, BigBlueButton current-user row) and warn on namesakes.
- Skyroom in-room name dialog filling and self-rename, plus queue recheck and automatic rejoin.
- BigBlueButton adapter and guest join helper.
- Optional Mana iMessage notification relay (`integrations/mana/`).
