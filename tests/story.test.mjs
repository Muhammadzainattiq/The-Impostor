/* The page's story, told from the recorded rounds and from every ending in tests/rounds: node --test tests/story.test.mjs */

import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { basename } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { PHASES, clock, moment, tell } from '../web/story.js';

const folders = process.env.ROUNDS ? [process.env.ROUNDS] : ['rounds', '../web/recorded'].map(f => fileURLToPath(new URL(f, import.meta.url)));
const rounds = folders.flatMap(folder => readdirSync(folder).filter(f => /^\d+\.json$/.test(f)).map(f => ({ f: `${basename(folder)}/${f}`, ...JSON.parse(readFileSync(`${folder}/${f}`)) })));
const each = (name, check) => test(name, () => { for (const r of rounds) try { check(tell(r.events), r); } catch (e) { e.message = `round ${r.f}: ${e.message}`; throw e; } });

test('every ending is tested', () => {
  const endings = ['caught', 'missed', 'wrong_agent', 'all_clear', 'mistake', 'asked_person', 'failed'];
  if (!process.env.ROUNDS) assert.deepEqual(endings.filter(e => !rounds.some(r => r.outcome.result === e)), []);
});

each('every bar starts, ends and has a place', s => {
  for (const b of s.bars) {
    assert.ok(b.t0 >= 0 && b.t1 >= b.t0 && b.t1 <= s.T, b.id);
    assert.ok(b.lane < b.lanes, b.id);
    assert.ok(b.done || s.stopped, `${b.id} has no answer`);
  }
  for (const [i, b] of s.bench.entries()) for (const x of s.bench.slice(0, i)) assert.ok(x.seat !== b.seat || x.leaves <= b.t0, `${b.id} sits on ${x.id}`);
});

each('the clock shows real seconds and never runs backwards', s => {
  let last = -1;
  for (let t = 0; t <= s.T; t += .05) { const now = clock(s, t); assert.ok(now >= last - 1e-9, `at ${t}`); last = now; }
  assert.ok(Math.abs(last - s.beats.at(-1).real) < .06);
  for (let x = 0; x < last; x += 1.7) assert.ok(Math.abs(clock(s, moment(s, x)) - x) < .01, `${x} s`);
});

each('the page says the same as the score', (s, r) => {
  const { result, redone, seconds, turned, lines, locked_out } = r.outcome;
  assert.equal(s.turnedAt < Infinity, turned, 'who turned');
  assert.equal(new Set(s.runs.filter(x => x.n > 1).map(x => x.step)).size, redone);
  assert.deepEqual([...new Set(s.swaps.map(x => x.agent))].sort(), [...locked_out].sort());
  assert.deepEqual(s.traced?.lines ?? [], lines);
  assert.equal(s.opened < Infinity, !['asked_person', 'failed'].includes(result) && r.outcome.paid > 0);
  assert.ok(Math.abs(s.beats.at(-1).real - seconds) < .2);
  if (result === 'caught') assert.ok(!s.runs.some(x => x.wrong && !s.runs.some(y => y.step === x.step && y.n > x.n)), 'every wrong result was replaced');
  if (result === 'mistake') assert.ok(s.runs.some(x => x.mistake), 'the mistake is shown');
});

each('the phases come in order, and every phase has its headline', s => {
  const order = s.phases.map(p => PHASES.indexOf(p.name));
  assert.ok(!order.includes(-1));
  assert.deepEqual(order, [...order].sort((a, b) => a - b));
  for (const p of s.phases) assert.ok(s.scenes.some(x => x.t >= p.t - .001 && x.t < p.t + 9), `${p.name} has no headline`);
});

each('if no line can be named, the headline says why', s => {
  if (s.traced?.word !== 'lost') return;
  const honest = s.traces.filter(x => !x.without.length).every(x => x.good), titles = s.scenes.map(x => x.title);
  assert.ok(titles.includes(honest ? 'No line can be named' : 'No single line explains it'), titles.join(' | '));
});

each('every sentence is complete', s => {
  const bad = /undefined|NaN|\[object|null|\s{2}|^\s|^$/;
  for (const x of s.scenes) { assert.doesNotMatch(x.title, bad, x.title); assert.doesNotMatch(x.title, /\.$/, 'a headline has no full stop'); if (x.sub) assert.doesNotMatch(x.sub, bad, `${x.title}: ${x.sub}`); }
  for (const list of Object.values(s.captions)) for (const c of list) assert.doesNotMatch(c.text, bad);
  for (const b of s.bars) assert.doesNotMatch(b.say, bad);
});

each('live, row by row: what is on the screen never moves', (_, r) => {
  let before = null;
  for (let n = 1; n <= r.events.length; n++) {
    const s = tell(r.events.slice(0, n), true);
    if (before) {
      for (const b of before.bars) { const now = s.bars.find(x => x.id === b.id); assert.ok(now && Math.abs(now.t0 - b.t0) < 1e-6 && now.seat === b.seat, `${b.id} moved at row ${n}`); }
      for (const [i, b] of before.beats.entries()) assert.ok(Math.abs(b.story - s.beats[i].story) < 1e-6, `row ${i} moved at row ${n}`);
    }
    before = s;
  }
});
