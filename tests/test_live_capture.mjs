// node --test tests/test_live_capture.mjs (Node 22+). No microphone or browser.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

let Worklet;
globalThis.registerProcessor = (name, processor) => {
  assert.equal(name, 'live-capture');
  Worklet = processor;
};
globalThis.AudioWorkletProcessor = class {
  port = {};
};
await import('../web/live-capture.js');

// Run the real worklet in render quanta, detaching transferred buffers just as
// MessagePort does. `at` is the end of the input quantum, not wall-clock time.
function microphone(mode, rate = 16000, meter = true) {
  globalThis.sampleRate = rate;
  const mic = new Worklet({ processorOptions: { meter } });
  const messages = [];
  let samples = 0;
  mic.port.postMessage = (data, transfer) => {
    messages.push({ at: samples * 1000 / rate, ...structuredClone(data, { transfer }) });
  };
  const command = data => mic.port.onmessage({ data });
  if (mode) command(mode);
  function feed(input) {
    for (let i = 0; i < input.length; i += 128) {
      const block = input.subarray(i, i + 128);
      globalThis.currentTime = 3 + samples / rate;
      samples += block.length;
      assert.equal(mic.process([[block]]), true);
    }
  }
  return { messages, feed, command, audio: () => messages.filter(m => m.pcm) };
}

const silence = ms => new Float32Array(ms * 16);
const tone = (ms, peak, hz = 200) => silence(ms).map((_, i) => peak * Math.sin(2 * Math.PI * hz * i / 16000));
const rms = samples => Math.sqrt(samples.reduce((s, x) => s + x * x, 0) / samples.length);
const level = ({ pcm }) => rms(new Int16Array(pcm)) / 32768;

function noise(ms, peak) {
  let seed = 42;
  return silence(ms).map(() => {
    seed = (1664525 * seed + 1013904223) >>> 0;
    return peak * (seed / 2 ** 31 - 1);
  });
}

test('listen: weak synthetic speech opens once and keeps the quiet lead-in', () => {
  const mic = microphone('listen');
  const wav = readFileSync(new URL('../web/clips/yes.wav', import.meta.url));
  const voice = Float32Array.from(new Int16Array(wav.buffer, wav.byteOffset + 44), x => x / 32768 * .014);
  mic.feed(silence(800));
  const lead = silence(80);
  lead[0] = -.125;
  mic.feed(lead);
  mic.feed(voice);
  mic.feed(silence(1200));
  const audio = mic.audio();
  assert.equal(audio.filter(m => m.first).length, 1);
  assert.ok(audio[0].first && audio[0].at <= 880 + 80 + 150);
  assert.ok(audio.some(m => new Int16Array(m.pcm).includes(-4096)), 'lost the leading sample');
  assert.ok(audio.every(m => m.pcm.byteLength === 1280 && m.full === false));
  assert.equal(audio.filter(m => m.last).length, 1);
  assert.ok(audio.at(-1).last);
  assert.ok(Math.max(...audio.map(level)) > .012, 'weak speech was not boosted');
});

test('listen: background noise, mains hum and isolated knocks do not start a turn', () => {
  const mic = microphone('listen');
  mic.feed(noise(1200, .025));
  mic.feed(tone(1200, .024, 60));
  mic.feed(silence(500));
  mic.feed(tone(20, .4));
  mic.feed(silence(500));
  assert.equal(mic.audio().length, 0);
});

for (const mode of ['listen', 'stream']) {
  test(`${mode}: steady hiss and low rumble neither trigger the VAD nor get boosted`, () => {
    const hiss = noise(1000, .002);
    for (let i = 1; i < hiss.length; i++) hiss[i] -= .65 * hiss[i - 1];
    for (const input of [hiss, tone(1000, .008, 120)]) {
      const mic = microphone(mode);
      mic.feed(input);
      assert.equal(mic.messages.filter(m => m.first).length, 0);
      if (mode === 'listen') assert.equal(mic.audio().length, 0);
      else {
        const power = mic.audio().reduce((sum, m) => sum + level(m) ** 2, 0);
        assert.ok(Math.abs(Math.sqrt(power / 50) - rms(input)) < .00002);
      }
    }
  });
}

test('listen: weak speech over a noise floor, with 800 ms to think mid-answer', () => {
  const mic = microphone('listen');
  const signal = noise(3200, .002);
  for (const start of [800, 1800]) {
    tone(200, .005).forEach((x, i) => { signal[start * 16 + i] += x; });
  }
  mic.feed(signal);
  const audio = mic.audio();
  assert.equal(audio.filter(m => m.first).length, 1);
  assert.ok(audio[0].at > 800 && audio[0].at <= 950);
  assert.ok(audio.at(-1).last && audio.at(-1).at > 2800 && audio.at(-1).at <= 3040);
});

test('listen: meter every 80 ms while waiting, but not in old tabs or before ready', () => {
  const mic = microphone();
  mic.feed(tone(200, .5));
  assert.equal(mic.messages.length, 0);
  mic.command('listen');
  mic.feed(silence(240));
  assert.deepEqual(mic.messages, [280, 360, 440].map(at => ({ at, rms: 0 })));
  const old = microphone('listen', 16000, false);
  old.feed(silence(1000));
  assert.equal(old.messages.length, 0);
});

test('listen: exactly 20 s, then no output until rearmed', () => {
  const mic = microphone('listen');
  mic.feed(tone(20500, .2));
  assert.equal(mic.audio().length, 500);
  assert.ok(mic.messages.at(-1).last && mic.messages.at(-1).full);
  mic.command('listen');
  mic.feed(tone(120, .2));
  assert.ok(mic.audio()[500].first);
});

for (const rate of [16000, 44100, 48000]) {
  test(`stream at ${rate} Hz: first block at 20 ms, PCM16LE, phase and silence preserved`, () => {
    const mic = microphone('stream', rate);
    const input = new Float32Array(rate);
    input.fill(-.5, 0, rate / 100);
    input.fill(.5, rate / 100, rate / 50);
    mic.feed(input.subarray(0, rate / 50));
    assert.equal(mic.messages.length, 1);
    assert.equal(mic.messages[0].at, 20);
    mic.feed(input.subarray(rate / 50));
    assert.equal(mic.messages.length, 50);
    assert.ok(mic.messages.every(m => m.pcm.byteLength === 640 && !m.first && !m.last && !('full' in m)));
    const first = new DataView(mic.messages[0].pcm);
    for (let i = 0; i < 320; i++) assert.equal(first.getInt16(2 * i, true), i < 160 ? -16384 : 16384);
    assert.ok(mic.messages.slice(1).every(m => level(m) === 0));
    assert.equal(mic.messages.filter(m => m.rms !== undefined).length, 12);
    assert.equal(mic.messages[3].rms, .25);
  });
}

test('stream: no gate, repeated first/last are local, no stop at 20 s', () => {
  const mic = microphone('stream');
  mic.feed(silence(400));
  mic.feed(tone(240, .004));
  mic.feed(silence(500));
  mic.feed(tone(20200, .25));
  mic.feed(silence(400));
  const first = mic.messages.filter(m => m.first);
  const last = mic.messages.filter(m => m.last);
  assert.equal(first.length, 2);
  assert.equal(last.length, 2);
  assert.ok(first[0].at > 400 && first[0].at <= 500 && first[1].at > 1140 && first[1].at <= 1240);
  assert.ok(last[0].at >= 900 && last[0].at <= 1000 && last[1].at > 21340);
  assert.equal(mic.messages.length, 21740 / 20);
  assert.ok(mic.messages.every(m => m.pcm.byteLength === 640));
});

test('stream: only last timestamps the final voice block in AudioContext time, not the pause', () => {
  const rate = 44100;
  const mic = microphone('stream', rate);
  const input = new Float32Array(rate * .68);
  for (let i = 0; i < rate * .3; i++) input[i] = .1 * Math.sin(2 * Math.PI * 200 * i / rate);
  mic.feed(input);
  const last = mic.messages.find(m => m.last);
  assert.ok(Math.abs(last.voiceEnd - 3.3) < 1 / rate);
  assert.ok(mic.messages.every(m => m.last || !('voiceEnd' in m)));
});

test('stream: boost quiet voice only, meter the original input, no clipping on a loud switch', () => {
  const mic = microphone('stream');
  const room = noise(800, .003);
  mic.feed(room);
  assert.equal(mic.messages.filter(m => m.first).length, 0);
  assert.equal(mic.messages.length, 40);
  for (const [i, m] of mic.messages.entries()) {
    assert.ok(Math.abs(level(m) - rms(room.subarray(i * 320, (i + 1) * 320))) < .00002);
  }
  const soft = tone(320, .004);
  mic.feed(soft);
  const boosted = mic.messages.at(-1);
  assert.ok(level(boosted) > .01 && level(boosted) <= rms(soft) * 8);
  assert.ok(Math.abs(boosted.rms - rms(soft)) < 1e-6);
  mic.feed(tone(80, .98));
  for (const m of mic.messages.slice(-4)) assert.ok(Math.abs(level(m) - .98 / Math.SQRT2) < .0001);
});
