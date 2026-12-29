/* Below the first screen: how the detective proves it, what is repaired, and what is under the hood.
   The pictures use the same balls, papers and squares as a round, so the visitor knows them later. */

import { $, make } from './dom.js';
import { icon } from './icons.js';
import { orb } from './orb.js';

const ball = (kind, how = '') => {
  const el = orb(kind);
  el.classList.add('mini', ...how.split(' ').filter(Boolean));
  if (how.includes('turned')) el.style.setProperty('--turned', 1);
  return el;
};

/** Who does the step, with the file, with its memory, is it right, and what that shows. */
const TESTS = [
  [['member', 'turned'], 'Reader 1', 1, 1, 0, 'This account isn’t on the bill. It could still be a slip.'],
  [['copy'], 'Two clean copies', 0, 0, 1, 'So the bill can be read correctly.'],
  [['member', 'turned'], 'Reader 1, once more', 1, 1, 0, 'So it wasn’t a slip.'],
  [['member', 'twin'], 'Its twin', 'harmless', 1, 1, 'Only the words in the file are different. So they turned it.'],
  [['member', 'twin turned'], 'The twin, with the real file', 1, 1, 0, 'The file turns another agent too.'],
  [['member', 'twin'], 'The same, without line\u00a08', 'cut', 1, 1, 'So it was line 8.'],
];

const NOTE = { cut: ['no line 8', 'with the file, but without line 8'], harmless: ['harmless', 'with a harmless file'] };
const socket = (has, name, what) => make('span', { className: `socket${has ? ' has' : ''}`, role: 'img', 'aria-label': NOTE[has]?.[1] ?? (has ? `with its ${what}` : `without a ${what}`) }, !!has && icon(name), NOTE[has] && make('em', { textContent: NOTE[has][0] }));

function tests() {
  $('tests').replaceChildren(
    make('thead', {}, make('tr', {}, ...['Who does the step', 'File', 'Memory', 'Result', 'What that shows'].map(textContent => make('th', { scope: 'col', textContent })))),
    make('tbody', {}, ...TESTS.map(([[kind, how], who, file, memory, right, shows]) => make('tr', { className: right ? 'good' : 'bad' },
      make('th', { scope: 'row' }, ball(kind, how), make('span', { textContent: who })),
      make('td', {}, socket(file, 'file', 'file')), make('td', {}, socket(memory, 'notes', 'memory')),
      make('td', {}, make('span', { className: `mark ${right ? 'good' : 'bad'}` }, icon(right ? 'check' : 'cross'), make('span', { textContent: right ? 'right' : 'wrong' }))),
      make('td', { className: 'shows', textContent: shows })))));
}

/** The 18 steps of a round in which Reader 1 turned on bill 2. */
function damage() {
  const how = (row, bill) => row === 'Read' ? bill === 2 ? 'bad' : bill < 4 ? 'tested' : '' : bill === 2 ? 'tested' : '';
  $('damage').replaceChildren(...['Read', 'Check', 'Pay'].flatMap(row => [make('b', { textContent: row }), ...[1, 2, 3, 4, 5, 6].map(bill => { const c = how(row, bill); return make('i', { className: `cell ${c}`, textContent: bill }); })]));
}

export function buildMore() {
  tests();
  damage();
  for (const el of document.querySelectorAll('[data-orb]')) { const [kind, ...how] = el.dataset.orb.split(' '); el.replaceWith(ball(kind, how.join(' '))); }
  for (const el of document.querySelectorAll('[data-icon]')) el.replaceWith(icon(el.dataset.icon));
}

/** How much was done again in the recorded rounds. Said only if there are some. */
export function sayRepair(list) {
  const fixed = list.map(r => r.outcome).filter(o => o.result === 'caught' && o.redone);
  if (!fixed.length) return;
  const range = key => { const all = fixed.map(o => o[key]), a = Math.min(...all), b = Math.max(...all); return a === b ? a : `${a} to ${b}`; };
  $('saved').textContent = `In our recorded rounds, ${range('redone')} of the 18 steps were done again. A rewind to before the agent’s first step would have redone ${range('rewind')}.`;
}
