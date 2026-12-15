import { FRAME, LIMIT, RATE } from './pcm.js';

const STREAM_FRAME = RATE * 20 / 1000;
const METER = RATE * 80 / 1000;

// Vogais têm periodicidade, ao contrário de ruído difuso. Procurar um ciclo
// entre 80 e 500 Hz depois de um vale (não confundir DC e ronco de 50/60 Hz
// com uma vogal). O /s/ inicial tem muita energia nas frequências altas.
function speechLike(frame, power) {
  let difference = 0, lag2 = 0;
  for (let i = 2; i < frame.length; i++) {
    difference += (frame[i] - frame[i - 1]) ** 2;
    lag2 += frame[i] * frame[i - 2];
  }
  // Pouca variação: só graves sem harmônicos. Nos agudos, exigir também
  // anticorrelação a duas amostras para não amplificar chiado contínuo.
  if (difference < .0035 * power) return false;
  if (difference > 2.65 * power) return lag2 < -.05 * power;
  let valley = false;
  for (let lag = RATE / 500; lag <= RATE / 80; lag += 2) {
    let dot = 0, energy = 0;
    for (let i = lag; i < frame.length; i += 2) {
      const x = frame[i], y = frame[i - lag];
      dot += x * y;
      energy += x * x + y * y;
    }
    if (dot <= 0) valley = true;
    if (valley && 2 * dot > .5 * energy) return true;
  }
  return false;
}

// Mistura mono na entrada. O nó não devolve o microfone aos alto-falantes.
class LiveCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.meter = options?.processorOptions?.meter === true;
    this.noise = .0005;
    this.port.onmessage = ({ data }) => {
      if (data !== 'listen' && data !== 'stream') return;
      this.stream = data === 'stream';
      this.listening = true;
      this.speaking = false;
      this.used = this.sent = this.quiet = this.loud = 0;
      this.sum = this.weight = this.power = this.peak = 0;
      this.meterPower = this.meterSamples = this.voiceLevel = 0;
      this.gain = 1;
      this.frame = new Float32Array(this.stream ? STREAM_FRAME : FRAME);
      this.lead = [];
    };
  }

  // Só compensar fala fraca, sem elevar o piso da sala durante as pausas.
  // O pico do próprio bloco limita até uma mudança brusca de volume.
  encode(voice, rms) {
    this.voiceLevel = Math.max(this.voiceLevel * .94, voice ? rms : 0);
    const ceiling = Math.max(1, .95 / this.peak);
    const gain = voice ? Math.max(1, Math.min(6, .025 / this.voiceLevel, ceiling)) : 1;
    const start = Math.min(this.gain, gain);
    const pcm = new DataView(new ArrayBuffer(this.frame.length * 2));
    for (let i = 0; i < this.frame.length; i++) {
      const value = this.frame[i] * (start + (gain - start) * (i + 1) / this.frame.length);
      pcm.setInt16(2 * i, Math.round(value * (value < 0 ? 32768 : 32767)), true);
    }
    this.gain = gain;
    return pcm.buffer;
  }

  send(pcm, last, rms) {
    const first = this.sent === 0;
    this.sent += FRAME;
    const full = this.sent >= LIMIT;
    const message = { first, pcm, last: last || full, full };
    if (rms !== undefined) message.rms = rms;
    this.port.postMessage(message, [pcm]);
    if (message.last) this.listening = false;
  }

  detect(offset) {
    const rms = Math.sqrt(this.power / this.frame.length);
    this.meterPower += this.power;
    this.meterSamples += this.frame.length;
    let level;
    if (this.meterSamples === METER) {
      if (this.stream || this.meter) level = Math.sqrt(this.meterPower / METER);
      this.meterSamples = this.meterPower = 0;
    }

    // Histerese com piso aprendido fora da fala. Confirmar em 60 ou 80 ms.
    const threshold = this.speaking ? Math.max(.00045, 1.2 * this.noise) : Math.max(.0009, 1.5 * this.noise);
    const voice = rms >= threshold && speechLike(this.frame, this.power);
    if (!this.speaking && !voice) this.noise += (rms - this.noise) * (rms < this.noise ? .25 : .08);
    this.loud = voice ? this.loud + 1 : 0;
    this.quiet = voice ? 0 : this.quiet + 1;
    const first = !this.speaking && this.loud >= (this.stream ? 3 : 2);
    // No fluxo o fim é apenas visual (300 ms). Na entrevista, preservar
    // pausas para pensar e corrigir a resposta antes de enviá-la (920 ms).
    const last = this.speaking && this.quiet >= (this.stream ? 15 : 23);
    if (first) this.speaking = true;
    if (last) this.speaking = false;

    const pcm = this.encode(voice, rms);
    if (this.stream) {
      const message = { pcm, first, last };
      // Relógio local do AudioContext no fim da voz, sem a pausa de confirmação.
      if (last && typeof currentTime === 'number') {
        message.voiceEnd = currentTime + offset / sampleRate - this.quiet * STREAM_FRAME / RATE;
      }
      if (level !== undefined) message.rms = level;
      this.port.postMessage(message, [pcm]);
    } else if (this.sent) {
      this.send(pcm, last, level);
    } else if (first) {
      for (const block of this.lead) this.send(block, false);
      this.lead = [];
      this.send(pcm, false, level);
    } else {
      this.lead.push(pcm);
      // Até 480 ms anteriores, inclusive as consoantes que o VAD não reconheceu.
      if (this.lead.length > 12) this.lead.shift();
      // Abas antigas esperam PCM em todas as mensagens.
      if (level !== undefined) this.port.postMessage({ rms: level });
    }
  }

  process([input]) {
    if (!this.listening || !input.length) return true;
    // Integrar a entrada no intervalo de cada amostra de 16 kHz, inclusive
    // frações nas bordas. Manter a fase entre chamadas a 44,1 ou 48 kHz.
    for (let i = 0; i < input[0].length; i++) {
      const sample = input[0][i];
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
        this.peak = Math.max(this.peak, Math.abs(value));
        this.frame[this.used++] = value;
        if (this.used === this.frame.length) {
          this.detect(i + 1 - remaining / RATE);
          if (!this.listening) return true;
          this.used = this.power = this.peak = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('live-capture', LiveCapture);
