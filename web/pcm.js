export const RATE = 16000;
export const FRAME = RATE * 40 / 1000; // amostras por bloco de 40 ms
export const LIMIT = RATE * 20;

// Os dez WAVs locais têm cabeçalho PCM canônico. Validá-lo antes de extrair
// as amostras originais, sem passar pela frequência do dispositivo.
export function clipPCM(bytes) {
  const view = new DataView(bytes);
  const tag = offset => String.fromCharCode(...new Uint8Array(bytes, offset, 4));
  if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE' || tag(12) !== 'fmt ' || view.getUint32(16, true) !== 16 ||
      view.getUint16(20, true) !== 1 || view.getUint16(22, true) !== 1 || view.getUint32(24, true) !== RATE ||
      view.getUint16(34, true) !== 16 || tag(36) !== 'data' || view.getUint32(40, true) !== bytes.byteLength - 44 ||
      bytes.byteLength <= 44 || bytes.byteLength > 44 + LIMIT * 2 || bytes.byteLength % 2) throw new Error('WAV inválido');
  return bytes.slice(44);
}
