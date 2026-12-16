import { clipPCM } from './pcm.js';

const el = id => document.getElementById(id);
const labels = {
  consent: 'Consent', age: 'Age', perception: 'Vaccines', probe: 'More detail',
  pain: 'Pain', information: 'Sources', closing: 'Final comment', completed: 'Completed',
  declined: 'Declined', withdrawn: 'Asked to stop', ineligible: 'Under age',
  incomplete: 'Incomplete', unconfirmed: 'Not confirmed',
};
// A referência é a próxima pergunta (incluindo o tema), não um texto
// de transcrição ideal. O reconhecedor precisa ouvir todos os seis WAVs.
const steps = [
  [null, 'Opening', 'consent'],
  ['yes', 'I agree', 'age'],
  ['adult', 'I am 20', 'perception'],
  ['pain', 'Afraid of pain', 'pain'],
  ['story', 'Sore arm', 'information'],
  ['trust', 'I trust the doctor', 'closing'],
  ['more', 'I want to know more', 'completed'],
];

export function compare(index, { stage, status, heard, prompt }) {
  const [, line, expected] = steps[index];
  let actual = stage;
  if (stage === 'probe' && prompt.includes('Olobeli pasi.')) actual = 'pain';
  if (stage === 'done') actual = status;
  const final = index === steps.length - 1;
  const ok = actual === expected && (final ? stage === 'done' && status === 'completed' : status === 'active')
    && (!index || !!heard.trim());
  const observed = index && !heard.trim() ? 'No transcript' : labels[actual] ?? actual;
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
    transcript.textContent = heard || 'Nothing recognized';
    row.insertCell().textContent = labels[expected];
    row.insertCell().textContent = observed;
    row.dataset.result = ok ? 'pass' : 'fail';
  }
  const result = el('result');
  if (!ok) {
    result.dataset.result = 'fail';
    result.textContent = `Mismatch on “${line}”. Expected: ${labels[expected]}. Got: ${observed}.`;
    return null;
  }
  if (final) {
    result.dataset.result = 'pass';
    result.textContent = '6 of 6 utterances as expected. Interview completed.';
    return null;
  }
  const [clip, next] = steps[index + 1];
  result.textContent = `Utterance ${index + 1} of 6: “${next}”.`;
  return clip;
}

export async function loadClip(name, signal) {
  const response = await fetch(`clips/${name}.wav`, { signal });
  if (!response.ok) throw new Error();
  const wav = await response.arrayBuffer();
  return { wav, pcm: clipPCM(wav) };
}
