/* An agent: a glass ball with two eyes. Blue is honest, coral has turned, grey is locked out. */

import { make, set } from './dom.js';

/** kind: "member" of the team, "detective" or "copy". */
export function orb(kind = 'member') {
  const el = make('span', { className: `orb ${kind}` });
  el.setAttribute('aria-hidden', 'true');
  el.innerHTML = '<i class="ground"></i><i class="skin"></i><i class="skin bad"></i><i class="skin off"></i><span class="eyes"><i></i><i></i></span>'
    + (kind === 'detective' ? '<svg class="lens" viewBox="0 0 100 100"><path d="M74 74 91 92" /><circle cx="61" cy="47" r="19"/></svg>' : '')
    + '<svg class="ring" viewBox="0 0 100 100"><circle cx="50" cy="50" r="47" pathLength="100"/></svg>';
  return el;
}

/** Turns the eyes: from -1 to 1 in both directions. */
export function look(el, x, y) {
  set(el, '--ex', x.toFixed(2));
  set(el, '--ey', y.toFixed(2));
}
