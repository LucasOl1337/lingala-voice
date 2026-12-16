// Node 22+ com jsdom: node --experimental-vm-modules --test tests/test_live_access.cjs
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { test } = require('node:test');
const { SourceTextModule } = require('node:vm');
const { JSDOM } = require('jsdom');

const origin = 'https://lingala.symbiose.si';
const native = 'gemini-live', eleven = 'elevenlabs';
const local = { languages: ['ln', 'pt', 'en'], voices: ['local'], brains: ['rules'] };
const access = authorized => ({ streams: [native, eleven], streamLanguages: ['pt', 'en', 'ln'], lingalaInput: 'gemini', authorized });
const tick = () => new Promise(resolve => setImmediate(resolve));
const file = name => readFileSync(resolve(__dirname, '../web', name), 'utf8');
const response = (data, status = 200) => ({ ok: status === 200, status, json: async () => data });

async function page(t, { host = origin, get = response(access(false)), options = local } = {}) {
  const dom = new JSDOM(file('live.html'), { url: host + '/live.html', runScripts: 'outside-only' });
  const w = dom.window, $ = id => w.document.getElementById(id);
  t.after(() => w.close());
  const requests = [], sockets = [], microphones = [];
  const server = { get, post: response(access(true)), delete: response(null) };
  w.fetch = async (url, init = {}) => {
    const method = init.method || 'GET';
    requests.push({ url, method, ...init });
    if (url === '/live/options') return response(options);
    if (url === '/live/access') return server[method.toLowerCase()];
    throw new Error(url);
  };
  w.navigator.mediaDevices = { async getUserMedia(input) {
    microphones.push(input);
    const track = { stop() {} };
    return { getTracks: () => [track], getAudioTracks: () => [track] };
  } };
  w.AudioContext = class {
    audioWorklet = { addModule() {} };
    resume() {} close() {}
    createMediaStreamSource() { return { connect: n => n, disconnect() {} }; }
  };
  w.AudioWorkletNode = class {
    port = { close() {} };
    connect() {} disconnect() {}
  };
  w.WebSocket = class {
    constructor(url) { this.url = url; sockets.push(this); }
    send(message) { this.config = JSON.parse(message); }
    close() {}
  };
  const context = dom.getInternalVMContext();
  const app = new SourceTextModule(file('live.js'), { context });
  await app.link(spec => new SourceTextModule(file(spec), { context }));
  await app.evaluate();
  await tick();
  function select(id, value) {
    const menu = $(id);
    assert(!menu.disabled && Array.from(menu.options).some(o => !o.disabled && o.value === value), `${id}: ${value}`);
    menu.value = value;
    menu.dispatchEvent(new w.Event('change'));
    assert(!$('cloud').checked);
  }
  async function start(path, config, button = 'start') {
    const count = sockets.length;
    $(button).click();
    await tick();
    assert.equal(sockets.length, count + 1);
    const socket = sockets.at(-1);
    assert.equal(socket.url, `wss://lingala.symbiose.si${path}`);
    socket.onopen();
    assert.deepEqual(socket.config, config);
    $('stop').click();
    assert(!$('cloud').checked);
  }
  return { w, $, select, start, requests, sockets, microphones, server };
}

test('PT, LN e EN: ambos os menus funcionam antes da liberação e conservam a escolha', async t => {
  const pending = Promise.withResolvers();
  const { w, $, select, requests, sockets, microphones, start } = await page(t, { get: pending.promise });
  assert.equal($('voice').value, native);
  assert.equal($('brain').value, native);
  assert.deepEqual(requests.map(r => r.url).sort(), ['/live/access', '/live/options']);
  assert.doesNotMatch($('availability').textContent, /atalho|PC/);
  for (const lang of ['pt', 'ln', 'en']) {
    select('lang', lang);
    for (const [voice, brain] of [[eleven, 'gemini'], ['local', 'rules'], [native, native]]) {
      select('voice', voice);
      assert.equal($('brain').value, brain);
    }
    for (const [brain, voice] of [['rules', 'local'], [native, native], ['gemini', eleven]]) {
      select('brain', brain);
      assert.equal($('voice').value, voice);
    }
  }
  pending.resolve(response(access(false)));
  await tick();
  assert(!$('code').closest('[hidden]'));
  assert.equal($('code').type, 'password');
  assert($('start').disabled);
  $('cloud').checked = true;
  $('start').onclick();
  await tick();
  assert.equal(microphones.length + sockets.length, 0);
  $('code').value = 'Exemplo123';
  $('unlock').click();
  await tick();
  const post = requests.at(-1);
  assert.equal(post.url, '/live/access');
  assert.equal(post.method, 'POST');
  assert.equal(post.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(post.body), { code: 'Exemplo123' });
  assert.equal($('code').value, '');
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
  assert(!$('cloud').checked && $('start').disabled);
  assert.match($('privacy').textContent, /ElevenLabs.*continuous.*Gemini/);
  $('cloud').click();
  await start('/live/cloud', { lang: 'en', voice: eleven, brain: 'gemini', cloud: true, stream: true });
  assert($('start').disabled);
  select('brain', native);
  $('cloud').click();
  await start('/live/cloud', { lang: 'en', voice: native, brain: native, cloud: true, stream: true });
  $('cloud').click();
  $('logout').click();
  await tick();
  assert.equal(requests.at(-1).method, 'DELETE');
  assert(!$('code').closest('[hidden]'));
  assert(!$('cloud').checked && $('start').disabled);
});

test('Servidor antigo não aceita LN na nuvem mesmo com acesso liberado', async t => {
  const { $, select } = await page(t, { get: response({ streams: [native, eleven], authorized: true }) });
  select('lang', 'ln');
  for (const voice of [native, eleven]) {
    select('voice', voice);
    assert($('cloud').disabled && $('start').disabled);
  }
  select('lang', 'en');
  assert(!$('cloud').disabled);
});

test('LN com ElevenLabs bloqueia o microfone se o servidor ainda usa a entrada anterior', async t => {
  const old = access(true);
  delete old.lingalaInput;
  const { $, select } = await page(t, { get: response(old) });
  select('lang', 'ln');
  select('voice', eleven);
  assert($('start').disabled && $('cloud').disabled);
  select('voice', native);
  assert(!$('cloud').disabled);
});

test('LN no site: os dois pares usam áudio contínuo com aviso e aceite por escolha', async t => {
  const pending = Promise.withResolvers();
  const { $, select, start } = await page(t, { get: response(access(true)), options: pending.promise });
  $('cloud').click();
  select('lang', 'ln');
  assert.equal($('voice').value, native);
  assert.equal($('brain').value, native);
  assert.match($('availability').textContent, /Gemini Live in Lingala is experimental.*Google does not list/);
  assert.equal($('privacy').textContent, 'Google (Gemini Live) receives continuous audio, pauses included, until you end.');
  assert($('start').disabled && !$('authorization').hidden);
  $('cloud').click();
  pending.resolve({ ...local, languages: ['ln'] });
  await tick();
  assert($('cloud').checked && !$('start').disabled);
  await start('/live/cloud', { lang: 'ln', voice: native, brain: native, cloud: true, stream: true });

  $('cloud').click();
  select('voice', eleven);
  assert.equal($('brain').value, 'gemini');
  assert.match($('availability').textContent, /Gemini Live listens.*ElevenLabs reads/);
  assert.equal($('privacy').textContent, 'Google (Gemini Live) receives continuous audio, pauses included, until you end. ' +
    'ElevenLabs receives only the text of the answer.');
  assert($('start').disabled && !$('authorization').hidden);
  $('cloud').click();
  await start('/live/cloud', { lang: 'ln', voice: eleven, brain: 'gemini', cloud: true, stream: true, audioTo: 'gemini' });
});

test('Acesso já autorizado ainda exige aceite e não habilita pares inválidos', async t => {
  const { $, select, sockets, microphones, start } = await page(t, { get: response(access(true)) });
  assert($('start').disabled && !$('cloud').checked);
  assert($('code').closest('[hidden]'));
  $('cloud').click();
  assert(!$('start').disabled);
  select('voice', eleven);
  assert($('start').disabled);
  for (const [lang, voice, brain] of [['pt', eleven, 'grok'], ['en', 'local', 'gemini'], ['en', eleven, 'rules'],
    ['ln', native, 'gemini'], ['ln', eleven, native]]) {
    $('lang').value = lang;
    $('voice').value = voice;
    $('brain').value = brain;
    $('cloud').checked = true;
    $('start').onclick();
    await tick();
    assert.equal(microphones.length + sockets.length, 0);
  }
  select('lang', 'ln');
  select('voice', 'local');
  const config = { lang: 'ln', voice: 'local', brain: 'rules', cloud: false };
  assert($('authorization').hidden);
  assert.equal($('availability').textContent, '');
  await start('/live', config);
  select('voice', native);
  select('lang', 'pt');
  assert.equal($('availability').textContent, '');
  await start('/live', config, 'auto');
  assert.equal(microphones.length, 1);
});

test('O catálogo local tardio não troca a IA e o erro de acesso não impede entrevista local', async t => {
  const pending = Promise.withResolvers();
  const { $, select, start } = await page(t, { options: pending.promise, get: response(null, 503) });
  select('lang', 'en');
  select('voice', eleven);
  pending.resolve(local);
  await tick();
  assert.equal($('lang').value, 'en');
  assert.equal($('brain').value, 'gemini');
  assert($('start').disabled && $('authorization').hidden);
  select('brain', 'rules');
  await start('/live', { lang: 'en', voice: 'local', brain: 'rules', cloud: false });
});

test('Código inválido, 403 e 429 não liberam a conversa nem guardam o código', async t => {
  const { $, server, start, requests } = await page(t);
  $('code').value = 'inválido!';
  $('unlock').click();
  assert.equal($('code').value, '');
  assert(!requests.some(r => r.method === 'POST'));
  for (const status of [403, 429]) {
    server.post = response(null, status);
    $('code').value = 'Exemplo123';
    $('unlock').click();
    await tick();
    assert.equal($('code').value, '');
    assert($('start').disabled && !$('unlock').disabled);
    assert.match($('access-status').textContent, status === 429 ? /wait|attempts/i : /code/i);
  }
  await start('/live', { lang: 'ln', voice: 'local', brain: 'rules', cloud: false }, 'auto');
});

test('Outros origins não consultam acesso, mesmo em outra porta ou HTTP', async t => {
  for (const host of ['http://lingala.symbiose.si', origin + ':8443', 'http://localhost:30001']) {
    const { $, requests } = await page(t, { host });
    assert.deepEqual(requests.map(r => r.url), ['/live/options']);
    assert.equal($('voice').value, 'local');
    assert(!$('start').disabled && $('access').hidden);
  }
});

test('Localhost mantém LN só local mesmo quando anuncia as duas IAs', async t => {
  const options = { ...local, voices: ['local', eleven, native], brains: ['rules', 'gemini', native, 'grok'] };
  const { $, select } = await page(t, { host: 'http://localhost:30001', options });
  assert.equal($('voice').value, native);
  select('lang', 'ln');
  const enabled = id => Array.from($(id).options).filter(o => !o.disabled).map(o => o.value);
  assert.deepEqual(enabled('voice'), ['local']);
  assert.deepEqual(enabled('brain'), ['rules']);
  assert.match($('availability').textContent, /only the local voice/);
  assert($('authorization').hidden && !$('start').disabled && !$('auto').disabled);
});
