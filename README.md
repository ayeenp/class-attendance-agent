# Class Attendance Agent

Keeps you present in an online class while you're away. Every few seconds a cheap audio model listens to the last
8 seconds of class and a text model looks at the chat and participant list. When something may need you (your name,
roll call, "everyone type your student number", hands going up, a question to you), a small decider model picks what
to do: answer the way your classmates do, or notify you. You choose what it may do by itself.

- Any OpenAI-compatible endpoint (OpenRouter by default). About 2–5 cents per class hour.
- Your own Chromium-based browser, over the DevTools protocol. Never touches mic or camera.
- One small JavaScript **adapter** per classroom platform. A Skyroom adapter is included; for any other platform your
  own coding agent writes one during setup (see `adapters/INTERFACE.md`).
- Notifications through [Apprise](https://github.com/caronc/apprise): desktop (Linux, macOS, Windows), ntfy, Telegram
  and more.

## Setup
Give [SETUP.md](SETUP.md) to your coding agent (Claude Code, Codex, ...) and ask it to set things up. It asks for your
name, student number and anything else you want the agent to know, your permissions, and where to notify you.

Manual: `pip install -r requirements.txt`, copy `config.example.yaml` to `config.yaml`, set the API key variable,
start your browser with `--remote-debugging-port=9222`, open the class, then:

```
python -m class_attendance_agent check      # what it sees, no actions
python -m class_attendance_agent run
python -m class_attendance_agent view       # timeline at http://127.0.0.1:8787
```

## Logs and report
Every class gets a folder in `logs/` with a live event log (`events.jsonl`: what was said, chat, hands and other states, every wake, decision and action, running cost) and, at the end, `report.md`: what was taught, announcements, when you were needed, what the agent did, and the cost. `python -m class_attendance_agent view` opens a timeline of it in your browser (live while the class runs). The format is in [docs/LOGS.md](docs/LOGS.md), so your own agent can read it too.

## Architecture

Four stages. Only the two cheap checks run all the time; the transcriber and the decider run only when one of them is
fairly sure something needs you.

```mermaid
flowchart LR
  subgraph S1["① Your browser · class tab"]
    direction TB
    CLASS["🎓 Class page<br/>Skyroom · Meet · BBB · Zoom web · ..."]
    REC["🎙️ recorder.js<br/>8 s audio window every 4 s<br/>(+ how loud it was)"]
    ADP["🧩 adapter.js · one per platform<br/>participants + statuses, chat,<br/>on-screen prompts"]
    CLASS --> REC
    CLASS --> ADP
  end

  subgraph S2["② Every ~4 s · cheap checks"]
    direction TB
    L1["👂 Listener · MiMo v2.6 Flash<br/>hears the 8 s<br/>'does this need the student?' → 0..1<br/><i>skipped when silent</i>"]
    TL["🕒 Room timeline<br/>last ~30 s of changes:<br/>'4× present', '+3 hands', '5 IDs posted'"]
    L2["👀 Room check · GPT-6 Luna<br/>'are classmates responding?' → 0..1<br/><i>only when the room changed</i>"]
    TL --> L2
  end

  G{"max ≥ 0.3<br/>and 8 s since<br/>last wake?"}

  subgraph S3["③ Only on wake"]
    direction TB
    L3["✍️ Transcriber · MiMo v2.6 Flash<br/>last ~12 s → text"]
    L4["🧠 Decider · DeepSeek v4.1 Flash<br/>(fallback GPT-6 Luna)<br/>sees transcript, timeline, chat,<br/>your profile, rules, what it did<br/>→ calls one or two tools"]
    L3 --> L4
  end

  subgraph S4["④ Act within your permissions"]
    direction TB
    PERM{"🔐 permission<br/>for this action"}
    DO["🧩 adapter acts in the class tab<br/>send_chat · set_hand · react · ..."]
    NOTE["🔔 Notification · Apprise<br/>desktop · ntfy phone · Telegram"]
    PERM -- "auto" --> DO
    PERM -- "tell" --> NOTE
    DO -- "'I did ...'" --> NOTE
  end

  REC -- "audio" --> L1
  ADP -- "room state" --> TL
  L1 -- "p_audio" --> G
  L2 -- "p_room" --> G
  G -- "yes" --> L3
  L4 -- "send_chat, set_hand, ..." --> PERM
  L4 -- "notify_student" --> NOTE
```

### The algorithm, one tick at a time

```mermaid
flowchart TD
  A(["⏱️ Tick (every ~4 s)"]) --> B["Pull new 8 s audio windows<br/>+ room state from the adapter"]
  B --> C["📒 Log what changed:<br/>chat · statuses · joins/leaves · on-screen prompts"]
  C --> D{"Audio louder than<br/>min_audio_level?"}
  C --> E{"Anything new in<br/>the room timeline?"}
  D -- "yes" --> D1["👂 Listener → p_audio"]
  D -- "no" --> D0["p_audio = 0<br/>no model call"]
  E -- "yes" --> E1["👀 Room check → p_room"]
  E -- "no" --> E0["p_room = 0<br/>no model call"]
  D1 & D0 & E1 & E0 --> F{"max(p_audio, p_room) ≥ 0.3<br/>and 8 s since the last wake?"}
  F -- "yes: WAKE" --> G["✍️ Transcribe the last ~12 s"]
  G --> H["🧠 Decider picks tools"]
  H --> I{"Which tool?"}
  I -- "no_action" --> Z["📒 Log the reason"]
  I -- "notify_student" --> N["🔔 Tell you<br/>(asked a question by name, a quiz...)"]
  I -- "a class action" --> J{"Same thing in the last 90 s,<br/>or already in chat?"}
  J -- "yes" --> Z
  J -- "no" --> K{"Permission"}
  K -- "auto" --> K1["Do it in the class tab<br/>+ 🔔 'I did ...'"]
  K -- "tell" --> K2["🔔 'You may want to ...'"]
  K -- "off" --> Z
  F -- "no" --> NEXT(["Wait for the next tick"])
  Z & N & K1 & K2 --> NEXT
```

### Example: the teacher calls your name

```mermaid
sequenceDiagram
  autonumber
  participant T as 👩‍🏫 Teacher
  participant B as Class tab<br/>(recorder + adapter)
  participant R as class_attendance_agent
  participant L as 👂 Listener
  participant X as ✍️ Transcriber
  participant D as 🧠 Decider
  participant Y as 🔔 You
  T->>B: "Ms. Morgan? ... Alex Morgan, are you here?"
  Note over B: within ≤ 4 s an 8 s window<br/>containing the name is ready
  R->>B: tick: new window + room state
  R->>L: 8 s audio + room summary
  L-->>R: 0.98 (≈ 0.8 s)
  Note over R: 0.98 ≥ 0.3 → wake
  R->>X: last ~12 s of audio
  X-->>R: "... Alex Morgan, are you here?" (≈ 1 s)
  R->>D: transcript, timeline, profile, rules, tools
  D-->>R: send_chat("present") (≈ 1 s)
  Note over R: permission send_chat = auto
  R->>B: adapter types "present" + Enter
  R->>Y: "I wrote 'present' for you. Heard: ..."
  Note over T,Y: name spoken → answer in chat: about 4–8 s
```

### Where the logs go

```mermaid
flowchart LR
  LOOP["🔁 Every check, wake,<br/>decision and action"] --> EV[("📒 logs/&lt;date&gt;_&lt;class&gt;/<br/>events.jsonl<br/>one JSON event per line")]
  SP["✍️ Running transcript<br/>every other 8 s window"] --> EV
  RM["🧩 Chat, statuses,<br/>joins, on-screen prompts"] --> EV
  EV --> RL["run.log<br/>same, as plain lines"]
  EV --> VIEW["🖥️ Timeline page<br/>python -m class_attendance_agent view<br/>live while class runs"]
  EV --> AG["🤖 Your own agent<br/>reads it via docs/LOGS.md"]
  EV -- "class ends" --> REP["📝 report.md + report.json<br/>what was taught · announcements<br/>when you were needed · what it did<br/>cost per model"]
  REP --> NOTE["🔔 Report notification"]
  REP --> VIEW
```

## Models and cost
| Step | Default model | When |
|---|---|---|
| Listener: does this need the student? (0–1) | MiMo v2.6 Flash, audio | every ~4 s, skipped when silent |
| Room check: are classmates responding to something? | GPT-6 Luna | when chat or statuses change |
| Transcript of the last ~12 s | MiMo v2.6 Flash | on wake |
| Decider with tools | DeepSeek v4.1 Flash (fallback GPT-6 Luna) | on wake |

Tested Dec 2026 on real Persian lectures and scripted roll calls: the listener caught 106 of 108 cues with 4 false
wakes in 150; the decider chose correctly in 36 of 36 cases (same as Claude Sonnet, at about 1/90 the cost).

Use it within your course's rules.

MIT license.
