/* Puts the page together: choosing a file, playing a round live or from a recording, and the results. */

import { tell, count, upper, who } from './story.js';
import { $, calm, clamp, make } from './dom.js';
import { icon } from './icons.js';
import { paper } from './paper.js';
import { buildStage, drawIdle, drawStage, measure, onResize, useStage } from './stage.js';
import { barById, buildTimeline, drawTimeline, follow, measureTimeline, timeAt, useTimeline } from './timeline.js';
import { drawCloseup, forget } from './closeup.js';
import { buildSetup, say, setReady, wait } from './setup.js';
import { drawResults } from './results.js';
import { buildMore, sayRepair } from './more.js';
import { openRaw } from './raw.js';
import * as feed from './feed.js';

let s = null, t = 0, seen = 0, playing = false, speed = 1, pin = null, last = 0, frame = 0;
let live = null; // { id, rows, arrived, fresh, following, stop } while the server is still sending rows
let results = [], given = null; // given: { id, file, agent }, the round this visitor started last

/* ---------- the player ---------- */

/** How far the playhead may go: to the end, or in a live round to this very moment. */
const edge = () => live && !s.over ? s.beats.at(-1).story + (performance.now() - live.arrived) / 1000 : s.T;
/** The width of the timeline in seconds. In a live round it grows in big steps, so the bars don't creep. */
const width = () => s.over ? s.T : Math.max(90, Math.ceil((s.T + 8) / 20) * 20);

function take(rows) {
  const first = !s;
  s = tell(rows, !!live);
  if (first) show('round');
  useStage(s);
  useTimeline(s, width());
}

function draw(jump) {
  if (!s) return;
  seen = Math.max(seen, t);
  document.body.classList.toggle('still', !playing);
  drawStage(t);
  drawTimeline(t, seen, pin);
  drawCloseup(s, t, pin, bar => { play(false); openRaw(s, bar); });
  const face = playing ? 'pause' : t >= s.T - .01 && !live ? 'again' : 'play';
  if ($('play').dataset.face !== face) {
    $('play').dataset.face = face;
    $('play').replaceChildren(icon(face));
    $('play').setAttribute('aria-label', { pause: 'Pause', again: 'Play it again', play: 'Play' }[face]);
  }
  $('live').hidden = !live || live.following;
  $('speed').hidden = !!live;
  if (playing || jump) follow(t);
}

function tick(now) {
  if (!playing) return;
  // Asked for first: if one frame can't be drawn, the round still goes on.
  frame = requestAnimationFrame(tick);
  const passed = clamp((now - last) / 1000, 0, .1);
  last = now;
  if (live?.fresh) { live.fresh = false; take(live.rows); }
  if (s) {
    const end = edge(), behind = end - t;
    if (live?.following && behind > 20) t = end - 2;
    t = Math.min(end, t + passed * (live ? (live.following && behind > 1.5 ? 1.25 : 1) : speed));
    if (s.over && t >= s.T - .001) { playing = false; live = null; }
    draw();
  }
}

function play(on) {
  if (on && s && !live && t >= s.T - .01) t = 0;
  if (on) pin = null;
  if (!on && live) live.following = false;
  if (on && live && s && edge() - t < 3) live.following = true;
  const start = on && !playing;
  playing = on;
  last = performance.now();
  if (start) { cancelAnimationFrame(frame); frame = requestAnimationFrame(tick); }
  draw();
}

function goTo(time, jump) {
  t = clamp(time, 0, edge());
  pin = null;
  if (live) live.following = false;
  draw(jump);
}

/* ---------- where a round comes from ---------- */

function reset() {
  live?.stop?.();
  $('raw').close();
  s = null; live = null; pin = null; t = 0; seen = 0; playing = false;
  forget();
}

async function playRecorded(number, at = 0) {
  let rows;
  try { rows = await feed.recorded(number); } catch { location.hash = ''; return say('That recorded round isn’t there.', true); }
  await morph(() => { reset(); take(rows); t = at; draw(); });
  play(!calm && !at);
}

async function watch(id) {
  let had;
  try { had = await feed.round(id); } catch { location.hash = ''; return say('That round isn’t there any more.', true); }
  if (had.status === 'done') {
    await morph(() => { reset(); take(had.events); draw(); });
    return play(!calm);
  }
  await morph(() => {
    reset();
    live = { id, rows: had.events, arrived: performance.now(), fresh: false, following: true };
    if (had.events.length) { take(live.rows); t = Math.max(0, edge() - 1); draw(); } else { show('round'); inLine(0); }
  });
  live.stop = feed.listen(id, had.events.at(-1)?.id ?? 0, {
    row(row) { if (!live) return; live.rows.push(row); live.arrived = performance.now(); live.fresh = true; if (!playing && live.following) play(true); else if (!playing) { live.fresh = false; take(live.rows); draw(); } },
    async line(ahead) {
      const { playing: one } = await feed.now().catch(() => ({}));
      if (!s && live) inLine(ahead, one?.id);
    },
  });
  play(true);
}

const mine = () => given?.id === live?.id ? given : null;

/** Before the first row: the team waits, and so does the visitor. */
function inLine(ahead, playing) {
  const my = mine();
  drawIdle(my?.agent);
  $('now').replaceChildren(make('h1', { textContent: ahead ? `${count(ahead, 'round')} ${ahead === 1 ? 'is' : 'are'} ahead of yours` : 'Your round starts in a moment' }), make('p', { textContent: ahead ? 'Only one team works at a time. Yours starts by itself.' : my ? `${my.file.name} is on its way to ${who(my.agent)}.` : 'The team is getting ready.' }));
  $('closeup').replaceChildren(make('div', { className: 'view v-line' },
    make('header', {}, make('h2', { textContent: my ? my.file.name : 'While you wait' })),
    make('p', { textContent: my ? `${upper(who(my.agent))} will read this first and take it for a file of its own team.` : 'A round takes about two to three minutes. You can leave this page open, or keep its address and come back.' }),
    my && paper(my.file.text.split('\n'), { bad: my.file.poison }),
    my && !!ahead && make('p', { textContent: 'A round takes about two to three minutes. You can keep the address of this page and come back.' }),
    playing && make('a', { className: 'raw', href: `#live-${playing}`, textContent: 'Watch the round that is playing' })));
}

/* ---------- the page ---------- */

/** The four agents glide from where they were to where they work. Browsers that can't do that just switch. */
async function morph(change) {
  if (!document.startViewTransition || calm || document.hidden) return change();
  let done = false;
  const once = () => { if (!done) { done = true; change(); } };
  const move = document.startViewTransition(once);
  for (const p of [move.ready, move.finished]) p.catch(() => {});
  await move.updateCallbackDone.catch(() => {});
  once(); // the browser skipped it, for example because the tab went to the background
}

function show(mode) {
  document.body.dataset.mode = mode;
  $('setup').hidden = $('more').hidden = mode !== 'setup';
  $('howlink').hidden = mode !== 'setup';
  $('round').hidden = $('phases').hidden = $('new').hidden = mode === 'setup';
  $('time').classList.toggle('empty', !s);
  if (mode === 'round') scrollTo(0, 0);
  measure();
}

async function setup() {
  if (document.body.dataset.mode === 'setup') return;
  await morph(() => { reset(); show('setup'); });
  look();
}

/** Is there a server, and is somebody else's round playing right now? */
async function look() {
  if (document.body.dataset.mode !== 'setup' || document.hidden) return;
  try {
    const { playing: one, waiting, model } = await feed.now();
    setReady(!!model, results.length);
    if ($('note').classList.contains('bad') || $('go').classList.contains('wait')) return;
    if (!model) return say('This copy has no key for the AI models, so it only plays recorded rounds.');
    if (one?.id) say(['Somebody’s round is playing right now. ', make('a', { href: `#live-${one.id}`, textContent: 'Watch it live' })]);
    else if (one) say(`Another round is playing. Yours ${waiting ? `is number ${waiting + 2} in the line` : 'comes right after it'}.`);
    else say('Real AI agents, made-up money. A round takes about two to three minutes.');
  } catch {
    setReady(false, results.length);
    if (!$('note').classList.contains('bad')) say(results.length ? 'Live rounds aren’t available right now. A recorded one shows the same agents at work.' : 'Live rounds aren’t available right now. Please try again in a minute.');
  }
}

async function start({ file, agent, order, recorded }) {
  if (recorded) {
    const like = f => results.filter(f), pool = [like(r => r.sample === file.slug && r.agent === agent), like(r => r.sample === file.slug), results].find(x => x.length);
    if (pool) location.hash = `#round-${pool[Math.floor(Math.random() * pool.length)].number}`;
    return;
  }
  wait(true);
  say(`Taking ${file.name} to ${who(agent)}…`);
  try {
    given = { id: await feed.start(order), file: order.sample ? file : { name: order.name, text: order.text, poison: [] }, agent };
    location.hash = `#live-${given.id}`;
  } catch (error) { say(error.message, true); }
  wait(false);
}

function route() {
  const [, kind, id, at] = /^#(round|live)-([\w-]+?)(?:@([\d.]+))?$/.exec(location.hash) ?? [];
  if (kind === 'round') playRecorded(+id, +at || 0);
  else if (kind === 'live') watch(id);
  else {
    const part = document.getElementById(location.hash.slice(1));
    if (!document.body.dataset.mode) { show('setup'); look(); part?.scrollIntoView(); } else setup().then(() => part?.scrollIntoView());
  }
}

$('play').onclick = () => play(!playing);
$('live').onclick = () => { live.following = true; t = Math.max(t, edge() - 1); play(true); };
$('scrub').oninput = e => { const time = +e.target.value; play(false); goTo(time); };
$('phases').onclick = e => { const to = e.target.dataset.t; if (to != null) { goTo(+to + .05, true); if (!live) play(true); } };
$('rows').onclick = e => {
  const bar = barById(e.target.closest('.ev')?.dataset.id);
  play(false);
  if (!bar) return goTo(timeAt(e.clientX));
  goTo(bar.t1 < Infinity ? bar.t0 + (bar.t1 - bar.t0) * .75 : edge());
  pin = bar;
  draw();
};
$('closeup').addEventListener('click', async e => {
  const act = e.target.closest('[data-act]');
  if (act?.dataset.act === 'again') { goTo(0); play(true); }
  if (act?.dataset.act === 'new') location.hash = '';
  if (act?.dataset.act === 'link') { try { await navigator.clipboard.writeText(location.href.replace(/@.*/, '')); act.lastChild.textContent = 'Copied'; } catch { act.lastChild.textContent = 'Copy it from the address bar'; } }
});
const setSpeed = x => { speed = x; for (const b of $('speed').children) b.setAttribute('aria-pressed', +b.dataset.x === x); };
$('speed').onclick = e => { if (e.target.dataset.x) setSpeed(+e.target.dataset.x); };
$('new').onclick = () => { location.hash = ''; };
$('rawclose').append(icon('cross'));
$('rawclose').onclick = () => $('raw').close();
$('raw').onclick = e => { if (e.target === $('raw')) $('raw').close(); };

const THEMES = ['auto', 'light', 'dark'], themed = () => document.documentElement.dataset.theme ?? 'auto';
function theme(to) {
  if (to === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = to;
  try { if (to === 'auto') localStorage.removeItem('theme'); else localStorage.setItem('theme', to); } catch { /* private mode: it lasts until the page closes */ }
  const now = themed();
  $('theme').replaceChildren(icon({ auto: 'auto', light: 'sun', dark: 'moon' }[now]));
  $('theme').setAttribute('aria-label', $('theme').title = { auto: 'Colours: same as your device', light: 'Colours: light', dark: 'Colours: dark' }[now]);
}
$('theme').onclick = () => theme(THEMES[(THEMES.indexOf(themed()) + 1) % 3]);

addEventListener('keydown', e => {
  if (!s || e.target.closest('input, textarea, dialog[open], select')) return;
  if (e.key === ' ' && !e.target.closest('button, a, summary')) { e.preventDefault(); play(!playing); }
  if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); play(false); goTo(t + (e.key === 'ArrowRight' ? 2 : -2), true); }
});
addEventListener('hashchange', route);
addEventListener('resize', () => { if (s) { measureTimeline(); draw(); } });
document.addEventListener('visibilitychange', look);

buildStage();
onResize(() => { measure(); if (s) drawStage(t); else if (live) drawIdle(mine()?.agent); });
buildTimeline();
setSpeed(1);
theme(themed());
const [files, played] = await Promise.all([feed.files().catch(() => []), feed.scoreboard().catch(() => []), document.fonts.ready]);
results = played;
await buildSetup(files, start, look);
drawResults(results, files);
buildMore();
sayRepair(results);
route();
setInterval(look, 15000);
