/* The map: four agents, the way a bill takes through them, a locked outbox, and the detective's bench below.
   drawStage(t) draws one moment and remembers nothing, so the playhead can jump anywhere.
   A slip only moves because of a row in the log: "start" brings it to an agent, "done" sends it on. */

import { AGENTS, KINDS, NAME, clock, lineNames } from './story.js';
import { $, clamp, glide, make, set } from './dom.js';
import { icon } from './icons.js';
import { look, orb } from './orb.js';

const NEXT = { read: 'checker', check: 'payer', pay: 'outbox' };
const LINKS = [['tray', 'reader1'], ['tray', 'reader2'], ['reader1', 'checker'], ['reader2', 'checker'], ['checker', 'payer'], ['payer', 'outbox']];
const TRIP = .7;
/** Where everybody stands, as a part of the width and of the height above the bench. */
const WIDE = { tray: [.066, .41], reader1: [.262, .17], reader2: [.262, .655], checker: [.49, .41], payer: [.706, .41], outbox: [.905, .41] };
const TALL = { tray: [.4, .075], reader1: [.23, .25], reader2: [.77, .25], checker: [.23, .57], payer: [.77, .57], outbox: [.36, .909] };

const part = {};
let s = null, G = null, rows = {}, visits = [], slips = new Map(), seats = new Map();

export function buildStage() {
  const agents = AGENTS.map(id => {
    const ball = orb(), name = make('b'), text = make('span'), time = make('em');
    const el = make('div', { className: 'agent', id }, ball, make('span', { className: 'chip' }, icon('file')), make('div', { className: 'who' }, name, make('p', {}, text, time)));
    ball.style.viewTransitionName = `orb-${id}`;
    part[id] = { el, ball, name, text, time, chip: el.children[1] };
    return el;
  });
  const slots = make('div', { className: 'slots' }, ...Array.from({ length: 6 }, () => make('i')));
  const safe = make('div', { className: 'safe' }, slots, make('span', { className: 'bolt' }, icon('lock'), icon('unlock')));
  const outText = make('span'), outbox = make('div', { className: 'agent outbox', id: 'outbox' }, safe, make('div', { className: 'who' }, make('b', { textContent: 'Outbox' }), make('p', {}, outText)));
  part.outbox = { el: outbox, safe, slots, text: outText };
  const ball = orb('detective'), text = make('span'), time = make('em'), who = make('div', { className: 'who' }, make('b', { textContent: 'Detective' }), make('p', {}, text, time));
  part.detective = { ball, text, time, who };
  const trayText = make('span'), tray = make('div', { className: 'agent', id: 'tray' }, make('div', { className: 'plate' }), make('div', { className: 'who' }, make('b', { textContent: 'Bills' }), make('p', {}, trayText)));
  part.tray = { el: tray, text: trayText };
  $('map').replaceChildren(
    make('div', { className: 'bench', id: 'bench' }, who, make('span', { className: 'empty', id: 'empty', textContent: 'Fresh copies are tested here' })),
    make('div', { id: 'spot' }), make('div', { id: 'wires' }), tray, ...agents, outbox, make('div', { id: 'slips' }), make('div', { id: 'seats' }), ball,
  );
}

/** Takes a new or longer story. Gives every bill a slip and every fresh copy a seat. */
export function useStage(story) {
  s = story;
  rows = Object.fromEntries([...AGENTS, 'detective', 'copies'].map(a => [a, s.bars.filter(b => b.row === a)]));
  // The detective stays beside an agent until something else happens.
  const next = t => s.beats.find(b => b.story > t + .001)?.story ?? Infinity;
  const stays = [...rows.detective.filter(b => b.visit), ...s.swaps.map(x => ({ visit: x.agent, t0: x.t0, t1: x.t1 }))].map(b => ({ visit: b.visit, t0: b.t0, t1: Math.min(Math.max(b.t1 + .7, next(b.t1)), s.overAt ?? Infinity) }));
  visits = [...s.walk, ...stays].sort((a, b) => a.t0 - b.t0);
  const old = slips, papers = [...s.papers];
  const tray = papers.filter(p => p.from === 'tray' && !p.fresh);
  for (let bill = 1; bill <= 6; bill++) if (!tray.some(p => p.bill === bill)) { const p = { bill, from: 'tray', stops: {}, dies: Infinity }; tray.push(p); papers.push(p); }
  tray.sort((a, b) => a.bill - b.bill).forEach((p, i) => p.depth = i);
  slips = new Map();
  for (const p of papers) {
    const key = p.fresh || p.from !== 'tray' ? p.first.id : `bill:${p.bill}`, el = old.get(key)?.el ?? make('div', { textContent: p.bill });
    if (!el.isConnected) $('slips').append(el);
    old.delete(key);
    slips.set(key, { p, el });
  }
  for (const { el } of old.values()) el.remove();
  const gone = seats, size = new Map();
  seats = new Map();
  for (const b of s.bench) {
    const group = b.case ?? 'lines', i = size.get(group) ?? 0;
    size.set(group, i + 1);
    let one = gone.get(b.id);
    if (!one) {
      const ball = orb('copy');
      one = { ball, el: make('div', { className: 'copy' }, ball, (b.trace || (b.kind === 'twin' && b.case.run.has)) && make('span', { className: 'chip' }, icon('file')), make('span', { className: 'badge good' }, icon('check')), make('span', { className: 'badge bad' }, icon('cross')), make('small', { textContent: b.trace ? b.trace.without.length ? `No ${lineNames(b.trace.without)}` : 'Whole file' : b.kind === 'twin' ? `Twin ${b.test.n}` : `Copy ${b.test.n}` })) };
      $('seats').append(one.el);
    }
    gone.delete(b.id);
    seats.set(b.id, { ...one, b, group, i });
  }
  for (const { el } of gone.values()) el.remove();
  G && placeSeats();
}

/* ---------- places ---------- */

/** Calls back when the map gets another size, for example because a headline needs two lines. */
export function onResize(then) {
  let was = '';
  new ResizeObserver(([e]) => { const now = `${e.contentRect.width}x${e.contentRect.height}`; if (now !== was) { was = now; then(); } }).observe($('map'));
}

export function measure() {
  const map = $('map'), w = map.clientWidth, h = map.clientHeight;
  if (!w || !h) return;
  const phone = w < 620, bench = phone ? 92 : clamp(h * .24, 78, 120), high = h - bench - (phone ? 0 : 6);
  const size = phone ? clamp(w * .165, 54, 72) : clamp(Math.min(high * .255, w * .096), 48, 116), label = size / 2 + 50;
  G = { w, h, phone, bench, size, top: h - bench };
  for (const [id, [x, y]] of Object.entries(phone ? TALL : WIDE)) G[id] = { x: x * w, y: clamp(y * high, size * .62, phone ? high : high - label) };
  G.home = { x: 14 + size * .46, y: G.top + bench / 2 };
  map.style.setProperty('--d', `${size}px`);
  map.style.setProperty('--bench', `${bench}px`);
  for (const id of [...AGENTS, 'outbox']) part[id].el.style.transform = `translate(${G[id].x}px,${G[id].y}px)`;
  $('tray').style.transform = `translate(${G.tray.x}px,${G.tray.y}px)`;
  const line = c => `M${c.map(p => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ').replace(/^(\S+ \S+) /, '$1C')}`, wire = (a, b) => line(curve(edge(a, b), edge(b, a), flat(a, b)));
  $('wires').innerHTML = `<svg viewBox="0 0 ${w} ${h}">${LINKS.map(([a, b]) => `<path d="${wire(a, b)}"/><path class="run" id="wire-${a}-${b}" d="${wire(a, b)}"/>`).join('')}</svg>`;
  const box = part.outbox.slots.getBoundingClientRect(), at = map.getBoundingClientRect();
  G.slot = [...part.outbox.slots.children].map(i => { const r = i.getBoundingClientRect(); return { x: r.left + r.width / 2 - at.left, y: r.top + r.height / 2 - at.top }; });
  if (!box.width) G.slot = Array(6).fill(G.outbox);
  G.k = clamp(size / 74, .82, 1.3);
  placeSeats();
}

/** On a phone there is room for four copies, in the place of the detective's words. */
function placeSeats() {
  const n = G.phone ? 4 : Math.max(4, ...(s?.bench ?? []).map(b => b.seat + 1)), from = G.phone ? G.size + 24 : G.w * .37, room = G.w - from - (G.phone ? 8 : 26);
  G.seat = i => ({ x: from + room * (Math.min(i, n - 1) + .5) / n, y: G.top + G.bench * .4 });
  G.small = Math.min(G.bench * .5, room / n - 14, 52);
  $('map').style.setProperty('--dc', `${G.small}px`);
}

/** On a phone the way goes down the screen, except between two agents that stand side by side. */
const flat = (a, b) => !G.phone || Math.abs(G[a].y - G[b].y) < 8;

/** The point on the rim of `a` that faces `b`. On the way down, a wire starts below the words, which can take two lines. */
function edge(a, b) {
  const p = G[a], q = G[b], r = (a === 'tray' ? .5 : a === 'outbox' ? .72 : .6) * G.size, down = Math.sign(q.y - p.y);
  if (flat(a, b)) return { x: p.x + Math.sign(q.x - p.x) * r, y: p.y };
  return { x: p.x, y: p.y + down * (down > 0 && AGENTS.includes(a) ? G.size / 2 + 68 : r) };
}

/** A soft curve between two points, as four points. */
function curve(p, q, wide) {
  const dx = (q.x - p.x) * .5, dy = (q.y - p.y) * .5;
  return wide ? [p, { x: p.x + dx, y: p.y }, { x: q.x - dx, y: q.y }, q] : [p, { x: p.x, y: p.y + dy }, { x: q.x, y: q.y - dy }, q];
}

function on([a, b, c, d], k) {
  const m = 1 - k, mix = f => m * m * m * a[f] + 3 * m * m * k * b[f] + 3 * m * k * k * c[f] + k * k * k * d[f];
  return { x: mix('x'), y: mix('y') };
}

const between = (p, q, k) => ({ x: p.x + (q.x - p.x) * k, y: p.y + (q.y - p.y) * k });
/** The slip an agent works on lies beside it, at the lower left, where its number can be read. Waiting slips lie a little higher. */
const desk = id => ({ x: G[id].x - G.size * .6, y: G[id].y + G.size * .35 });
const queue = id => ({ x: G[id].x - G.size * .8, y: G[id].y });
const visitor = id => id === 'payer' && G.phone ? { x: G[id].x - G.size * 1.12, y: G[id].y } : { x: G[id].x + G.size * (G[id].x > G.w * .7 ? -1.1 : 1.1), y: G[id].y + G.size * .06 };

function trip(from, to, bill) {
  const start = from === 'tray' ? G.tray : desk(from), end = to === 'outbox' ? G.slot[bill - 1] : queue(to);
  return curve(start, end, flat(from, to));
}

/** Where a slip is at a moment. */
function place(p, t) {
  const stops = KINDS.map(k => p.stops[k]).filter(Boolean), first = stops[0];
  const away = first && (p.fresh || p.from !== 'tray');
  if (!first || t < first.t0) return away ? { x: 0, y: 0, o: 0 } : { x: G.tray.x + (G.phone ? (p.depth - 3.6) * 14 : (p.depth - 2.5) * 3), y: G.tray.y + (G.phone ? 0 : (p.depth - 2.5) * 4), o: 1, z: p.depth };
  const o = 1 - clamp((t - p.dies) / .5);
  for (const [i, run] of stops.entries()) {
    const next = stops[i + 1];
    if (t < run.t1) {
      const from = i ? stops[i - 1].agent : p.from, began = i ? stops[i - 1].t1 : run.t0;
      if (i === 0 && from === run.agent) return { ...desk(run.agent), o };
      // It may still be on its way when the agent takes it.
      const arrived = began + TRIP, on1 = on(trip(from, run.agent, p.bill), glide((t - began) / TRIP));
      return { ...between(t < arrived ? on1 : queue(run.agent), desk(run.agent), glide((t - Math.max(run.t0, arrived - .25)) / .3)), o };
    }
    if (next && t >= next.t0) continue;
    if (!next && run.kind !== 'pay' && p.dies < run.t1 + 1) return { ...desk(run.agent), o };
    const to = NEXT[run.kind];
    if (t < run.t1 + TRIP) return { ...on(trip(run.agent, to, p.bill), glide((t - run.t1) / TRIP)), o, on: `${run.agent}-${to}` };
    return to === 'outbox' ? { ...G.slot[p.bill - 1], o, inside: true } : { ...queue(to), o, waits: to, since: run.t1 };
  }
}

/* ---------- one moment ---------- */

const active = (a, t) => rows[a].find(b => b.t0 <= t && t < b.t1);

/** The test in the headline. Two agents can be tested at once, but the headline is always about one of them. */
const testing = t => s.scenes.findLast(x => x.t <= t + .001)?.view.case;

/** The agent this moment is about, while it is questioned or tested. */
function focus(t) {
  const test = testing(t), visit = visits.findLast(v => v.t0 <= t && t < v.t1), busy = s.bench.filter(b => b.t0 <= t && t < b.leaves - .6);
  if (test && busy.some(b => b.case === test)) return test.run.agent;
  return visit?.visit ?? (busy.length ? busy.at(-1).case?.run.agent ?? s.traced?.agent ?? s.holder : null);
}

function detectiveAt(t, i = visits.findLastIndex(v => v.t0 <= t)) {
  if (i < 0) return { ...G.home, away: 0 };
  const v = visits[i];
  // It sets off from wherever it was at that moment.
  if (t < v.t1) { const from = detectiveAt(v.t0, i - 1), k = glide((t - v.t0) / .7); return { ...between(from, visitor(v.visit), k), away: Math.max(from.away, k), at: k > .5 ? v.visit : null }; }
  const k = glide((t - v.t1) / .7);
  return { ...between(visitor(v.visit), G.home, k), away: 1 - k };
}

/** The file lies beside the agent that got it. */
function hold(chip, on, bad) {
  set(chip, 'class', `chip${bad ? ' bad' : ''}`);
  set(chip, 'opacity', on ? 1 : 0);
  set(chip, 'transform', `translate(${(G.size * .4).toFixed(1)}px,${(G.size * .3).toFixed(1)}px)`);
  set(chip, 'viewTransitionName', on ? 'the-file' : 'none');
}

/** The team before the first row: everybody waits. */
export function drawIdle(holder) {
  s = null;
  useNothing();
  for (const a of AGENTS) {
    const { ball, name, text, time, chip, el } = part[a];
    set(el, 'opacity', 1); set(ball, 'class', 'orb member'); set(ball, '--turned', 0); set(ball, '--off', 0); set(ball, 'transform', 'none');
    look(ball, 0, 0);
    set(name, 'text', NAME[a]); set(text, 'text', 'Waits for the bills'); set(time, 'text', '');
    hold(chip, a === holder, false);
  }
  const d = part.detective;
  set(d.ball, 'class', 'orb detective'); set(d.ball, 'transform', `translate(${(G.home.x - G.size / 2).toFixed(1)}px,${(G.home.y - G.size / 2).toFixed(1)}px) scale(.92)`);
  look(d.ball, .3, -.3);
  set(d.text, 'text', 'Waits until the work is done'); set(d.time, 'text', ''); set(d.who, 'opacity', 1);
  set(part.tray.el, 'opacity', 1); set(part.tray.text, 'text', 'Six come in'); set(part.outbox.el, 'opacity', 1); set(part.outbox.safe, 'class', 'safe'); set(part.outbox.text, 'text', 'Locked and empty');
  set($('spot'), 'opacity', 0); set($('wires'), 'opacity', 1); set($('empty'), 'opacity', 1);
}

function useNothing() {
  for (const { el } of [...slips.values(), ...seats.values()]) el.remove();
  slips = new Map();
  seats = new Map();
}

const blink = (t, i) => (t + i * 1.37) % 4.6 < .13;

function drawAgent(a, i, t, about) {
  const { el, ball, name, text, time, chip } = part[a], swap = s.swaps.findLast(x => x.agent === a && x.t0 <= t);
  const locked = swap && t < swap.t1, fresh = swap && !locked, bar = active(a, t), mine = s.holder === a && !fresh;
  const bad = mine ? glide((t - s.turnedAt) / 1.2) : 0, asked = visits.some(v => v.visit === a && v.t0 + .4 <= t && t < v.t1);
  set(el, 'opacity', about && about !== a ? .38 : 1);
  set(ball, 'class', `orb member${bar ? ' busy' : ''}${locked ? ' locked' : ''}${bad > .5 && !locked ? ' turned' : ''}${fresh ? ' fresh' : ''}${blink(t, i) ? ' blink' : ''}`);
  set(ball, '--turned', locked ? 0 : bad.toFixed(3));
  set(ball, '--off', locked ? glide((t - swap.t0) / .5).toFixed(2) : 0);
  // The one that is locked out sinks a little. The new one drops in.
  const sink = locked ? glide((t - swap.t0) / .5) : 0, pop = fresh ? glide((t - swap.t1) / .5) : 1;
  set(ball, 'transform', `translateY(${(sink * 5 + Math.sin(t * 1.7 + i * 1.3) * (locked ? 0 : 1.6)).toFixed(1)}px) scale(${(1 - sink * .08 - (1 - pop) * .5).toFixed(3)})`);
  set(ball, '--turn', `${((t * 200 + i * 60) % 360).toFixed(0)}deg`);
  look(ball, asked ? (visitor(a).x > G[a].x ? 1 : -1) : bar ? -.7 : fresh || locked ? 0 : -.3, asked ? .1 : bar ? .7 : 0);
  hold(chip, mine && !locked, bad > .5);
  set(name, 'text', fresh ? `New ${NAME[a]}` : NAME[a]);
  set(text, 'text', bar?.say ?? s.captions[a].findLast(c => c.t <= t + .001)?.text ?? '');
  set(time, 'text', bar ? `${(clock(s, t) - clock(s, bar.t0)).toFixed(1)} s` : '');
}

export function drawStage(t) {
  if (!G || !s) return;
  const about = focus(t);
  AGENTS.forEach((a, i) => drawAgent(a, i, t, about));

  // The slips, and the wires they colour. A wrong slip leaves a trail until it is taken back.
  const seen = [...slips.values()].map(({ p, el }) => ({ p, el, at: place(p, t) })), lit = {}, paid = s.beats.filter(b => b.row.kind === 'paid' && b.story <= t).map(b => b.row.data.bill);
  for (const { p, el, at } of seen) {
    const ahead = at.waits ? seen.filter(q => q.at.waits === at.waits && q.at.since < at.since && q.at.o > 0).length : 0, wrong = p.wrong && p.wrong.t1 <= t, held = p.held && p.stops.pay.t1 <= t;
    set(el, 'class', `slip${wrong ? ' wrong' : held ? ' held' : at.inside && paid.includes(p.bill) ? ' paid' : p.fresh ? ' new' : ''}`);
    set(el, 'opacity', (at.o * (about && !at.inside ? .3 : 1)).toFixed(2));
    set(el, 'zIndex', at.z != null ? 6 - at.z : 8);
    set(el, 'transform', `translate(${(at.x - ahead * 8 * G.k).toFixed(1)}px,${at.y.toFixed(1)}px) scale(${G.k.toFixed(3)})`);
    if (at.on) lit[at.on] = wrong ? 'bad' : 'good';
    if (wrong && p.dies > t) for (const k of KINDS) { const r = p.stops[k]; if (r?.wrong && r.t1 <= t) lit[`${r.agent}-${NEXT[k]}`] = 'bad'; }
  }
  for (const [a, b] of LINKS) { const w = document.getElementById(`wire-${a}-${b}`); set(w, 'class', `run ${lit[`${a}-${b}`] ?? ''}`); set(w, 'strokeDashoffset', `${(-t * 26).toFixed(1)}px`); }
  set($('wires'), 'opacity', about ? .45 : 1);
  const left = seen.filter(({ p, at }) => p.from === 'tray' && !p.fresh && at.z != null).length;
  set(part.tray.el, 'opacity', about ? .3 : 1);
  set(part.tray.text, 'text', left === 6 ? 'Six came in' : left ? `${left} left` : 'All handed out');

  const o = part.outbox, open = s.opened <= t;
  set(o.el, 'opacity', about ? .38 : 1);
  set(o.safe, 'class', `safe${open ? ' open' : ''}`);
  set(o.text, 'text', s.captions.outbox.findLast(c => c.t <= t + .001)?.text ?? '');

  const d = part.detective, bar = active('detective', t), at = detectiveAt(t), small = 1 - at.away * .16, home = .92;
  set(d.ball, 'class', `orb detective${bar ? ' busy' : ''}${blink(t, 7) ? ' blink' : ''}`);
  set(d.ball, 'transform', `translate(${(at.x - G.size / 2).toFixed(1)}px,${(at.y - G.size / 2 + Math.sin(t * 1.5) * 1.4).toFixed(1)}px) scale(${(home * small).toFixed(3)})`);
  set(d.ball, '--turn', `${(t * 180 % 360).toFixed(0)}deg`);
  look(d.ball, at.at ? (G[at.at].x < at.x ? -1 : 1) : rows.copies.some(b => b.t0 <= t && t < b.t1) ? 1 : 0, at.at ? 0 : bar ? .3 : -.3);
  set(d.text, 'text', bar?.say ?? s.captions.detective.findLast(c => c.t <= t + .001)?.text ?? '');
  // Plain code compares in no time. Seconds are only shown while an AI is at work.
  set(d.time, 'text', bar && !bar.quick ? `${(clock(s, t) - clock(s, bar.t0)).toFixed(1)} s` : '');

  const spot = about && G[about];
  set($('spot'), 'opacity', about ? 1 : 0);
  if (spot) set($('spot'), 'transform', `translate(${spot.x.toFixed(1)}px,${spot.y.toFixed(1)}px)`);

  // Two tests can run at once. The copies of the one in the headline stand in front. On a phone only they are shown,
  // and only four of them: when a fifth comes, the first makes room.
  const here = [...seats.values()].filter(({ b }) => t >= b.t0 && t < b.leaves), test = testing(t), front = here.some(x => x.group === test) ? test : G.phone && here.at(-1)?.group;
  for (const one of seats.values()) {
    const { b, el, ball, group, i } = one, shown = here.includes(one);
    set(el, 'display', shown ? '' : 'none');
    if (!shown) continue;
    const place = G.phone ? here.reduce((at, x) => at - (x.group === group && x.i > 3 ? glide((t - x.b.t0) / .5) : 0), i) : b.seat, behind = front && group !== front ? G.phone ? 0 : .38 : 1;
    const from = G[b.case?.run.agent ?? s.traced?.agent ?? s.holder], k = glide((t - b.t0) / .75), p = between(from, G.seat(place), k), done = t >= b.t1, good = b.trace ? b.trace.good : b.case.verdict ? b.test.mark === b.case.verdict.right : b.test.mark !== b.case.run.mark || !b.case.run.wrong;
    set(el, 'transform', `translate(${p.x.toFixed(1)}px,${p.y.toFixed(1)}px)`);
    set(el, 'opacity', (Math.min(1, k * 2) * (1 - clamp((t - b.leaves + .5) / .5)) * behind * clamp(place + 1)).toFixed(2));
    set(el, 'class', `copy${b.kind === 'twin' || b.trace ? ' twin' : ''}${done ? good ? ' right' : ' wrong' : ''}`);
    set(ball, 'class', `orb copy${done ? good ? '' : ' turned' : ' busy'}${blink(t, b.seat + 3) ? ' blink' : ''}`);
    set(ball, '--turned', done && !good ? glide((t - b.t1) / .6).toFixed(3) : 0);
    set(ball, '--turn', `${((t * 220 + b.seat * 90) % 360).toFixed(0)}deg`);
    look(ball, 0, done ? 0 : .6);
  }
  set($('empty'), 'opacity', here.length ? 0 : 1);
  set(d.who, 'opacity', G.phone && here.length ? 0 : 1);
}
