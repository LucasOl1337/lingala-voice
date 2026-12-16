const el = id => document.getElementById(id);
const lang = el('lang'), voice = el('voice'), brain = el('brain'), cloud = el('cloud');
const device = el('device');
const privateHost = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
// O HTML antigo não tem como liberar ou revogar o acesso. Nele, manter só o modo local no site.
const site = location.origin === 'https://lingala.symbiose.si' && !!el('access');
const localTest = { lang: 'ln', voice: 'local', brain: 'rules', cloud: false };
const native = 'gemini-live';
const pairs = { local: 'rules', elevenlabs: 'gemini', [native]: native };
const languages = { ln: 'Lingala', pt: 'Portuguese', en: 'English' };
const names = { local: 'local', elevenlabs: 'ElevenLabs', gemini: 'Gemini', grok: 'Grok' };
let options, brainChosen;
let access, pendingAccess, logoutFailed;

export function describe({ lang, voice, brain, cloud, stream }, auto) {
  if (auto) return 'Lingala · Local scripted interview · Synthetic voice, no microphone';
  const kind = brain === 'rules' ? 'Scripted interview' : `Open chat with ${names[brain]}`;
  const providers = brain === native ? 'Gemini Live · Voice and open chat' : `${names[voice]} voice · ${kind}`;
  const mode = stream ? 'Continuous cloud audio' : cloud ? 'Cloud authorized' : 'No cloud';
  return `${languages[lang]} · ${providers} · ${mode}`;
}

function allowed({ lang, voice, brain }) {
  // O catálogo local não anuncia as IAs do site. Selecionar não requer acesso.
  if (site && voice !== 'local') {
    return ['pt', 'en', 'ln'].includes(lang) && (voice === native || voice === 'elevenlabs') && pairs[voice] === brain;
  }
  if (!options?.languages.includes(lang) || !options.voices.includes(voice) || !options.brains.includes(brain)) return false;
  if ((voice !== 'local' || brain !== 'rules') && (!privateHost || lang === 'ln')) return false;
  if (voice === 'local' && !(options.localLanguages ?? options.languages).includes(lang)) return false;
  return (voice === native) === (brain === native);
}

function selected() {
  const config = { lang: lang.value, voice: voice.value, brain: brain.value,
    cloud: voice.value !== 'local' || brain.value !== 'rules' };
  // Servidores anteriores só aceitam os quatro campos originais.
  if ((site || (privateHost && Array.isArray(options?.streams) && options.streams.includes(config.voice))) &&
      config.voice !== 'local' && pairs[config.voice] === config.brain) config.stream = true;
  if (site && config.lang === 'ln' && config.voice === 'elevenlabs') config.audioTo = 'gemini';
  return config;
}

export function selection(auto) {
  if (auto) return allowed(localTest) ? localTest : null;
  const config = selected();
  if (site && config.cloud && !unlocked(config.voice)) return null;
  return allowed(config) && (!config.cloud || cloud.checked) ? config : null;
}

function unlocked(voice) {
  const available = access?.streamLanguages ?? ['pt', 'en'];
  if (lang.value === 'ln' && voice === 'elevenlabs' && access?.lingalaInput !== 'gemini') return false;
  return access?.authorized === true && access.streams.includes(voice) &&
    Array.isArray(available) && available.includes(lang.value);
}

function limit(select, available) {
  for (const option of select.options) option.disabled = !available(option.value);
  if (select.selectedOptions[0]?.disabled) select.value = [...select.options].find(o => !o.disabled)?.value ?? '';
}

function authorize() {
  el('start').disabled = !selection(false);
}

function showAccess() {
  const { cloud: external, voice } = selected();
  const ready = !site || unlocked(voice);
  el('authorization').hidden = !external || !ready;
  cloud.disabled = !ready;
  if (site) {
    el('access').hidden = !external && !access?.authorized && pendingAccess !== 'DELETE' && !logoutFailed;
    el('unlock-form').hidden = !!access?.authorized || !!pendingAccess || logoutFailed;
    el('logout').hidden = !access?.authorized && !logoutFailed;
    if (access?.authorized) el('access-status').textContent = external && !ready
      ? 'This AI is not available. Choose another voice.' : 'AI access unlocked.';
    if (el('access').hidden) el('code').value = '';
  }
  authorize();
}

async function requestAccess(method) {
  if (pendingAccess) return;
  const status = el('access-status');
  const init = { method, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(12000) };
  if (method === 'POST') {
    const code = el('code').value.trim();
    el('code').value = '';
    if (!/^[a-zA-Z0-9]+$/.test(code)) {
      status.textContent = 'Use only letters and numbers in the access code.';
      return;
    }
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify({ code });
  }
  pendingAccess = method;
  logoutFailed = false;
  access = null;
  cloud.checked = false;
  status.textContent = method === 'DELETE' ? 'Signing out…' : 'Checking access…';
  showAccess();
  try {
    const response = await fetch('/live/access', init);
    if (method === 'POST' && response.status === 403) {
      status.textContent = 'Invalid access code. Please try again.';
    } else if (method === 'POST' && response.status === 429) {
      status.textContent = 'Too many attempts. Please wait before trying again.';
    } else if (!response.ok) {
      throw new Error();
    } else if (method === 'DELETE') {
      status.textContent = 'Signed out.';
    } else {
      const data = await response.json();
      if (!Array.isArray(data.streams) || typeof data.authorized !== 'boolean') throw new Error();
      access = data;
      status.textContent = '';
    }
  } catch {
    logoutFailed = method === 'DELETE';
    status.textContent = logoutFailed ? 'Sign-out not confirmed. Please try again.'
      : 'Could not check access. Please try again.';
  } finally {
    pendingAccess = null;
    cloud.checked = false;
    showAccess();
  }
}

export function configure(event) {
  stopCheck();
  cloud.checked = false;
  if (options || site) updateMenus(event);
}

function updateMenus(event) {
  const voices = [...voice.options].map(o => o.value);
  const brains = [...brain.options].map(o => o.value);
  const supports = (lang, brain) => voices.some(voice => allowed({ lang, voice, brain }));
  limit(lang, value => brains.some(b => supports(value, b)));
  const pair = (v, b) => allowed({ lang: lang.value, voice: v, brain: b });
  // A voz é um atalho, exceto se a pessoa acabou de escolher a conversa primeiro.
  if (event?.target === voice && !(brainChosen && pair(voice.value, brain.value))) {
    const preferred = pairs[voice.value];
    brain.value = pair(voice.value, preferred) ? preferred : 'rules';
  }
  brainChosen = event?.target === brain;
  limit(brain, value => supports(lang.value, value));
  limit(voice, value => brains.some(b => pair(value, b)));
  if (!pair(voice.value, brain.value)) {
    voice.value = brain.value === 'gemini' && pair('elevenlabs', brain.value)
      ? 'elevenlabs' : voices.find(v => pair(v, brain.value));
  }
  voice.disabled = false;
  const config = selected();
  let availability = '';
  if (!site && (!privateHost || (options.voices.length === 1 && options.brains.length === 1)))
    availability = 'Cloud disabled here.';
  else if (!site && config.lang === 'ln') availability = 'Lingala uses only the local voice and the scripted interview here.';
  else if (site && config.lang === 'ln' && config.voice === native)
    availability = 'Gemini Live in Lingala is experimental. Google does not list this language. Captions may contain errors.';
  else if (site && config.audioTo === 'gemini')
    availability = 'Gemini Live listens and answers in Lingala (experimental). ElevenLabs reads the answer aloud.';
  else if (options && !pair('local', 'rules')) availability = 'No local voice for this language.';
  el('availability').textContent = availability;
  const purpose = config.brain === 'rules' ? 'Interview about vaccines.' : 'Open chat.';
  el('purpose').textContent = config.stream ? 'Open chat. You speak first.' : `${purpose} Up to 20 s per turn.`;
  let privacy = 'The app server processes audio in memory, without sending it to third parties.';
  if (config.audioTo === 'gemini') {
    privacy = 'Google (Gemini Live) receives continuous audio, pauses included, until you end. ' +
      'ElevenLabs receives only the text of the answer.';
  } else if (config.stream) {
    const recipient = config.voice === native ? 'Google (Gemini Live)' : 'ElevenLabs';
    privacy = `${recipient} receives continuous audio, pauses included, until you end.`;
    if (config.voice === 'elevenlabs') privacy += ' Google (Gemini) and ElevenLabs receive text.';
  } else if (config.brain === native) {
    privacy = 'Google receives the audio of each turn for Gemini Live. You speak first.';
  } else if (config.cloud) {
    const external = [];
    if (config.voice === 'elevenlabs') external.push('ElevenLabs receives audio and text.');
    if (config.brain !== 'rules') external.push(`${names[config.brain]} receives the conversation text.`);
    privacy = external.join(' ');
  }
  el('privacy').textContent = privacy;
  el('auto').disabled = !selection(true);
  showAccess();
}

export async function loadOptions() {
  el('retry').hidden = true;
  el('status').textContent = 'Checking the available languages and voices…';
  if (site && lang.disabled) {
    lang.value = 'ln';
    brain.value = voice.value = native;
    lang.disabled = brain.disabled = false;
    configure();
    requestAccess('GET');
  }
  try {
    const response = await fetch('/live/options', { cache: 'no-store', signal: AbortSignal.timeout(12000) });
    if (!response.ok) throw new Error();
    options = await response.json();
    if (!allowed(localTest)) throw new Error();
    if (site) {
      // Adicionar o modo local sem desfazer a escolha, o diagnóstico ou o aceite em curso.
      updateMenus();
    } else {
      const live = allowed({ lang: 'pt', voice: native, brain: native });
      lang.value = live || allowed({ ...localTest, lang: 'pt' }) ? 'pt' : 'ln';
      brain.value = live ? native : 'rules';
      voice.value = live ? native : 'local';
      lang.disabled = brain.disabled = false;
      configure();
    }
    if (!el('setup').hidden) el('status').textContent = '';
  } catch {
    options = null;
    if (!el('setup').hidden) el('status').textContent = 'Could not reach the voice server.';
    el('retry').hidden = false;
  }
}

const check = el('check'), level = el('check-level'), signal = el('check-signal');
const hasCheck = check && level && signal;
let checking;

async function listDevices() {
  if (!device) return;
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const previous = device.value;
    const microphones = devices.filter(d => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default');
    device.replaceChildren(new Option('System default', ''),
      ...microphones.map((d, i) => new Option(d.label || `Microphone ${i + 1}`, d.deviceId)));
    if (previous && microphones.some(d => d.deviceId === previous)) device.value = previous;
    else if (previous) configure();
  } catch {
    // A lista pode estar bloqueada. O padrão ainda pode funcionar após o clique.
  }
}

function release(stream) {
  for (const track of stream.getTracks()) {
    track.onended = null;
    track.stop();
  }
}

function stopCheck(message = 'Local test, nothing is sent.') {
  if (!hasCheck) return;
  const test = checking;
  checking = null;
  if (test) {
    clearTimeout(test.timeout);
    clearInterval(test.interval);
    if (test.stream) release(test.stream);
    test.source?.disconnect();
    test.audio?.close();
  }
  level.value = 0;
  level.hidden = true;
  check.textContent = 'Check signal';
  signal.textContent = message;
}

async function checkInput() {
  if (checking) return stopCheck('Test ended. Mic off.');
  cloud.checked = false;
  authorize();
  const test = checking = {};
  check.textContent = 'Stop test';
  signal.textContent = 'Waiting for permission…';
  test.timeout = setTimeout(() => stopCheck('Tempo esgotado. Tente novamente.'), 30000);
  try {
    const audio = { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true };
    if (device?.value) audio.deviceId = { exact: device.value };
    const stream = await navigator.mediaDevices.getUserMedia({ audio });
    // O pedido de permissão não é cancelável. Pode haver outro teste ou conversa em curso.
    if (checking !== test) return release(stream);
    test.stream = stream;
    stream.getAudioTracks()[0].onended = () => stopCheck('Microphone disconnected.');
    listDevices();
    test.audio = new AudioContext();
    await test.audio.resume();
    if (checking !== test) return;
    const analyser = test.audio.createAnalyser();
    test.source = test.audio.createMediaStreamSource(stream);
    test.source.connect(analyser); // Sem saída de áudio ou conexão ao servidor.
    const samples = new Float32Array(analyser.fftSize);
    level.hidden = false;
    test.interval = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      let power = 0;
      for (const sample of samples) power += sample * sample;
      const rms = Math.sqrt(power / samples.length);
      level.value = Math.max(0, Math.min(1, (80 + 20 * Math.log10(rms)) / 70));
      const text = rms < .0001 ? 'No signal' : rms < .005 ? 'Low signal' : 'Signal OK';
      if (signal.textContent !== text) signal.textContent = text;
    }, 80);
    clearTimeout(test.timeout);
    test.timeout = setTimeout(() => stopCheck('Test ended. Mic off.'), 15000);
  } catch {
    if (checking === test) stopCheck('Check the microphone and the permission.');
  }
}

// O HTML em cache pode ainda não ter os controles de diagnóstico.
if (hasCheck) {
  check.onclick = checkInput;
  for (const id of ['start', 'auto']) el(id).addEventListener('click', () => stopCheck(), true);
  window.addEventListener('pagehide', () => stopCheck());
  window.addEventListener('keydown', event => {
    if (checking && event.key === 'Escape') stopCheck();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopCheck();
  });
} else if (check) check.hidden = true;
if (device) {
  device.onchange = configure;
  navigator.mediaDevices?.addEventListener?.('devicechange', listDevices);
  listDevices();
}
for (const select of [lang, voice, brain]) select.onchange = configure;
if (site) {
  el('unlock-form').onsubmit = event => {
    event.preventDefault();
    requestAccess('POST');
  };
  el('logout').onclick = () => requestAccess('DELETE');
  window.addEventListener('pagehide', () => { el('code').value = ''; });
  window.addEventListener('pageshow', event => { if (event.persisted) requestAccess('GET'); });
}
cloud.onchange = authorize;
el('retry').onclick = loadOptions;
