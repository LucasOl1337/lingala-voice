const el = id => document.getElementById(id);
const lang = el('lang'), voice = el('voice'), brain = el('brain'), cloud = el('cloud');
const device = el('device');
const privateHost = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
const localTest = { lang: 'ln', voice: 'local', brain: 'rules', cloud: false };
const native = 'gemini-live';
const languages = { ln: 'Lingala', pt: 'Português', en: 'Inglês' };
const names = { local: 'local', elevenlabs: 'ElevenLabs', gemini: 'Gemini', grok: 'Grok' };
let options, brainChosen;

export function describe({ lang, voice, brain, cloud, stream }, auto) {
  if (auto) return 'Lingala · Entrevista local com regras · Voz sintética, sem microfone';
  const kind = brain === 'rules' ? 'Entrevista com regras' : `Conversa livre com ${names[brain]}`;
  const providers = brain === native ? 'Gemini Live · Voz e conversa livre' : `Voz ${names[voice]} · ${kind}`;
  const mode = stream ? 'Áudio contínuo na nuvem' : cloud ? 'Nuvem autorizada' : 'Sem nuvem';
  return `${languages[lang]} · ${providers} · ${mode}`;
}

function allowed({ lang, voice, brain }) {
  if (!options?.languages.includes(lang) || !options.voices.includes(voice) || !options.brains.includes(brain)) return false;
  if ((voice !== 'local' || brain !== 'rules') && (!privateHost || lang === 'ln')) return false;
  if (voice === 'local' && !(options.localLanguages ?? options.languages).includes(lang)) return false;
  return (voice === native) === (brain === native);
}

function selected() {
  const config = { lang: lang.value, voice: voice.value, brain: brain.value,
    cloud: voice.value !== 'local' || brain.value !== 'rules' };
  // Servidores anteriores só aceitam os quatro campos originais.
  if (privateHost && Array.isArray(options?.streams) && options.streams.includes(config.voice) &&
      ((config.voice === native && config.brain === native) ||
       (config.voice === 'elevenlabs' && config.brain === 'gemini'))) config.stream = true;
  return config;
}

export function selection(auto) {
  if (auto) return allowed(localTest) ? localTest : null;
  const config = selected();
  return allowed(config) && (!config.cloud || cloud.checked) ? config : null;
}

function limit(select, available) {
  for (const option of select.options) option.disabled = !available(option.value);
  if (select.selectedOptions[0]?.disabled) select.value = [...select.options].find(o => !o.disabled)?.value ?? '';
}

function authorize() {
  el('start').disabled = !selection(false);
}

export function configure(event) {
  stopCheck();
  cloud.checked = false;
  if (!options) return;
  const voices = [...voice.options].map(o => o.value);
  const brains = [...brain.options].map(o => o.value);
  const supports = (lang, brain) => voices.some(voice => allowed({ lang, voice, brain }));
  limit(lang, value => brains.some(b => supports(value, b)));
  const pair = (v, b) => allowed({ lang: lang.value, voice: v, brain: b });
  // A voz é um atalho, exceto se a pessoa acabou de escolher a conversa primeiro.
  if (event?.target === voice && !(brainChosen && pair(voice.value, brain.value))) {
    const preferred = { local: 'rules', elevenlabs: 'gemini', [native]: native }[voice.value];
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
  const locked = [];
  if (!privateHost || (options.voices.length === 1 && options.brains.length === 1))
    locked.push('Nuvem desativada aqui. Para comparar IAs, abra o atalho Lingala Voice no PC.');
  else if (lang.value === 'ln') locked.push('Lingala usa só voz local e entrevista com regras.');
  else if (!pair('local', 'rules')) locked.push('Sem voz local neste idioma.');
  el('availability').textContent = locked.join(' ');
  const config = selected();
  const purpose = config.brain === 'rules' ? 'Entrevista sobre vacinas.' : 'Conversa livre.';
  el('purpose').textContent = config.stream ? 'Conversa livre. Você fala primeiro.' : `${purpose} Até 20 s por fala.`;
  let privacy = 'O servidor do aplicativo processa o áudio em memória, sem enviar a terceiros.';
  if (config.stream) {
    const recipient = config.voice === native ? 'O Google (Gemini Live)' : 'A ElevenLabs';
    privacy = `${recipient} recebe áudio contínuo, inclusive nas pausas, até você encerrar.`;
    if (config.voice === 'elevenlabs') privacy += ' O Google (Gemini) e a ElevenLabs recebem texto.';
  } else if (config.brain === native) {
    privacy = 'O Google recebe o áudio de cada fala para o Gemini Live. Você fala primeiro.';
  } else if (config.cloud) {
    const external = [];
    if (config.voice === 'elevenlabs') external.push('A ElevenLabs recebe áudio e texto.');
    if (config.brain !== 'rules') external.push(`${names[config.brain]} recebe o texto da conversa.`);
    privacy = external.join(' ');
  }
  el('privacy').textContent = privacy;
  el('authorization').hidden = !config.cloud;
  el('auto').disabled = !selection(true);
  authorize();
}

export async function loadOptions() {
  el('retry').hidden = true;
  el('status').textContent = 'Consultando os idiomas e as vozes disponíveis…';
  try {
    const response = await fetch('/live/options', { cache: 'no-store', signal: AbortSignal.timeout(12000) });
    if (!response.ok) throw new Error();
    options = await response.json();
    if (!allowed(localTest)) throw new Error();
    const live = allowed({ lang: 'pt', voice: native, brain: native });
    lang.value = live || allowed({ ...localTest, lang: 'pt' }) ? 'pt' : 'ln';
    brain.value = live ? native : 'rules';
    voice.value = live ? native : 'local';
    lang.disabled = brain.disabled = false;
    configure();
    el('status').textContent = '';
  } catch {
    options = null;
    el('status').textContent = 'Não foi possível consultar o servidor de voz.';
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
    device.replaceChildren(new Option('Padrão do sistema', ''),
      ...microphones.map((d, i) => new Option(d.label || `Microfone ${i + 1}`, d.deviceId)));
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

function stopCheck(message = 'Teste local, sem envio.') {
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
  check.textContent = 'Conferir sinal';
  signal.textContent = message;
}

async function checkInput() {
  if (checking) return stopCheck('Teste encerrado. Mic desligado.');
  cloud.checked = false;
  authorize();
  const test = checking = {};
  check.textContent = 'Parar teste';
  signal.textContent = 'Aguardando permissão…';
  test.timeout = setTimeout(() => stopCheck('Tempo esgotado. Tente novamente.'), 30000);
  try {
    const audio = { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true };
    if (device?.value) audio.deviceId = { exact: device.value };
    const stream = await navigator.mediaDevices.getUserMedia({ audio });
    // O pedido de permissão não é cancelável. Pode haver outro teste ou conversa em curso.
    if (checking !== test) return release(stream);
    test.stream = stream;
    stream.getAudioTracks()[0].onended = () => stopCheck('Microfone desconectado.');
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
      const text = rms < .0001 ? 'Sem sinal' : rms < .005 ? 'Sinal baixo' : 'Com sinal';
      if (signal.textContent !== text) signal.textContent = text;
    }, 80);
    clearTimeout(test.timeout);
    test.timeout = setTimeout(() => stopCheck('Teste encerrado. Mic desligado.'), 15000);
  } catch {
    if (checking === test) stopCheck('Confira o microfone e a permissão.');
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
cloud.onchange = authorize;
el('retry').onclick = loadOptions;
