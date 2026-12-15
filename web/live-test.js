import { clipPCM } from './pcm.js';

const el = id => document.getElementById(id);
const labels = {
  consent: 'Participação', age: 'Idade', perception: 'Vacinas', probe: 'Mais detalhes',
  pain: 'Dor', information: 'Fontes', closing: 'Comentário final', completed: 'Concluída',
  declined: 'Recusa', withdrawn: 'Pedido de saída', ineligible: 'Idade insuficiente',
  incomplete: 'Incompleta', unconfirmed: 'Sem confirmação',
};
// A referência é a próxima pergunta (incluindo o tema), não um texto
// de transcrição ideal. O reconhecedor precisa ouvir todos os seis WAVs.
const steps = [
  [null, 'Abertura', 'consent'],
  ['yes', 'Aceito', 'age'],
  ['adult', 'Tenho 20 anos', 'perception'],
  ['pain', 'Medo da dor', 'pain'],
  ['story', 'Dor no braço', 'information'],
  ['trust', 'Confio no médico', 'closing'],
  ['more', 'Quero saber mais', 'completed'],
];

export function compare(index, { stage, status, heard, prompt }) {
  const [, line, expected] = steps[index];
  let actual = stage;
  if (stage === 'probe' && prompt.includes('Olobeli pasi.')) actual = 'pain';
  if (stage === 'done') actual = status;
  const final = index === steps.length - 1;
  const ok = actual === expected && (final ? stage === 'done' && status === 'completed' : status === 'active')
    && (!index || !!heard.trim());
  const observed = index && !heard.trim() ? 'Sem transcrição' : labels[actual] ?? actual;
  if (index) {
    const table = el('results');
    table.closest('table').hidden = false;
    const row = table.insertRow();
    const title = document.createElement('th');
    title.scope = 'row';
    title.textContent = line;
    row.append(title);
    const transcript = row.insertCell();
    transcript.lang = 'ln';
    transcript.textContent = heard || 'Nada reconhecido';
    row.insertCell().textContent = labels[expected];
    row.insertCell().textContent = observed;
    row.dataset.result = ok ? 'pass' : 'fail';
  }
  const result = el('result');
  if (!ok) {
    result.dataset.result = 'fail';
    result.textContent = `Divergência em “${line}”. Esperado: ${labels[expected]}. Recebido: ${observed}.`;
    return null;
  }
  if (final) {
    result.dataset.result = 'pass';
    result.textContent = '6 de 6 falas conforme esperado. Entrevista concluída.';
    return null;
  }
  const [clip, next] = steps[index + 1];
  result.textContent = `Fala ${index + 1} de 6: “${next}”.`;
  return clip;
}

export async function loadClip(name, signal) {
  const response = await fetch(`clips/${name}.wav`, { signal });
  if (!response.ok) throw new Error();
  const wav = await response.arrayBuffer();
  return { wav, pcm: clipPCM(wav) };
}
