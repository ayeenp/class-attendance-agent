// BigBlueButton (HTML5 client 2.6-3.0; Greenlight v2/v3 room pages; self-hosted and Iranian servers, Persian UI).
// Joins by itself as a guest (platforms.join_bigbluebutton): types the name, waits in the guest lobby, picks
// "Listen only" (تنها شنونده), never the microphone or the camera.
// @match /html5client/
// @match /bigbluebutton/api/join
// @match ^https?://[^/]+/rooms/[^/?#]+/join
// @match ^https?://[^/]+/b/[a-z0-9]{3}(-[a-z0-9]{3,6}){2,3}/?([?#]|$)
// @match ^https?://[^/]*(bbb|bigbluebut+on)[^/]*/
// @detect document.querySelector('[data-test="userListItem"], [data-test="userListItemCurrent"], [data-test="audioModal"], [data-test="guestMessage"], #joinFormName, .join-meeting-btn, input[name$="[join_name]"]') || /bigbluebutton|greenlight/i.test(document.title + ' ' + ((document.querySelector('meta[name="description"], meta[name="application-name"]') || {}).content || ''))
// Self marker: my own participant row is [data-test=userListItemCurrent]; the agent finds itself only by it.
// @detect-html bigbluebutton|bigbluebuton|/html5client/|greenlight|id="joinFormName"|join-meeting-btn|\[join_name\]
//
// Where every selector comes from (Dec 2026; details in docs/BIGBLUEBUTTON.md). READ from the client's own source
// (github.com/bigbluebutton/bigbluebutton, branches v3.0.x-release and v2.7.x-release, bigbluebutton-html5/imports/ui;
// Greenlight v3 app/javascript/components/rooms/room/join), not yet seen rendered in a live room:
//  - participants: [data-test=userListItem] / [data-test=userListItemCurrent] (my own row), aria-label = name in 3.0,
//    name in the first <span> of the row in 2.7; avatar [data-test=moderatorAvatar|viewerAvatar] (3.0) or
//    [data-test=userAvatar] (2.7), [data-test-presenter]; the avatar shows the status as an <em-emoji native="✋">,
//    a plain emoji (3.0 reactions) or <i class="icon-bbb-hand"> (statuses of 2.4-2.6); 3.0 lists raised hands apart:
//    [data-test=raisedHandsTitle] with rows #raised-hand-index-<n>; 2.7 labels "Moderator"/"Guest" under the name;
//  - chat: 3.0 [data-test=chatMessageItem] > header (name, <time>) + [data-test=messageContent]; 2.7
//    span[data-test=msgListItem] > meta (name, <time>) + p[data-test=chatUserMessageText]; a message without a header
//    is from the sender above; input textarea#message-input (both), Enter sends, disabled when chat is locked;
//  - raise hand: 3.0 [data-test=raiseHandBtn|lowerHandBtn] in the actions bar; 2.7 the same inside the reactions
//    menu ([data-test=reactionsButton]); 2.4-2.6 [data-test=raiseHandLabel|lowerHandLabel];
//  - reactions: [data-test=reactionsButton] opens a menu of li[data-test=reaction] with <em-emoji native=...>,
//    3.0 adds li[data-test=remove-reaction]; default set 😃 😐 🙁 👎 👍 👏 (settings.yml userReaction.reactions);
//  - polls: [data-test=pollingContainer] (shown only until I vote), [data-test=pollQuestion], buttons
//    [data-test=pollAnswerOption]; typed answer input[data-test=pollAnswerOption] + [data-test=submitAnswer];
//    several answers [data-test=optionsAnswers] checkboxes + [data-test=submitAnswersMultiple];
//  - activity check ("Are you still in the session?"): a dialog titled "User activity check" / «بررسی فعالیت کاربر»
//    with one button "Check" / «بررسی»; unanswered, BBB removes the user for inactivity.
//  - audio is a WebRTC stream on <audio id="remote-media"> in the DOM, so js/recorder.js finds it; no tap needed.
window.__caAdapter = (() => {
  const EMOJI = [   // what the avatar shows -> readable status
    [/✋|icon-bbb-hand\b/, 'hand raised'], [/⏰|icon-bbb-time\b/, 'away'], [/👍|icon-bbb-thumbs_up\b/, 'thumbs up'],
    [/👎|icon-bbb-thumbs_down\b/, 'thumbs down'], [/👏|icon-bbb-applause\b/, 'applause'], [/😃|icon-bbb-happy\b/, 'happy'],
    [/😐|icon-bbb-undecided\b/, 'neutral'], [/🙁|icon-bbb-sad\b/, 'sad'], [/icon-bbb-confused\b/, 'confused'],
  ];
  const KINDS = { thumbs_up: '👍', thumbs_down: '👎', applause: '👏', happy: '😃', neutral: '😐', sad: '🙁' };
  const YOU = /\s*[(（]\s*(you|شما|me|من)\s*[)）]\s*$/i;
  const txt = e => ((e && (e.innerText || e.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = e => !!(e && (e.offsetParent || e.getClientRects().length));
  const q = (s, r) => [...(r || document).querySelectorAll(s)];
  const first = (s, r) => q(s, r).find(vis) || null;
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  function avatarStatus(av) {
    if (!av) return [];
    const bits = [txt(av)];
    q('em-emoji', av).forEach(e => bits.push(e.getAttribute('native') || ''));
    q('i[class*="icon-bbb-"]', av).forEach(e => bits.push(e.className));
    const s = bits.join(' ');
    return EMOJI.filter(([re]) => re.test(s)).map(x => x[1]);
  }
  function rowName(row) {
    const aria = (row.getAttribute('aria-label') || '').trim();
    if (aria) return aria.replace(YOU, '');
    const span = q('span', row).find(s => !s.closest('[data-test$="Avatar"], [data-test-avatar]') && txt(s));
    return txt(span).replace(YOU, '');
  }
  function people() {
    const out = [], idx = {}; let me = null;
    for (const row of q('[data-test="userListItem"], [data-test="userListItemCurrent"]')) {
      const name = rowName(row); if (!name) continue;
      const av = row.querySelector('[data-test="moderatorAvatar"], [data-test="viewerAvatar"], [data-test="userAvatar"], [data-test-avatar]');
      const status = avatarStatus(av);
      if (row.querySelector('[data-test="moderatorAvatar"]')) status.push('moderator');
      if (row.querySelector('[data-test-presenter]')) status.push('presenter');
      const rest = txt(row).replace(name, '');
      if (/\b(moderator)\b|مدیر/i.test(rest) && !status.includes('moderator')) status.push('moderator');
      if (/\bguest\b|مهمان/i.test(rest)) status.push('guest');
      const self = row.getAttribute('data-test') === 'userListItemCurrent';   // my own row, BBB's marker
      if (self && me === null) me = name;
      const key = name + (self ? ' #me' : '');
      if (idx[key]) continue;
      idx[key] = { name, status, self }; out.push(idx[key]);
    }
    for (const r of q('[id^="raised-hand-index-"]')) {   // 3.0: raised hands are listed apart from the user list
      const n = txt(r.querySelector('span') || r).replace(YOU, '');
      const self = /[(（]\s*(you|شما|me|من)\s*[)）]/i.test(txt(r));
      const p = out.find(x => n && x.name === n && x.self === self) || idx[n];
      if (p && !p.status.includes('hand raised')) p.status.unshift('hand raised');
    }
    return { participants: out, me };
  }
  function senderOf(item) {
    // header = the element holding the message time; the sender's name is its first element
    const head = item.querySelector('[role="listitem"]:not(.chat-message-content) time, [data-test="msgListItem"] time') || item.querySelector('time');
    if (!head || head.closest('.chat-message-content')) return null;
    const n = head.parentElement && head.parentElement.firstElementChild;
    if (!n || n === head) return null;
    return txt(n.querySelector('span') || n).replace(/\s*\((offline|آفلاین)\)\s*$/i, '');
  }
  // the time shown with a message (in its header, or on a follow-up line of the same sender)
  const timeOf = item => txt(item.querySelector('time'));
  function chat(p) {
    // BigBlueButton marks no chat message as mine: one is mine when the sender is my own name and nobody else in the
    // room has that name; with a namesake in the room it is unknown (null) and the agent decides from what it typed
    p = p || people();
    const namesakes = p.participants.filter(x => !x.self && x.name === p.me).length;
    const mine = f => p.me && f === p.me ? (namesakes ? null : true) : false;
    const out = []; let from = '', time = '';
    const items = q('[data-test="chatMessageItem"]');
    if (items.length) {
      for (const it of items) {
        from = senderOf(it) || from;
        time = timeOf(it) || time;   // a line without its own time takes the one above: never newer than it is
        const t = txt(it.querySelector('[data-test="messageContent"], [data-test="chatUserMessageText"]'));
        if (t) out.push({ from, text: t, mine: mine(from), time });
      }
    } else {
      for (const it of q('[data-test="msgListItem"]')) {
        from = senderOf(it) || from;
        time = timeOf(it) || time;
        for (const m of q('[data-test="chatUserMessageText"]', it)) { const t = txt(m); if (t) out.push({ from, text: t, mine: mine(from), time }); }
      }
    }
    return out;
  }
  function poll() {
    const box = first('[data-test="pollingContainer"]'); if (!box) return null;
    const question = txt(box.querySelector('[data-test="pollQuestion"]'));
    const buttons = q('button[data-test="pollAnswerOption"], [role="button"][data-test="pollAnswerOption"]', box).filter(vis);
    const typed = q('input[data-test="pollAnswerOption"], textarea[data-test="pollAnswerOption"]', box).find(vis);
    const checks = q('[data-test="optionsAnswers"]', box).map(c => {
      const input = c.querySelector('input'); const id = input && input.id;
      const lab = id && box.querySelector('[for="' + id + '"], #' + CSS.escape(id.replace(/^answerInput/, 'pollAnswerLabel')));
      const row = c.closest('tr') || c.parentElement;
      return { el: input, label: txt(lab) || txt(row) };
    }).filter(x => x.el);
    const options = buttons.length ? buttons.map(b => ({ el: b, label: txt(b) || (b.getAttribute('aria-label') || '').trim() })) : checks;
    return { box, question, options, typed, multi: !buttons.length && checks.length > 0 };
  }
  function activityCheck() {
    for (const d of q('[role="dialog"], [role="alertdialog"], .ReactModal__Content, [class*="ModalSimple"]').filter(vis)) {
      if (/activity check|still in (the )?session|بررسی فعالیت|هنوز در جلسه/i.test(txt(d))) {
        const btn = q('button', d).filter(vis).pop();
        return { dialog: d, button: btn };
      }
    }
    return null;
  }
  function notes() {
    const parts = [];
    const p = poll();
    if (p) {
      const head = (p.question ? p.question + ' ' : '');
      if (p.typed && !p.options.length) parts.push('Poll (typed answer) open: ' + head.trim());
      else parts.push((p.multi ? 'Poll (several answers) open: ' : 'Poll open: ') + head + 'Options: ' +
        p.options.map((o, i) => (i + 1) + ') ' + o.label).join(' '));
    }
    const a = activityCheck();
    if (a) parts.push('Activity check on screen: "' + txt(a.dialog).slice(0, 160) + '" (confirm_attendance presses its button)');
    const end = first('[data-test="meetingEndedModal"], [data-test="errorScreenMessage"]');
    if (end) parts.push('Session over: ' + txt(end).slice(0, 160));
    return parts.join(' | ').slice(0, 900);
  }
  function handState() {   // true / false from my own controls, else null
    if (first('[data-test="lowerHandBtn"], [data-test="lowerHandLabel"]')) return true;
    if (first('[data-test="raiseHandBtn"], [data-test="raiseHandLabel"]')) return false;
    const mine = people().participants.find(x => x.self);
    return mine ? mine.status.includes('hand raised') : null;
  }
  async function openReactions() {
    if (first('[data-test="reaction"]')) return true;
    const b = first('[data-test="reactionsButton"]'); if (!b) return false;
    b.click(); await sleep(400);
    return !!first('[data-test="reaction"], [data-test="raiseHandBtn"], [data-test="lowerHandBtn"]');
  }
  function closeMenu() { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); const b = first('.MuiBackdrop-root'); if (b) b.click(); }
  function clickable(el) { return (el && (el.closest('[role="menuitem"], button, [role="button"]') || el)); }
  function native(el) { const e = el && el.querySelector('em-emoji'); return (e && e.getAttribute('native')) || (el ? txt(el) : ''); }
  function myReaction() {   // the reactions button shows my current reaction (✋ there means my hand, not a reaction)
    const b = first('[data-test="reactionsButton"]');
    const n = b && b.querySelector('em-emoji') ? native(b) : '';
    return n && n !== '✋' ? n : null;
  }

  return {
    name: 'bigbluebutton',
    state() {
      const p = people();
      const all = chat(p);
      return { me: p.me, participants: p.participants, chat: all.slice(-15), notes: notes(),
        my_chat: all.filter(m => m.mine === true && m.time).slice(-3).map(m => ({ text: m.text, time: m.time })),
        clock: new Date().toTimeString().slice(0, 8) };
    },
    actions: {
      send_chat: {
        description: 'Type a message in the public class chat as me.',
        params: { text: { type: 'string' } }, required: ['text'],
        run({ text }) {
          if (!String(text || '').trim()) return { ok: false, error: 'empty text' };
          const box = first('textarea#message-input, #message-input');
          if (!box) return 'chat box not found (is the public chat open?)';
          if (box.disabled || box.readOnly) return 'cannot send: chat is locked by the moderator';
          box.focus();
          return { keyboard: { text, press: 'Enter' } };
        },
      },
      set_hand: {
        description: 'Raise (up=true) or lower (up=false) my hand.',
        params: { up: { type: 'boolean' } }, required: ['up'],
        async run({ up }) {
          const isUp = handState();
          if (isUp !== null && isUp === !!up) return 'already ' + (up ? 'up' : 'down');
          let b = first(up ? '[data-test="raiseHandBtn"], [data-test="raiseHandLabel"]' : '[data-test="lowerHandBtn"], [data-test="lowerHandLabel"]');
          if (!b && await openReactions()) b = first(up ? '[data-test="raiseHandBtn"]' : '[data-test="lowerHandBtn"]');
          if (!b) { closeMenu(); return 'hand button not found'; }
          if (b.disabled || b.getAttribute('aria-disabled') === 'true') return 'cannot: the hand button is disabled';
          clickable(b).click(); return 'clicked';
        },
      },
      react: {
        description: 'Show a reaction next to my name (BigBlueButton reactions), or clear it.',
        params: { kind: { type: 'string', enum: Object.keys(KINDS).concat(['clear']) } }, required: ['kind'],
        async run({ kind }) {
          const cur = myReaction();
          if (kind === 'clear') {
            if (!cur) return 'already clear';
            if (!(await openReactions())) return 'reactions menu not found';
            const rm = first('[data-test="remove-reaction"]');
            const same = q('[data-test="reaction"]').find(x => native(x) === cur);
            const el = rm || same;   // 2.7 has no remove item: picking the current reaction again clears it
            if (!el) { closeMenu(); return 'no clear option found'; }
            clickable(el).click(); return 'cleared';
          }
          const emoji = KINDS[kind]; if (!emoji) return 'unknown kind ' + kind;
          if (cur === emoji) return 'already ' + kind.replace('_', ' ');
          if (!(await openReactions())) return 'reactions menu not found (reactions may be off in this room)';
          const it = q('[data-test="reaction"]').find(x => native(x) === emoji);
          if (!it) { closeMenu(); return 'no such reaction in this room: ' + kind; }
          clickable(it).click(); return 'clicked';
        },
      },
      answer_poll: {
        description: 'Answer the open poll: pick one option (number from 1, or its text); for a typed-answer poll, the text to send. An answer once given is never changed.',
        params: { option: { type: 'string' }, question: { type: 'string', description: 'part of the question, only to make sure it is the right poll' } },
        required: ['option'],
        run({ option, question }) {
          const s = String(option ?? '').trim();
          if (!s) return { ok: false, error: 'no option given' };
          const p = poll(), last = window.__caBbbVote;
          if (!p) return last && Date.now() - last.t < 600000 ? 'already answered ' + last.label : 'no open poll';
          if (question && p.question && !p.question.toLowerCase().includes(String(question).toLowerCase())) return 'no open poll with that question (open: ' + p.question + ')';
          const mark = label => { window.__caBbbVote = { q: p.question, label, t: Date.now() }; };
          if (p.typed && !p.options.length) {
            if (p.typed.disabled) return 'cannot answer: the poll input is disabled';
            p.typed.focus(); mark(s);
            return { keyboard: { text: s, press: 'Enter' } };
          }
          const n = /^\d+$/.test(s) ? +s : 0;
          const o = (n && p.options[n - 1]) || p.options.find(x => x.label === s) || p.options.find(x => x.label.toLowerCase().includes(s.toLowerCase()));
          if (!o) return 'no such option: ' + s;
          if (o.el.disabled) return 'cannot answer: that option is disabled';
          if (p.multi) {
            if (!o.el.checked) o.el.click();
            const sub = first('[data-test="submitAnswersMultiple"]', p.box);
            if (!sub) return 'submit button not found';
            sub.click(); mark(o.label); return 'answered ' + o.label;
          }
          o.el.click(); mark(o.label); return 'answered ' + o.label;
        },
      },
      confirm_attendance: {
        description: 'Press the button of BigBlueButton\'s activity check ("are you still in the session?"), so I am not removed for inactivity.',
        params: {}, required: [],
        run() {
          const a = activityCheck();
          if (!a) return 'no open activity check';
          if (!a.button) return 'activity check button not found';
          if (a.button.disabled) return 'cannot: the activity check button is disabled';
          a.button.click(); return 'confirmed';
        },
      },
    },
  };
})();
