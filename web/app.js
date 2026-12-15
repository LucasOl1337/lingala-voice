'use strict';

const el = id => document.getElementById(id);
const app = el('app');
const stages = {
  consent: ['Participação', 'O teste sobre vacinas é voluntário. Você pode pular perguntas ou sair a qualquer momento. Aceita participar?'],
  age: ['Idade', 'Você já completou 18 anos?'],
  perception: ['Vacinas', 'O que vem à sua cabeça quando ouve a palavra “vacinas”?'],
  probe: ['Sua opinião', 'Se quiser, conte um pouco mais sobre a sua resposta.'],
  information: ['Fontes de informação', 'Em quem você confia para se informar sobre vacinas? Por quê?'],
  closing: ['Última pergunta', 'Antes de terminar, quer acrescentar alguma coisa?'],
  done: ['Fim da conversa', 'Obrigado pelo seu tempo. Até mais!'],
};
const endings = {
  declined: 'Participação recusada.', withdrawn: 'Você pediu para parar.',
  ineligible: 'Este teste é só para quem já completou 18 anos.',
  unconfirmed: 'Não foi possível confirmar a participação.',
  incomplete: 'Não foi possível concluir a entrevista.',
};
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
let voiceVersion = 0;

function show(state, message = '') {
  app.dataset.state = state;
  el('bar').hidden = el('dock').hidden = state === 'idle';
  el('turn').hidden = !app.dataset.stage;
  for (const node of document.querySelectorAll('[data-states]')) {
    node.hidden = !node.dataset.states.split(' ').includes(state);
  }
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

function play() {
  stopPlayback();
  if (!audio || !wav) return;
  const node = audio.createBufferSource();
  source = node;
  node.buffer = wav;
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
  audio = wav = sentBy = pendingAudio = null;
  delete app.dataset.stage;
  delete app.dataset.status;
  for (const id of ['prompt', 'hint', 'stage', 'heard', 'answer-label', 'themes']) el(id).textContent = '';
  show('idle');
}

function fail(message = 'A conexão foi interrompida. Confira a internet e tente de novo.') {
  reset();
  el('stage').textContent = 'Conversa interrompida';
  show('error', message);
}

function displayTurn({ stage, status, prompt, heard, themes, audio: encoded }) {
  const done = stage === 'done';
  const stopped = done && status !== 'completed';
  const previous = app.dataset.stage;
  const repeat = stage === previous;
  const [title, hint] = stages[stage];
  app.dataset.stage = stage;
  app.dataset.status = status;
  el('stage').textContent = title;
  el('prompt').textContent = prompt;
  el('hint').textContent = stopped ? `${endings[status] || 'Conversa encerrada.'} Respostas descartadas.` : hint;
  el('answer').hidden = !sentBy || stopped;
  const label = sentBy === 'example' ? 'Exemplo transcrito' : 'Sua resposta transcrita';
  el('answer-label').textContent = previous ? `${label} · ${stages[previous][0]}` : '';
  el('heard').textContent = sentBy && !stopped ? heard || 'Nenhuma fala reconhecida.' : '';
  el('themes').hidden = !done || stopped || !themes?.length;
  if (!el('themes').hidden) {
    el('themes').textContent = 'Temas mencionados: ' + themes.map(t => topics[t] || t).join(', ') + '.';
  }
  const tip = {
    consent: 'Grave até 20 s ou use o exemplo: “Aceito participar”.',
    age: 'Grave até 20 s ou use o exemplo: “Tenho 20 anos”.',
  }[stage] || 'Fale em lingala por até 20 s ou use um exemplo.';
  show(done ? 'done' : 'ready', done ? '' : repeat ? 'Vamos repetir. Responda de novo ou use um exemplo.' : tip);
  el('turn').scrollTop = 0;
  el('replay').disabled = true;
  if (audio) loadVoice(encoded);
  else el('status').textContent = 'Este navegador não suporta áudio. Acompanhe pelo texto.';
}

function waitForTurn() {
  waitTimer = setTimeout(() => fail(errors.timeout), 90000);
}

function start() {
  reset();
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
  sentBy = typeof payload === 'string' ? 'example' : 'mic';
  show('waiting', sentBy === 'example' ? 'Transcrevendo o exemplo…' : 'Transcrevendo sua resposta…');
  if (socket?.readyState !== WebSocket.OPEN) return fail();
  socket.send(payload);
  waitForTurn();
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
  if (app.dataset.state !== 'ready') return;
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

el('start').onclick = el('restart').onclick = start;
el('end').onclick = reset;
el('stop').onclick = stopPlayback;
el('replay').onclick = () => {
  audio.resume().catch(() => {});
  play();
};
el('record').onclick = record;
el('example').onclick = () => {
  if (app.dataset.state === 'ready') send(JSON.stringify({ action: 'example' }));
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
