# BigBlueButton

Built in: `caa join "<room link>"` works for BigBlueButton rooms, including the self-hosted servers Iranian universities,
schools and providers run (Persian UI). Recognised from the link: Greenlight v3 rooms (`/rooms/<id>/join`), Greenlight
v2 rooms (`/b/<id>`), client links (`/html5client/...`), API join links (`/bigbluebutton/api/join?...`) and hosts with
`bbb` or `bigbluebutton` in the name (`bbb.<uni>.ac.ir`, `*.bigbluebuton.ir`, ...); otherwise from the page itself. A
provider's own join page that does not look like BigBlueButton (just a name box and a «ورود به کلاس» button): pass
`--adapter bigbluebutton` (or `caa setup --adapter bigbluebutton`).
The adapter is `adapters/bigbluebutton.js`, the join helper `join_bigbluebutton` in `class_attendance_agent/platforms.py`.
No audio tap is needed: the client plays the class on `<audio id="remote-media">`, which `js/recorder.js` finds by itself.

## Joining: name, waiting, audio, sign-in
- **Name.** The guest name it types is `profile.display_name` (`caa setup --display-name`), so that is what the class
  sees. Use the name as the teacher knows it, in the class's script (Persian for an Iranian class).
- **Join pages.** Greenlight v3: types the name into `#joinFormName`, ticks the room's recording notice when the room
  requires it (Greenlight will not let anyone join without it; logged), presses Join Meeting. Greenlight v2: the
  `[join_name]` box and Join. A provider's or university's own page: an empty name box and a button reading «ورود به
  کلاس» / «پیوستن به جلسه» / «ورود» / Join (it prefers a button naming the class or session, since a bare «ورود» may be a
  login). A direct client link needs nothing.
- **Waiting.** "The meeting has not started yet" (Greenlight; it joins by itself when the meeting starts) and the guest
  lobby («لطفاً منتظر بمانید تا مدیر، پیوستن شما به جلسه را تأیید کند») give `state: queued`; it waits up to
  `class.join_timeout_min` (default 30), then ends with `ended_by: join_timeout` and notifies the student.
- **Audio.** In the audio dialog it presses **Listen only** («تنها شنونده»), never Microphone. If the dialog was closed or
  never shown, it opens it once from the Join audio button. A room that offers only the microphone is entered
  **without audio**: the session logs an `error` (`where: audio`) and notifies the student once; the agent then follows
  only the chat and the participants.
- **Refused.** "Guest denied", "You have been removed from the session", "Session ended", "Session does not exist", a
  full room (in English or Persian): the session ends at once with `state: error`, the reason, and a notice to the
  student, instead of waiting for the timeout.
- **Login-only rooms** (Greenlight "You must be signed in", Moodle, a provider panel asking for a password) and rooms
  with an **access code**: `state: needs_sign_in`, student notified once. They sign in (or type the code) once in the
  agent's browser window (`caa setup --headless false`, or attach mode with their own browser); the agent keeps waiting
  and joins after that. The launched browser keeps the sign-in in its profile.

## What it does
- **State:** participants with `moderator` / `presenter` / `guest` and statuses (`hand raised`, `away`, `thumbs up`,
  `thumbs down`, `applause`, `happy`, `neutral`, `sad`, `confused`), `me` from the row BigBlueButton marks as mine, the
  public chat (oldest first; a message without a header is credited to the sender above it), and `notes` with an open
  poll and its options, BigBlueButton's activity check, and a "session ended" screen.
- **Actions:**
  - `send_chat {text}`: types into the public chat (`#message-input`); "cannot send" when the moderator locked the chat.
  - `set_hand {up}`: the raise-hand button (3.0), the same item in the reactions menu (2.7), or the raise-hand status
    button (2.4-2.6); checks my state first ("already up").
  - `react {kind}`: `thumbs_up`, `thumbs_down`, `applause`, `happy`, `neutral`, `sad`, or `clear`, from the reactions
    menu (reactions may be off on a server: then it says so).
  - `answer_poll {option, question?}`: option number or text; for a typed-answer poll the text to send; several-answer
    polls get one option ticked and submitted. BigBlueButton hides the poll once answered, so an answer is never changed
    ("already answered X").
  - `confirm_attendance {}`: presses the button of the activity check («بررسی فعالیت کاربر» / "User activity check"),
    which BigBlueButton shows to users it thinks are inactive and removes them if nobody answers. Set it to `auto`
    (`caa allow confirm_attendance auto`, with the student's OK) so a long class does not end with the agent kicked out.
  - Never microphone, camera or screen sharing.

## Where the selectors come from (Dec 2026)
Read from the client's own source, `github.com/bigbluebutton/bigbluebutton` branches `v3.0.x-release` and
`v2.7.x-release` (`bigbluebutton-html5/imports/ui`), its `fa_IR` locale for the Persian texts, and Greenlight v3
(`app/javascript/components/rooms/room/join`): the `data-test` attributes the BigBlueButton team keeps for its own
end-to-end tests (`userListItem`, `userListItemCurrent`, `moderatorAvatar`, `raisedHandsTitle`, `chatMessageItem`,
`messageContent`, `msgListItem`, `chatUserMessageText`, `raiseHandBtn`, `lowerHandBtn`, `reactionsButton`, `reaction`,
`remove-reaction`, `pollingContainer`, `pollQuestion`, `pollAnswerOption`, `submitAnswer`, `optionsAnswers`,
`submitAnswersMultiple`, `audioModal`, `listenOnlyBtn`, `microphoneBtn`, `joinAudio`, `leaveListenOnly`, `guestMessage`,
`meetingEndedModal`), plus `#message-input`, `#remote-media`, `#raised-hand-index-<n>`, `#joinFormName`,
`.join-meeting-btn`.

## Not verified
Nothing here has run against a live BigBlueButton room yet (we never enter or post in real rooms). Not covered by the
fixture: Greenlight v2's exact markup (`[join_name]`, `#room-join` are from memory of v2), versions before 2.6 beyond the
raise-hand status button, the 3.0 user list when it pages a very large class (only rendered rows are seen), breakout
rooms, private chat. Run `caa adapter test --url <link>` in a real class (read only; add `--join` to enter as a guest
first, with the student's OK) and fix selectors here if something is missing.

## Test without a class
From the repo root with the venv active: `python tests/test_bigbluebutton.py` (no models; needs Chrome or
`python -m playwright install chromium`). `tests/fixtures/bigbluebutton/` holds a Persian Greenlight v3 join page, an
Iranian provider's own join page, and a fake client (`html5client/`, 3.0 markup, or 2.7 with `?v=27`; `&nolisten` for a
microphone-only room) with a guest lobby, the audio dialog, a roll call naming «سارا کریمی» on `#remote-media`, a chat
wave, hands, reactions, a poll (typed in 2.7) and an activity check. Full run with the models: serve the folder
(`python -m http.server 8000 -d tests/fixtures/bigbluebutton`), then `caa setup --headless true ...` and
`caa join http://127.0.0.1:8000/rooms/abc-xyz-123/join --until 2m`.

## Identity
The agent types the display name on the join page (over a remembered one; a name fixed by a sign-in is reported) and,
once in, reads back the name of its own row (`[data-test=userListItemCurrent]`), never matching by name. Guests cannot
rename themselves after entering, so a different shown name (for example an API join link that carries another
`fullName`) is reported to the student. Chat has no "mine" marker: a message is the student's own only when no one else
in the room has that name (else, only text the agent typed).
