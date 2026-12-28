// Microphone to 16 kHz mono blocks of 100 ms. The browser does the resampling; nothing is recorded.
// Asleep, silence stays here. The level is the one doze() in speech-core.js uses, and it still gets its silent end (10 blocks) and the 3 blocks before a sound.
class Mic extends AudioWorkletProcessor {
  constructor(o) { super(); this.b = new Float32Array(1600); this.n = 0; this.asleep = !!(o && o.processorOptions && o.processorOptions.asleep); this.quiet = 99; this.before = []; }
  block(b) {
    if (this.asleep) { let e = 0; for (const x of b) e += x * x; this.quiet = Math.sqrt(e / b.length) > 0.0025 ? 0 : this.quiet + 1; if (this.quiet > 12) { this.before.push(b); if (this.before.length > 3) this.before.shift(); return; } }
    for (const x of this.before.splice(0)) this.port.postMessage(x); this.port.postMessage(b);
  }
  process(inp) { const c = inp[0] && inp[0][0]; if (c) for (const s of c) { this.b[this.n++] = s; if (this.n === 1600) { this.block(this.b.slice()); this.n = 0; } } return true; }
}
registerProcessor('pet-mic', Mic);
