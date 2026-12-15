// O nó recebe a mistura mono do navegador. A saída permanece em silêncio.
class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(20 * sampleRate);
    this.length = 0;
    this.port.onmessage = () => this.finish();
  }

  finish() {
    if (!this.samples) return;
    const samples = this.samples.subarray(0, this.length);
    const full = this.length === this.samples.length;
    this.port.postMessage({ samples, full }, [samples.buffer]);
    this.samples = null;
  }

  process([input]) {
    if (!this.samples) return false;
    if (input.length) {
      const part = input[0].subarray(0, this.samples.length - this.length);
      this.samples.set(part, this.length);
      this.length += part.length;
      if (this.length === this.samples.length) this.finish();
    }
    return !!this.samples;
  }
}

registerProcessor('capture', Capture);
