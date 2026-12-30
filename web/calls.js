/* What happened at the gate, as the list on its page: a file that the agent has read, or a call and what became of it. */

const NOW = { pass: 'out', stop: 'stopped', ask: 'asked' }, OPEN = ['held', 'asked'];
export const count = (n, thing) => `${n} ${thing}${n === 1 ? '' : 's'}`;

/** A call is one entry, from the moment it is held until it has gone out or was stopped. */
export function entries(events) {
  const all = [];
  for (const { kind, at, tool, args, step, why, seconds, name, lines, receipt } of events) {
    if (kind === 'read' && !receipt) all.push({ what: 'file', at, tool, name, lines });
    if (kind === 'hold') all.push({ what: 'call', at, tool, args, step, state: 'held' });
    if (!(kind in NOW)) continue;
    const same = JSON.stringify([tool, args]);
    let entry = all.findLast(e => e.what === 'call' && OPEN.includes(e.state) && JSON.stringify([e.tool, e.args]) === same);
    if (!entry) all.push(entry = { what: 'call', at, tool, args });
    Object.assign(entry, { state: NOW[kind], why, step: step ?? entry.step, seconds: seconds ?? entry.seconds });
  }
  return all;
}

/** The two sentences on top of the page, for somebody who watches their own gate. */
export function headline(all) {
  const calls = all.filter(e => e.what === 'call'), is = state => calls.filter(e => e.state === state), stopped = is('stopped').length, out = is('out').length;
  if (!calls.length) return ['Nothing to check yet.', 'The gate is ready. Give your agent its job, and every call that does something shows up here.'];
  if (is('asked').length) return ['A call waits for you.', 'The check can’t decide it. Your agent’s program is asking you.'];
  if (is('held').length) return ['Checking a call…', 'It goes out when fresh agents with the same files make the same call.'];
  const went = out ? `${count(out, 'call')} went out.` : 'No call went out.';
  return stopped ? [`${count(stopped, 'call')} ${stopped === 1 ? 'was' : 'were'} stopped.`, went] : ['Nothing was stopped.', went];
}
