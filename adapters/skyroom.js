// Skyroom (skyroom.online, vc.<university> rooms). Tested Dec 2026 on vc.sharif.edu (Skyroom 12.6.3), Persian and
// English UI. Joins by itself as a guest (platforms.join_skyroom).
// @match skyroom\.online
// @match ^https?://vc\d*\.[^/]+/ch/
// @match ^https?://vc\d*\.[^/]+/\d+-\d+/?([?#]|$)
// @match ^https?://[^/]+/ch/[^/]+/?$
// @detect document.querySelector('row.user-row, #btn_guest, #page_room, #page_login #btn_login, #page_reload #btn_reload') && /skyroom|Conference\.init\(/i.test(document.documentElement.innerHTML.slice(0, 200000))
// @detect-html skyroom\.online|/data/skyroom/|avatars/skyroom\.|Conference\.init\(|id="btn_guest"
// @rejoin-after-silence 180
//
// Self markers (read from Skyroom 12.6.3's app.min.js): my own participant row is `row.user-row.my-user`; my own chat
// messages are `div.chat-msg.my-chat-msg` (others' are `div.chat-msg.user-chat-msg`), each with `data-userid`, the
// sender in `.username` and the text in `.text` (which also holds a `.message-time`). The name prompt is
// `div.dialog.dlg-nickname` (title «نام و نام خانوادگی» / "Nickname"). The agent finds itself only by these markers.
window.__caAdapter = {
  name: 'skyroom',
  state() {
    const txt = e => ((e && (e.innerText || e.textContent)) || '').replace(/\s+/g, ' ').trim();
    const rows = [...document.querySelectorAll('row.user-row')].filter(r => r.offsetParent);
    let me = null;
    const participants = rows.map(r => {
      const status = [];
      if (r.querySelector('.raised-hand:not(.off)')) status.push('hand raised');
      if (/role-admin/.test((r.querySelector('.user-icon') || {}).className || '')) status.push('host');
      if (r.classList.contains('disconnected')) status.push('disconnected');
      const nn = r.querySelector('.user-nickname');
      const name = ((nn && (nn.title || nn.innerText)) || '').trim();
      const self = r.classList.contains('my-user');
      if (self && me === null) me = name;
      return { name, status, self };
    });
    // chat: one div.chat-msg per message (my own: .my-chat-msg); older layouts only had text lines (sender, text, ...)
    // `time` is the HH:MM Skyroom puts in each message (visually hidden, so textContent), in the browser's timezone
    let chat = [];
    const msgs = [...document.querySelectorAll('div.chat-msg')];
    let myId = null;
    if (msgs.length) {
      for (const m of msgs) {
        const t = m.querySelector('.text');
        let text = '';
        const time = txt(m.querySelector('.message-time'));
        if (t) { const c = t.cloneNode(true); c.querySelectorAll('.message-time, .message-commands').forEach(x => x.remove()); text = txt(c); }
        const mine = m.classList.contains('my-chat-msg');
        const uid = m.getAttribute('data-userid') || m.getAttribute('data-userId') || null;
        if (mine && uid) myId = uid;
        if (text) chat.push({ from: txt(m.querySelector('.username')), text, mine, uid, time });
      }
    } else {
      const mb = document.querySelector('.message-box');
      const lines = mb ? mb.innerText.trim().split('\n').map(s => s.trim()).filter(Boolean) : [];
      for (let i = 0; i + 1 < lines.length; i += 2) chat.push({ from: lines[i], text: lines[i + 1] });
    }
    // Skyroom's own name prompt is open (right after a guest enters without a saved name): the agent fills it
    const dlg = [...document.querySelectorAll('div.dialog.dlg-nickname')].find(d => d.offsetParent && !d.classList.contains('hidden'));
    // Out of the room (network drop, kicked, the room restarted): the agent opens the room again and re-enters.
    const shown = id => { const e = document.getElementById(id); return !!(e && e.offsetParent); };
    const room = document.getElementById('page_room');
    let dropped = null;
    if (!room) dropped = rows.length ? null : 'the tab no longer shows the Skyroom room';   // older layouts have no #page_room
    else if (shown('page_reload')) dropped = 'Skyroom asks to reload the page';
    else if (shown('btn_guest')) dropped = 'back on the login page';
    else if (!room.offsetParent) dropped = 'out of the room' + ((document.getElementById('error_message') || {}).innerText || '').trim().replace(/\s+/g, ' ').replace(/^(.)/, ': $1').slice(0, 160);
    // my own last messages from the whole chat: a busy roll call pushes them out of the last 15
    const my_chat = chat.filter(m => m.mine && m.time).slice(-3).map(m => ({ text: m.text, time: m.time }));
    const clock = new Date().toTimeString().slice(0, 8);   // the browser's time of day, to read those times against
    return { me, my_id: myId, participants, chat: chat.slice(-15), my_chat, clock, notes: '', name_prompt: !!dlg, dropped };
  },
  actions: {
    send_chat: {
      description: 'Type a message in the public class chat as me.',
      params: { text: { type: 'string' } }, required: ['text'],
      run({ text }) {
        if (!String(text || '').trim()) return { ok: false, error: 'empty text' };
        const b = [...document.querySelectorAll('div.input.box[contenteditable=true]')].filter(e => e.offsetParent).pop();
        if (!b) return 'chat box not found';
        b.focus();
        return { keyboard: { text, press: 'Enter' } };
      },
    },
    set_hand: {
      description: 'Raise (up=true) or lower (up=false) my hand.',
      params: { up: { type: 'boolean' } }, required: ['up'],
      run({ up }) {
        const mine = document.querySelector('row.user-row.my-user');   // my own row, by Skyroom's marker (never by name)
        const isUp = !!(mine && mine.querySelector('.raised-hand:not(.off)'));
        if (isUp === !!up) return 'already ' + (up ? 'up' : 'down');
        const b = [...document.querySelectorAll('[title*="دست"],[aria-label*="دست"],[title*="hand" i],[aria-label*="hand" i]')]
          .find(e => e.offsetParent && !e.closest('row.user-row'));
        if (!b) return 'hand button not found';
        b.click(); return 'clicked';
      },
    },
  },
};
