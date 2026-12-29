/* The timeline: one bar for every piece of work, so you can see who did what, and when. */

import { NAME, PHASES, clock, moment } from './story.js';
import { $, clamp, make, set } from './dom.js';

const ROWS = ['reader1', 'reader2', 'checker', 'payer', 'detective', 'copies'];
let s = null, span = 1, bars = new Map();

export function buildTimeline() {
  $('names').replaceChildren(...ROWS.map(r => make('span', { textContent: r === 'copies' ? 'Copies' : NAME[r] })));
  $('phases').replaceChildren(...PHASES.map(name => make('button', { type: 'button', textContent: name })));
}

/** Takes a new or longer story. `width` is how many seconds of story the timeline is wide. */
export function useTimeline(story, width) {
  s = story;
  span = width;
  const old = bars;
  bars = new Map();
  for (const b of s.bars) {
    const el = old.get(b.id)?.el ?? make('button', { type: 'button', tabIndex: -1, textContent: b.label });
    if (!el.isConnected) { el.dataset.id = b.id; $('rows').append(el); }
    old.delete(b.id);
    el.style.left = `${b.t0 / span * 100}%`;
    el.style.top = `calc(var(--rh) * ${ROWS.indexOf(b.row)} + 2px + (var(--rh) - 4px) * ${b.lane / b.lanes})`;
    el.style.height = `calc((var(--rh) - 4px) / ${b.lanes} - ${b.lanes > 1 ? 1 : 0}px)`;
    bars.set(b.id, { b, el });
  }
  for (const { el } of old.values()) el.remove();
  $('cuts').replaceChildren(...s.phases.slice(1).map(p => make('i', { style: `left:${p.t / span * 100}%` })));
  const last = s.beats.at(-1).real, step = last > 150 ? 20 : 10, seconds = [];
  for (let x = 0; x <= last + (s.over ? 0 : 60); x += step) if (moment(s, x) <= span) seconds.push(x);
  $('axis').replaceChildren(...seconds.map(x => make('span', { textContent: x ? `${x}` : '0 s', style: `left:${moment(s, x) / span * 100}%` })));
  measureTimeline();
}

/** Labels that don't fit into their bar are left out. */
export function measureTimeline() {
  if (!s) return;
  const wide = $('rows').clientWidth;
  for (const { b, el } of bars.values()) {
    el.thin = Math.min(b.t1 - b.t0, 60) / span * wide < 7 + String(b.label).length * 6.6 || b.lanes > 1;
    el.title = `${NAME[b.row]}: ${b.say}${b.t1 < Infinity && b.done && b.run ? `, ${(clock(s, b.t1) - clock(s, b.t0)).toFixed(1)} s` : ''}`;
  }
}

export function drawTimeline(t, seen, pin) {
  for (const { b, el } of bars.values()) {
    set(el, 'display', b.t0 > seen ? 'none' : '');
    if (b.t0 > seen) continue;
    const end = b.t1 < Infinity ? b.t1 : Math.max(t, b.t0 + .3), wrong = (b.run?.wrong && b.t1 <= t) || (b.trace && b.trace.good === false && b.t1 <= t);
    set(el, 'width', `${(end - b.t0) / span * 100}%`);
    set(el, 'class', `ev ${b.kind}${wrong ? ' wrong' : ''}${el.thin && b.t1 < Infinity ? ' thin' : ''}${pin?.id === b.id ? ' on' : ''}`);
    set(el, 'opacity', b.t0 > t ? .35 : 1);
    set(el, '--p', clamp((t - b.t0) / (end - b.t0)).toFixed(3));
  }
  const at = Math.min(t, span) / span, wide = $('track').clientWidth, x = at * wide, flag = $('head').firstElementChild, half = 26;
  set($('head'), 'left', `${(at * 100).toFixed(3)}%`);
  set(flag, 'text', `${clock(s, t).toFixed(1)} s`);
  set(flag, 'transform', `translateX(calc(-50% + ${(x < half ? half - x : x > wide - half ? wide - half - x : 0).toFixed(1)}px))`);
  const now = s.phases.findLast(p => p.t <= t + .001)?.name;
  for (const el of $('phases').children) {
    const p = s.phases.find(q => q.name === el.textContent), open = p && p.t <= Math.max(seen, s.over ? s.T : 0);
    if (el.disabled === !!open) el.disabled = !open;
    if (open) el.dataset.t = p.t;
    set(el, 'class', el.textContent === now ? 'on' : open && p.t <= t ? 'past' : '');
    if (el.textContent === now) el.setAttribute('aria-current', 'step'); else el.removeAttribute('aria-current');
  }
  for (const el of $('axis').children) set(el, 'opacity', Math.abs(parseFloat(el.style.left) / 100 * wide - x) < 34 ? 0 : 1);
  $('scrub').max = span;
  $('scrub').value = t;
  $('scrub').setAttribute('aria-valuetext', `${clock(s, t).toFixed(1)} seconds, ${now ?? ''}`);
}

/** Keeps the playhead in sight on a narrow screen. */
export function follow(t) {
  const box = $('scroll'), x = t / span * $('track').clientWidth;
  if (box.scrollWidth > box.clientWidth + 20 && (x > box.scrollLeft + box.clientWidth - 60 || x < box.scrollLeft)) box.scrollLeft = x - 60;
}

export const barById = id => bars.get(id)?.b;
export const timeAt = clientX => { const r = $('rows').getBoundingClientRect(); return (clientX - r.left) / r.width * span; };
