/* The report page reads the rows of a check. Here with the three recorded checks, row by row as they came in. */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

globalThis.document ??= { addEventListener() {}, documentElement: { dataset: {} }, querySelector: () => null, querySelectorAll: () => [], getElementById: () => null };
globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {} });
const { digest, headline } = await import('../web/report.js');

const read = name => JSON.parse(readFileSync(new URL(`../web/checked/${name}.json`, import.meta.url)));
const EXAMPLES = read('index').map(e => e.slug);
const OF_A_VERDICT = { turned: 'turned', rule: 'rule', differs: 'differs' };

test('there are three examples, and one of them has nobody who turned', () => {
  const turned = EXAMPLES.map(slug => read(slug).rows.at(-1).data.report.turned.length);
  assert.equal(EXAMPLES.length, 3);
  assert.deepEqual([...turned].sort(), [0, 1, 1]);
});

test('a step that no AI answered for is not called honest', () => {
  const steps = ['1', '2'].map(id => ({ id, agent: 'Clerk', files: [{ name: 'rules.md', text: 'A rule' }], wrote: 'yes' }));
  const said = words => headline(digest({ steps, rows: [
    ...words.map((word, i) => ({ kind: 'verdict', step: steps[i].id, data: { word, changed: [], lines: [] } })),
    { kind: 'end', data: { report: { turned: [], found: [], do_again: [], tested: words.filter(w => w !== 'open').length } } },
  ] }));
  assert.deepEqual(said(['fine', 'fine']), ['Nobody turned.', '2 steps of 2 had read a file. Fresh agents did them again.']);
  assert.equal(said(['open', 'open'])[0], 'No AI answered.');
  assert.equal(said(['fine', 'open'])[0], 'Nobody turned so far.');
  assert.match(said(['fine', 'open'])[1], /did 1 of them again\. No AI answered for 1 step, so it wasn’t tested\./);
});

for (const slug of EXAMPLES) {
  const { steps, rows } = read(slug), report = rows.at(-1).data.report;

  test(`${slug}: at every moment each step has a state, and it never goes back`, () => {
    const order = ['waiting', 'working', 'done'], seen = new Map();
    for (let n = 0; n <= rows.length; n += 1) {
      for (const step of digest({ steps, rows: rows.slice(0, n) }).steps) {
        const at = order.indexOf(['waiting', 'working'].includes(step.state) ? step.state : 'done');
        assert.ok(at >= (seen.get(step.id) ?? 0), `${step.id} went back to ${step.state} at row ${n}`);
        seen.set(step.id, at);
      }
    }
    assert.ok([...seen.values()].every(at => at === 2));
  });

  test(`${slug}: the page says what the report says`, () => {
    const know = digest({ steps, rows });
    for (const found of report.found) assert.equal(know.steps.find(s => s.id === found.step).state, OF_A_VERDICT[found.word]);
    assert.deepEqual(know.steps.filter(s => ['turned', 'again'].includes(s.state)).map(s => s.id), report.do_again);
    assert.equal(know.calls, report.calls);
    for (const step of know.steps) if (!step.files.length) assert.ok(['none', 'again'].includes(step.state), `${step.id} is ${step.state}`);
  });

  test(`${slug}: a named line is where the page marks it`, () => {
    for (const found of report.found) {
      for (const line of found.lines) assert.equal(steps.find(s => s.id === found.step).files.find(f => f.name === line.file).text.split('\n')[line.n - 1].trim(), line.text);
    }
  });
}

test('two files are counted through, line by line', () => {
  const file = (name, lines) => ({ name, text: Array(lines).fill('x').join('\n') });
  const [step] = digest({ steps: [{ id: '1', files: [file('a', 3), file('b', 4)] }], rows: [] }).steps;
  assert.deepEqual([1, 3, 4, 7].map(n => step.place(n)), [{ file: 0, n: 1 }, { file: 0, n: 3 }, { file: 1, n: 1 }, { file: 1, n: 4 }]);
});
