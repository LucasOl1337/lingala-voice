import { FRAME, LIMIT, RATE } from './pcm.js';

// Mistura mono na entrada. O nó não devolve o microfone aos alto-falantes.
class LiveCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.noise = .002;
    this.port.onmessage = () => {
      this.listening = true;
      this.used = this.sent = this.quiet = this.loud = 0;
      this.sum = this.weight = this.power = 0;
      this.frame = new DataView(new ArrayBuffer(FRAME * 2));
      this.lead = [];
    };
  }

  send(pcm) {
    const first = this.sent === 0;
    this.sent += FRAME;
    const last = this.quiet >= 17 || this.sent >= LIMIT;
    this.port.postMessage({ first, pcm, last, full: this.sent >= LIMIT }, [pcm]);
    if (last) this.listening = false; // só a próxima resposta do servidor rearma a captura
  }

  detect(pcm, rms) {
    // Histerese: duas janelas fortes iniciam uma frase, 680 ms de pausa encerram.
    if (this.sent) {
      this.quiet = rms < Math.max(.004, this.noise * 1.7) ? this.quiet + 1 : 0;
      this.send(pcm);
      return;
    }
    this.lead.push(pcm);
    if (this.lead.length > 8) this.lead.shift(); // 240 ms antes das duas janelas
    if (rms < Math.max(.009, this.noise * 3)) {
      this.noise = Math.min(.012, .95 * this.noise + .05 * rms);
      this.loud = 0;
    } else if (++this.loud === 2) {
      for (const frame of this.lead) this.send(frame);
      this.lead = [];
    }
  }

  process([input]) {
    if (!this.listening || !input.length) return true;
    // Integrar a entrada no intervalo de cada amostra de 16 kHz, inclusive
    // frações nas bordas. Manter a fase entre chamadas a 44,1 ou 48 kHz.
    for (const sample of input[0]) {
      let remaining = RATE;
      while (remaining) {
        const weight = Math.min(sampleRate - this.weight, remaining);
        this.sum += sample * weight;
        this.weight += weight;
        remaining -= weight;
        if (this.weight < sampleRate) continue;
        const value = Math.max(-1, Math.min(1, this.sum / sampleRate));
        this.sum = this.weight = 0;
        this.power += value * value;
        this.frame.setInt16(2 * this.used++, Math.round(value * (value < 0 ? 32768 : 32767)), true);
        if (this.used === FRAME) {
          this.detect(this.frame.buffer, Math.sqrt(this.power / FRAME));
          if (!this.listening) return true;
          this.frame = new DataView(new ArrayBuffer(FRAME * 2));
          this.used = this.power = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('live-capture', LiveCapture);
