// Gapless playback of 24 kHz PCM16 from Gemini. "flush" drops queued audio on barge-in.
class PlaybackProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.queue = [];
    this.cur = null;
    this.idx = 0;
    this.playing = false;
    this.tick = 0;
    this.port.onmessage = (e) => {
      if (e.data === "flush") { this.queue = []; this.cur = null; this.idx = 0; return; }
      const i16 = new Int16Array(e.data);
      const f = new Float32Array(i16.length);
      for (let i = 0; i < i16.length; i++) f[i] = i16[i] / 0x8000;
      this.queue.push(f);
    };
  }
  process(_, outputs) {
    const out = outputs[0][0];
    let level = 0;
    for (let i = 0; i < out.length; i++) {
      if (!this.cur || this.idx >= this.cur.length) {
        this.cur = this.queue.shift() || null;
        this.idx = 0;
      }
      const s = this.cur ? this.cur[this.idx++] : 0;
      out[i] = s;
      level += s * s;
    }
    const active = !!this.cur || this.queue.length > 0;
    if (active !== this.playing) {
      this.playing = active;
      this.port.postMessage({ playing: active });
    }
    if (active && ++this.tick % 6 === 0) this.port.postMessage({ level: Math.sqrt(level / out.length) });
    return true;
  }
}
registerProcessor("playback", PlaybackProcessor);
