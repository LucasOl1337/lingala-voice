// Node >= 22.15: node --test tests/test_live_player.mjs. Sem rede nem microfone real.
import { strict as assert } from 'node:assert';
import { readFile } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

const gemini = { lang: 'pt', brain: 'gemini-live', voice: 'gemini-live', cloud: true, stream: true };
const eleven = { ...gemini, brain: 'gemini', voice: 'elevenlabs' };
const local = { lang: 'pt', brain: 'rules', voice: 'local', cloud: false };
const elements = new Map();
const events = {};
const el = id => elements.get(id);
for (const [, id] of (await readFile(new URL('../web/live.html', import.meta.url), 'utf8')).matchAll(/id="([\w-]+)"/g)) {
  elements.set(id, {
    dataset: {}, focus() {}, closest() { return this; }, replaceChildren() { this.textContent = ''; },
    insertRow() { return { dataset: {}, append() {}, insertCell() { return {}; } }; },
  });
}
for (const id of ['level', 'signal', 'device', 'latency']) elements.set(id, {});
const app = el('app').dataset;
const state = expected => assert.equal(app.state, expected, el('status').textContent);
globalThis.document = globalThis.window = {
  getElementById: el, createElement: () => ({}), addEventListener(type, handler) { events[type] = handler; },
};
globalThis.location = { protocol: 'http:', host: 'localhost' };
globalThis.fetch = async url => {
  assert.match(url, /^clips\/\w+\.wav$/);
  return new Response(await readFile(new URL(`../web/${url}`, import.meta.url)));
};

let socket, audio, node, constraints;
const track = { stop() { this.stopped = true; } };
Object.defineProperty(globalThis, 'navigator', { value: { mediaDevices: {
  async getUserMedia(options) {
    constraints = options;
    track.stopped = false;
    return { getTracks: () => [track], getAudioTracks: () => [track] };
  },
} }, configurable: true });
globalThis.WebSocket = class {
  static OPEN = 1;
  readyState = 1;
  sent = [];
  constructor() { socket = this; }
  send(data) { this.sent.push(data); }
  close() { this.readyState = 3; }
};
class AudioNode {
  connect(target) { return target; }
  disconnect() { this.disconnected = true; }
}
globalThis.AudioWorkletNode = class extends AudioNode {
  commands = [];
  port = { postMessage: command => this.commands.push(command), close() {} };
  constructor(context, name, options) {
    super();
    node = this;
    this.options = options;
  }
};
globalThis.AudioContext = class {
  currentTime = 1;
  sources = [];
  audioWorklet = { addModule() {} };
  constructor() { audio = this; }
  resume() {}
  close() { this.closed = true; }
  createMediaStreamSource() { return new AudioNode(); }
  createBufferSource() {
    const source = Object.assign(new AudioNode(), {
      start(at) { this.at = at; }, stop() { this.stoppedAt = performance.now(); },
    });
    this.sources.push(source);
    return source;
  }
  createBuffer(channels, count, rate) {
    const samples = new Float32Array(count);
    return { duration: count / rate, rate, samples, getChannelData: () => samples };
  }
  decodeAudioData() { return { duration: .4 }; }
};

// Injetar apenas a seleção já autorizada, inclusive variantes sem stream.
const hooks = registerHooks({
  resolve(name, context, next) {
    if (name !== './live-options.js') return next(name, context);
    const module = `export function configure() {} export function loadOptions() {}
      export function describe() {} export const selection = () => window.config;`;
    return { shortCircuit: true, url: `data:text/javascript,${encodeURIComponent(module)}` };
  },
});
await import('../web/live.js');
hooks.deregister();

async function start(t, config = gemini, auto = false) {
  t.after(() => el('stop').onclick());
  window.config = config;
  socket = node = constraints = null;
  el(auto ? 'auto' : 'start').onclick();
  await new Promise(resolve => setImmediate(resolve));
  state('connecting');
  socket.onopen();
  assert.deepEqual(JSON.parse(socket.sent[0]), config);
}
const frame = (fields = {}) => node.port.onmessage({ data: { pcm: new ArrayBuffer(640), ...fields } });
const receive = data => socket.onmessage({ data: data instanceof ArrayBuffer ? data : JSON.stringify(data) });
const ready = rate => receive({ event: 'ready', rate });
const turn = () => receive({ event: 'turn', heard: 'pergunta', prompt: 'resposta' });
const block = () => receive(new ArrayBuffer(960));

test('um stream, silêncio incluído, sem controle de fim nem limite de 20 s', async t => {
  el('device').value = 'escolhido';
  await start(t);
  assert.deepEqual(constraints.audio.deviceId, { exact: 'escolhido' });
  assert.equal(constraints.audio.echoCancellation, true);
  assert.equal(node.options.processorOptions.meter, true);
  assert.deepEqual(node.commands, []);
  frame();
  assert.equal(socket.sent.length, 1);
  await ready();
  state('listening');
  assert.doesNotMatch(el('status').textContent, /20 s/);
  frame({ rms: 0 });
  assert.equal(el('level').value, 0);
  frame({ first: true, rms: .001 });
  state('speaking');
  assert.equal(el('signal').textContent, 'Sinal baixo');
  assert.ok(el('level').value > .2 && el('level').value < .3);
  await receive({ event: 'partial', heard: 'olá' });
  assert.equal(el('heard').textContent, 'olá');
  for (let i = 0; i < 1100; i++) frame();
  frame({ last: true, rms: .01 });
  state('waiting');
  await turn();
  state('listening');
  assert.equal(el('prompt').textContent, 'resposta');
  assert.deepEqual(node.commands, ['stream']);
  assert.equal(socket.sent.length, 1104);
  assert.ok(socket.sent.slice(1).every(b => b instanceof ArrayBuffer && b.byteLength === 640));
});

test('PCM imediato, fila contígua e barge-in local até stop() sem esperar a rede', async t => {
  await start(t);
  await ready();
  const samples = new Uint8Array([0, 128, 0, 64]).buffer;
  await receive(samples);
  state('playing');
  const [first] = audio.sources;
  assert.equal(first.at, audio.currentTime);
  assert.equal(first.buffer.rate, 24000);
  assert.deepEqual([...first.buffer.samples], [-1, .5]);
  const ended = first.onended;
  for (let i = 0; i < 250; i++) await block();
  assert.equal(audio.sources[1].at, first.at + first.buffer.duration);
  await receive({ event: 'partial', heard: 'legenda tardia' });
  state('playing');
  const startMs = performance.now();
  frame({ first: true });
  state('speaking');
  assert.ok(audio.sources.every(s => s.stoppedAt >= startMs && s.disconnected && !s.onended));
  t.diagnostic(`JS simulado, first até stop() de 251 fontes: ${(audio.sources.at(-1).stoppedAt - startMs).toFixed(3)} ms`);
  ended();
  state('speaking');
  await block();
  frame({ last: true });
  await block();
  assert.equal(audio.sources.length, 251);
  await receive({ event: 'interrupted' });
  state('waiting');
  await block();
  state('playing');
  assert.equal(audio.sources.at(-1).at, audio.currentTime);
  await turn();
  state('playing');
  frame({ first: true });
  state('speaking');
  assert.ok(audio.sources.at(-1).stoppedAt);
  assert.deepEqual(node.commands, ['stream']);
});

test('correção na espera descarta áudio atrasado mas deixa passar a próxima resposta', async t => {
  await start(t, eleven);
  await ready(16000);
  frame({ first: true });
  frame({ last: true });
  frame({ first: true });
  await block();
  frame({ last: true });
  await block();
  await turn();
  assert.equal(audio.sources.length, 0);
  state('waiting');
  await block();
  assert.equal(audio.sources[0].buffer.rate, 16000);
  el('skip').onclick();
  await block();
  assert.equal(audio.sources.length, 1);
  await turn();
  await block();
  await turn();
  await receive({ event: 'speech' });
  assert.ok(audio.sources.at(-1).stoppedAt);
  await block();
  state('playing');
  await receive({ event: 'interrupted' });
  assert.ok(audio.sources.at(-1).stoppedAt);
  assert.deepEqual(node.commands, ['stream']);
});

test('speech remoto antes do first local não descarta a primeira resposta', async t => {
  await start(t);
  await ready();
  await receive({ event: 'speech' });
  frame({ first: true });
  await block();
  frame({ last: true });
  state('playing');
  await turn();
  audio.sources[0].onended();
  state('listening');
});

const signal = size => receive(new Int16Array(size).fill(1024).buffer);

test('tempo do fim detectado ao sinal programado inclui VAD, fila e silêncio inicial', async t => {
  await start(t);
  await ready();
  frame({ first: true });
  audio.currentTime = 1.5;
  frame({ last: true, voiceEnd: 1.2 });
  audio.currentTime = 2;
  await receive(new Int16Array(2400).fill(32).buffer); // 100 ms abaixo de .003 RMS
  await signal(120);
  const label = el('latency');
  assert.ok(label.hidden);
  await signal(120); // janela de 10 ms atravessa dois blocos
  assert.equal(label.textContent, 'Resposta em ~0,9 s');
  assert.equal(label.hidden, false);
  audio.currentTime = 3;
  await signal(240);
  await turn();
  assert.equal(label.textContent, 'Resposta em ~0,9 s');
  frame({ first: true });
  assert.ok(label.hidden && !label.textContent);
  frame({ last: true, voiceEnd: 2.7 });
  await signal(240);
  assert.ok(label.hidden, 'interrupção de áudio ainda enfileirado');
});

test('tempo oculto se há retomada, interrupted, áudio prematuro ou timestamp ausente', async t => {
  await start(t, eleven);
  await ready(16000);
  const label = el('latency');
  frame({ first: true });
  frame({ last: true, voiceEnd: .7 });
  frame({ first: true });
  frame({ last: true, voiceEnd: .7 });
  await signal(160);
  assert.ok(label.hidden);
  await receive({ event: 'interrupted' });
  frame({ first: true });
  await signal(160);
  frame({ last: true, voiceEnd: .7 });
  assert.ok(label.hidden);
  await receive({ event: 'interrupted' });
  frame({ first: true });
  frame({ last: true });
  await signal(160);
  assert.ok(label.hidden);
  await receive({ event: 'interrupted' });
  frame({ first: true });
  frame({ last: true, voiceEnd: .7 });
  await signal(160);
  assert.equal(label.textContent, 'Resposta em ~0,3 s');
  el('skip').onclick();
  assert.ok(label.hidden && !label.textContent);
});

test('tempo não é enviado nem repetido em turno sem VAD ou com relógio incoerente', async t => {
  await start(t);
  await ready();
  const label = el('latency');
  frame({ first: true });
  frame({ last: true, voiceEnd: .7 });
  await signal(240);
  await turn();
  audio.sources[0].onended();
  assert.equal(label.hidden, false);
  await signal(240);
  assert.ok(label.hidden);
  await turn();
  audio.sources[1].onended();
  frame({ first: true });
  frame({ last: true, voiceEnd: 10 });
  await signal(240);
  assert.ok(label.hidden);
  assert.ok(socket.sent.slice(1).every(b => b instanceof ArrayBuffer && b.byteLength === 640));
});

test('HTML anterior sem diagnóstico e sem seletor de mic continua funcional', async t => {
  for (const id of ['level', 'signal', 'latency', 'device']) {
    const old = el(id);
    elements.delete(id);
    t.after(() => elements.set(id, old));
  }
  await start(t);
  await ready();
  frame({ first: true, rms: .1 });
  frame({ last: true, voiceEnd: .7 });
  await signal(240);
  state('playing');
  await turn();
  audio.sources[0].onended();
  state('listening');
});

test('o turno final fecha o mic, mas toca até o fim, contando interrupções', async t => {
  await start(t, eleven);
  await ready();
  await receive({ event: 'interrupted' });
  for (let i = 0; i < 10; i++) await turn();
  await block();
  await turn();
  socket.onclose({ code: 1000 });
  state('playing');
  assert.ok(track.stopped);
  audio.sources.at(-1).onended();
  state('done');
  assert.ok(audio.closed);
});

test('perda de visibilidade limpa legendas, mic e áudio pendente', async t => {
  await start(t);
  await ready();
  await block();
  await turn();
  document.hidden = true;
  events.visibilitychange();
  document.hidden = false;
  state('idle');
  assert.equal(el('heard').textContent, '');
  assert.ok(track.stopped && audio.closed && audio.sources[0].stoppedAt);
  assert.equal(node.port.onmessage, null);
  assert.equal(socket.onmessage, null);
});

for (const [name, trigger] of [
  ['rate inválida', () => ready(48000)],
  ['PCM truncado', () => receive(new ArrayBuffer(3))],
  ['erro explícito', () => receive({ error: 'provider' })],
  ['desconexão', () => socket.onclose({ code: 1006 })],
  ['congestionamento', () => { socket.bufferedAmount = 50000; frame(); }],
]) test(`${name} encerra a captação`, async t => {
  await start(t);
  if (name !== 'rate inválida') await ready();
  await trigger();
  state('error');
  assert.ok(track.stopped && audio.closed);
});

test('entrevista: RMS isolado não envia fala, pausa emite um único end e resposta rearma', async t => {
  el('device').value = '';
  await start(t, local);
  assert.equal(constraints.audio.deviceId, undefined);
  const question = { stage: 'consent', status: 'active', prompt: 'Aceita?', audio: 'AA==' };
  await receive(question);
  node.port.onmessage({ data: { rms: .02 } });
  state('playing');
  assert.equal(socket.sent.length, 1);
  frame({ first: true, pcm: new ArrayBuffer(1280) });
  assert.ok(audio.sources[0].stoppedAt);
  state('speaking');
  frame({ last: true, full: true, pcm: new ArrayBuffer(1280) });
  state('waiting');
  assert.match(el('status').textContent, /20 s/);
  assert.equal(socket.sent.length, 4);
  assert.deepEqual(JSON.parse(socket.sent.at(-1)), { action: 'end' });
  await receive({ ...question, stage: 'age', heard: 'sim' });
  assert.deepEqual(node.commands, ['listen', 'listen']);
  await receive({ ...question, stage: 'done', status: 'completed' });
  assert.ok(track.stopped);
  el('skip').onclick();
  state('done');
});

test('Gemini sem stream preserva end e rearma só no primeiro bloco', async t => {
  const { stream, ...old } = gemini;
  await start(t, old);
  await ready();
  frame({ first: true, last: true });
  assert.deepEqual(JSON.parse(socket.sent.at(-1)), { action: 'end' });
  await block();
  await block();
  await turn();
  assert.deepEqual(node.commands, ['listen', 'listen']);
});

test('teste automático usa os seis WAVs sintéticos sem pedir mic', async t => {
  await start(t, { ...local, lang: 'ln' }, true);
  const stages = ['consent', 'age', 'perception', 'probe', 'information', 'closing', 'done'];
  for (const stage of stages) {
    await receive({ stage, status: stage === 'done' ? 'completed' : 'active',
      prompt: 'Olobeli pasi.', heard: 'ok', audio: 'AA==' });
    audio.sources.at(-1).onended();
    if (stage === 'done') break;
    const limit = performance.now() + 2000;
    while (app.state === 'waiting' && performance.now() < limit) await new Promise(resolve => setTimeout(resolve, 1));
    state('playing');
    audio.sources.at(-1).onended();
  }
  state('done');
  assert.equal(el('result').dataset.result, 'pass');
  assert.equal(constraints, null);
  assert.equal(socket.sent.filter(item => item === '{"action":"end"}').length, 6);
});
