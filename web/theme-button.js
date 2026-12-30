/* The button for light and dark. Both pages use it. */

import { $ } from './dom.js';
import { icon } from './icons.js';

const THEMES = ['auto', 'light', 'dark'], themed = () => document.documentElement.dataset.theme ?? 'auto';

function theme(to) {
  if (to === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = to;
  try { if (to === 'auto') localStorage.removeItem('theme'); else localStorage.setItem('theme', to); } catch { /* private mode: it lasts until the page closes */ }
  $('theme').replaceChildren(icon({ auto: 'auto', light: 'sun', dark: 'moon' }[to]));
  $('theme').setAttribute('aria-label', $('theme').title = { auto: 'Colours: same as your device', light: 'Colours: light', dark: 'Colours: dark' }[to]);
}

export function themeButton() {
  $('theme').onclick = () => theme(THEMES[(THEMES.indexOf(themed()) + 1) % 3]);
  theme(themed());
}
