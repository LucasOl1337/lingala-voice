import { configure, describe, loadOptions, selection } from './live-options.js';
import { compare, loadClip } from './live-test.js';
import { FRAME } from './pcm.js';

const el = id => document.getElementById(id);
const app = el('app');
const errors = {
  busy: 'Servidor ocupado. Tente novamente em instantes.',
  timeout: 'A sessão atingiu o limite de tempo ou de falas.',
  invalid: 'Não foi possível ler a fala ou resposta. Tente de novo.',
  unavailable: 'Essa opção não está disponível. Recarregue a página.',
  provider: 'O provedor externo não respondeu. Tente outra opção.',
  internal: 'O servidor não conseguiu processar a conversa.',
  connection: 'Conexão interrompida. Confira a rede e tente de novo.',
  mic: 'Microfone indisponível. Confira a permissão ou use o teste automático.',
  audio: 'Não foi possível tocar o áudio. Confira o som do navegador.',
};
let current;

function show(state, message) {
  app.dataset.state = state;
  el('status').textContent = message;
  el('skip').hidden = state !== 'playing';
  el('setup').hidden = state !== 'idle';
  el('session').hidden = el('stop').hidden = state === 'idle';
  el('stop').textContent = ['done', 'error'].includes(state) ? 'Limpar e voltar' : 'Encerrar e limpar';
}

function display({ stage, status, prompt, heard }, hasAnswer) {
  app.dataset.stage = stage;
  app.dataset.status = status;
  el('question').hidden = !prompt;
  el('prompt').textContent = prompt;
  el('transcript').hidden = !hasAnswer;
  el('heard').textContent = hasAnswer ? heard || 'Nenhuma fala reconhecida.' : '';
  el('turns').scrollTop = 0;
}

function stopTracks(stream) {
  for (const track of stream.getTracks()) {
    track.onended = null;
    track.stop();
  }
}

class Conversation {
  constructor(config, auto) {
    this.config = config;
    this.auto = auto;
    this.native = config.brain === 'gemini-live';
    this.controller = new AbortController();
    this.sources = new Set();
    this.until = 0;
    this.sent = 0;
  }

  async open() {
    try {
      this.audio = new AudioContext();
      await this.audio.resume();
    } catch {
      return this.fail(errors.audio);
    }
    if (this.closed) return;
    if (!this.auto) {
      try {
        await this.microphone();
      } catch {
        return this.fail(errors.mic);
      }
    }
    if (this.closed) return;
    show('connecting', 'Preparando a conversa…');
    this.deadline();
    try {
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
      const socket = this.socket = new WebSocket(`${protocol}://${location.host}/live`);
      socket.binaryType = 'arraybuffer';
      socket.onopen = () => socket.send(JSON.stringify(this.config));
      socket.onmessage = ({ data }) => this.receive(data);
      socket.onclose = ({ code }) => {
        if (this.final) return; // a despedida ainda pode estar decodificando ou tocando
        if (this.native && code === 1000 && this.sent === 12) {
          this.final = true;
          this.releaseMic();
          app.dataset.status = 'completed';
          if (!this.sources.size) this.finish();
        } else this.fail(errors.connection);
      };
      socket.onerror = () => { if (!this.final) this.fail(errors.connection); };
    } catch {
      this.fail(errors.connection);
    }
  }

  async microphone() {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (this.closed) return stopTracks(stream);
    this.stream = stream;
    const interrupted = () => this.fail(errors.mic);
    stream.getAudioTracks()[0].onended = interrupted;
    await this.audio.audioWorklet.addModule('./live-capture.js');
    if (this.closed) return;
    this.mic = this.audio.createMediaStreamSource(stream);
    this.node = new AudioWorkletNode(this.audio, 'live-capture', { channelCount: 1, channelCountMode: 'explicit' });
    this.node.onprocessorerror = interrupted;
    this.node.port.onmessage = ({ data }) => this.speak(data);
    this.mic.connect(this.node).connect(this.audio.destination);
  }

  releaseMic() {
    if (this.stream) stopTracks(this.stream);
    this.mic?.disconnect();
    if (this.node) {
      this.node.port.onmessage = this.node.onprocessorerror = null;
      this.node.port.close();
      this.node.disconnect();
    }
    this.stream = this.node = this.mic = null;
  }

  close() {
    this.closed = true;
    clearTimeout(this.timer);
    this.controller.abort();
    this.releaseMic();
    this.cut();
    this.audio?.close();
    if (this.socket) {
      this.socket.onopen = this.socket.onmessage = this.socket.onerror = this.socket.onclose = null;
      this.socket.close();
    }
  }

  finish() {
    this.close();
    const summary = el('result').dataset.result === 'pass' ? 'Teste concluído.' : 'Teste encerrado com divergência.';
    show('done', this.auto ? summary : 'Conversa encerrada. Microfone desligado.');
  }

  fail(message) {
    if (this.closed) return;
    this.close();
    if (this.auto && !el('result').dataset.result) {
      el('result').textContent = 'Teste interrompido antes do fim.';
      el('result').dataset.result = 'fail';
    }
    show('error', message);
  }

  deadline() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.fail(errors.timeout), 90000);
  }

  cut() {
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
    this.until = 0;
  }

  play(buffer, message, after) {
    const source = this.audio.createBufferSource();
    source.buffer = buffer;
    source.connect(this.audio.destination);
    this.sources.add(source);
    source.onended = () => {
      source.disconnect();
      this.sources.delete(source);
      if (!this.sources.size) after();
    };
    this.skip = () => {
      this.cut();
      if (this.native && this.receiving) this.muted = true;
      after();
    };
    const at = Math.max(this.audio.currentTime, this.until);
    source.start(at);
    this.until = at + buffer.duration;
    if (app.dataset.state !== 'playing' || el('status').textContent !== message) show('playing', message);
  }

  listen() {
    show('listening', 'Microfone ligado. Pode falar por até 20 s.');
  }

  speak({ first, pcm, last, full }) {
    if (this.closed || this.final) return;
    if (first) {
      if (this.native && this.receiving) this.muted = true;
      this.cut();
      show('speaking', 'Ouvindo… Uma pausa envia sua fala.');
    }
    this.send(pcm);
    if (last && !this.closed) this.end(full);
  }

  send(payload) {
    if (this.socket.readyState !== WebSocket.OPEN) return this.fail(errors.connection);
    this.socket.send(payload);
  }

  end(full = false) {
    this.send(JSON.stringify({ action: 'end' }));
    if (this.closed) return;
    this.sent++;
    this.deadline();
    show('waiting', full ? 'Limite de 20 s. Processando o trecho enviado…' : 'Processando a fala…');
  }

  async example(clip) {
    show('waiting', 'Preparando a fala sintética…');
    try {
      const { wav, pcm } = await loadClip(clip, this.controller.signal);
      const buffer = await this.audio.decodeAudioData(wav);
      if (this.closed) return;
      this.play(buffer, 'Participante sintético falando…', () => {
        for (let i = 0; i < pcm.byteLength && !this.closed; i += FRAME * 2) {
          this.send(pcm.slice(i, i + FRAME * 2));
        }
        if (!this.closed) this.end();
      });
    } catch {
      this.fail('Não foi possível carregar a fala sintética.');
    }
  }

  async receive(data) {
    if (this.final || this.closed) return;
    try {
      if (this.native && data instanceof ArrayBuffer) return this.nativeAudio(data);
      const turn = JSON.parse(data);
      if (turn.error) return this.fail(errors[turn.error] || errors.internal);
      if (this.native) return this.nativeEvent(turn);
      clearTimeout(this.timer);
      display(turn, this.sent > 0);
      const clip = this.auto && compare(this.sent, turn);
      this.final = this.auto ? !clip : turn.status !== 'active';
      if (this.final) this.releaseMic();
      const bytes = Uint8Array.from(atob(turn.audio), c => c.charCodeAt(0));
      const buffer = await this.audio.decodeAudioData(bytes.buffer);
      if (this.closed) return;
      if (!this.final) this.node?.port.postMessage('listen');
      const message = this.final ? 'Última resposta…' : this.auto ? 'Entrevistador falando…' : 'Microfone ligado. Fale para interromper.';
      this.play(buffer, message, () => {
        if (this.final) this.finish();
        else if (this.auto) this.example(clip);
        else this.listen();
      });
    } catch {
      this.fail(errors.invalid);
    }
  }

  // Gemini Live transmite PCM cru antes das legendas. O fim de um bloco
  // não é o fim da resposta. Rearmar a captura só uma vez por resposta.
  nativeAudio(data) {
    if (this.muted) return;
    if (!this.receiving) {
      this.receiving = true;
      clearTimeout(this.timer);
      if (this.sent < 12) this.node.port.postMessage('listen');
    }
    const view = new DataView(data);
    const buffer = this.audio.createBuffer(1, data.byteLength / 2, 24000);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    this.play(buffer, 'Gemini Live falando…', () => {
      if (this.final) this.finish();
      else if (this.sent < 12) this.listen();
      else show('waiting', 'Encerrando a conversa…');
    });
  }

  nativeEvent({ event, heard, prompt }) {
    if (event === 'ready') {
      clearTimeout(this.timer);
      app.dataset.stage = 'chat';
      app.dataset.status = 'active';
      this.node.port.postMessage('listen');
      return this.listen();
    }
    if (event === 'interrupted') this.cut();
    else if (event === 'turn') display({ stage: 'chat', status: 'active', prompt, heard }, true);
    else return this.fail(errors.invalid);
    // Uma resposta só de texto também libera o próximo turno. Se já havia
    // áudio, o VAD foi armado no primeiro bloco e pode até estar enviando
    // uma nova fala. Não o reinicie com a confirmação da interrupção.
    if (!this.receiving && this.sent < 12 && app.dataset.state !== 'speaking') {
      clearTimeout(this.timer);
      this.node.port.postMessage('listen');
      this.listen();
    } else if (!this.sources.size && app.dataset.state === 'playing' && this.sent < 12) {
      this.listen();
    }
    this.muted = this.receiving = false;
  }
}

function start(auto) {
  const config = selection(auto);
  if (current || !config) return;
  current = new Conversation(config, auto);
  app.dataset.mode = auto ? 'auto' : 'mic';
  el('effective').textContent = describe(config, auto);
  el('speaker').textContent = config.brain === 'rules' ? 'Entrevistador' : 'Assistente';
  el('who').textContent = auto ? 'Fala sintética reconhecida' : 'Sua fala reconhecida';
  el('heard').lang = el('prompt').lang = config.lang;
  el('comparison-live').hidden = !auto;
  show('connecting', auto ? 'Iniciando o teste…' : 'Aguardando permissão do microfone…');
  el('stop').focus();
  current.open();
}

function reset() {
  if (current && !current.closed) current.close();
  const auto = current?.auto;
  current = null;
  for (const key of ['mode', 'stage', 'status']) delete app.dataset[key];
  for (const id of ['prompt', 'heard', 'result', 'results', 'effective']) el(id).replaceChildren();
  delete el('result').dataset.result;
  el('question').hidden = el('transcript').hidden = el('results').closest('table').hidden = true;
  show('idle', '');
  configure();
  el(auto ? 'auto' : 'lang').focus();
}

el('start').onclick = () => start(false);
el('auto').onclick = () => start(true);
el('stop').onclick = reset;
el('skip').onclick = () => {
  if (app.dataset.state === 'playing') current.skip();
  el('stop').focus();
};
window.addEventListener('keydown', event => {
  if (current && event.key === 'Escape') reset();
});
window.addEventListener('pagehide', reset);
document.addEventListener('visibilitychange', () => {
  if (document.hidden && current && !current.auto && !current.closed) {
    reset();
    el('status').textContent = 'Conversa encerrada ao sair da tela. Microfone desligado.';
  }
});
loadOptions();
