/* The page for checking a log: send one, watch the check, read the report. */

import { $, calm, make } from './dom.js';
import { fillIcons, icon } from './icons.js';
import { orb } from './orb.js';
import { count, drawReport } from './report.js';
import { themeButton } from './theme-button.js';

const MOST = 400_000, FASTER = 2;
const json = async url => { const answer = await fetch(url); if (!answer.ok) throw Error((await answer.json().catch(() => ({}))).detail ?? 'gone'); return answer.json(); };

let check = null, selected = null, chosen = false, stop = () => {}, samples = [], pasted = '';

/* ---------- showing a check ---------- */

/** Until the visitor clicks a step, the page shows the one where something happens. */
function draw() {
  const know = drawReport(check, selected, id => { selected = id; chosen = true; draw(); if (innerWidth <= 1000) $('proof').scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' }); });
  if (chosen) return;
  const best = know.steps.find(s => s.state === 'turned') ?? (know.end && (know.steps.find(s => s.state === 'rule') ?? know.steps.find(s => s.state === 'differs'))) ?? know.steps.find(s => s.id === selected && s.state === 'working') ?? know.steps.find(s => s.state === 'working') ?? know.steps.find(s => s.files.length);
  if (best && best.id !== selected) { selected = best.id; draw(); }
}

function add(row) {
  if (check.rows.some(r => r.n === row.n)) return;
  check.rows.push(row);
  draw();
}

function open(next, ...acts) {
  stop();
  check = next;
  selected = null;
  chosen = false;
  $('send').hidden = true;
  $('report').hidden = false;
  $('new').hidden = false;
  document.body.dataset.mode = 'report';
  $('acts').replaceChildren(...acts);
  draw();
  scrollTo(0, 0);
}

function close() {
  stop();
  check = null;
  $('report').hidden = true;
  $('send').hidden = false;
  $('new').hidden = true;
  document.body.dataset.mode = 'setup';
}

/* ---------- where checks come from ---------- */

/** One of our own examples: every row is played back, twice as fast as it happened. */
async function playSample(slug) {
  const record = await json(`checked/${slug}.json`);
  const act = (text, onclick) => make('button', { type: 'button', className: 'quiet', onclick }, text), log = async () => (await fetch(`checked/${slug}.log.json`)).text();
  open({ id: slug, name: record.name, steps: record.steps, rows: [] },
    act('Check it live', async () => { close(); send(await log(), record.name); }), act('Change this log', async () => { history.pushState({}, '', location.pathname); close(); paste(await log(), record.name); }), act('Play again', () => playSample(slug)),
    make('small', { textContent: `Recorded with real AI models${calm ? '' : ', played at double speed'}.` }));
  if (calm) { check.rows = record.rows; draw(); return; }
  const began = Date.parse(record.rows[0].at) - 900, timers = record.rows.map(row => setTimeout(() => add(row), (Date.parse(row.at) - began) / FASTER));
  stop = () => timers.forEach(clearTimeout);
}

/** A visitor's own log, live or done. */
async function follow(id) {
  const all = await json(`api/checks/${id}/all`);
  const link = make('button', { type: 'button', className: 'quiet', onclick: async () => { await navigator.clipboard.writeText(location.href); link.replaceChildren('Copied'); setTimeout(() => link.replaceChildren('Copy the link'), 1600); } }, 'Copy the link');
  open({ id, name: all.name, steps: all.steps, rows: all.rows }, link, make('small', { textContent: 'Only people with the link can see it. It is deleted after a day.' }));
  if (all.rows.at(-1)?.kind === 'end') return;
  const live = new EventSource(`api/checks/${id}/stream?after=${all.rows.at(-1)?.n ?? 0}`);
  live.onmessage = e => { const row = JSON.parse(e.data); add(row); if (row.kind === 'end') live.close(); };
  stop = () => live.close();
}

/* ---------- sending one ---------- */

function say(text, bad = true) {
  $('told').textContent = text;
  $('told').classList.toggle('bad', bad);
}

async function send(text, name) {
  if (!text.trim()) return say('There is nothing in it yet.');
  if (new Blob([text]).size > MOST) return say('This log is larger than 400 KB. Send a part of it, or check it on your own computer: there is no limit there.');
  say('Sending the copy…', false);
  document.body.classList.add('sending');
  try {
    const answer = await fetch(`api/checks?name=${encodeURIComponent(name.slice(0, 80))}`, { method: 'POST', body: text, headers: { 'Content-Type': 'application/json' } });
    const said = await answer.json().catch(() => null);
    if (!answer.ok) return say(typeof said?.detail === 'string' ? said.detail : 'Our server doesn’t answer right now. The three examples still work.');
    say('', false);
    history.pushState({}, '', `?id=${said.id}`);
    await follow(said.id);
  } catch {
    say('Our server doesn’t answer right now. The three examples still work.');
  } finally {
    document.body.classList.remove('sending');
  }
}

const read = async file => { if (file) send(await file.text(), file.name.replace(/\.\w+$/, '')); };

/** Opens the box for text, or the drop area again. */
function paste(text, name = 'Your agents') {
  $('drop').classList.toggle('pasting', text !== null);
  say('', false);
  if (text === null) return;
  pasted = name;
  $('text').value = text;
  $('text').focus();
  $('text').setSelectionRange(0, 0);
  $('text').scrollTop = 0;
}

function buildForm() {
  const drop = $('drop');
  const holds = e => !$('send').hidden && e.dataTransfer?.types.includes('Files');
  $('pick').onchange = e => { read(e.target.files[0]); e.target.value = ''; };
  $('paste').onclick = () => paste('');
  $('back').onclick = () => paste(null);
  drop.onsubmit = e => { e.preventDefault(); send($('text').value, pasted); };
  addEventListener('dragover', e => { if (!holds(e)) return; e.preventDefault(); drop.classList.add('over'); });
  addEventListener('dragleave', e => { if (!e.relatedTarget) drop.classList.remove('over'); });
  addEventListener('drop', e => { if (!holds(e)) return; e.preventDefault(); drop.classList.remove('over'); read(e.dataTransfer.files[0]); });
}

function buildSamples() {
  $('samples').replaceChildren(...samples.map(s => make('li', {}, make('a', { href: `#${s.slug}` },
    make('span', {}, make('b', { textContent: s.name }), make('small', { textContent: s.about })),
    make('small', { className: 'kind', textContent: `${count(s.steps, 'step')}, ${s.kind}` }), icon('arrow')))));
}

/* ---------- the rest of the page ---------- */

async function route() {
  const id = new URLSearchParams(location.search).get('id'), slug = location.hash.slice(1);
  try {
    if (samples.some(s => s.slug === slug)) await playSample(slug);
    else if (id) await follow(id);
    else if (!slug || $('send').hidden) close();
  } catch (error) {
    close();
    say(id ? 'There is no such check. We delete them after a day.' : error.message);
  }
}

for (const el of document.querySelectorAll('[data-orb]')) { const ball = orb(el.dataset.orb); ball.classList.add('mini'); el.replaceWith(ball); }
fillIcons();
$('curl').textContent = `curl --data-binary @log.json \\\n  "${new URL('api/checks', location.href.split(/[?#]/)[0])}?name=nightly"`;
for (const el of document.querySelectorAll('[data-copy]')) el.onclick = async () => { await navigator.clipboard.writeText($(el.dataset.copy).textContent); el.textContent = 'Copied'; setTimeout(() => { el.textContent = 'Copy'; }, 1600); };
$('new').onclick = () => { history.pushState({}, '', location.pathname); close(); scrollTo(0, 0); };
themeButton();
buildForm();
samples = await json('checked/index.json').catch(() => []);
buildSamples();
addEventListener('popstate', route);
await route();
