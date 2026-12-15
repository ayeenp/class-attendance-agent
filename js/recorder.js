(() => {
  // Platform-independent audio capture. Mixes every playing <audio>/<video> (WebRTC srcObject or file) into one
  // stream and keeps two staggered 8 s recorders, so every ~4 s there is a fresh 8 s window (no name cut in half).
  // Each chunk carries its peak level so silent windows can be skipped without calling a model.
  if (window.__caRec) return 'already';
  const st = window.__caRec = { chunks: [], n: 0, sources: 0, ctxState: '' };
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const dest = ctx.createMediaStreamDestination();
  const an = ctx.createAnalyser(); an.fftSize = 1024; const buf = new Float32Array(1024);
  const seen = new Set(); const hookedEls = new WeakSet();
  function add(stream) {
    if (!stream || seen.has(stream.id) || !stream.getAudioTracks().length) return false;
    seen.add(stream.id); const s = ctx.createMediaStreamSource(stream); s.connect(dest); s.connect(an); st.sources++; return true;
  }
  function hook() {
    document.querySelectorAll('audio,video').forEach(el => {
      if (el.srcObject) { add(el.srcObject); return; }
      if (hookedEls.has(el) || el.paused || !el.captureStream) return;
      try { const s = el.captureStream(); if (s.getAudioTracks().length && add(s)) hookedEls.add(el); } catch (e) {}
    });
    const A = window.__caAdapter;
    if (A && A.audioStreams) { try { (A.audioStreams() || []).forEach(add); } catch (e) {} }
    if (ctx.state === 'suspended') ctx.resume();
    st.ctxState = ctx.state;
  }
  hook(); setInterval(hook, 2000);
  function rec() {
    const r = new MediaRecorder(dest.stream, { mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 16000 });
    const parts = []; const t0 = Date.now(); let peak = 0;
    const iv = setInterval(() => { an.getFloatTimeDomainData(buf); let s = 0; for (const v of buf) s += v * v; peak = Math.max(peak, Math.sqrt(s / buf.length)); }, 250);
    r.ondataavailable = e => e.data.size && parts.push(e.data);
    r.onstop = async () => {
      clearInterval(iv);
      const b = new Uint8Array(await new Blob(parts).arrayBuffer()); let s = '';
      for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
      st.chunks.push({ t: t0, level: +peak.toFixed(4), b64: btoa(s) }); if (st.chunks.length > 10) st.chunks.shift(); st.n++;
    };
    r.start(); setTimeout(() => { r.stop(); rec(); }, 8000);
  }
  rec(); setTimeout(rec, 4000);
  return 'ok';
})()
