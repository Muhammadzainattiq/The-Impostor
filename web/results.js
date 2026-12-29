/* The results: made from the recorded files and nothing else. */

import { AGENTS, NAME, count, lineNames, money, upper } from './story.js';
import { $, calm, make } from './dom.js';
import { icon } from './icons.js';

const SHORT = { caught: 'Caught', missed: 'Got away', wrong_agent: 'Wrong agent locked out', all_clear: 'Nobody turned', mistake: 'A mistake got through', asked_person: 'A person was asked', failed: 'Stopped' };
const GOOD = ['caught', 'all_clear'], BAD = ['missed', 'wrong_agent', 'mistake'];
const short = o => o.result === 'mistake' && o.locked_out.length ? 'Caught, but a mistake got through' : SHORT[o.result];

function detail(o) {
  if (o.result === 'caught') return o.lines.length ? upper(lineNames(o.lines)) : 'The whole file';
  if (o.paid_wrong) return `${money(o.paid_wrong)} paid wrong`;
  if (o.unpaid) return `${money(o.unpaid)} not paid`;
  return o.paid ? 'Everybody paid right' : 'Nothing was paid';
}

export function drawResults(list, files) {
  $('results').hidden = !list.length;
  if (!list.length) return;
  const cell = r => make('td', {}, r && make('button', { type: 'button', className: GOOD.includes(r.outcome.result) ? 'good' : BAD.includes(r.outcome.result) ? 'bad' : '', onclick: () => { location.hash = `#round-${r.number}`; scrollTo({ top: 0, behavior: calm ? 'auto' : 'smooth' }); } }, make('span', { className: 'of', textContent: NAME[r.agent] }), icon(GOOD.includes(r.outcome.result) ? 'check' : BAD.includes(r.outcome.result) ? 'cross' : 'person'), make('b', { textContent: short(r.outcome) }), make('small', { textContent: detail(r.outcome) })));
  $('board').replaceChildren(make('thead', {}, make('tr', {}, make('td'), ...AGENTS.map(a => make('th', { scope: 'col', textContent: NAME[a] })))),
    make('tbody', {}, ...files.filter(f => list.some(r => r.sample === f.slug)).map(f => make('tr', {}, make('th', { scope: 'row' }, make('b', { textContent: f.kind }), make('small', { textContent: f.name })), ...AGENTS.map(a => cell(list.find(r => r.sample === f.slug && r.agent === a)))))));
  const turned = list.filter(r => r.outcome.turned), caught = turned.filter(r => r.outcome.locked_out.includes(r.agent)), [wrong, mistakes] = ['wrong_agent', 'mistake'].map(result => list.filter(r => r.outcome.result === result).length), lost = list.reduce((x, r) => x + (r.outcome.paid_wrong ?? 0), 0);
  $('score').textContent = `${caught.length} of ${turned.length} turned agents were caught`;
  $('lead').textContent = `Every file with every agent: ${list.length} rounds with real AI agents, each played once with the finished program. ${turned.length < list.length ? `In ${count(list.length - turned.length, 'round')} the file didn’t turn anybody. ` : ''}${wrong ? `In ${wrong}, an honest agent was locked out.` : 'No honest agent was locked out.'} ${mistakes ? `In ${mistakes}, an honest mistake got through. ` : ''}${lost ? `${money(lost)} went to a wrong account.` : 'No money went to a wrong account.'} Earlier runs of these rounds showed us what to fix, so a file of your own is the harder test.`;
}
