// Adobe Connect (HTML client in the browser; *.adobeconnect.com, *.acms.com and self-hosted university servers).
// Joins by itself as a guest (platforms.join_adobeconnect) and always opens the HTML client, never the desktop app.
// @match ^https?://[^/]+\.adobeconnect\.com/
// @match ^https?://[^/]+\.acms\.com/
// @detect document.querySelector('#html-meeting-frame, #guestEntry, form[name=contentForm] [name=guestName], #launchMeetingOptionsPage') || /macromedia\.airspeed|adobeconnect|meetingAS3|meeting_launch_pages/i.test(document.documentElement.outerHTML.slice(0, 300000))
// @detect-html macromedia\.airspeed|adobeconnect\.com|meetingAS3|meeting_launch_pages|name="guestName"|id="guestEntry"
// @init init/adobeconnect-audio.js
// Self marker: my own attendee row has #attendeeItemYou-<id> (and the name span class attendeeUserNameSelf); the
// agent finds itself only by it, never by name.
//
// Where every selector comes from (Dec 2026; details in docs/ADOBE_CONNECT.md):
//  SEEN on real pages (public Adobe Connect 12.12.2 recordings on noaabroadcast.adobeconnect.com, same HTML client
//  as live meetings):
//   - the client runs inside iframe#html-meeting-frame (same origin) of the room page;
//   - pods: div[id^=connectPod] with h2[class*=podTitle--] titles;
//   - chat pod: #chatPod, tabs div[id^=chatIndex_] (Everyone), messages div[class*=chatIndividualMessage--] with
//     span[class*=chatMessageSender--] ("Name:") and span[class*=chatIndividualMessageContent--];
//   - poll pod: #pollPod, #pollPodContentDiv, empty state #participantContentEditViewDiv;
//   - audio is Web Audio inside the iframe, no <audio> in the DOM (hence the @init tap);
//   - launch page: #launchMeetingOptionsPage, card #launchMeetingOptionCard with #launchMeetingConnectInBrowserLogo
//     ("Continue in this browser", continueInBrowser('launcher=false...')); launcher=false skips the launcher.
//  READ from that client's own code (meetinghtml bundles 12.12.2), not yet seen rendered in a live room:
//   - attendee rows div#attendeeItemDiv-<id>[role=listitem] (aria-label = name + "Guest"/"You" + first status),
//     #attendeeItemUserNameSpan-<id>, #attendeeItemYou-<id> (own row), right icons #attendeeItemRightIconContainer-<id>
//     whose SVG classes are UsRaiseHandAttendeePod18Cls, UsAgreeAttendeePod18Cls, ... (one per status);
//     group headers div[class*=customAccordionHeader] > span[class*=customAttendeeGroupText] ("Hosts" ...);
//   - status menu #usDropDown (icon button: no status -> raise hand, else clears the newest status), menu
//     #userStatusMenu with items #usMenuItem-<speechQuestion|speechAgree|speechDisagree|speechApplause|speechLaughter|
//     steppedAway|speechLouder|speechQuieter|speechFaster|speechSlower>, #usClearStatus; picking a selected item clears it;
//   - chat input: textarea in [class*=chatComposeArea] (aria-label "Chat Typing Area..."), Enter sends;
//   - open poll: [class*=pollPodContentOpenViewDiv] > [class*=pollQuestion--], options
//     div[id^=singleChoiceOptionUpperDiv_] with radio #singleChoiceOptionRadioButton_<pod>_<n> (disabled when closed)
//     and label #singleChoiceRadioButtonLabel_<pod>_<n>; multiple choice is handled the same way by id prefix.
//  NOT verified: the menu trigger of #usDropDown (we look for its second button), the multiple-choice ids, quiz pods.
window.__caAdapter = (() => {
  const STATUS = [   // icon class in the attendee row, readable name, aria text, status-menu value
    ['RaiseHand', 'hand raised', 'has raised hand', 'speechQuestion'],
    ['Agree', 'agree', 'has agreed', 'speechAgree'],
    ['Disagree', 'disagree', 'has disagreed', 'speechDisagree'],
    ['Applaud', 'applause', 'has applauded', 'speechApplause'],
    ['Laugh', 'laughter', 'has laughed', 'speechLaughter'],
    ['StepAway', 'stepped away', 'has stepped away', 'steppedAway'],
    ['SpeakLouder', 'speak louder', 'requested to speak louder', 'speechLouder'],
    ['SpeakSoftly', 'speak softer', 'requested to speak softer', 'speechQuieter'],
    ['SpeedUp', 'speed up', 'requested to speed up', 'speechFaster'],
    ['SlowDown', 'slow down', 'requested to slow down', 'speechSlower'],
  ];
  const KINDS = { agree: 'speechAgree', disagree: 'speechDisagree', applause: 'speechApplause', laughter: 'speechLaughter',
    speak_louder: 'speechLouder', speak_softer: 'speechQuieter', speed_up: 'speechFaster', slow_down: 'speechSlower',
    step_away: 'steppedAway' };
  const ROLE = [[/^(hosts?|میزبان)/i, 'host'], [/^(presenters?|ارائه)/i, 'presenter']];
  const txt = e => ((e && (e.innerText || e.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = e => !!(e && (e.offsetParent || e.getClientRects().length));

  function doc() {   // the meeting client lives in an iframe of the room page; fall back to this document
    const f = document.querySelector('#html-meeting-frame');
    try { if (f && f.contentDocument && f.contentDocument.body) return f.contentDocument; } catch (e) {}
    return document;
  }
  function people(d) {
    const out = []; let role = null, me = null;
    for (const n of d.querySelectorAll('[class*="customAccordionHeader"], [id^="attendeeItemDiv-"]')) {
      if (!n.id || n.id.indexOf('attendeeItemDiv-') !== 0) {
        const label = txt(n.querySelector('[class*="customAttendeeGroupText"]') || n);
        role = (ROLE.find(([re]) => re.test(label)) || [null, null])[1];
        continue;
      }
      const id = n.id.slice('attendeeItemDiv-'.length);
      const nameEl = d.getElementById('attendeeItemUserNameSpan-' + id);
      const name = txt(nameEl) || (n.getAttribute('aria-label') || '').trim();
      if (!name) continue;
      const status = [];
      const icons = d.getElementById('attendeeItemRightIconContainer-' + id) || n;
      const aria = (n.getAttribute('aria-label') || '').toLowerCase();
      for (const [cls, label, spoken] of STATUS)
        if (icons.querySelector('[class*="Us' + cls + 'AttendeePod18Cls"]') || aria.includes(spoken)) status.push(label);
      if (role) status.push(role);
      if (d.getElementById('attendeeItemGuest-' + id)) status.push('guest');
      const self = !!d.getElementById('attendeeItemYou-' + id) || /attendeeUserNameSelf/.test((nameEl || {}).className || '');
      if (self && me === null) me = name;
      out.push({ name, status, self });
    }
    return { participants: out, me };
  }
  function chatPod(d) {   // the first visible chat pod (rooms usually have one "Chat"/"General Chat")
    const pods = [...d.querySelectorAll('#chatPod, [class*="chatPod--"]')].filter(vis);
    return pods[0] || null;
  }
  function chat(d, p) {
    const pod = chatPod(d); if (!pod) return [];
    // Adobe Connect marks no chat message as mine: one is mine when the sender is my own name and nobody else in the
    // room has that name; with a namesake in the room it is unknown (null) and the agent decides from what it typed
    p = p || people(d);
    const namesakes = p.participants.filter(x => !x.self && x.name === p.me).length;
    return [...pod.querySelectorAll('[class*="chatIndividualMessage--"]')].map(m => {
      const from = txt(m.querySelector('[class*="chatMessageSender--"]')).replace(/\s*:\s*$/, '');
      const text = txt(m.querySelector('[class*="chatIndividualMessageContent--"]'));
      return { from, text, mine: p.me && from === p.me ? (namesakes ? null : true) : false };
    }).filter(m => m.text).slice(-15);
  }
  function polls(d) {   // open polls a participant can answer
    const out = [];
    for (const view of d.querySelectorAll('[class*="pollPodContentOpenViewDiv"]')) {
      if (!vis(view)) continue;
      const pod = view.closest('[id^="connectPod"]') || view;
      const q = txt(view.querySelector('[class*="pollQuestion--"]')) || txt(pod.querySelector('h2'));
      const opts = [...view.querySelectorAll('[id^="singleChoiceOptionUpperDiv_"], [id^="multipleChoiceOptionUpperDiv_"]')].map(o => {
        const input = o.querySelector('input[type=radio], input[type=checkbox]');
        const label = txt(o.querySelector('[id*="ButtonLabel_"], [id*="CheckboxLabel_"], [id*="Label_"]')) || txt(o);
        return { o, input, label, open: !!input && !input.disabled, checked: !!(input && input.checked) };
      });
      const short = view.querySelector('[class*="shortAnswerOpenView"]');
      if (opts.some(x => x.open)) out.push({ pod, q, opts, multi: opts.some(x => x.input && x.input.type === 'checkbox') });
      else if (short && short.querySelector('textarea, input[type=text]')) out.push({ pod, q, opts: [], short: true });
    }
    return out;
  }
  function notes(d) {
    const parts = [];
    for (const p of polls(d)) {
      if (p.short) { parts.push('Poll (short answer) open: ' + p.q); continue; }
      const mine = p.opts.filter(o => o.checked).map(o => o.label);
      parts.push((p.multi ? 'Poll (several answers) open: ' : 'Poll open: ') + p.q + ' Options: ' +
        p.opts.map((o, i) => (i + 1) + ') ' + o.label).join(' ') + (mine.length ? ' [my answer: ' + mine.join(', ') + ']' : ''));
    }
    for (const pod of d.querySelectorAll('[id^="connectPod"]')) {   // quiz pods: no answer action yet, just say so
      const t = txt(pod.querySelector('h2'));
      if (vis(pod) && /quiz|آزمون|کوییز/i.test(t)) parts.push('Quiz pod on screen: ' + t);
    }
    for (const dlg of [...d.querySelectorAll('[role=dialog], [role=alertdialog]')].filter(vis)) {
      const t = txt(dlg);
      if (t && t.length < 400 && !/play recording/i.test(t)) parts.push('Dialog: ' + t);
    }
    return parts.join(' | ').slice(0, 900);
  }
  function myStatus(d) {   // my own row, by the client's "You" marker
    const mine = people(d).participants.find(x => x.self);
    return mine ? mine.status : null;
  }
  function statusMenuItem(d, value) { return d.getElementById('usMenuItem-' + value); }
  async function openStatusMenu(d) {
    if (statusMenuItem(d, 'speechQuestion')) return true;
    const dd = d.getElementById('usDropDown'); if (!dd) return false;
    const btns = [...dd.querySelectorAll('button, [role=button], [aria-haspopup]')].filter(b => !/user status icon/i.test(b.getAttribute('aria-label') || ''));
    for (const b of btns) {
      b.click(); await new Promise(r => setTimeout(r, 400));
      if (statusMenuItem(d, 'speechQuestion')) return true;
    }
    return false;
  }
  async function pick(d, value) {
    if (!(await openStatusMenu(d))) return null;
    const it = statusMenuItem(d, value);
    if (!it) return null;
    if (it.getAttribute('aria-disabled') === 'true' || it.hasAttribute('disabled')) return 'disabled by the host';
    it.click(); return 'clicked';
  }

  return {
    name: 'adobeconnect',
    state() {
      const d = doc();
      const p = people(d);
      return { me: p.me, participants: p.participants, chat: chat(d, p), notes: notes(d) };
    },
    // Meeting audio for js/recorder.js: the init tap's streams plus media elements that are not in the main DOM.
    audioStreams() {
      const out = [], cache = (window.__caElStreams = window.__caElStreams || new WeakMap());
      const wins = [window];
      const f = document.querySelector('#html-meeting-frame');
      try { if (f && f.contentWindow) wins.push(f.contentWindow); } catch (e) {}
      for (const w of wins) {
        let T; try { T = w.__caTap; } catch (e) { continue; }
        if (!T) continue;
        out.push(...T.streams);
        for (const el of T.els) {
          if (el.srcObject) { out.push(el.srcObject); continue; }
          if (el.paused || !el.captureStream || /dummy(Audio|Video)/.test(el.currentSrc || '')) continue;
          if (!cache.has(el)) { try { cache.set(el, el.captureStream()); } catch (e) { continue; } }
          out.push(cache.get(el));
        }
      }
      if (f) try { f.contentDocument.querySelectorAll('audio, video').forEach(el => el.srcObject && out.push(el.srcObject)); } catch (e) {}
      return out;
    },
    actions: {
      send_chat: {
        description: 'Type a message in the class chat (the Everyone tab) as me.',
        params: { text: { type: 'string' } }, required: ['text'],
        run({ text }) {
          if (!String(text || '').trim()) return { ok: false, error: 'empty text' };
          const d = doc(), pod = chatPod(d);
          if (!pod) return 'chat pod not found';
          const everyone = pod.querySelector('[id^="chatIndex_0"]');
          if (everyone && everyone.getAttribute('aria-selected') === 'false') everyone.click();
          const box = [...pod.querySelectorAll('[class*="chatComposeArea"] textarea, textarea')].find(vis);
          if (!box) return 'chat box not found';
          if (box.disabled) return 'chat is paused by the host';
          box.focus();
          return { keyboard: { text, press: 'Enter' } };
        },
      },
      set_hand: {
        description: 'Raise (up=true) or lower (up=false) my hand.',
        params: { up: { type: 'boolean' } }, required: ['up'],
        async run({ up }) {
          const d = doc(), st = myStatus(d);
          const isUp = !!(st && st.includes('hand raised'));
          if (st && isUp === !!up) return 'already ' + (up ? 'up' : 'down');
          const r = await pick(d, 'speechQuestion');
          if (r) return r;
          // menu would not open: the status icon raises the hand when I have no status, and clears my newest status
          const icon = [...d.querySelectorAll('#usDropDown [aria-label*="User Status Icon" i]')].find(vis);
          const onlyHand = st && st.filter(s => STATUS.some(x => x[1] === s)).join() === 'hand raised';
          if (icon && ((up && st && !st.some(s => STATUS.some(x => x[1] === s))) || (!up && onlyHand))) { icon.click(); return 'clicked status icon'; }
          return 'hand control not found';
        },
      },
      react: {
        description: 'Show a status next to my name (Adobe Connect "Actions"/"Requests"), or clear it.',
        params: { kind: { type: 'string', enum: Object.keys(KINDS).concat(['clear']) } }, required: ['kind'],
        async run({ kind }) {
          const d = doc();
          if (kind === 'clear') {
            if (!(await openStatusMenu(d))) return 'status menu not found';
            const c = d.getElementById('usClearStatus');
            if (!c) return 'no status to clear';
            c.click(); return 'cleared';
          }
          const value = KINDS[kind]; if (!value) return 'unknown kind ' + kind;
          const label = STATUS.find(x => x[3] === value)[1], st = myStatus(d);
          if (st && st.includes(label)) return 'already ' + label;
          return (await pick(d, value)) || 'status menu not found';
        },
      },
      answer_poll: {
        description: 'Answer the open poll by picking one of its options (number from 1, or the option text). Never changes an answer already given.',
        params: { option: { type: 'string' }, question: { type: 'string', description: 'part of the question, only if several polls are open' } },
        required: ['option'],
        run({ option, question }) {
          const d = doc();
          let ps = polls(d).filter(p => !p.short);
          if (question) ps = ps.filter(p => p.q.toLowerCase().includes(String(question).toLowerCase())) ;
          if (!ps.length) return 'no open poll';
          if (ps.length > 1) return 'several polls are open: say which with question';
          const p = ps[0], s = String(option ?? '').trim(), n = /^\d+$/.test(s) ? +s : 0;
          if (!s) return { ok: false, error: 'no option given' };
          const o = n ? p.opts[n - 1] : (p.opts.find(x => x.label === s) || p.opts.find(x => x.label.toLowerCase().includes(s.toLowerCase())));
          if (!o) return 'no such option: ' + s;
          if (!o.open) return 'that poll is closed';
          if (o.checked) return 'already answered ' + o.label;
          const mine = p.opts.find(x => x.checked);   // never change a vote already given (by the student or an earlier wake)
          if (mine) return 'already answered ' + mine.label + ', not changing it';
          o.input.click(); return 'answered ' + o.label;
        },
      },
    },
  };
})();
