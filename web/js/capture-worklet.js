// Microphone capture: resample to 16 kHz mono PCM16, emit 40 ms frames (640 samples)
// plus an RMS level for the on-device speech detector and noise meter.
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;
    this.frame = new Int16Array(640);
    this.n = 0;
    this.blocks = 0;
    this.acc = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    let sum = 0;
    for (let i = 0; i < ch.length; i++) sum += ch[i] * ch[i];
    this.acc += sum / ch.length;
    if (++this.blocks === 8) {           // ~21 ms at 48 kHz: report level ~47x per second
      this.port.postMessage({ rms: Math.sqrt(this.acc / 8) });
      this.blocks = 0; this.acc = 0;
    }
    // linear-interpolation resampler
    while (this.pos < ch.length - 1) {
      const i = Math.floor(this.pos), f = this.pos - i;
      const s = ch[i] * (1 - f) + ch[i + 1] * f;
      this.frame[this.n++] = Math.max(-1, Math.min(1, s)) * 0x7fff;
      if (this.n === this.frame.length) {
        this.port.postMessage({ pcm: this.frame.buffer }, [this.frame.buffer]);
        this.frame = new Int16Array(640);
        this.n = 0;
      }
      this.pos += this.ratio;
    }
    this.pos -= ch.length;
    return true;
  }
}
registerProcessor("capture", CaptureProcessor);
