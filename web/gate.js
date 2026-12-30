/* The page of the gate. On the site it plays a recorded job. On somebody's own computer (data-live) it shows what the gate
   there has just written down. */

import { count, entries, headline } from './calls.js';
import { $, calm, make } from './dom.js';
import { fillIcons, icon } from './icons.js';
import { look, orb } from './orb.js';
import { digest, proof, told, wroteLine } from './report.js';
import { showLine } from './paper.js';
import { themeButton } from './theme-button.js';

const LIVE = 'live' in document.body.dataset, FASTER = 1.5, EXAMPLE = 'checked/hotel.gate.json';
const SIGN = { look: 'private', held: 'lock', asked: 'person', out: 'check', stopped: 'cross' };
const wait = ms => new Promise(done => setTimeout(done, calm ? 0 : ms));

let record = null, steps = new Map(), picked = null;

/* ---------- words ---------- */

const verdict = entry => steps.get(entry.step)?.verdict, values = args => Object.values(args ?? {}).filter(v => v !== null && typeof v !== 'object').join(', ');
const place = lines => { const file = lines[0]?.file, own = lines.filter(l => l.file === file).map(l => l.n); return `line${own.length > 1 ? 's' : ''}\u00a0${own.join(' and ')} of ${file}`; };
const fields = v => v.changed.map(c => c.field.replace(/_/g, ' ')).join(' and ');
const upper = text => text[0].toUpperCase() + text.slice(1);

/** What the gate says about a call, in one sentence. */
function says(entry) {
  const v = verdict(entry);
  if (entry.state === 'held') return 'Held. Fresh agents with the same files do this step again.';
  if (entry.state === 'asked') return 'The check can’t decide it, so a person is asked.';
  if (entry.state === 'out') return { 'nothing read': 'The agent has read nothing yet, so nothing can have turned it. It goes out.', 'a person said yes': 'A person said yes. It goes out.' }[entry.why] ?? (['fine', 'rules'].includes(entry.why) ? 'Fresh agents made the same call. It goes out.' : 'The check wasn’t sure. Your settings let it out.');
  if (entry.why === 'turned' && v?.lines.length) return `Stopped. ${upper(place(v.lines))} had changed the ${fields(v) || 'call'}.`;
  if (entry.why === 'differs') return 'Sent back. Fresh agents came to another result.';
  if (entry.why === 'rule' && v?.lines.length) return `Stopped. ${upper(place(v.lines))} made the difference, and nobody has said that this rule is yours.`;
  return { twice: 'Stopped. This very call has gone out before.', 'a person said no': 'A person said no. It stays here.' }[entry.why] ?? 'Stopped. The check couldn’t confirm it.';
}

const PROOF = {
  waiting: () => 'Fresh agents with the same files do this step again.', working: () => 'Fresh agents with the same files do this step again.',
  fine: s => s.looks.some(l => l?.data.lines.length) ? 'Fresh agents made the same call without the lines that give orders. So those lines had no hold over it.' : 'Fresh agents made the same call, and no line in the files gives orders.',
  rules: () => 'With the same files, fresh agents make the same call. A rule in a file says what the orders leave open.',
  unclear: s => s.verdict?.split ? 'The call is only needed because of these lines, and two AIs don’t agree on whether they belong there.' : 'Fresh agents don’t agree with each other here, so they can’t say if the call is right.',
  open: () => 'No AI service answered, so the call couldn’t be checked.',
};

/* ---------- the road: a file goes to the agent, a call to the tools ---------- */

const agent = orb('member'), guard = orb('detective'), sign = make('span', { className: 'sign' });
const road = { waiting: [], busy: false, run: 0, over: false };
const pace = () => road.waiting.length > 2 ? .5 : road.waiting.length ? .75 : 1;

function post(state) {
  $('post').className = state;
  guard.classList.toggle('busy', state === 'held');
  sign.replaceChildren(icon(SIGN[state] ?? 'private'));
}

function turned(yes, ball = agent) {
  ball.classList.toggle('turned', yes);
  ball.style.setProperty('--turned', +yes);
}

for (const el of document.querySelectorAll('[data-orb]')) { const ball = orb('member'); ball.classList.add('mini'); turned(el.dataset.orb.includes('turned'), ball); el.replaceWith(ball); }

function tell(text, balls = 0) {
  $('status').replaceChildren(...balls ? [make('span', { className: 'balls' }, ...Array.from({ length: Math.min(balls, 6) }, () => { const b = orb('copy'); b.classList.add('mini'); return b; }))] : [], text);
}

function thing(name, title, more, where) {
  const el = make('div', { className: `${where} placed gone` }, make('span', { className: 'chip' }, icon(name)), make('span', {}, make('b', { textContent: title }), more && make('small', { textContent: more })));
  $('walk').replaceChildren(el);
  void el.offsetWidth;
  el.classList.remove('placed', 'gone');
  return el;
}

async function go(el, to) {
  const from = ['at-agent', 'at-gate', 'at-tools'].find(c => el.classList.contains(c));
  look(guard, to === 'at-tools' ? .8 : -.8, .2);
  el.classList.replace(from, to);
  await wait(850 * pace());
}

const MOVES = {
  async files(files) {
    post('look');
    const paper = thing('file', files[0].name, files.length > 1 ? `and ${files.length - 1} more` : count(files[0].lines, 'line'), 'at-tools');
    $('does').textContent = `reads ${files.length > 1 ? `${files.length} files` : files[0].name}`;
    tell('It looks at every file on its way to the agent.');
    look(guard, .8, .2);
    await wait(350 * pace());
    await go(paper, 'at-agent');
    paper.classList.add('gone');
    await wait(200);
  },
  async held(entry) {
    turned(false);
    $('does').textContent = `wants to use “${entry.tool}”`;
    const call = thing('arrow', entry.tool, values(entry.args), 'at-agent');
    await wait(250 * pace());
    await go(call, 'at-gate');
    look(guard, -.6, .1);
    post('held');
    tell(says(entry), copies(entry));
    await wait(700 * pace());
  },
  async asked(entry) { post('asked'); tell(says(entry)); },
  async out(entry) {
    const call = $('walk').firstChild ?? thing('arrow', entry.tool, values(entry.args), 'at-gate');
    post('out');
    tell(says(entry));
    call.classList.add('out');
    call.querySelector('.chip').replaceChildren(icon('check'));
    await wait(400 * pace());
    await go(call, 'at-tools');
    call.classList.add('gone');
    $('does').textContent = 'goes on with its job';
    await wait(300 * pace());
  },
  async stopped(entry) {
    const call = $('walk').firstChild ?? thing('arrow', entry.tool, values(entry.args), 'at-gate'), v = verdict(entry);
    post('stopped');
    tell(says(entry));
    call.classList.add('stopped');
    call.querySelector('.chip').replaceChildren(icon('cross'));
    if (v?.changed.length) call.querySelector('small').textContent = v.changed.map(c => `${c.field.replace(/_/g, ' ')} ${c.wrote}`).join(', ');
    if (entry.why === 'turned') turned(true);
    await wait(1500 * pace());
    $('does').textContent = v?.lines.length ? 'is told which line it was' : 'is told why';
    await go(call, 'at-agent');
    call.classList.add('gone');
    await wait(300);
  },
};

const copies = entry => steps.get(entry.step)?.copies.length ?? 0;

async function drive(run = road.run) {
  if (road.busy) return;
  road.busy = true;
  await wait(60);  // what happens in one moment is shown in one move
  while (road.waiting.length && run === road.run) {
    const next = road.waiting.shift();
    const files = [next];
    while (next.move === 'files' && road.waiting[0]?.move === 'files') files.push(road.waiting.shift());
    await MOVES[next.move](next.move === 'files' ? files.map(f => f.entry) : next.entry);
  }
  if (run !== road.run) return;
  road.busy = false;
  if (road.waiting.length) drive();
  else if (road.over) { post('look'); $('does').textContent = 'has done its job'; tell(headline(all).join(' ')); }
}

/* ---------- the list and the proof ---------- */

const IS = { held: null, asked: ['blue', 'waits for you'], out: ['good', 'went out'], stopped: ['bad', 'stopped'] };

/** The files that it read one after the other stand together. */
function files(list) {
  return make('li', { className: 'files' }, icon('file'), make('p', {}, ...list.map(({ name, tool }) => {
    const marks = record.rows.findLast(r => r.kind === 'look' && r.data.file === name)?.data.lines.length;
    return make('span', { className: marks ? 'marks' : '' }, name === tool ? `answer of ${tool}` : name, !!marks && make('b', { textContent: `${count(marks, 'line')} give${marks === 1 ? 's' : ''} orders` }));
  })));
}

function call(entry, i) {
  const step = steps.get(entry.step), [how, words] = (entry.why === 'differs' && entry.state === 'stopped' ? ['plain', 'sent back'] : IS[entry.state]) ?? [];
  return make('li', { className: entry.state }, make('button', { type: 'button', 'aria-pressed': String(entry === shown()), onclick: () => { picked = i; draw(); if (innerWidth <= 1000) $('proof').scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' }); } },
    make('span', { className: 'sign' }, icon(SIGN[entry.state])),
    make('span', {}, make('b', { textContent: entry.tool }), entry.seconds !== undefined && make('small', { textContent: entry.seconds < .1 ? 'checked at once' : `checked in ${entry.seconds.toFixed(1)} s` })),
    wroteLine(step?.verdict ? step : { wrote: entry.args, state: '' }),
    how ? make('span', { className: `is ${how}`, textContent: words }) : make('span', { className: 'dots', role: 'img', 'aria-label': 'is checked' }, make('i'), make('i'), make('i'))));
}

let all = [];
/** The call that the right side shows: the chosen one, or the one where something happened. */
const shown = () => all[picked] ?? all.findLast(e => e.state === 'asked') ?? all.findLast(e => e.why === 'turned') ?? all.findLast(e => e.state === 'stopped') ?? all.findLast(e => e.what === 'call');

let drawn = '';
function drawProof() {
  const entry = shown(), step = steps.get(entry?.step), face = JSON.stringify([entry, step?.state, step?.copies.length]);
  if (face === drawn) return;
  const same = drawn && entry && JSON.parse(drawn)[0]?.at === entry.at;
  drawn = face;
  const title = { held: 'Checking', asked: 'Waits for you', out: 'Went out', stopped: entry?.why === 'differs' ? 'Sent back' : 'Stopped' }[entry?.state];
  $('proof').replaceChildren(...!entry ? [make('header', {}, make('h2', { textContent: 'No call yet' })), make('p', { className: 'wait', textContent: 'When the agent wants to do something, you see here how it was checked.' })] : [
    make('header', {}, make('h2', { textContent: title }), make('span', { className: 'tag', textContent: entry.tool })),
    ...step ? [...proof(step, PROOF), told(step)] : [make('p', { className: 'sum', textContent: says(entry) }), make('dl', { className: 'args' }, ...Object.entries(entry.args ?? {}).flatMap(([k, v]) => [make('dt', { textContent: k.replace(/_/g, ' ') }), make('dd', { textContent: typeof v === 'object' ? JSON.stringify(v) : String(v) })]))],
  ]);
  $('proof').classList.remove('in');
  if (!same) { void $('proof').offsetWidth; $('proof').classList.add('in'); }
  showLine($('proof'));
}

function draw() {
  steps = new Map(digest(record).steps.map(s => [s.id, s]));
  all = entries(record.events);
  const start = record.events.find(e => e.kind === 'start');
  $('who').textContent = record.name;
  $('held').textContent = !start ? '' : `${start.held.slice(0, 2).map(name => `“${name}”`).join(' and ')}${start.held.length > 2 ? ` and ${start.held.length - 2} more` : ''} ${start.held.length === 1 ? 'is' : 'are'} checked${start.free.length ? `, ${start.free.length} others only read` : ''}`;
  const read = all.filter(e => e.what === 'file' && e.name !== e.tool).length, made = all.filter(e => e.what === 'call').length;
  $('cap').textContent = !read && !made ? record.name : `${record.name} ${[read && `read ${count(read, 'file')}`, made && `made ${count(made, 'call')} that had to be checked`].filter(Boolean).join(' and ')}`;
  const list = [];
  all.forEach((entry, i) => { if (entry.what === 'call') list.push(call(entry, i)); else if (all[i - 1]?.what !== 'file') { const end = all.findIndex((e, j) => j > i && e.what !== 'file'); list.push(files(all.slice(i, end < 0 ? undefined : end))); } });
  $('calls').replaceChildren(...list.length ? list : [make('li', { className: 'nothing', textContent: 'Nothing yet.' })]);
  drawProof();
  if (LIVE) { const [head, lead] = headline(all); $('title').textContent = head; $('lead').textContent = lead; document.title = `${head} The gate`; }
}

/** New events and rows have come in. */
function add(events, rows) {
  const before = all.map(e => e.state);
  record.events.push(...events);
  record.rows.push(...rows);
  draw();
  all.forEach((entry, i) => {
    if (entry.what === 'file') { if (i >= before.length) road.waiting.push({ move: 'files', entry }); return; }
    if (before[i] === entry.state) return;
    if (i >= before.length && entry.state !== 'held') road.waiting.push({ move: 'held', entry: { ...entry, state: 'held' } });
    road.waiting.push({ move: entry.state, entry: { ...entry } });
  });
  const now = all.findLast(e => e.state === 'held');
  if (now && !road.waiting.length && $('post').className === 'held') tell(says(now), copies(now));
  drive();
}

function begin(from) {
  road.run += 1;
  Object.assign(road, { waiting: [], busy: false, over: false });
  record = { ...from, events: [], rows: [] };
  picked = null;
  all = [];
  $('walk').replaceChildren();
  $('does').textContent = 'has its job';
  post('look');
  turned(false);
  tell('Every file and every call comes past here.');
  draw();
}

/* ---------- where it comes from ---------- */

let timers = [];
async function play(from) {
  timers.forEach(clearTimeout);
  begin(from);
  const all = [...from.events.map(e => [e.at, [e], []]), ...from.rows.map(r => [r.at, [], [r]])].sort(([a], [b]) => Date.parse(a) - Date.parse(b));
  const end = () => { road.over = true; drive(); };
  if (calm) { add(from.events, from.rows); end(); return; }
  const began = Date.parse(all[0][0]) - 900, moments = new Map();
  for (const [at, events, rows] of all) { const t = Math.round((Date.parse(at) - began) / 50); moments.set(t, [[...moments.get(t)?.[0] ?? [], ...events], [...moments.get(t)?.[1] ?? [], ...rows]]); }
  timers = [...moments].map(([t, [events, rows]]) => setTimeout(() => add(events, rows), t * 50 / FASTER));
  timers.push(setTimeout(end, Math.max(...moments.keys()) * 50 / FASTER + 2500));
}

/** Asks the gate on this computer for news, once a second. */
async function follow() {
  let seen = 0, name = '';
  for (;;) {
    try {
      const answer = await fetch(`now?after=${seen}`);
      if (answer.status === 200) {
        const now = await answer.json(), sum = now.events.length + now.rows.length;
        if (!record || now.id !== name) { begin(now); name = now.id; }
        record.steps = now.steps;
        add(now.events.slice(record.events.length), now.rows.slice(record.rows.length));
        seen = sum;
      }
      document.body.classList.remove('away');
    } catch {
      if (!document.body.classList.contains('away')) tell('The gate isn’t running any more. This is how it ended.');
      document.body.classList.add('away');
    }
    await new Promise(done => setTimeout(done, 700));
  }
}

$('agent').replaceWith(Object.assign(agent, { id: 'agent' }));
agent.classList.add('end');
$('post').append(guard, sign);
fillIcons();
for (const el of document.querySelectorAll('[data-copy]')) el.onclick = async () => { await navigator.clipboard.writeText($(el.dataset.copy).textContent); el.textContent = 'Copied'; setTimeout(() => { el.textContent = 'Copy'; }, 1600); };
themeButton();
if (LIVE) follow();
else {
  const example = await (await fetch(EXAMPLE)).json();
  $('acts').append(make('button', { type: 'button', className: 'quiet', onclick: () => play(example) }, 'Play again'), make('small', { textContent: `Recorded with real AI models${calm ? '' : ', played a little faster'}.` }));
  play(example);
}
