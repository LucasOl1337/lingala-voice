const el = id => document.getElementById(id);
const lang = el('lang'), voice = el('voice'), brain = el('brain'), cloud = el('cloud');
const privateHost = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
const localTest = { lang: 'ln', voice: 'local', brain: 'rules', cloud: false };
const native = 'gemini-live';
const languages = { ln: 'Lingala', pt: 'Português', en: 'Inglês' };
const names = { local: 'local', elevenlabs: 'ElevenLabs', gemini: 'Gemini', grok: 'Grok' };
let options;

export function describe({ lang, voice, brain, cloud }, auto) {
  if (auto) return 'Lingala · Entrevista local com regras · Voz sintética, sem microfone';
  const kind = brain === 'rules' ? 'Entrevista com regras' : `Conversa livre com ${names[brain]}`;
  const providers = brain === native ? 'Gemini Live · Voz e conversa livre' : `Voz ${names[voice]} · ${kind}`;
  return `${languages[lang]} · ${providers} · ${cloud ? 'Nuvem autorizada' : 'Sem nuvem'}`;
}

function allowed({ lang, voice, brain }) {
  if (!options?.languages.includes(lang) || !options.voices.includes(voice) || !options.brains.includes(brain)) return false;
  if ((voice !== 'local' || brain !== 'rules') && (!privateHost || lang === 'ln')) return false;
  if (voice === 'local' && !(options.localLanguages ?? options.languages).includes(lang)) return false;
  return (voice === native) === (brain === native);
}

export function selection(auto) {
  if (auto) return allowed(localTest) ? localTest : null;
  const config = { lang: lang.value, voice: voice.value, brain: brain.value,
    cloud: voice.value !== 'local' || brain.value !== 'rules' };
  if (!allowed(config) || (config.cloud && !cloud.checked)) return null;
  return config;
}

function limit(select, available) {
  for (const option of select.options) option.disabled = !available(option.value);
  if (select.selectedOptions[0]?.disabled) select.value = [...select.options].find(o => !o.disabled)?.value ?? '';
}

function authorize() {
  el('start').disabled = !selection(false);
}

export function configure() {
  cloud.checked = false;
  if (!options) return;
  const voices = [...voice.options].map(o => o.value);
  const brains = [...brain.options].map(o => o.value);
  const supports = (lang, brain) => voices.some(voice => allowed({ lang, voice, brain }));
  limit(lang, value => brains.some(b => supports(value, b)));
  limit(brain, value => supports(lang.value, value));
  limit(voice, value => allowed({ lang: lang.value, voice: value, brain: brain.value }));
  voice.disabled = brain.value === native;
  const locked = [];
  if (lang.value === 'ln') locked.push('Lingala usa só voz local e entrevista com regras.');
  if (!privateHost || (options.voices.length === 1 && options.brains.length === 1)) {
    locked.push('Nuvem desativada aqui. Para comparar IAs, abra o atalho Lingala Voice no PC.');
  } else if (lang.value !== 'ln') {
    const missing = ['elevenlabs', 'gemini', 'grok'].filter(id => ![...options.voices, ...options.brains].includes(id));
    if (missing.length) locked.push(`Sem acesso nesta bancada: ${missing.map(id => names[id]).join(', ')}.`);
    if (!options.brains.includes(native)) locked.push('Gemini Live não habilitado.');
    else locked.push('Gemini Live usa voz própria.');
    if (!allowed({ lang: lang.value, voice: 'local', brain: 'rules' })) locked.push('Sem voz local neste idioma.');
  }
  el('availability').textContent = locked.join(' ');
  el('purpose').textContent = brain.value === 'rules'
    ? 'Entrevista sobre vacinas. Cada fala pode durar até 20 s.'
    : 'Conversa livre de teste, sem entrevista. Use até 20 s por fala.';
  const external = [];
  if (voice.value === 'elevenlabs') external.push('A ElevenLabs recebe áudio e texto.');
  if (brain.value === native) external.push('O Google recebe áudio para o Gemini Live. Você fala primeiro.');
  else if (brain.value !== 'rules') external.push(`${names[brain.value]} recebe o texto da conversa.`);
  el('privacy').textContent = external.join(' ') || 'O servidor processa o áudio em memória, sem enviar a provedores externos.';
  el('authorization').hidden = !external.length;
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
    // Se só houver modelo local para lingala, começar sem propor uso de APIs.
    lang.value = allowed({ ...localTest, lang: 'pt' }) ? 'pt' : 'ln';
    brain.value = 'rules';
    voice.value = 'local';
    lang.disabled = brain.disabled = false;
    configure();
    el('status').textContent = '';
  } catch {
    options = null;
    el('status').textContent = 'Não foi possível consultar o servidor de voz.';
    el('retry').hidden = false;
  }
}

for (const select of [lang, voice, brain]) select.onchange = configure;
cloud.onchange = authorize;
el('retry').onclick = loadOptions;
