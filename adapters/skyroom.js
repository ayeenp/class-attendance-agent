// Skyroom (skyroom.online, vc.<university> rooms). Tested Dec 2026, Persian UI. Joins by itself as a guest.
// @match skyroom\.online
// @match ^https?://vc\d*\.[^/]+/ch/
// @match ^https?://[^/]+/ch/[^/]+/?$
// @detect document.querySelector('row.user-row, #btn_guest') && /skyroom/i.test(document.documentElement.innerHTML.slice(0, 200000))
// @rejoin-after-silence 180
window.__caAdapter = {
  name: 'skyroom',
  state() {
    const rows = [...document.querySelectorAll('row.user-row')].filter(r => r.offsetParent);
    const participants = rows.map(r => {
      const status = [];
      if (r.querySelector('.raised-hand:not(.off)')) status.push('hand raised');
      if (/role-admin/.test((r.querySelector('.user-icon') || {}).className || '')) status.push('host');
      return { name: (r.querySelector('.user-nickname') || {}).title || '', status };
    });
    const mb = document.querySelector('.message-box');
    const lines = mb ? mb.innerText.trim().split('\n').map(s => s.trim()).filter(Boolean) : [];
    const chat = [];
    for (let i = 0; i + 1 < lines.length; i += 2) chat.push({ from: lines[i], text: lines[i + 1] });
    // Out of the room (network drop, kicked, the room restarted): the agent opens the room again and re-enters.
    const shown = id => { const e = document.getElementById(id); return !!(e && e.offsetParent); };
    const room = document.getElementById('page_room');
    let dropped = null;
    if (!room) dropped = rows.length ? null : 'the tab no longer shows the Skyroom room';   // older layouts have no #page_room
    else if (shown('page_reload')) dropped = 'Skyroom asks to reload the page';
    else if (shown('btn_guest')) dropped = 'back on the login page';
    else if (!room.offsetParent) dropped = 'out of the room' + ((document.getElementById('error_message') || {}).innerText || '').trim().replace(/\s+/g, ' ').replace(/^(.)/, ': $1').slice(0, 160);
    return { me: null, participants, chat: chat.slice(-15), notes: '', dropped };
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
      run({ up }, ctx) {
        const mine = [...document.querySelectorAll('row.user-row')].find(r => ((r.querySelector('.user-nickname') || {}).title || '') === ctx.me);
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
