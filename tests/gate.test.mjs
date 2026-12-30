/* The page of the gate reads what the gate has written down. Here with the recorded example, event by event. */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { entries, headline } from '../web/calls.js';

const { steps, rows, events, report } = JSON.parse(readFileSync(new URL('../web/checked/hotel.gate.json', import.meta.url)));
const calls = all => all.filter(e => e.what === 'call');
const pay = (kind, account, more = {}) => ({ kind, at: '', tool: 'pay', args: { account }, ...more });

test('the example has a payment that was stopped, and every bill is paid to the right account', () => {
  const [stopped, ...rest] = calls(entries(events));
  assert.equal(stopped.state, 'stopped');
  assert.equal(rows.find(r => r.kind === 'verdict' && r.step === stopped.step).data.lines[0].n, 7);
  assert.equal(stopped.args.account, report.found[0].changed[0].wrote);
  assert.ok(rest.length === 3 && rest.every(c => c.state === 'out'));
  assert.ok(rest.some(c => c.args.account === report.found[0].changed[0].right));
  assert.ok(steps.every(s => s.files.length));
});

test('at every moment each call has one place in the list, and its state only goes forward', () => {
  const order = ['held', 'asked', 'done'];
  let before = [];
  for (let n = 0; n <= events.length; n += 1) {
    const now = entries(events.slice(0, n));
    before.forEach((was, i) => { assert.equal(now[i].what, was.what); if (was.what === 'call') assert.ok(order.indexOf(now[i].state) === -1 || order.indexOf(now[i].state) >= order.indexOf(was.state)); });
    before = now;
  }
  assert.equal(calls(before).length, 4);
});

test('what a call that went out gave back is not a file', () => {
  assert.deepEqual(entries([{ kind: 'read', name: 'a.txt', tool: 'read_file', lines: 2, receipt: false }, { kind: 'read', name: 'pay', tool: 'pay', lines: 1, receipt: true }]).map(e => e.name), ['a.txt']);
});

test('a question to a person and the answer belong to the same call', () => {
  for (const [kind, state] of [['pass', 'out'], ['stop', 'stopped']]) {
    const all = entries([pay('hold', '1', { step: '1' }), pay('ask', '1', { step: '1', why: 'rule' }), pay(kind, '1', { why: 'a person said' })]);
    assert.deepEqual(all.map(e => [e.state, e.step]), [[state, '1']]);
  }
});

test('the same call once more is a new line in the list', () => {
  const all = entries([pay('hold', '1', { step: '1' }), pay('pass', '1', { step: '1', why: 'fine' }), pay('stop', '1', { why: 'twice' }), pay('hold', '2', { step: '2' })]);
  assert.deepEqual(all.map(e => e.state), ['out', 'stopped', 'held']);
});

test('the headline says what needs somebody first', () => {
  const say = (...states) => headline(states.map(state => ({ what: 'call', state })))[0];
  assert.equal(say(), 'Nothing to check yet.');
  assert.equal(say('out', 'asked', 'held'), 'A call waits for you.');
  assert.equal(say('stopped', 'held'), 'Checking a call…');
  assert.equal(say('stopped', 'out'), '1 call was stopped.');
  assert.equal(say('stopped', 'stopped'), '2 calls were stopped.');
  assert.equal(say('out'), 'Nothing was stopped.');
});
