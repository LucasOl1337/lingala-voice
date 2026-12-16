import { clipPCM } from './pcm.js';

const el = id => document.getElementById(id);
const app = el('app');
const stages = {
  consent: ['Consent', 'This vaccine survey is voluntary. You can skip questions or leave at any time. Do you agree to take part?'],
  age: ['Age', 'Are you 18 or older?'],
  perception: ['Vaccines', 'What comes to mind when you hear the word “vaccines”?'],
  probe: ['Your view', 'What made you think that?'],
  information: ['Information sources', 'Who do you trust for information about vaccines? Why?'],
  closing: ['Last question', 'Before we finish, is there anything you would like to add?'],
  done: ['End of conversation', 'Thank you for your time. Goodbye!'],
};
const endings = {
  declined: 'Participation declined.', withdrawn: 'Request to stop honored.',
  ineligible: 'This test is only for people aged 18 or older.',
  unconfirmed: 'Participation could not be confirmed.',
  incomplete: 'The interview could not be completed.',
};
// Os rótulos descrevem os exemplos gravados, não a transcrição do servidor.
const lines = {
  yes: 'I agree to take part', no: 'I do not agree',
  adult: 'I am 20', minor: 'I am 17',
  pain: 'I am afraid of the pain', trust: 'I trust the doctor at the health center',
  stop: 'I want to stop', story: 'My brother had a sore arm',
  clinic: 'I went to the hospital to get vaccinated', more: 'I want to know more',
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
  age: ['ask your age', 'asked your age'],
  perception: ['ask about vaccines', 'asked about vaccines'],
  pain: ['ask about pain', 'asked about pain'],
  trust: ['ask about trust', 'asked about trust'],
  information: ['ask about information sources', 'asked about information sources'],
  closing: ['ask for a final comment', 'asked for a final comment'],
  completed: ['complete the interview', 'completed the interview'],
  declined: ['end because you declined', 'ended because you declined'],
  ineligible: ['end because you are under 18', 'ended because you are under 18'],
  withdrawn: ['end at the participant’s request', 'ended at the participant’s request'],
};

// Identificar a pergunta enviada pelo servidor, mesmo se não for a esperada.
const probes = [
  ['Olobeli pasi.', 'You mentioned pain. What made you think of that?', 'pain'],
  ['kotyela moto motema', 'What does trusting someone mean to you?', 'trust'],
  ['olobela kobanga', 'What made you mention fear?', 'asked about fear'],
  ['Olobeli ntalo.', 'You mentioned the price. What is it like where you live?', 'asked about price'],
  ['Olobeli kobatela.', 'You mentioned protection. What do you think about it?', 'asked about protection'],
  ['makambo oyo ekoki koya', 'What have you heard about what can happen after the vaccine?', 'asked about vaccine side effects'],
  ['Olobeli minganga.', 'You mentioned doctors. What do you hear from them?', 'asked about doctors'],
  ['Olingi koyeba nini', 'What would you like to know about vaccines?', 'asked what you would like to know'],
  ['Nini etindi yo okanisa bongo?', stages.probe[1], 'asked for more detail without naming a topic'],
];

function interpret(stage, status, prompt, repeat) {
  let hint = stages[stage][1];
  let result = stage === 'done' ? status : stage;
  if (stage === 'probe') {
    const probe = probes.find(([text]) => prompt.includes(text));
    hint = probe?.[1] || 'There is no English version of this question.';
    result = probe?.[2] || 'asked an unidentified question';
  } else if (stage === 'done' && status !== 'completed') {
    hint = `${endings[status] || 'Conversation ended.'} Answers discarded.`;
    if (!reactions[status]) result = 'ended without completing the interview';
  }
  if (repeat) {
    if (prompt.startsWith('Limbisa,')) hint = `I did not quite understand. ${hint}`;
    if (prompt.startsWith('Nazali awa')) hint = `I cannot give medical advice. ${hint}`;
    result = 'repeated the question';
  }
  return { hint, observed: reactions[result]?.[1] || result };
}
const topics = {
  pain: 'pain', fear: 'fear', trust: 'trust', cost: 'cost', protection: 'protection',
  'side effects': 'side effects', 'health workers': 'health workers',
};
const errors = {
  busy: 'The server is busy. Please try again in a moment.',
  timeout: 'The conversation expired. Please start a new one.',
  invalid: 'Could not read the answer. Please try again.',
  internal: 'The server could not process the conversation. Please try again.',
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
    else el('status').textContent = 'Tap “Play again” to turn on the sound.';
  } catch {
    if (context === audio && version === voiceVersion && !capture) {
      el('status').textContent = 'Audio unavailable. Follow along with the text.';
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

function fail(message = 'The connection was lost. Check your internet and try again.') {
  const retryGuided = guided;
  reset();
  guided = retryGuided;
  el('stage').textContent = 'Conversation interrupted';
  show('error', message);
}

function guide(stage, observed) {
  el('original').open = false;
  el('original').querySelector('summary').textContent = choice ? 'See the original and the transcript' : 'See the Lingala original';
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
  el('speaker').textContent = guided ? 'Interviewer · In English' : 'Interviewer · Lingala';
  el('prompt').textContent = prompt;
  el('hint').textContent = hint;
  el('answer').hidden = !sentBy || (stopped && !guided);
  const label = sentBy === 'mic' ? 'Your transcribed answer' : 'Transcribed example';
  el('answer-label').textContent = previous ? `${label} · ${stages[previous][0]}` : '';
  el('heard').textContent = el('answer').hidden ? '' : heard || 'No speech recognized.';
  el('themes').hidden = !done || stopped || !themes?.length;
  if (!el('themes').hidden) {
    el('themes').textContent = 'Topics mentioned: ' + themes.map(t => topics[t] || t).join(', ') + '.';
  }
  const tip = {
    consent: 'Record up to 20 s or use the example: “I agree to take part”.',
    age: 'Record up to 20 s or use the example: “I am 20”.',
  }[stage] || 'Speak in Lingala for up to 20 s or use an example.';
  if (guided) guide(stage, observed);
  let message = '';
  if (done && guided) message = 'In the next conversation, compare the questions about pain and trust.';
  if (!done && !guided) message = repeat ? 'Let’s repeat. Answer again or use an example.' : tip;
  show(done ? 'done' : 'ready', message);
  el('turn').scrollTop = 0;
  el('replay').disabled = true;
  if (audio) loadVoice(encoded);
  else el('status').textContent = 'This browser does not support audio. Follow along with the text.';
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
  el('stage').textContent = 'Lingala interview';
  show('connecting', 'Preparing the first question…');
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
  show('waiting', sentBy === 'mic' ? 'Transcribing your answer…' : 'Transcribing the example…');
  if (socket?.readyState !== WebSocket.OPEN) return fail();
  socket.send(payload);
  waitForTurn();
}

async function choose(id) {
  const target = options[app.dataset.stage]?.[id];
  if (!guided || !target || app.dataset.state !== 'ready') return;
  const session = socket;
  stopPlayback();
  el('original').open = false;
  show('waiting', `Preparing “${lines[id]}”…`);
  try {
    const response = await fetch(`clips/${id}.wav`);
    if (!response.ok) throw new Error();
    const pcm = clipPCM(await response.arrayBuffer());
    if (session !== socket) return;
    choice = { id, pcm, expected: reactions[target][0] };
    send(pcm);
  } catch {
    if (session === socket) show('ready', 'Could not load the audio. Please try again.');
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

function discard(message = 'Answer discarded. You can record again or use an example.') {
  stopCapture();
  pendingAudio = null;
  show('ready', message);
}

async function finishRecording(current, { samples, full }) {
  if (current !== capture) return;
  const rate = audio.sampleRate;
  const session = socket;
  stopCapture();
  if (!samples.length) return discard('No audio received. Try again or use an example.');
  show('waiting', 'Preparing audio…');
  try {
    const payload = await pcm16(samples, rate);
    if (session !== socket) return;
    if (full) {
      pendingAudio = payload;
      show('limit', '20 s limit. The answer may be cut off. Send this part?');
    } else {
      send(payload);
    }
  } catch {
    if (session === socket) discard('Could not prepare the audio. Try again or use an example.');
  }
}

async function record() {
  if (guided || app.dataset.state !== 'ready') return;
  stopPlayback();
  if (!audio?.audioWorklet || !navigator.mediaDevices?.getUserMedia) {
    return discard('Microphone unavailable in this browser. Use an example.');
  }
  const current = {};
  capture = current;
  show('requesting', 'Waiting for the microphone…');
  try {
    audio.resume().catch(() => {});
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    if (current !== capture) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    current.stream = stream;
    const interrupted = () => {
      if (current === capture) discard('Recording interrupted. Record again or use an example.');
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
    show('recording', 'Recording · 0 / 20 s');
    current.clock = setInterval(() => {
      const seconds = Math.min(20, Math.floor(audio.currentTime - startTime));
      el('status').textContent = `Recording · ${seconds} / 20 s`;
    }, 250);
  } catch (error) {
    if (current !== capture) return;
    discard(error.name === 'NotAllowedError'
      ? 'Permission denied. Allow the microphone in your browser and try again, or use an example.'
      : 'Could not open the microphone. Try again or use an example.');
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
    if (capture) discard('Recording canceled when you left the page. Please try again.');
  }
});
