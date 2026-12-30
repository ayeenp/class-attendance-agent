# Adapter interface

An adapter is one JavaScript file that teaches class-attendance-agent one classroom (Skyroom, BigBlueButton, Meet, Zoom web,
Adobe Connect, a university's own page...). It runs inside the class tab and defines `window.__caAdapter`.
Built-in adapters live in `adapters/`; your own go in `~/.class-attendance-agent/adapters/` (`caa adapter new <name>`
writes a template there; a file with a built-in's name replaces it). `caa adapter list` shows both.
Audio needs no adapter: `js/recorder.js` captures whatever the tab plays.

```js
window.__caAdapter = {
  name: 'my-platform',

  // Called every ~4 s. Must be fast, must never click or change anything. Return what a person would see.
  state() {
    return {
      me: 'My Name',                      // the name the room shows for MY OWN participant, from the platform's own
                                          // "this is me" marker (a row class, a "(You)" label), never matched by name
      participants: [                     // everyone in the room
        { name: 'Sara K', status: ['hand raised'], self: false },   // any short visible states: 'hand raised',
        { name: 'My Name', status: [], self: true },                // 'thumbs up', 'away'... self: true on MY row only
        { name: 'My Name', status: [], self: false },               // a namesake: another person, same name
      ],
      chat: [ { from: 'Sara K', text: 'present', mine: false, time: '13:38' } ],   // last ~15 public chat messages,
                                          // oldest first; mine: true / false from the platform's own marker, null when it
                                          // cannot tell; time: optional, the send time as the page shows it (below)
      clock: '13:40:02',                  // optional, needed with `time`: the browser's time of day now
      my_chat: [ { text: '40112345', time: '13:39' } ],   // optional: my own last messages from the whole chat,
                                          // for when a busy chat has pushed them out of `chat`
      name_prompt: false,                 // optional: true while the room asks for my name (its name dialog is open)
      notes: '',                          // anything else on screen that may ask for a response, as short text:
                                          // an open poll, an attendance popup, a quiz banner. '' when nothing.
      dropped: null,                      // optional: a short reason when the page shows the student is no longer in
                                          // the room (dropped, kicked, "reload the page"); the agent then opens the
                                          // class link again and re-enters through the join helper. null when in.
    };
  },

  // What the agent may do. Only things this platform really has. Each one is offered to the deciding model,
  // filtered by the user's permissions. Keep descriptions short and literal.
  actions: {
    send_chat: {
      description: 'Type a message in the public class chat as me.',
      params: { text: { type: 'string' } },
      required: ['text'],
      run({ text }, ctx) {
        const box = document.querySelector('...');   // the chat input
        box.focus();
        return { keyboard: { text, press: 'Enter' } };  // let the runner type it with real key events
      },
    },
    set_hand: {
      description: 'Raise or lower my hand.',
      params: { up: { type: 'boolean' } },
      required: ['up'],
      run({ up }, ctx) { /* click only if the current state differs; return a short string */ },
    },
    // react: { ... }, answer_poll: { ... }, confirm_attendance: { ... } — only if the platform has them.
  },
};
```

Things that matter:
- **Send times, if the page shows them.** Give each chat message the `time` exactly as shown (`13:38`, `1:38 PM`,
  `۱۳:۳۸`; hidden elements are fine, read `textContent`) and give `clock` as `new Date().toTimeString().slice(0, 8)`.
  Ages are worked out against that clock, so the browser's timezone does not have to match caa's. With them, chat sent
  up to about 2-3 minutes before a join counts as still going on (a roll call caa walked in on). Without `time` or `clock`,
  chat already on screen is only "before join", as before. Do not pass relative text such as "2 min ago".
- **Identity: mark yourself, never match by name.** Someone else can be in the room under the student's name (the
  student on another device, a classmate). So set `self: true` on the student's own participant, and `me` to its shown
  name, from whatever the platform uses to mark the current user (Skyroom `row.user-row.my-user`, Adobe Connect
  `#attendeeItemYou-<id>`, BigBlueButton `[data-test=userListItemCurrent]`), and `self: false` on every other row. For chat,
  set `mine` from the platform's marker when it has one (Skyroom `div.chat-msg.my-chat-msg`); without one, `mine: true`
  only when the sender is the student's shown name and no other participant has it, else `null` (the runner then counts
  a message as mine only if it typed that text itself). Once any participant has a `self` key (or `me` is set), the
  runner uses only these markers. An adapter without them still works: the runner then matches the profile's names
  (case-insensitive; a trailing "(You)"/"(me)" is ignored) and says so in the log. Return names without such suffixes.
  `caa adapter test` reports `me_found`, `me_by` (`marker` or `name`), `name_ok` and `namesakes`.
- **Name prompts.** If the room can ask for the student's name after entering (Skyroom does), return `name_prompt: true`
  while it is open; the runner fills it with the display name through the platform's helper (`platforms.NAME_FIX`).
- **Action names the model knows well.** Any name works (each action is listed to it with its description), but
  these are the conventions the built-in adapters and the permissions use:

  | action | params | does |
  |---|---|---|
  | `send_chat` | `{text: string}` | type in the public chat (return `{keyboard: {text, press: 'Enter'}}`) |
  | `set_hand` | `{up: boolean}` | raise / lower my hand, only if it is not already so |
  | `react` | `{kind: string}` (enum of the platform's reactions) | set a reaction / status; `clear` removes it |
  | `answer_poll` | `{option: string}` (number or text), optional `question` | pick an option of the open poll |
  | `confirm_attendance` | `{}` | press an attendance / "I'm here" button |

  `caa allow` accepts the action names of every installed adapter (built in and yours) plus `default`.
- **Toggles check their state first.** `set_hand({up})` must do nothing when the hand is already in that state.
- Actions without parameters: `params: {}`, `required: []`.
- **Platform detection (URL hints and page signatures).** Self-hosted classroom URLs are often ambiguous
  (for example, `vc.<university>/<room>` can serve Skyroom at one school and Adobe Connect at another). Declare both
  URL hints and cheap page signatures in the adapter's header comments (all three directives are repeatable):
  - `// @match <regex>`: URL hint tested against the class link. `caa` picks by URL **only when the match is unique**
    across all installed adapters. If zero or more than one adapter matches the URL, `caa` loads the page and falls
    back to page signatures.
  - `// @detect <JS expression>`: cheap DOM/script signature evaluated in the loaded page (for example,
    `document.querySelector('row.user-row, #btn_guest') && /skyroom/i.test(document.documentElement.innerHTML.slice(0, 200000))`).
    Keep it read-only, fast, and specific enough not to fire on other platforms. Multiple `// @detect` lines are OR-ed.
  - `// @detect-html <regex>`: cheap HTML signature tested against the raw HTML by `caa doctor` (without launching a
    browser) and as a fallback against `page.content()`. Multiple `// @detect-html` lines are OR-ed.
  - `--adapter <name or path>` always overrides auto-detection. When no unique adapter matches, `caa` fails with an
    error listing every URL hint, page signature, and HTML signature it probed.
  - `// @init <file>` names a script (under `adapters/`) that runs before the page's own scripts, e.g. an audio tap
    (`adobeconnect.js` uses this).
  `// @rejoin-after-silence <seconds>` makes the agent re-enter when the class tab has heard nothing from its server over
  a websocket for that long (a dead connection the page does not show); only for platforms whose socket pings every few
  seconds (skyroom.js: 180).
- **Audio the recorder cannot see** (Web Audio, media elements outside the DOM, iframes): add `audioStreams()` returning
  MediaStreams; the recorder mixes them in. `run()` may be `async` (e.g. open a menu, then pick an item).
- `notes` is re-checked every ~20 s while non-empty, so an attendance popup open before the run is not missed.

Rules for writing one:
- `state()` is read-only and must not throw on a half-loaded page (return empty lists).
- `run()` returns a short string, `{keyboard: {text, press}}`, `{noop: '...'}` or `{ok: false, error: '...'}`. The log
  marks each action `done`, `noop` or `failed`: a string starting with "already" (e.g. "already up", "already
  answered X") is a no-op; one saying "not found", "no such", "unknown", "no open", "closed", "cannot", "failed",
  "invalid", "missing" or "empty" is a failure; anything else is done. Empty required parameters never reach `run()`.
  It must act only on the user's own controls, and must not undo a choice already made (e.g. never change a poll
  vote: return "already answered X").
- Never touch microphone, camera or screen sharing.
- Prefer stable selectors (aria-label, title, data-* attributes) over generated class names.
- Test with `caa --json adapter test --url <class link>`: it loads the adapter and the recorder into the page and prints
  the state, the actions, audio levels, `me_found` and `hints` without clicking or running any action. `ok` is true only
  when the template line is gone, participants and the student are found, `state()` does not throw and audio is captured.
