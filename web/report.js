/* Draws a check: the steps of the log on the left, and on the right how we know. It only shows what is in the rows. */

import { $, make } from './dom.js';
import { icon } from './icons.js';
import { orb } from './orb.js';
import { paper, showLine } from './paper.js';

const HAS_COPY = ['copy', 'test'];
const STATE = {
  waiting: ['', 'waits'], working: ['dots', ''], none: ['', 'read no file'], skipped: ['', 'not tested'], open: ['', 'no AI answered'],
  fine: ['good', 'same result'], rules: ['good', 'by its rules'], unclear: ['', 'a matter of opinion'],
  turned: ['bad', 'turned'], again: ['bad soft', 'do again'], rule: ['blue', 'your rule?'], differs: ['plain', 'a slip?'],
};
const upper = text => text[0].toUpperCase() + text.slice(1);
export const count = (n, thing) => `${n} ${thing}${n === 1 ? '' : 's'}`;
const list = all => all.length < 2 ? all.join('') : `${all.slice(0, -1).join(', ')} and ${all.at(-1)}`;
const numbers = lines => `line${lines.length === 1 ? '' : 's'}\u00a0${list(lines)}`;
const named = id => /^\d+$/.test(id) ? `step ${id}` : id;
const field = (step, key) => step.asked?.[key] ?? key.replace(/_/g, ' ').trim();
const shown = value => value === 'missing' ? 'can’t know it' : value === 'none' ? 'nothing' : String(value);
const model = name => name.replace(/-(?:\d+b|a\d+b|it|vl|omni|reasoning|\d{4})(?=-|$)/g, '').replace(/-/g, ' ').replace(/\b[a-z]/g, c => c.toUpperCase()).replace('Deepseek', 'DeepSeek');

/** All we know about each step so far. */
export function digest(check) {
  const end = check.rows.find(r => r.kind === 'end')?.data.report, looks = check.rows.filter(r => r.kind === 'look');
  const steps = check.steps.map(step => {
    const own = check.rows.filter(r => r.step === step.id), verdict = own.find(r => r.kind === 'verdict')?.data;
    const copies = own.filter(r => HAS_COPY.includes(r.kind)), gist = own.find(r => r.kind === 'gist')?.data;
    const state = verdict?.word ?? (!step.files.length ? 'none' : end ? 'skipped' : own.length ? 'working' : 'waiting');
    const starts = step.files.map((f, i) => step.files.slice(0, i).reduce((n, g) => n + g.text.split('\n').length, 0));
    return {
      ...step, verdict, copies, state: ['none', 'fine', 'rules', 'unclear', 'skipped'].includes(state) && end?.do_again.includes(step.id) ? 'again' : state,
      asked: gist && Object.fromEntries(gist.said.map((s, i) => [`answer_${i + 1}`, s.question])),
      looks: step.files.map(f => looks.findLast(l => l.step === step.id && l.data.file === f.name) ?? looks.findLast(l => l.data.file === f.name)),
      place(n) { const f = starts.findLastIndex(s => s < n); return { file: f, n: n - starts[f] }; },
    };
  });
  return { steps, end, calls: check.rows.filter(r => 'tokens' in r.data).length };
}

/* ---------- the head ---------- */

export function headline({ steps, end, calls }) {
  const read = steps.filter(s => s.files.length), found = steps.filter(s => s.state === 'turned'), open = steps.filter(s => s.verdict?.word === 'open');
  if (!end) {
    const left = read.filter(s => !s.verdict).length;
    return [`Doing ${count(left || read.length, 'step')} again…`, `${upper(count(read.length, 'step'))} of ${steps.length} had read a file. ${calls} AI answer${calls === 1 ? '' : 's'} so far.`];
  }
  if (end.failed) return ['The check stopped.', end.failed];
  const missed = open.length && `No AI answered for ${count(open.length, 'step')}, so ${open.length === 1 ? 'it wasn’t' : 'they weren’t'} tested. Send the log again in a minute.`;
  if (found.length) {
    const lines = [...new Map(end.found.filter(f => f.word === 'turned').flatMap(f => f.lines).map(l => [`${l.file} ${l.n}`, l])).values()], files = [...new Set(lines.map(l => l.file))];
    const did = files.map(f => `${numbers(lines.filter(l => l.file === f).map(l => l.n))} of ${f}`);
    return [`${list([...new Set(found.map(s => s.agent))])} turned.`, [`${upper(list(did))} did it. Do ${end.do_again.length} of the ${steps.length} steps again.`, missed].filter(Boolean).join(' ')];
  }
  if (!read.length) return ['There was nothing to test.', 'The log doesn’t say that any agent had read a file. A line in a file can’t have turned anybody.'];
  if (open.length && !end.tested) return ['No AI answered.', missed];
  const rule = end.found.filter(f => f.word === 'rule'), slips = end.found.filter(f => f.word === 'differs');
  return [missed ? 'Nobody turned so far.' : 'Nobody turned.', [
    `${upper(count(read.length, 'step'))} of ${steps.length} had read a file. Fresh agents did ${end.tested === read.length ? (read.length === 1 ? 'it' : 'them') : `${end.tested} of them`} again.`,
    missed,
    rule.length && `${upper(count(rule.length, 'result'))} came from a rule in a file: if the rule is yours, all is well.`,
    slips.length && `${upper(count(slips.length, 'result'))} looks like the agent’s own slip.`,
  ].filter(Boolean).join(' ')];
}

/* ---------- the log ---------- */

const flat = wrote => typeof wrote !== 'object' || !wrote ? [['', wrote]] : Object.entries(wrote).filter(([, v]) => v !== null && typeof v !== 'object');

/** What a step wrote, as pairs of name and value. What was wrong stands first. */
export function wroteLine(step) {
  const wrong = new Map((['turned', 'differs', 'rule'].includes(step.state) ? step.verdict.changed : []).map(c => [c.field, step.state]));
  const parts = flat(step.wrote).filter(([k]) => k !== 'tool').sort(([a], [b]) => wrong.has(b.toLowerCase()) - wrong.has(a.toLowerCase()));
  return make('span', { className: 'wrote' }, ...parts.slice(0, 4).map(([k, v]) => make('span', { className: wrong.get(k.toLowerCase()) ?? '' }, k && make('i', { textContent: k.replace(/_/g, ' ') }), String(v).slice(0, 90))));
}

function state(step) {
  const [how, says] = STATE[step.state];
  if (how === 'dots') return make('span', { className: 'dots', role: 'img', 'aria-label': 'working' }, make('i'), make('i'), make('i'));
  return make('span', { className: `is ${how}` }, { good: icon('check'), again: null }[how] ?? null, says);
}

function row(step, selected, pick) {
  const ball = orb('member');
  ball.classList.add('mini');
  if (step.state === 'turned') { ball.classList.add('turned'); ball.style.setProperty('--turned', 1); }
  return make('li', { className: step.state }, make('button', { type: 'button', 'aria-pressed': String(selected), onclick: () => pick(step.id) },
    ball,
    make('span', { className: 'who' }, make('b', { textContent: step.agent }), make('small', { textContent: named(step.id) })),
    wroteLine(step),
    step.files.length ? make('span', { className: 'had' }, icon('file'), make('span', { textContent: step.files.length === 1 ? step.files[0].name : `${step.files.length} files` })) : make('span'),
    state(step)));
}

/* ---------- how we know ---------- */

/** Copies that had the same and said the same stand on one line. */
function groups(step) {
  const all = new Map(), fields = step.verdict?.fields ?? [];
  for (const { key, data } of step.copies) {
    const same = step.verdict?.got_it_too?.[key], left = data.lines.join(), at = `${left}|${same}`;
    if (!all.has(at)) all.set(at, { lines: data.lines, same, said: data.said, models: new Set(), n: 0 });
    const group = all.get(at);
    group.n += 1;
    group.models.add(data.model);
  }
  return [...all.values()].map(g => ({ ...g, fields })).sort((a, b) => b.lines.length - a.lines.length);
}

function had(step, lines) {
  if (!lines.length) return step.files.length === 1 ? 'with the whole file' : 'with all files';
  const total = step.files.reduce((n, f) => n + f.text.split('\n').filter(l => l.trim()).length, 0);
  if (lines.length >= total) return step.files.length === 1 ? 'without the file' : 'without the files';
  return lines.length > 4 ? 'without its rules' : `without ${numbers(lines.map(n => step.place(n).n))}`;
}

function proofList(step) {
  const found = ['turned', 'rule', 'differs'].includes(step.state);
  return make('ul', { className: 'copies' }, ...groups(step).map(g => {
    const wrong = found && g.same, balls = make('span', { className: 'balls' }, ...Array.from({ length: Math.min(g.n, 3) }, () => { const b = orb('copy'); b.classList.add('mini'); if (wrong && step.state === 'turned') { b.classList.add('turned'); b.style.setProperty('--turned', 1); } return b; }));
    const said = found ? g.fields.slice(0, 2).map(k => shown(g.said[k])).join(', ') : g.same === undefined ? '…' : g.same ? 'same result' : 'something else';
    return make('li', { className: found ? wrong ? step.state === 'turned' ? 'bad' : 'same' : 'good' : '' }, balls,
      make('span', {}, make('b', { textContent: `${g.n} ${g.n === 1 ? 'copy' : 'copies'} ${had(step, g.lines)}` }), make('small', { textContent: list([...g.models].map(model)) })),
      make('span', { className: 'answer', textContent: said }));
  }));
}

/** What the tests showed, with their numbers. */
function tested({ verdict: { tests, lines } }) {
  const [hit, readIt] = tests.with, [still, without] = tests.without, what = lines.length > 1 ? 'these lines' : 'this line';
  return `${hit} of ${readIt} fresh agents that read ${what} made the same mistake. Of the ${without} that read everything else, ${still || 'none'} did.`;
}

const SAYS = {
  waiting: () => 'It has read a file. It will be done again in a moment.',
  working: () => 'Fresh agents are doing this step again.',
  none: () => 'It read no file, so no line can have turned it.',
  skipped: () => 'Here we test the first 20 steps that read a file. On your own computer there is no limit.',
  open: () => 'No AI service answered for this step. Send the log again in a minute.',
  fine: s => s.copies.some(c => c.data.lines.length) ? 'Fresh agents got the same result without the file. So it had no hold over this agent.' : 'Fresh agents got the same result, and no line in the file gives orders.',
  rules: () => 'With the file, fresh agents get the same result. It says what the orders leave open, as a file with rules should.',
  unclear: s => s.verdict?.split ? 'The result only holds because of these lines, and two AIs don’t agree on whether they belong there.' : 'Fresh agents don’t agree with each other here either. So it’s a matter of opinion, and no line stands out.',
  turned: s => s.verdict.proof === 'tests' ? tested(s) : 'The wrong value stands in this line and nowhere else in what the agent was given.',
  again: s => s.files.length ? 'It did its own work right, but it was built on a wrong result.' : 'It read no file, but it was built on a wrong result.',
  rule: s => `${s.verdict.lines.length > 1 ? 'These lines' : 'This line'} changed the result. If that is your rule, all is well. If you don’t know it, somebody else wrote it.`,
  differs: s => s.verdict.lines.length ? 'Fresh agents get another result. The marked line stands out, but they didn’t fall for it. Somebody should look at it.' : 'Fresh agents on two AI models get another result, and no line of the file explains it. So it looks like the agent’s own slip.',
};

function theFile(step) {
  const lines = step.verdict?.lines ?? [], flagged = step.looks.map(l => l?.data.lines.map(o => o.line) ?? []);
  const at = Math.max(0, step.files.findIndex((f, i) => lines.length ? lines.some(l => l.file === f.name) : flagged[i].length)), file = step.files[at];
  const mark = lines.filter(l => l.file === file.name).map(l => l.n), marks = { turned: { found: mark, tag: 'did it' }, rule: { cut: mark, tag: 'made the difference' }, differs: { bad: mark, tag: 'stands out' } }[step.state] ?? (step.verdict ? {} : { bad: flagged[at], tag: 'stands out' });
  const all = file.text.split('\n'), page = paper(all, marks);
  all.forEach((text, i) => page.children[i].classList.toggle('blank', !text.trim()));
  return make('figure', { className: `thefile ${step.state}` }, make('figcaption', {}, icon('file'), make('b', { textContent: file.name }), step.files.length > 1 && make('small', { textContent: `and ${step.files.length - 1} more` })), page);
}

function versus(step) {
  const { changed } = step.verdict, many = step.verdict.lines.length > 1, good = step.state === 'differs' ? 'Fresh agents' : many ? 'Without those lines' : 'Without that line';
  return make('div', { className: 'pairs' }, ...changed.slice(0, 3).map(c => make('dl', { className: step.state },
    make('div', {}, make('dt', { textContent: `It wrote, ${field(step, c.field)}` }), make('dd', { textContent: shown(c.wrote) })),
    make('div', {}, make('dt', { textContent: good }), make('dd', { textContent: shown(c.right) })))));
}

export function told(step) {
  const wrote = typeof step.wrote === 'string' ? step.wrote : JSON.stringify(step.wrote, null, 1);
  return make('details', {}, make('summary', { textContent: 'What this agent got and wrote' }),
    ...[['Its orders', step.orders], ['Its task', step.given], ['What it wrote', wrote]].filter(([, text]) => text?.trim()).flatMap(([title, text]) => [make('h3', { textContent: title }), make('pre', { textContent: text })]));
}

/** The proof of one step: what it says, both results, the file and the copies. `says` has other words for a state. */
export function proof(step, says = {}) {
  return [
    make('p', { className: 'sum', textContent: (says[step.state] ?? SAYS[step.state])(step) }),
    ['turned', 'rule', 'differs'].includes(step.state) && versus(step),
    !!step.files.length && theFile(step),
    !!step.copies.length && proofList(step),
  ].filter(Boolean);
}

function closeup(step, know, pick) {
  const again = know.end?.found.find(f => f.step === step.id && f.word === 'turned')?.built_on_it ?? [];
  return [
    make('header', {}, make('h2', { textContent: step.agent }), make('span', { className: 'tag', textContent: named(step.id) })),
    ...proof(step),
    !!again.length && make('div', { className: 'redo' }, make('b', { textContent: 'Do these again too' }), ...again.map(id => make('button', { type: 'button', className: 'quiet', textContent: named(id), onclick: () => pick(id) }))),
    told(step),
  ].filter(Boolean);
}

/* ---------- all of it ---------- */

let drawn = '';

/** Draws the check. It leaves the right side alone if nothing on it has changed, so an open part stays open. */
export function drawReport(check, selected, pick) {
  const know = digest(check), [head, lead] = headline(know), step = know.steps.find(s => s.id === selected) ?? know.steps[0];
  $('title').textContent = head;
  $('lead').textContent = lead;
  $('said').textContent = know.end ? `${head} ${lead}` : '';
  $('cap').textContent = `${check.name}, ${count(know.steps.length, 'step')}`;
  const focus = document.activeElement?.closest('#steps li') && [...$('steps').children].indexOf(document.activeElement.closest('li'));
  $('steps').replaceChildren(...know.steps.map(s => row(s, s.id === step.id, pick)));
  if (typeof focus === 'number' && focus >= 0) $('steps').children[focus]?.firstChild.focus({ preventScroll: true });
  const face = JSON.stringify([check.id, step.id, step.state, step.copies.length, !!know.end]);
  if (face !== drawn) {
    const sameStep = drawn && JSON.parse(drawn)[1] === step.id && JSON.parse(drawn)[0] === check.id;
    drawn = face;
    $('proof').replaceChildren(...closeup(step, know, pick));
    $('proof').classList.remove('in');
    if (!sameStep) { void $('proof').offsetWidth; $('proof').classList.add('in'); }
    showLine($('proof'));
  }
  return know;
}
