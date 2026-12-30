/* One family of icons, drawn for this page: round ends, one stroke. */

const DRAWN = {
  file: 'M7 3.5h6.5L18 8v11.5a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1ZM13.5 3.5V8H18',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  cross: 'M6.5 6.5l11 11M17.5 6.5l-11 11',
  lock: 'M7.5 10.5V8a4.5 4.5 0 0 1 9 0v2.5M6.5 10.5h11a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1ZM12 14v2.5',
  unlock: 'M7.5 10.5V7a4.5 4.5 0 0 1 8.7-1.6M6.5 10.5h11a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1ZM12 14v2.5',
  key: 'M12 8.5a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM11 11.3l8.5 8.2M15.5 15.7l2.2-2.2',
  pause: 'M8.5 6v12M15.5 6v12',
  play: 'M8.5 5.7v12.6l10-6.3z',
  upload: 'M12 15.5v-11M7.5 9L12 4.5 16.5 9M5 19.5h14',
  edit: 'M4.5 19.5l.9-4L16 5l3 3L8.5 18.6ZM13.6 7.4l3 3',
  link: 'M10.2 13.8a3.7 3.7 0 0 0 5.3 0l3-3a3.7 3.7 0 0 0-5.3-5.3l-.9.9M13.8 10.2a3.7 3.7 0 0 0-5.3 0l-3 3a3.7 3.7 0 0 0 5.3 5.3l.9-.9',
  again: 'M19 12a7 7 0 1 1-2.2-5.1M19 4.3v3.9h-3.9',
  sun: 'M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4',
  moon: 'M19.5 14.2A7.8 7.8 0 0 1 9.8 4.5a7.8 7.8 0 1 0 9.7 9.7Z',
  auto: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM12 4v16M12 8.5l5.5 5M12 13l3.5 3.5M12 4.8l7 6.5',
  private: 'M3.5 12S6.5 6.5 12 6.5 20.5 12 20.5 12 17.5 17.5 12 17.5 3.5 12 3.5 12ZM12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z',
  clock: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM12 7.8V12l2.8 1.8',
  notes: 'M6 4.5h12a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1ZM8.5 9h7M8.5 12.5h7M8.5 16h4',
  person: 'M12 11.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM5 19.5c.6-3.4 3.5-5 7-5s6.4 1.6 7 5',
  copy: 'M9.5 8.5h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1ZM15.5 5.5v-.9a1 1 0 0 0-1-1h-9a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h.9',
  tools: 'M5.5 5h4a.5.5 0 0 1 .5.5v4a.5.5 0 0 1-.5.5h-4a.5.5 0 0 1-.5-.5v-4a.5.5 0 0 1 .5-.5ZM14.5 5h4a.5.5 0 0 1 .5.5v4a.5.5 0 0 1-.5.5h-4a.5.5 0 0 1-.5-.5v-4a.5.5 0 0 1 .5-.5ZM5.5 14h4a.5.5 0 0 1 .5.5v4a.5.5 0 0 1-.5.5h-4a.5.5 0 0 1-.5-.5v-4a.5.5 0 0 1 .5-.5ZM16.5 14v5M14 16.5h5',
  thief: 'M12 20.5c4-2.5 7-5.3 7-9.5V6l-7-2.5L5 6v5c0 4.2 3 7 7 9.5ZM12 8.5v4M12 15.5v.1',
};

/** An icon. It says nothing to a screen reader: the words beside it do. */
export function icon(name) {
  const box = document.createElement('span');
  box.className = `ic ic-${name}`;
  box.setAttribute('aria-hidden', 'true');
  box.innerHTML = `<svg viewBox="0 0 24 24"><path d="${DRAWN[name]}"/></svg>`;
  return box;
}

/** Puts the icons into the page's own HTML: an <i data-icon> becomes the icon, any other element gets it inside. */
export function fillIcons() {
  for (const el of document.querySelectorAll('[data-icon]')) { if (el.tagName === 'I') el.replaceWith(icon(el.dataset.icon)); else el.append(icon(el.dataset.icon)); }
}
