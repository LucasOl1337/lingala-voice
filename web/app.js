'use strict';

const el = id => document.getElementById(id);
const app = el('app');
const stages = {
  consent: ['Participação', 'O teste sobre vacinas é voluntário. Você pode pular perguntas ou sair a qualquer momento. Aceita participar?'],
  age: ['Idade', 'Você já completou 18 anos?'],
  perception: ['Vacinas', 'O que vem à sua cabeça quando ouve a palavra “vacinas”?'],
  probe: ['Sua opinião', 'O que fez você pensar assim?'],
  information: ['Fontes de informação', 'Em quem você confia para se informar sobre vacinas? Por quê?'],
  closing: ['Última pergunta', 'Antes de terminar, quer acrescentar alguma coisa?'],
  done: ['Fim da conversa', 'Obrigado pelo seu tempo. Até mais!'],
};
const endings = {
  declined: 'Participação recusada.', withdrawn: 'Pedido para parar atendido.',
  ineligible: 'Este teste é só para quem já completou 18 anos.',
  unconfirmed: 'Não foi possível confirmar a participação.',
  incomplete: 'Não foi possível concluir a entrevista.',
};
// Os rótulos descrevem os exemplos gravados, não a transcrição do servidor.
const lines = {
  yes: 'Aceito participar', no: 'Não aceito',
  adult: 'Tenho 20 anos', minor: 'Tenho 17 anos',
  pain: 'Tenho medo da dor', trust: 'Confio no médico do posto de saúde',
  stop: 'Quero parar', story: 'Meu irmão sentiu dor no braço',
  clinic: 'Fui ao hospital tomar a vacina', more: 'Quero saber mais',
};
const options = {
  consent: { yes: 'age', no: 'declined' },
  age: { adult: 'perception', minor: 'ineligible' },
  perception: { pain: 'pain', trust: 'trust', stop: 'withdrawn' },
  probe: { story: 'information', clinic: 'information', stop: 'withdrawn' },
  information: { trust: 'closing', stop: 'withdrawn' },
  closing: { more: 'completed', stop: 'withdrawn' },
};
const reactions = {
  age: ['perguntar a idade', 'perguntou a idade'],
  perception: ['perguntar sobre vacinas', 'perguntou sobre vacinas'],
  pain: ['perguntar sobre dor', 'perguntou sobre dor'],
  trust: ['perguntar sobre confiança', 'perguntou sobre confiança'],
  information: ['perguntar sobre fontes de informação', 'perguntou sobre fontes de informação'],
  closing: ['pedir um comentário final', 'pediu um comentário final'],
  completed: ['concluir a entrevista', 'concluiu a entrevista'],
  declined: ['encerrar por recusa', 'encerrou por recusa'],
  ineligible: ['encerrar por idade inferior a 18 anos', 'encerrou por idade inferior a 18 anos'],
  withdrawn: ['encerrar a pedido do participante', 'encerrou a pedido do participante'],
};

// Identificar a pergunta enviada pelo servidor, mesmo se não for a esperada.
const probes = [
  ['Olobeli pasi.', 'Você falou em dor. O que fez você pensar nisso?', 'pain'],
  ['kotyela moto motema', 'Para você, o que significa confiar em alguém?', 'trust'],
  ['olobela kobanga', 'O que fez você falar em medo?', 'perguntou sobre medo'],
  ['Olobeli ntalo.', 'Você falou do preço. Como é aí onde você mora?', 'perguntou sobre preço'],
  ['Olobeli kobatela.', 'Você falou de proteção. O que pensa sobre isso?', 'perguntou sobre proteção'],
  ['makambo oyo ekoki koya', 'O que ouviu sobre o que pode acontecer após a vacina?', 'perguntou sobre efeitos da vacina'],
  ['Olobeli minganga.', 'Você falou de médicos. O que ouve deles?', 'perguntou sobre médicos'],
  ['Olingi koyeba nini', 'O que gostaria de saber sobre vacinas?', 'perguntou o que gostaria de saber'],
  ['Nini etindi yo okanisa bongo?', stages.probe[1], 'pediu mais detalhes sem citar um tema'],
];

function interpret(stage, status, prompt, repeat) {
  let hint = stages[stage][1];
  let result = stage === 'done' ? status : stage;
  if (stage === 'probe') {
    const probe = probes.find(([text]) => prompt.includes(text));
    hint = probe?.[1] || 'Não há versão em português desta pergunta.';
    result = probe?.[2] || 'fez uma pergunta não identificada';
  } else if (stage === 'done' && status !== 'completed') {
    hint = `${endings[status] || 'Conversa encerrada.'} Respostas descartadas.`;
    if (!reactions[status]) result = 'encerrou sem concluir a entrevista';
  }
  if (repeat) {
    if (prompt.startsWith('Limbisa,')) hint = `Não entendi bem. ${hint}`;
    if (prompt.startsWith('Nazali awa')) hint = `Não posso dar conselhos médicos. ${hint}`;
    result = 'repetiu a pergunta';
  }
  return { hint, observed: reactions[result]?.[1] || result };
}
const topics = {
  pain: 'dor', fear: 'medo', trust: 'confiança', cost: 'custo', protection: 'proteção',
  'side effects': 'efeitos colaterais', 'health workers': 'profissionais de saúde',
};
const errors = {
  busy: 'O servidor está ocupado. Tente de novo em instantes.',
  timeout: 'A conversa expirou. Inicie uma nova conversa.',
  invalid: 'Não foi possível ler a resposta. Tente de novo.',
  internal: 'O servidor não conseguiu processar a conversa. Tente de novo.',
};

let socket, audio, source, wav, capture, pendingAudio, sentBy, waitTimer;
let guided = false;
let choice;
let voiceVersion = 0;

function show(state, message = '') {
  app.dataset.state = state;
  el('bar').hidden = el('dock').hidden = state === 'idle';
  el('turn').hidden = !app.dataset.stage;
  for (const node of document.querySelectorAll('[data-states]')) {
    node.hidden = !node.dataset.states.split(' ').includes(state);
  }
  el('options').hidden = !guided || state !== 'ready';
  if (guided) el('record').hidden = el('example').hidden = true;
  el('status').textContent = message;
}

function stopPlayback() {
  if (source) {
    source.onended = null;
    source.stop();
    source.disconnect();
    source = null;
  }
  el('stop').hidden = true;
}

function play(buffer = wav) {
  stopPlayback();
  if (!audio || !buffer) return;
  const node = audio.createBufferSource();
  source = node;
  node.buffer = buffer;
  node.connect(audio.destination);
  node.onended = () => {
    if (source === node) stopPlayback();
  };
  node.start();
  el('stop').hidden = false;
}

async function loadVoice(encoded) {
  const context = audio;
  const version = ++voiceVersion;
  try {
    const bytes = Uint8Array.from(atob(encoded), ch => ch.charCodeAt(0));
    const buffer = await context.decodeAudioData(bytes.buffer);
    if (context !== audio || version !== voiceVersion) return;
    wav = buffer;
    el('replay').disabled = false;
    if (!['ready', 'done'].includes(app.dataset.state) || document.hidden) return;
    if (audio.state === 'running') play();
    else el('status').textContent = 'Toque em “Ouvir de novo” para ativar o som.';
  } catch {
    if (context === audio && version === voiceVersion && !capture) {
      el('status').textContent = 'Áudio indisponível. Acompanhe pelo texto.';
    }
  }
}

function stopCapture() {
  if (!capture) return;
  clearInterval(capture.clock);
  clearTimeout(capture.deadline);
  capture.stream?.getTracks().forEach(track => track.stop());
  capture.mic?.disconnect();
  if (capture.node) {
    capture.node.port.close();
    capture.node.disconnect();
  }
  capture = null;
}

function reset() {
  clearTimeout(waitTimer);
  stopCapture();
  stopPlayback();
  if (socket) {
    socket.onmessage = socket.onclose = socket.onerror = null;
    socket.close();
    socket = null;
  }
  audio?.close();
  audio = wav = sentBy = pendingAudio = choice = null;
  guided = false;
  delete app.dataset.mode;
  delete app.dataset.stage;
  delete app.dataset.status;
  el('choices').replaceChildren();
  el('comparison').hidden = el('original').hidden = el('listen').hidden = true;
  el('original').open = false;
  for (const id of ['prompt', 'hint', 'stage', 'heard', 'answer-label', 'themes', 'chosen', 'expected', 'observed']) {
    el(id).textContent = '';
  }
  show('idle');
}

function fail(message = 'A conexão foi interrompida. Confira a internet e tente de novo.') {
  const retryGuided = guided;
  reset();
  guided = retryGuided;
  el('stage').textContent = 'Conversa interrompida';
  show('error', message);
}

function guide(stage, observed) {
  el('original').open = false;
  el('original').querySelector('summary').textContent = choice ? 'Ver original e transcrição' : 'Ver original em lingala';
  el('comparison').hidden = !choice;
  if (choice) {
    el('chosen').textContent = `“${lines[choice.id]}”`;
    el('expected').textContent = choice.expected + '.';
    el('observed').textContent = observed + '.';
    el('listen').hidden = !audio;
  }
  el('choices').replaceChildren();
  for (const id of Object.keys(options[stage] || {})) {
    const button = document.createElement('button');
    button.dataset.choice = id;
    button.textContent = lines[id];
    button.onclick = () => choose(id);
    el('choices').append(button);
  }
}

function displayTurn({ stage, status, prompt, heard, themes, audio: encoded }) {
  const done = stage === 'done';
  const stopped = done && status !== 'completed';
  const previous = app.dataset.stage;
  const repeat = stage === previous;
  const { hint, observed } = interpret(stage, status, prompt, repeat);
  app.dataset.stage = stage;
  app.dataset.status = status;
  el('stage').textContent = stages[stage][0];
  el('speaker').textContent = guided ? 'Entrevistador · Em português' : 'Entrevistador · Lingala';
  el('prompt').textContent = prompt;
  el('hint').textContent = hint;
  el('answer').hidden = !sentBy || (stopped && !guided);
  const label = sentBy === 'mic' ? 'Sua resposta transcrita' : 'Exemplo transcrito';
  el('answer-label').textContent = previous ? `${label} · ${stages[previous][0]}` : '';
  el('heard').textContent = el('answer').hidden ? '' : heard || 'Nenhuma fala reconhecida.';
  el('themes').hidden = !done || stopped || !themes?.length;
  if (!el('themes').hidden) {
    el('themes').textContent = 'Temas mencionados: ' + themes.map(t => topics[t] || t).join(', ') + '.';
  }
  const tip = {
    consent: 'Grave até 20 s ou use o exemplo: “Aceito participar”.',
    age: 'Grave até 20 s ou use o exemplo: “Tenho 20 anos”.',
  }[stage] || 'Fale em lingala por até 20 s ou use um exemplo.';
  if (guided) guide(stage, observed);
  let message = '';
  if (done && guided) message = 'Na próxima conversa, compare as perguntas sobre dor e confiança.';
  if (!done && !guided) message = repeat ? 'Vamos repetir. Responda de novo ou use um exemplo.' : tip;
  show(done ? 'done' : 'ready', message);
  el('turn').scrollTop = 0;
  el('replay').disabled = true;
  if (audio) loadVoice(encoded);
  else el('status').textContent = 'Este navegador não suporta áudio. Acompanhe pelo texto.';
}

function waitForTurn() {
  waitTimer = setTimeout(() => fail(errors.timeout), 90000);
}

function start(useGuide) {
  reset();
  guided = useGuide;
  app.dataset.mode = guided ? 'guided' : 'voice';
  el('original').hidden = !guided;
  if (guided) {
    el('listen').before(el('prompt'), el('answer'));
  } else {
    el('hint').before(el('prompt'));
    el('question').after(el('answer'));
  }
  // Liberar o áudio no gesto inicial, antes de esperar o servidor ou pedir microfone.
  try {
    audio = new AudioContext();
    audio.resume().catch(() => {});
  } catch {
    audio = null;
  }
  el('stage').textContent = 'Entrevista em lingala';
  show('connecting', 'Preparando a primeira pergunta…');
  try {
    const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
    socket = new WebSocket(`${protocol}://${location.host}/ws`);
    waitForTurn();
    socket.onmessage = ({ data }) => {
      clearTimeout(waitTimer);
      try {
        const turn = JSON.parse(data);
        if (turn.error) return fail(errors[turn.error]);
        displayTurn(turn);
      } catch {
        fail(errors.invalid);
      }
    };
    socket.onerror = socket.onclose = () => {
      if (app.dataset.state !== 'done') fail();
    };
  } catch {
    fail();
  }
}

function send(payload) {
  voiceVersion++;
  stopPlayback();
  wav = pendingAudio = null;
  sentBy = guided ? 'choice' : typeof payload === 'string' ? 'example' : 'mic';
  show('waiting', sentBy === 'mic' ? 'Transcrevendo sua resposta…' : 'Transcrevendo o exemplo…');
  if (socket?.readyState !== WebSocket.OPEN) return fail();
  socket.send(payload);
  waitForTurn();
}

// Os dez WAVs locais têm cabeçalho PCM canônico. Validá-lo antes de extrair
// as amostras originais, sem passar pela frequência do dispositivo.
function clipPCM(bytes) {
  const view = new DataView(bytes);
  const tag = offset => String.fromCharCode(...new Uint8Array(bytes, offset, 4));
  if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE' || tag(12) !== 'fmt ' || view.getUint32(16, true) !== 16 ||
      view.getUint16(20, true) !== 1 || view.getUint16(22, true) !== 1 || view.getUint32(24, true) !== 16000 ||
      view.getUint16(34, true) !== 16 || tag(36) !== 'data' || view.getUint32(40, true) !== bytes.byteLength - 44 ||
      bytes.byteLength <= 44 || bytes.byteLength % 2) throw new Error('WAV inválido');
  return bytes.slice(44);
}

async function choose(id) {
  const target = options[app.dataset.stage]?.[id];
  if (!guided || !target || app.dataset.state !== 'ready') return;
  const session = socket;
  stopPlayback();
  el('original').open = false;
  show('waiting', `Preparando a fala “${lines[id]}”…`);
  try {
    const response = await fetch(`clips/${id}.wav`);
    if (!response.ok) throw new Error();
    const pcm = clipPCM(await response.arrayBuffer());
    if (session !== socket) return;
    choice = { id, pcm, expected: reactions[target][0] };
    send(pcm);
  } catch {
    if (session === socket) show('ready', 'Não foi possível carregar a fala. Tente novamente.');
  }
}

// O dispositivo pode operar, por exemplo, a 44,1 ou 48 kHz. Reamostrar antes
// de quantizar, sem MediaRecorder, cabeçalho de arquivo ou compressão.
async function pcm16(samples, sampleRate) {
  const count = Math.round(samples.length * 16000 / sampleRate);
  const offline = new OfflineAudioContext(1, count, 16000);
  const input = offline.createBuffer(1, samples.length, sampleRate);
  input.copyToChannel(samples, 0);
  const node = offline.createBufferSource();
  node.buffer = input;
  node.connect(offline.destination);
  node.start();
  const data = (await offline.startRendering()).getChannelData(0);
  const result = new DataView(new ArrayBuffer(count * 2));
  for (let i = 0; i < count; i++) {
    const sample = Math.max(-1, Math.min(1, data[i]));
    result.setInt16(2 * i, Math.round(sample * (sample < 0 ? 32768 : 32767)), true);
  }
  return result.buffer;
}

function discard(message = 'Resposta descartada. Você pode gravar de novo ou usar um exemplo.') {
  stopCapture();
  pendingAudio = null;
  show('ready', message);
}

async function finishRecording(current, { samples, full }) {
  if (current !== capture) return;
  const rate = audio.sampleRate;
  const session = socket;
  stopCapture();
  if (!samples.length) return discard('Não recebemos áudio. Tente de novo ou use um exemplo.');
  show('waiting', 'Preparando áudio…');
  try {
    const payload = await pcm16(samples, rate);
    if (session !== socket) return;
    if (full) {
      pendingAudio = payload;
      show('limit', 'Limite de 20 s. A resposta pode estar cortada. Quer enviar esse trecho?');
    } else {
      send(payload);
    }
  } catch {
    if (session === socket) discard('Falha ao preparar o áudio. Tente de novo ou use um exemplo.');
  }
}

async function record() {
  if (guided || app.dataset.state !== 'ready') return;
  stopPlayback();
  if (!audio?.audioWorklet || !navigator.mediaDevices?.getUserMedia) {
    return discard('Microfone indisponível neste navegador. Use um exemplo.');
  }
  const current = {};
  capture = current;
  show('requesting', 'Aguardando o microfone…');
  try {
    audio.resume().catch(() => {});
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    if (current !== capture) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    current.stream = stream;
    const interrupted = () => {
      if (current === capture) discard('Gravação interrompida. Grave de novo ou use um exemplo.');
    };
    stream.getAudioTracks()[0].onended = interrupted;
    current.deadline = setTimeout(interrupted, 10000);
    await Promise.all([audio.resume(), audio.audioWorklet.addModule('capture.js')]);
    if (current !== capture) return;
    current.mic = audio.createMediaStreamSource(stream);
    current.node = new AudioWorkletNode(audio, 'capture', { channelCount: 1, channelCountMode: 'explicit' });
    current.node.onprocessorerror = interrupted;
    current.node.port.onmessage = event => finishRecording(current, event.data);
    current.mic.connect(current.node).connect(audio.destination);
    clearTimeout(current.deadline);
    current.deadline = setTimeout(interrupted, 21000);
    const startTime = audio.currentTime;
    show('recording', 'Gravando · 0 / 20 s');
    current.clock = setInterval(() => {
      const seconds = Math.min(20, Math.floor(audio.currentTime - startTime));
      el('status').textContent = `Gravando · ${seconds} / 20 s`;
    }, 250);
  } catch (error) {
    if (current !== capture) return;
    discard(error.name === 'NotAllowedError'
      ? 'Permissão negada. Libere o microfone no navegador e tente de novo ou use um exemplo.'
      : 'Não foi possível abrir o microfone. Tente de novo ou use um exemplo.');
  }
}

el('guided').onclick = () => start(true);
el('start').onclick = () => start(false);
el('restart').onclick = () => start(guided);
el('end').onclick = reset;
el('stop').onclick = stopPlayback;
el('replay').onclick = () => {
  audio.resume().catch(() => {});
  play();
};
el('listen').onclick = () => {
  if (!audio || !choice || !['ready', 'done'].includes(app.dataset.state)) return;
  const samples = new DataView(choice.pcm);
  const buffer = audio.createBuffer(1, samples.byteLength / 2, 16000);
  const channel = buffer.getChannelData(0);
  for (let i = 0; i < channel.length; i++) channel[i] = samples.getInt16(i * 2, true) / 32768;
  audio.resume().catch(() => {});
  play(buffer);
};
el('record').onclick = record;
el('example').onclick = () => {
  if (!guided && app.dataset.state === 'ready') send(JSON.stringify({ action: 'example' }));
};
el('send').onclick = () => capture?.node.port.postMessage('stop');
el('confirm').onclick = () => {
  if (pendingAudio) send(pendingAudio);
};
el('discard').onclick = () => discard();
window.addEventListener('pagehide', reset);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stopPlayback();
    if (capture) discard('Gravação cancelada ao sair da tela. Tente de novo.');
  }
});
