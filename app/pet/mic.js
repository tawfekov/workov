// Microphone to 16 kHz mono blocks of 100 ms. The browser does the resampling; nothing is recorded.
class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.b = new Float32Array(1600); this.n = 0; }
  process(inp) { const c = inp[0] && inp[0][0]; if (c) for (const s of c) { this.b[this.n++] = s; if (this.n === 1600) { this.port.postMessage(this.b.slice()); this.n = 0; } } return true; }
}
registerProcessor('pet-mic', Mic);
