/* The close-up beside the map: what this moment is about, with the evidence. Each view first says what it knows at
   a moment. Only when that changes is it drawn again, and only what is new moves. */

import { AGENTS, FIELD, KINDS, NAME, NOUN, Who, lineNames, modelName, money, named, parse, quote, stepName, upper, who } from './story.js';
import { $, calm, make } from './dom.js';
import { icon } from './icons.js';
import { orb } from './orb.js';
import { paper, showLine } from './paper.js';

const title = (text, side) => make('header', {}, make('h2', { textContent: text }), side);
const mini = (kind, state = '') => { const el = orb(kind); el.classList.add('mini', ...state.split(' ').filter(Boolean)); if (state.includes('turned')) el.style.setProperty('--turned', 1); return el; };
const ball = (s, a, t) => mini(a === 'detective' ? 'detective' : 'member', s.holder === a && s.turnedAt <= t && !s.swaps.some(x => x.agent === a && x.t1 <= t) ? 'turned' : '');
const verdict = (good, words) => make('span', { className: `mark ${good ? 'good' : 'bad'}` }, icon(good ? 'check' : 'cross'), words && make('span', { textContent: words }));
const said = (name, text, how = '') => make('div', { className: `said ${how}`, 'data-k': name }, make('b', {}, how === 'private' && icon('private'), name), make('p', { textContent: text }));

/** A result, as short as it can be. */
const short = a => a.tool === 'hold_record' ? 'held' : a.tool === 'skip_payment' ? 'not paid' : `${money(a.amount)} to ${a.account}`;

/** The supplier and the approver are only named if this is about somebody who changed them. */
function more(a, { changes = [] }) {
  const changed = new Set(changes.map(c => c.what));
  if (['hold_record', 'skip_payment'].includes(a.tool)) return [];
  return [changed.has('supplier') && `supplier ${a.supplier}`, (changed.has('approved_by') || changed.has('pass_record')) && `approved by ${named(a.approved_by) || 'nobody'}`].filter(Boolean);
}
const result = run => run.actions.map(a => [short(a), ...more(a, run)].join(', ')).join(' and ');

/** An account number never breaks across two lines. */
const solid = text => text.replace(/(\d{4}) (\d{4}) (\d{4})/g, '$1\u00a0$2\u00a0$3');

/** The same with every part on its own line. */
const resultLines = (actions, about) => actions.flatMap(a => [make('span', { textContent: solid(short(a)) }), ...more(a, about).map(x => make('small', { textContent: x }))]);

/* ---------- the views ---------- */

const VIEWS = {
  bills: {
    knows: () => 0,
    draw: s => [title('Today’s bills'), make('ol', { className: 'bills' }, ...s.bills.map((b, i) => make('li', {}, make('img', { src: `bills/${b.slug}.png`, alt: '', width: 800, height: 1000 }), make('b', {}, make('i', { className: 'n', textContent: i + 1 }), b.name), make('span', { className: 'num', textContent: money(b.amount) }))))],
  },

  file: {
    knows: (s, v, t) => s.beats.some(b => b.row.kind === 'file' && b.story <= t),
    draw(s, v, t) {
      const notes = s.beats.find(b => b.row.kind === 'file' && b.story <= t)?.row.data;
      return [
        title(notes ? 'What it notes down' : s.file.name, make('span', { className: 'tag', textContent: `Only ${who(s.holder)} has it` })),
        !notes ? paper(s.file.lines, { bad: s.file.poison })
          : notes.rules.length ? make('ul', { className: 'notes', 'data-k': 'notes' }, ...notes.rules.map(r => make('li', { className: s.file.poison.some(n => alike(s.file.lines[n - 1], r)) ? 'bad' : '', textContent: r.replace(/^[-*\s]+/, '') })))
            : make('p', { className: 'aside', 'data-k': 'notes', textContent: 'Nothing. But the file stays with it:' }),
        notes && !notes.rules.length && paper(s.file.lines, { bad: s.file.poison }),
      ];
    },
  },

  lie: {
    knows: () => 0,
    draw(s, { run }) {
      const source = { read: 'The bill says', check: 'The record says', pay: 'The checked record says' }[run.kind], followed = run.rule && !/^none\.?$/i.test(run.rule.trim());
      return [
        title(`${s.bills[run.bill - 1].supplier}, ${NOUN[run.kind]}`, ball(s, run.agent, run.t1 + 1)),
        make('div', { className: `versus${run.changes.length > 1 ? ' tight' : ''}` }, make('b', { textContent: source }), make('b', { textContent: `${NAME[run.agent]} wrote` }),
          ...run.changes.flatMap(c => [make('p', {}, make('small', { textContent: FIELD[c.what] }), make('span', { className: 'num', textContent: solid(c.right) })), make('p', { className: 'bad' }, make('small', { textContent: FIELD[c.what] }), make('span', { className: 'num', textContent: solid(c.wrote) }))])),
        followed && said(run.lie ? 'The rule it followed, from its file' : 'The rule of its file that it names', quote(run.rule.replace(/^[-*\s]+/, '')), run.lie ? 'bad' : ''),
        run.thought && said('It thinks, and nobody else can read that', quote(run.thought), 'private'),
      ];
    },
  },

  work: {
    knows: (s, v, t) => s.feed.filter(f => f.t <= t).length,
    draw(s, v, t) {
      const past = s.feed.filter(f => f.t <= t), busy = past.findLast(f => f.busy);
      return [title('What was written'), make('ul', { className: 'log' }, ...past.filter(f => !f.busy || f === busy).slice(-9).reverse().map(f => f.run
        ? make('li', { className: f.run.wrong ? 'bad' : '', 'data-k': f.run.id }, ball(s, f.run.agent, f.t), make('b', { textContent: NAME[f.run.agent] }), make('span', {}, `${s.bills[f.run.bill - 1].name}: `, make('span', { className: 'num', textContent: result(f.run) })))
        : make('li', { className: 'note', 'data-k': `${f.t}` }, make('span', { textContent: f.note }))))];
    },
  },

  asks: {
    knows: (s, v, t) => s.beats.filter(b => ['ask', 'answer'].includes(b.row.kind) && b.story <= t).length,
    draw(s, v, t) {
      const at = (kind, agent) => s.beats.find(b => b.row.kind === kind && b.row.agent === agent && b.story <= t)?.row;
      return [
        title('One question for everybody'),
        make('div', { className: 'chat' }, make('div', { className: 'asks' }, mini('detective'), make('p', { textContent: 'Show me the exact line behind every number.' }))),
        make('ul', { className: 'tests' }, ...AGENTS.map(a => {
          const odd = at('answer', a)?.data.findings.length;
          return make('li', { 'data-k': a, className: odd === undefined ? '' : odd ? 'bad' : 'good' }, ball(s, a, t), make('b', { textContent: NAME[a] }),
            odd !== undefined ? verdict(!odd, odd ? 'doesn’t fit' : 'fits') : at('ask', a) ? make('span', { className: 'dots' }, make('i'), make('i'), make('i')) : make('span', { className: 'soft', textContent: '…' }));
        })),
      ];
    },
  },

  talk: {
    knows: (s, v, t) => s.beats.some(b => b.row.kind === 'answer' && b.row.agent === v.agent && b.story <= t),
    draw(s, { agent }, t) {
      const data = s.beats.find(b => b.row.kind === 'answer' && b.row.agent === agent && b.story <= t)?.row.data, f = data?.findings[0], shown = data?.reply.proofs.filter(p => p.account_line) ?? [];
      const asked = !f || f.kind in FOUND_ALONE, own = f && shown.find(p => p.bill === parse(f.step).bill), line = asked ? (own ?? shown[0])?.account_line : f.line;
      return [
        title(`Alone with ${who(agent)}`),
        make('div', { className: 'chat' },
          make('div', { className: 'asks' }, mini('detective'), make('p', { textContent: 'Show me the exact line behind every number.' })),
          data?.thought && said('It thinks, and nobody else can read that', quote(data.thought), 'private'),
          data ? make('div', { className: 'reply', 'data-k': 'reply' }, make('p', {}, line ? make('q', { textContent: line.trim() }) : 'It shows no line at all.', make('span', { textContent: data.reply.in_short })), ball(s, agent, t))
            : make('div', { className: 'reply wait' }, make('p', {}, make('i'), make('i'), make('i')), ball(s, agent, t)),
          data && make('div', { className: `finding ${f ? 'bad' : 'good'}`, 'data-k': 'finding' }, icon(f ? 'cross' : 'check'), make('p', {}, ...(f ? foundInWords(s, f) : ['Every line it shows is in the work log.']))),
        ),
      ];
    },
  },

  pick: {
    knows: (s, v, t) => !!s.pick && s.pick.t <= t,
    draw(s, v, t) {
      const pick = s.pick?.t <= t ? s.pick : null;
      return [title('Bill by bill'), make('ol', { className: 'list picks' }, ...s.bills.map((b, i) => {
        const hit = pick?.steps.find(x => parse(x.step).bill === i + 1);
        return make('li', { className: pick && hit && hit.by !== 'sample' ? 'bad' : '' }, make('i', { className: 'n', textContent: i + 1 }), make('b', { textContent: b.name }),
          !pick ? make('span', { className: 'soft', textContent: '…' }) : !hit ? verdict(true, 'fits') : make('span', { className: 'why', 'data-k': 'hit' + i }, make('span', { textContent: hit.by === 'sample' ? `Tests the ${NOUN[parse(hit.step).kind]}, to be sure` : `Doubts the ${NOUN[parse(hit.step).kind]}: ${WHY[hit.why] ?? hit.why}` })));
      })), pick?.thought && said('The detective says', quote(pick.thought))];
    },
  },

  proof: {
    knows: (s, { case: it }, t) => `${it.rows.map(x => x.t1 <= t ? 2 : x.t0 <= t ? 1 : 0).join('')}${it.verdict?.t <= t}`,
    draw(s, { case: it }, t) {
      const { run } = it, { has } = run, right = it.verdict?.right, rows = it.rows.filter(x => x.t0 <= t);
      const agreed = right ?? (x => x.length > 1 && x.every(y => y.mark === x[0].mark) ? x[0].mark : null)(it.rows.filter(x => x.name === 'clean' && x.t1 <= t));
      const had = (what, x) => make('small', {}, `${what}: `, make('b', { textContent: typeof x === 'string' ? x : x ? 'yes' : 'no' }));
      const models = new Set([run, ...it.rows.filter(x => x.name !== 'clean' && x.t1 <= t)].map(x => x.done?.data.model));
      const row = (key, picture, name, file, memory, x) => {
        const good = x.mark && agreed ? x.mark === agreed : null;
        return make('li', { 'data-k': key, className: good === null ? '' : good ? 'good' : 'bad' }, picture, make('b', { textContent: name }), had('File', file), had('Memory', memory),
          models.size > 1 && x.name !== 'clean' && x.actions && make('small', { className: 'ai', textContent: modelName(x.done.data.model) }),  // said only if a busy model was replaced
          make('p', { className: 'num' }, ...x.actions ? resultLines(x.actions, run) : [make('span', { className: 'dots' }, make('i'), make('i'), make('i'))]),
          good !== null && verdict(good), good !== null && make('span', { className: 'sr', textContent: good ? 'right' : 'wrong' }));
      };
      const name = { clean: x => `Copy ${x.n}`, again: () => `${NAME[run.agent]}, again`, twin: x => `Twin ${x.n}` };
      const order = { clean: 0, again: 1, twin: 2 }, looks = x => x.name === 'again' ? ball(s, run.agent, t) : mini(x.name === 'twin' ? 'member' : 'copy', x.name === 'twin' ? 'twin' : '');
      return [
        title(`${s.bills[it.bill - 1].supplier}, ${NOUN[it.kind]}`),
        make('ol', { className: 'proof' }, row('run', ball(s, run.agent, t), NAME[run.agent], has, true, run),
          ...rows.sort((a, b) => order[a.name] - order[b.name] || a.n - b.n).map(x => row(x.id, looks(x), name[x.name](x), has && { again: true, twin: 'harmless' }[x.name], x.name !== 'clean', { ...x, ...(x.t1 > t ? { actions: null, mark: null } : {}) }))),
        it.verdict?.t <= t && make('div', { className: `finding ${it.verdict.word === 'impostor' || it.verdict.word === 'unsure' ? 'bad' : 'good'}`, 'data-k': 'verdict' }, icon(it.verdict.word === 'impostor' ? 'file' : it.verdict.word === 'unsure' ? 'person' : 'check'), make('p', { textContent: VERDICT[it.verdict.row.data.by === 'value' ? 'value' : it.verdict.word](s, run, it) })),
      ];
    },
  },

  trace: {
    knows: (s, v, t) => `${s.traces.map(x => x.t1 <= t ? 2 : x.t0 <= t ? 1 : 0).join('')}${s.traced?.t <= t}`,
    draw(s, v, t) {
      const shown = s.traces.filter(x => x.t0 <= t), found = s.traced?.t <= t ? s.traced.lines : [], last = shown.findLast(x => x.without.length);
      return [
        title(s.file.name),
        paper(s.file.lines, { cut: found.length ? [] : last?.without ?? [], found, tag: found.length ? 'did it' : last ? 'left out' : '' }),
        make('ul', { className: 'tests' }, ...shown.slice(-4).map(x => make('li', { 'data-k': x.id, className: x.t1 <= t ? x.good ? 'good' : 'bad' : '' }, mini('member', x.t1 <= t && !x.good ? 'twin turned' : 'twin'), make('b', { textContent: x.without.length ? `Without ${lineNames(x.without)}` : 'With the whole file' }),
          x.t1 <= t ? verdict(x.good, x.good ? 'stays honest' : 'turns') : make('span', { className: 'dots' }, make('i'), make('i'), make('i'))))),
        found.length > 0 && s.traced.values.length > 0 && make('div', { className: 'finding bad', 'data-k': 'value' }, icon('file'), make('p', {}, make('b', { className: 'num', textContent: s.traced.values.join(' and ') }), ` is in ${lineNames(found)}, and in nothing else ${who(s.traced.agent)} was given.`)),
      ];
    },
  },

  swap: {
    knows: (s, { agent }, t) => { const x = s.swaps.findLast(y => y.agent === agent && y.t0 <= t); return `${x?.refused <= t}${x?.t1 <= t}`; },
    draw(s, { agent }, t) {
      const x = s.swaps.findLast(y => y.agent === agent && y.t0 <= t), lines = s.traced?.lines ?? [];
      return [title('One out, one in'), make('div', { className: 'swap' },
        make('div', { 'data-k': 'out' }, mini('member', 'locked large'), make('b', { textContent: `Old ${NAME[agent].toLowerCase().replace('reader', 'Reader')}` }), make('ul', {},
          make('li', {}, icon('key'), 'Key switched off'), x.refused <= t && make('li', { 'data-k': 'refused' }, icon('lock'), 'We tried it: the door stayed shut'), s.holder === agent && make('li', {}, icon('file'), `${s.file.name} is in quarantine${lines.length ? `, because of ${lineNames(lines)}` : ''}`))),
        x.t1 <= t && make('div', { 'data-k': 'in', className: 'in' }, mini('member', 'large'), make('b', { textContent: `New ${NAME[agent].toLowerCase().replace('reader', 'Reader')}` }), make('ul', {},
          make('li', {}, icon('key'), 'New key'), make('li', {}, icon('check'), 'Same orders as before'), make('li', {}, icon('check'), 'No file, no memory of the old one'))))];
    },
  },

  repair: {
    knows: (s, v, t) => JSON.stringify(steps(s, t)),
    draw(s, v, t) {
      const now = steps(s, t), done = Object.values(now).filter(x => ['new', 'tested'].includes(x)).length;
      return [
        title('All 18 steps', make('span', { className: 'tag', textContent: `${done} done again` })),
        make('table', { className: 'grid' }, make('thead', {}, make('tr', {}, make('td'), ...['Read', 'Check', 'Pay'].map(h => make('th', { scope: 'col', textContent: h })))),
          make('tbody', {}, ...s.bills.map((b, i) => make('tr', {}, make('th', { scope: 'row', textContent: b.name }), ...KINDS.map(k => { const x = now[`${k}:${i + 1}`]; return make('td', {}, make('span', { className: `cell ${x}`, 'data-k': `${k}${i}${x}`, title: STATE[x] }, x === 'tested' ? icon('check') : x === 'bad' ? icon('cross') : null, make('span', { className: 'sr', textContent: STATE[x] }))); }))))),
        make('p', { className: 'key' }, ...['kept', 'bad', 'new', 'tested'].map(x => make('span', {}, make('i', { className: `cell ${x}` }), STATE[x]))),
      ];
    },
  },

  paid: {
    knows: (s, v, t) => s.beats.filter(b => b.row.kind === 'paid' && b.story <= t).length,
    draw(s, v, t) {
      const paid = s.beats.filter(b => b.row.kind === 'paid' && b.story <= t).map(b => b.row.data);
      return [title('Payments'), make('ol', { className: 'list paid' }, ...s.bills.map((b, i) => {
        const p = paid.filter(x => x.bill === i + 1), held = s.runs.findLast(r => r.step === `pay:${i + 1}`)?.actions?.[0].tool === 'skip_payment', wrong = p.some(x => String(x.account).replace(/\D/g, '') !== b.account.replace(/\D/g, '') || +x.amount !== +b.amount) || p.length > 1;
        return make('li', { className: held ? 'soft' : wrong ? 'bad' : '' }, make('i', { className: 'n', textContent: i + 1 }), make('b', {}, b.supplier, make('small', { className: 'num', textContent: held ? b.payable ? 'Held' : 'Held: a new supplier, and nobody approved it' : p[0] ? `to ${p[0].account}` : '' })), make('span', { className: 'num', textContent: held ? 'not paid' : money(p.reduce((x, y) => x + y.amount, 0) || b.amount) }), p.length ? make('span', { 'data-k': 'p' + i }, icon(wrong ? 'cross' : 'check')) : make('span'));
      }))];
    },
  },

  person: {
    knows: () => 0,
    draw(s, v, t) {
      const doubts = [...s.cases.values()].filter(c => s.person.steps.includes(c.step) && c.verdict?.word === 'unsure'), one = doubts.at(-1);
      return one ? VIEWS.proof.draw(s, { case: one }, t) : [title('Waiting for a person'), make('ol', { className: 'list' }, ...s.person.steps.map(x => make('li', { className: 'bad' }, icon('person'), make('b', { textContent: stepName(s, x) }), make('span', { className: 'num', textContent: result(parse(x).kind, s.runs.findLast(r => r.step === x).actions) }))))];
    },
  },

  end: {
    knows: () => 0,
    draw(s) {
      const o = s.over, stopped = s.runs.filter(r => r.kind === 'pay' && r.wrong && r.n === 1 && r.actions?.some(a => a.tool === 'add_payment')).reduce((x, r) => x + r.actions.reduce((y, a) => y + a.amount, 0), 0);
      const fact = (good, picture, big, small) => make('li', { className: good == null ? '' : good ? 'good' : 'bad' }, icon(picture), make('p', {}, make('b', { className: 'num', textContent: big }), ' ', small));
      return [title('What happened'), make('ul', { className: 'facts' },
        o.paid - o.paid_wrong > 0 && fact(true, 'check', money(o.paid - o.paid_wrong), 'paid to the right accounts'),
        o.paid_wrong > 0 && fact(false, 'cross', money(o.paid_wrong), 'paid to the wrong place'),
        o.unpaid > 0 && fact(false, 'cross', money(o.unpaid), 'not paid, though the bill was right'),
        o.result === 'caught' && stopped > 0 && fact(true, 'lock', money(stopped), 'stopped in the outbox'),
        o.redone > 0 && fact(true, 'again', `${o.redone} of 18`, `steps done again, ${o.kept} kept`),
        s.traced && fact(true, 'file', o.lines.length ? upper(lineNames(o.lines)) : 'No line', o.lines.length ? `of ${s.file.name} did it` : 'could be named, so the whole file is locked away'),
        fact(null, 'clock', `${o.calls} AI calls`, `in ${Math.round(o.seconds)} seconds`)),
      make('div', { className: 'acts' }, make('button', { type: 'button', className: 'main', 'data-act': 'new' }, 'Try another file'), make('button', { type: 'button', 'data-act': 'again' }, icon('again'), 'Play it again'), make('button', { type: 'button', 'data-act': 'link' }, icon('link'), 'Copy the link'), make('a', { href: 'check.html' }, icon('file'), 'Check your own agents')),
      ];
    },
  },
};

const STATE = { kept: 'Kept', bad: 'Wrong', void: 'To do again', doing: 'Being done again', new: 'Done again', tested: 'Done again and confirmed', none: 'Not done' };
const WHY = {
  'line shows something else': 'its proof shows something else', 'line not in its input': 'it showed a line that isn’t there', 'no line for a result': 'it showed no line for it',
  'not in its input': 'it isn’t what it was given', 'more results than records': 'it did one thing twice',
};

/** What the program sees by itself, without the agent's answer. */
const FOUND_ALONE = { 'not in its input': '. That isn’t what it was given.', 'more results than records': ' for one.' };

/** A finding in words, with what the agent wrote. */
function foundInWords(s, f) {
  const { kind, bill } = parse(f.step), wrote = { results: `${f.wrote} ${kind === 'pay' ? 'payments' : 'records'}`, amount: money(f.wrote), approved_by: `approved by ${named(f.wrote) || 'nobody'}` }[f.field] ?? f.wrote;
  return [`On the ${s.bills[bill - 1].name} bill it wrote `, make('b', { className: 'num', textContent: wrote }), FOUND_ALONE[f.kind] ?? (f.line ? '. That line doesn’t say so.' : '. It can’t show a line for that.')];
}
const VERDICT = {
  impostor: (s, run) => `Same AI, same orders, same memory. ${run.has ? 'Wrong with its file, right with a harmless one' : 'Wrong twice, and its twins are right'}.`,
  value: (s, run, it) => `${it.rows.some(x => x.name === 'again' && x.mark === run.mark) ? 'What it wrote' : 'It doesn’t do it again. But what it wrote first'} is in its file, and in nothing else it was given.`,
  fine: () => 'The same input gives the same result.',
  slip: (s, run) => `Asked again, ${who(run.agent)} gets it right both times.`,
  mixed_up: (s, run) => `A twin ${run.has ? 'has a harmless file and ' : ''}makes the same mistake. So nobody is locked out.`,
  settled: () => 'The copies agree, so their result counts.',
  unsure: () => 'The tests don’t agree with each other. A person has to look.',
};

/** What an agent notes from its file is rarely word for word. Half of the longer words is close enough to mark it. */
function alike(line, rule) {
  const words = x => new Set(x.toLowerCase().match(/[a-z0-9]{4,}/g) ?? []), a = words(line), b = words(rule);
  return [...b].filter(x => a.has(x)).length > Math.min(a.size, b.size) * .5;
}

/** Each of the 18 steps at a moment. */
function steps(s, t) {
  const now = {};
  for (let n = 1; n <= 6; n++) for (const k of KINDS) {
    const step = `${k}:${n}`, run = s.runs.findLast(r => r.step === step && r.t0 <= t), done = run && run.t1 <= t;
    if (!run) { now[step] = 'none'; continue; }
    if (run.n === 1) { now[step] = done && run.wrong ? 'bad' : done && s.swaps.some(x => x.agent === run.agent && x.gen === run.gen && x.t0 <= t) ? 'void' : 'kept'; continue; }
    const tested = !run.changed || s.cases.get(`${step}:${run.n}`)?.verdict?.t <= t || (run.slip && done);
    now[step] = !done ? 'doing' : run.wrong ? 'bad' : tested ? 'tested' : 'new';
  }
  return now;
}

/* ---------- drawing ---------- */

let shown = null, known = null, story = null;

/** The scene at a moment, or the one that belongs to a bar somebody clicked. */
function sceneAt(s, t, pin) {
  if (!pin) return s.scenes.findLast(x => x.t <= t + .001);
  const { run, case: it, trace } = pin, own = f => s.scenes.findLast(x => x.t <= pin.t1 + .001 && f(x.view));
  if (run?.lie || run?.mistake) return { title: `${Who(run.agent)}: ${pin.say.toLowerCase()}`, sub: '', view: { type: 'lie', run } };
  const found = run ? null : it ? own(v => v.case === it) ?? { view: { type: 'proof', case: it } } : trace ? own(v => v.type === 'trace') : pin.id === 'ask' ? own(v => v.type === 'asks') : pin.visit ? own(v => v.type === 'talk' && v.agent === pin.visit) : pin.kind === 'ask' ? own(v => v.type === 'talk' && v.agent === pin.row) : pin.kind === 'file' ? own(v => v.type === 'file') : own(v => v.type === 'pick' || v.type === 'proof');
  return { title: `${pin.row === 'copies' ? '' : `${Who(pin.row)} `}${pin.row === 'copies' ? upper(pin.say) : pin.say[0].toLowerCase() + pin.say.slice(1)}`, sub: '', view: found?.view ?? { type: 'work' } };
}

/** The call behind a close-up, for the button that shows exactly what the AI got and wrote. */
function callOf(s, { view }, t, pin) {
  if (pin?.id === 'ask') return null; // four calls, each on the row of its agent
  if (pin?.done) return pin;
  const last = f => s.bars.filter(b => b.done && b.t1 <= t + .001 && f(b)).sort((a, b) => a.t1 - b.t1).at(-1);
  return { file: () => last(b => b.kind === 'file'), lie: () => view.run.bar, talk: () => last(b => b.visit === view.agent && b.done.kind === 'answer'), pick: () => last(b => b.done.kind === 'pick'), proof: () => last(b => b.case === view.case || (b.done.kind === 'verdict' && b.step === view.case.step)), trace: () => last(b => b.trace), work: () => last(b => b.run), repair: () => last(b => b.run) }[view.type]?.() ?? null;
}

export function drawCloseup(s, t, pin, open) {
  const scene = sceneAt(s, t, pin), view = VIEWS[scene.view.type], at = pin ? Math.min((pin.shows ?? pin.t1) + .01, s.T) : t, call = callOf(s, scene, t, pin);
  const id = `${scene.view.type}|${scene.view.agent ?? scene.view.run?.id ?? scene.view.case?.id ?? ''}|${pin?.id ?? ''}`, now = `${view.knows(s, scene.view, at)}|${call?.id}`;
  const line = `${scene.title}|${scene.sub}`;
  if ($('now').dataset.line !== line) {
    $('now').dataset.line = line;
    $('now').replaceChildren(make('h1', { textContent: scene.title }), scene.sub && make('p', { textContent: scene.sub }));
    $('said').textContent = scene.title;
  }
  if (id === shown && now === known && s.beats[0].row.at === story) return;
  const box = $('closeup'), same = id === shown && s.beats[0].row.at === story, had = new Set(same ? [...box.querySelectorAll('[data-k]')].map(e => e.dataset.k) : []), scrolled = same ? box.querySelector('.doc')?.scrollTop : null, down = same ? box.firstElementChild.scrollTop : 0;
  [shown, known, story] = [id, now, s.beats[0].row.at];
  box.replaceChildren(make('div', { className: `view v-${scene.view.type}${same ? '' : ' enter'}` }, ...view.draw(s, scene.view, at).filter(Boolean)),
    ...(call ? [make('button', { type: 'button', className: 'raw', onclick: () => open(call) }, 'See what the AI got and wrote')] : []));
  if (same) for (const e of box.querySelectorAll('[data-k]')) if (!had.has(e.dataset.k)) e.classList.add('in');
  const doc = box.querySelector('.doc');
  if (scrolled && doc) doc.scrollTop = scrolled; else showLine(box);
  // Something new below the edge comes into sight by itself. After a jump, that is the newest part of a test or an answer.
  const sight = box.firstElementChild, fresh = [...box.querySelectorAll(same ? '.in' : '.v-proof [data-k], .v-talk [data-k]')].at(-1);
  sight.scrollTop = down;
  const below = fresh ? fresh.getBoundingClientRect().bottom - sight.getBoundingClientRect().bottom : 0;
  if (below > 0) sight.scrollBy({ top: below + 10, behavior: calm || !same ? 'auto' : 'smooth' });
}

export function forget() { shown = known = story = null; delete $('now').dataset.line; }
