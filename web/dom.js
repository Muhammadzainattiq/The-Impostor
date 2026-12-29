/* Small helpers for the page. */

export const $ = id => document.getElementById(id);
export const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
export const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const ease = p => p < .5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;
/** From 0 to 1 with a soft start and end. With reduced motion it jumps. */
export const glide = x => calm ? +(x > 0) : ease(clamp(x));

/** Changes an element only when something is different: this runs 60 times a second. */
export function set(el, key, value) {
  const was = el.shown ??= {};
  if (was[key] === value) return;
  was[key] = value;
  if (key === 'text') el.textContent = value;
  else if (key === 'class') el.setAttribute('class', value);
  else if (key.startsWith('--')) el.style.setProperty(key, value);
  else el.style[key] = value;
}

/** Makes an element. Text always goes in as text and never as HTML, because an AI wrote some of it. */
export function make(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) if (value != null && value !== false) key in el && key !== 'list' ? el[key] = value : el.setAttribute(key, value);
  el.append(...children.filter(c => c != null && c !== false));
  return el;
}
