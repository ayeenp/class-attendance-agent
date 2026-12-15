// Adobe Connect audio tap. Loaded before the page's own scripts (adapter header: // @init init/adobeconnect-audio.js).
// Seen on a real Adobe Connect 12.12 HTML client (Dec 2026): meeting and recording audio is played through the Web
// Audio API (an AudioContext connected to its destination, inside the #html-meeting-frame iframe), and the <audio>/<video>
// elements it plays are not in the DOM, so js/recorder.js cannot find them. This keeps a copy of both:
//  - every node connected to an AudioContext's destination is also connected to a MediaStreamDestination of that context
//    (window.__caTap.streams), so the recorder hears exactly what the speakers get;
//  - every media element that is played is remembered (window.__caTap.els).
// It changes nothing the page sees or plays. The adapter's audioStreams() hands these streams to the recorder.
(() => {
  if (window.__caTap) return;
  const T = window.__caTap = { streams: [], els: [], ctxs: 0 };
  const taps = new WeakMap();
  function tapFor(ctx) {
    let d = taps.get(ctx);
    if (!d) {
      try { d = ctx.createMediaStreamDestination(); } catch (e) { return null; }
      taps.set(ctx, d); T.streams.push(d.stream); T.ctxs++;
    }
    return d;
  }
  const conn = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (dest, ...rest) {
    const r = conn.call(this, dest, ...rest);
    try {
      if (typeof AudioDestinationNode !== 'undefined' && dest instanceof AudioDestinationNode) {
        const d = tapFor(this.context);
        if (d) conn.call(this, d);
      }
    } catch (e) {}
    return r;
  };
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    try { if (!T.els.includes(this)) { T.els.push(this); if (T.els.length > 50) T.els.shift(); } } catch (e) {}
    return play.apply(this, arguments);
  };
})();
