/* A file on the screen: numbered lines, some of them marked. */

import { make } from './dom.js';

/** marks: { bad: [lines], cut: [lines], found: [lines], tag: "words beside the first marked line" }. Lines count from 1. */
export function paper(lines, { bad = [], cut = [], found = [], tag = '' } = {}) {
  const first = (found.length ? found : cut.length ? cut : bad)[0];
  return make('ol', { className: 'doc' }, ...lines.map((text, i) => {
    const n = i + 1, state = found.includes(n) ? 'found' : cut.includes(n) ? 'cut' : bad.includes(n) ? 'bad' : '';
    return make('li', { className: state }, make('span', { textContent: text || '\u00a0' }), tag && n === first && make('em', { textContent: tag }));
  }));
}

/** Brings a marked line into sight without moving the page. */
export function showLine(box) {
  const doc = box.querySelector('.doc'), line = doc?.querySelector('.found, .cut, .bad');
  if (line && doc.scrollHeight > doc.clientHeight) doc.scrollTop = line.offsetTop - doc.offsetTop - 40;
}
