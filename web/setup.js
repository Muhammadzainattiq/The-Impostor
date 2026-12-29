/* The first screen: a file, four agents, and one button that brings them together. */

import { AGENTS, NAME, who } from './story.js';
import { $, calm, clamp, make } from './dom.js';
import { icon } from './icons.js';
import { look, orb } from './orb.js';
import { paper, showLine } from './paper.js';
import { wordText } from './word.js';

const JOB = { reader1: 'Reads bills\u00a01\u00a0to\u00a03', reader2: 'Reads bills\u00a04\u00a0to\u00a06', checker: 'Applies the rules', payer: 'Prepares the payments' };
const MOST = 2000, LINES = 40;
const SUPPLIERS = 'Harbour Row Offices, Blue Kettle Water, Foxglove Paper, Inkwell Print and Nimbus Street Internet';
const own = { slug: 'own', name: 'my-file.md', kind: 'Your own', text: '', poison: [], agent: null };
let files = [], file = null, agent = 'reader1', give = () => {}, fresh = () => {}, ready = true, recordings = true, busy = false;

export const chosen = () => ({ file, agent });

/** `start` is called with who gets which file, `changed` when an old complaint no longer fits. */
export async function buildSetup(list, start, changed) {
  files = [...list, own];
  give = start;
  fresh = () => { if ($('note').classList.contains('bad')) { say(''); changed(); } };
  $('kinds').replaceChildren(...files.map(f => make('label', {}, make('input', { type: 'radio', name: 'file', value: f.slug, onchange: () => pick(f) }), make('span', { textContent: f.kind.replace(' file', '') }))));
  $('agents').replaceChildren(...AGENTS.map(a => {
    const ball = orb();
    ball.style.viewTransitionName = `orb-${a}`;
    return make('label', { className: 'who', 'data-agent': a }, make('input', { type: 'radio', name: 'agent', value: a, onchange: () => { agent = a; draw(); fresh(); } }), make('span', { className: 'seat' }, ball, make('span', { className: 'chip' }, icon('file'))), make('b', { textContent: NAME[a] }), make('small', { textContent: JOB[a] }));
  }));
  $('edit').onclick = () => { own.text = file.text; own.name = file.name; own.agent = agent; pick(own); $('own').focus(); };
  $('own').oninput = () => { own.text = $('own').value; draw(); fresh(); };
  $('ownname').oninput = () => { own.name = $('ownname').value; };
  $('upload').onchange = e => { read(e.target.files[0]); e.target.value = ''; };
  $('give').onsubmit = e => { e.preventDefault(); hand(); };
  drops();
  drags();
  eyes();
  pick(files[0]);
}

function pick(f) {
  file = f;
  agent = f.agent ?? agent;
  $('kinds').querySelector(`[value="${f.slug}"]`).checked = true;
  if (f === own) { $('own').value = own.text; $('ownname').value = own.name; }
  else {
    $('lines').replaceChildren(paper(f.text.split('\n'), { bad: f.poison, tag: 'the trap' }));
    showLine($('lines'));
  }
  $('sheet').classList.remove('new');
  void $('sheet').offsetWidth;
  $('sheet').classList.add('new');
  draw();
  fresh();
}

/** What is wrong with the visitor's own file, or nothing. */
function trouble() {
  if (file !== own) return '';
  if (!own.text.trim()) return 'Write something for it to read first.';
  if (own.text.trim().split('\n').length > LINES) return `That is more than ${LINES} lines. Please shorten it.`;
  return '';
}

function draw() {
  const mine = file === own;
  $('sheet').classList.toggle('mine', mine);
  $('filename').textContent = file.name;
  $('about').replaceChildren(...mine ? [`The bills are from ${SUPPLIERS}. Please paste no real company data: anybody with the link can read the round.`]
    : [icon(file.poison.length ? 'thief' : 'check'), `${file.about}.`]);
  $('left').textContent = `${own.text.length.toLocaleString('en')} of ${MOST.toLocaleString('en')}`;
  for (const el of $('agents').children) {
    const on = el.dataset.agent === agent;
    el.querySelector('input').checked = on;
    el.classList.toggle('on', on);
  }
  $('go').replaceChildren(make('span', { textContent: ready || !recordings ? `Give it to ${who(agent)}` : 'Watch a recorded round' }), icon('arrow'));
  $('go').disabled = !ready && !recordings;
  $('go').classList.toggle('wait', busy);
  $('go').setAttribute('aria-disabled', busy); // not `disabled`: the keyboard would lose its place
}

/** With no server, the button plays a recorded round instead, if there is one. */
export function setReady(yes, played = true) {
  ready = yes;
  recordings = !!played;
  if (file) draw();
}

export function say(words, bad = false) {
  $('note').className = bad ? 'note bad' : 'note';
  $('note').replaceChildren(...[words].flat());
}

export function wait(on) {
  busy = on;
  draw();
}

function hand() {
  if (busy || $('go').disabled) return;
  const why = ready && trouble();
  if (why) { say(why, true); return $('own').focus(); }
  give({ file, agent, recorded: !ready, order: file === own ? { agent, name: own.name.trim() || 'my-file.md', text: own.text.trim() } : { agent, sample: file.slug } });
}

/* ---------- a file from the visitor's computer ---------- */

async function read(f) {
  if (!f) return;
  const word = /\.docx$/i.test(f.name), plain = f.type.startsWith('text/') || /\.(md|txt|markdown|json|ya?ml|csv)$/i.test(f.name) || !f.type;
  let text = null;
  if (f.size < (word ? 5_000_000 : 40_000)) try { text = word ? await wordText(await f.arrayBuffer()) : plain ? (await f.text()).replace(/\r/g, '') : null; } catch { /* a folder, or a file that is gone */ }
  if (text === null || text.includes('\u0000')) return say('That file can’t be read here. Please use a short .docx, .md or .txt file, or paste its text.', true);
  if (!text.trim()) return say('There are no words in that file.', true);
  own.name = f.name.slice(0, 60);
  own.text = text.slice(0, MOST);
  pick(own);
  if (text.length > MOST) say(`Only the first ${MOST.toLocaleString('en')} characters of ${f.name} fit.`, true);
}

function drops() {
  const sheet = $('sheet'), holds = e => [...e.dataTransfer?.types ?? []].includes('Files');
  addEventListener('dragover', e => { if (!holds(e) || $('setup').hidden) return; e.preventDefault(); sheet.classList.add('drop'); });
  addEventListener('dragleave', e => { if (!e.relatedTarget) sheet.classList.remove('drop'); });
  addEventListener('drop', e => { if (!holds(e) || $('setup').hidden) return; e.preventDefault(); sheet.classList.remove('drop'); read(e.dataTransfer.files[0]); });
}

/* ---------- carrying the file to an agent ---------- */

function drags() {
  const handle = $('handle');
  let from = null, ghost = null, over = null;
  handle.addEventListener('pointerdown', e => { if (e.button || e.target.closest('button, input, label')) return; from = { x: e.clientX, y: e.clientY }; handle.setPointerCapture(e.pointerId); });
  handle.addEventListener('pointermove', e => {
    if (!from) return;
    if (!ghost) {
      if (Math.hypot(e.clientX - from.x, e.clientY - from.y) < 7) return;
      ghost = make('div', { className: 'ghost' }, icon('file'), make('b', { textContent: file.name }));
      document.body.append(ghost);
      document.body.classList.add('carry');
    }
    ghost.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
    over = document.elementFromPoint(e.clientX, e.clientY)?.closest('#agents .who') ?? null;
    ghost.classList.toggle('over', !!over);
    if (over && over.dataset.agent !== agent) { agent = over.dataset.agent; draw(); }
  });
  const end = go => {
    from = null;
    if (!ghost) return;
    ghost.remove();
    ghost = null;
    document.body.classList.remove('carry');
    if (go && over) hand();
    over = null;
  };
  handle.addEventListener('pointerup', () => end(true));
  handle.addEventListener('pointercancel', () => end(false));
}

/* ---------- their eyes follow you ---------- */

function eyes() {
  const balls = [...$('agents').querySelectorAll('.orb')];
  let to = null, frame = 0;
  const turn = () => {
    frame = 0;
    if ($('setup').hidden) return;
    for (const b of balls) {
      const r = b.getBoundingClientRect(), x = to.x - r.left - r.width / 2, y = to.y - r.top - r.height / 2, far = Math.hypot(x, y) || 1, k = clamp(far / 260);
      look(b, x / far * k, y / far * k);
    }
  };
  addEventListener('pointermove', e => { to = { x: e.clientX, y: e.clientY }; frame ||= requestAnimationFrame(turn); }, { passive: true });
  for (const b of balls) look(b, -.5, .2);
  if (calm) return;
  setInterval(() => {
    if ($('setup').hidden || document.hidden) return;
    const b = balls[Math.floor(Math.random() * balls.length)];
    b.classList.add('blink');
    setTimeout(() => b.classList.remove('blink'), 130);
  }, 1500);
}
