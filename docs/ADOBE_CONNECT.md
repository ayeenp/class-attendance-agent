# Adobe Connect

Built in: `caa join "<room link>"` works for `*.adobeconnect.com` / `*.acms.com` rooms and for university servers
(`vc.<uni>/<room>/`, recognised from the page). The adapter is `adapters/adobeconnect.js`, the join helper
`join_adobeconnect` in `class_attendance_agent/platforms.py`, the audio tap `adapters/init/adobeconnect-audio.js`.

## Joining: name, waiting room, sign-in
- **Name.** The guest name it types is `profile.display_name` (`caa setup --display-name`), so that is what the class
  sees in the attendee list. Use the name as the teacher knows it, in the class's script; add other spellings with
  `--name-variant`. `caa adapter test --url <link> --join` shows `me_as_shown`, how the room lists it.
- **Waiting room.** While the host has not started the room or not admitted guests, `caa status` shows
  `state: queued` and the log a `join` event `queued`. It waits up to `class.join_timeout_min` (default 30 min), then
  ends the session (`state: error`, `ended_by: join_timeout`) and notifies the student. A host who never admits it
  therefore costs nothing but that wait; join again later if the class starts late.
- **Login-only rooms** (no "Enter as a Guest"): `state: needs_sign_in`, and the student is notified once. They sign in
  once in the agent's browser window (so not headless: `caa setup --headless false`, or attach mode with their own
  browser); the agent keeps waiting and enters after that. The launched browser keeps the sign-in in its profile
  (`~/.class-attendance-agent/browser`), so next time it enters by itself.
- **A tab that was already open** (attach mode): the audio tap must be in place before the room loads, so the agent
  reloads the tab once at join (and enters again if the reload left the room). `class.reload_for_audio: false` turns
  this off; then it logs an `error` (`where: audio`) and notifies the student to reload it themselves.

## What it does
- **Join:** picks guest entry (`#guestEntry` radio or a Guest tab), types the name into `#guestName` / `[name=guestName]`,
  presses Enter Room (`#btnEnter` or the form's submit), then on the launch page picks **Continue in this browser**
  (`#launchMeetingConnectInBrowserLogo`) or a button reading "Open in browser" / "ورود با مرورگر"; never anything about
  the app, a download or an install. If the launch page stays, it reloads with `launcher=false` (the server then opens
  the HTML client directly). While the room shows "Waiting for Host" / "request to enter has been sent" it waits.
  Rooms that only admit registered users: it logs that the student must sign in once in the opened window.
- **State:** participants with `host`/`presenter`/`guest` and statuses (hand raised, agree, disagree, applause, laughter,
  stepped away, speak louder/softer, speed up, slow down), `me` from the row marked "You", chat of the first chat pod
  (oldest first, sender + text), and `notes` with open polls and their options, quiz pods and open dialogs.
- **Actions:** `send_chat`, `set_hand {up}` (checks my row first), `react {kind}` (the real status menu; `clear` clears),
  `answer_poll {option, question?}` (option number or text; never changes a vote already given: "already answered X").
  Never mic, camera or screen share.
- **Audio:** the HTML client plays sound through Web Audio inside the `#html-meeting-frame` iframe, with no `<audio>` in
  the DOM, so the init script tees whatever reaches the speakers into a stream the recorder reads. It must be in place
  before the room loads: caa adds it when it opens the tab. A tab that was already open (attach mode) needs one reload.

## Verified (Dec 2026)
Against public recordings on `noaabroadcast.adobeconnect.com` (Adobe Connect 12.12.2, same HTML client as live rooms),
read only: the iframe layout, pod/title markup, the real chat pod DOM (state() read all 8 messages correctly), the empty
poll pod, the launch page and its browser card, `launcher=false`, and audio capture (the tap + recorder got the speech
at levels 0.07-0.1; a captured 8 s chunk transcribed to the webinar's opening). The real 12.12 login page confirms the
guest field name `guestName`.

## Read from the client's code, not yet seen rendered live
Attendee rows (`#attendeeItemDiv-<id>`, `#attendeeItemUserNameSpan-<id>`, `#attendeeItemYou-<id>`, status icons with SVG
classes `Us<Status>AttendeePod18Cls`, group headers `customAccordionHeader`/`customAttendeeGroupText`), the status menu
(`#usDropDown`, `#userStatusMenu`, `#usMenuItem-<speechQuestion|speechAgree|...>`, `#usClearStatus`), the chat input
(textarea in `chatComposeArea`, Enter sends), open poll options (`singleChoiceOptionUpperDiv_<pod>_<n>`, radio
`singleChoiceOptionRadioButton_<pod>_<n>`, label `singleChoiceRadioButtonLabel_<pod>_<n>`), lobby texts.

## Not verified
Live guest entry on a real room (no public room allowing guests was reachable; we never enter or post in real rooms),
the classic `#guestEntry`/`#btnEnter` form (taken from github.com/MohammadAmin-Andy/adobe-connect-auto-attendance, used on
Iranian university servers), the element that opens `#usDropDown`'s menu (it tries the dropdown's non-icon button, and
falls back to the status icon, which raises the hand when there is no status), multiple-choice and short-answer polls,
quiz pods, and the newer device entry screen ("Join"). Run `caa adapter test --url <link>` in a real class (read only; add `--join` to enter as a guest first, with the
student's OK) and fix selectors here if something is missing.

## Test without a class
Run the tests from the repo root with the venv active (`. .venv/bin/activate`; they need the package's dependencies and
Chrome or `python -m playwright install chromium`).
`tests/fixtures/adobeconnect/` is a fake room with the structure above (login, launch page, lobby, HTML client in the
iframe, Web Audio roll call naming «سارا کریمی», a chat wave, hands, a poll). `python tests/test_adobeconnect.py` checks
join, state and every action (no models). Full run: serve the folder (`python -m http.server -d tests/fixtures/adobeconnect`),
then `caa setup --browser launch --headless true ...`, `caa join http://127.0.0.1:8000/myclass/ --until 2m`.

## Identity
The agent types the display name into the guest form (over a name the browser remembers) and, once in, reads back the
name of its own attendee row (`#attendeeItemYou-<id>`, the client's "You" marker), never matching by name. Guests
cannot rename themselves after entering, so a different shown name is reported to the student. Chat has no "mine"
marker: a message is the student's own only when no one else in the room has that name (else, only text the agent
typed).
