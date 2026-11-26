// The page's icons: small inline SVGs (12 x 12, drawn with currentColor: the CSS colours them, 1em
// sized). No emoji / text glyphs as icons. One place to swap them for the game's own icons (or
// authored versions of them) later.

const ICONS = {
  check: `<path d="M2.4 6.4 4.9 8.9 9.7 3.4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>`,
  diamond: `<path d="M6 1.6 10.4 6 6 10.4 1.6 6Z" fill="currentColor"/>`,
  objective: `<path d="M6 1 11 6 6 11 1 6Z" fill="currentColor"/><circle cx="6" cy="6" r="1.5" style="fill: var(--map-ink)"/>`, // the map's objective marker (an active mission)
  checkCircle: `<circle cx="6" cy="6" r="4.8" fill="currentColor"/>` + // ready to turn in: a check in a disc
    `<path d="M3.7 6.2 5.3 7.8 8.4 4.4" fill="none" style="stroke: var(--bg)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>`,
  circle: `<circle cx="6" cy="6" r="3.5" fill="none" stroke="currentColor" stroke-width="1.5"/>`,
  timer: `<circle cx="6" cy="6.8" r="4.2" fill="none" stroke="currentColor" stroke-width="1.3"/>` + // the shops' restock countdown
    `<path d="M6 6.8V4.4M4.8 1.3h2.4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>`,
  star: `<path d="M6 1.2 7.4 4.3 10.8 4.6 8.2 6.9 9 10.2 6 8.5 3 10.2 3.8 6.9 1.2 4.6 4.6 4.3Z" fill="currentColor"/>`, // a vending machine's item of the day
  lock: `<rect x="2.8" y="5.4" width="6.4" height="4.8" rx="0.9" fill="currentColor"/>` +
    `<path d="M4.2 5.4V4a1.8 1.8 0 0 1 3.6 0v1.4" fill="none" stroke="currentColor" stroke-width="1.3"/>`,
  question: `<circle cx="6" cy="6" r="4.6" fill="none" stroke="currentColor" stroke-width="1.2"/>` +
    `<path d="M4.6 4.7a1.5 1.5 0 1 1 2.1 1.4c-.5.3-.7.6-.7 1.1" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>` +
    `<circle cx="6" cy="8.7" r=".75" fill="currentColor"/>`,
  exclamation: `<path d="M3.9 1.5Q3.9 1 4.4 1H7.6Q8.1 1 8.1 1.5L6.8 7.1H5.2Z" fill="currentColor" stroke="currentColor" stroke-width=".4" stroke-linejoin="round"/>` + // a stylised "!" (the game's unknown mission): a wedge, wide on top
    `<circle cx="6" cy="9.7" r="1.45" fill="currentColor"/>`,
  play: `<path d="M3.6 2.2 9.8 6 3.6 9.8Z" fill="currentColor" stroke="currentColor" stroke-width="0.8" stroke-linejoin="round"/>`,
  pause: `<rect x="3" y="2.4" width="2.1" height="7.2" rx="0.5" fill="currentColor"/><rect x="6.9" y="2.4" width="2.1" height="7.2" rx="0.5" fill="currentColor"/>`,
  close: `<path d="M3 3 9 9M9 3 3 9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>`,
  back: `<path d="M7.6 2.4 4 6l3.6 3.6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>`,
  chevronDown: `<path d="M3.2 4.6 6 7.4l2.8-2.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>`,
  chevronUp: `<path d="M3.2 7.4 6 4.6l2.8 2.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>`,
  // the drawer's lists' fold (ui/listfold.js), what a click does (as its tooltip - the step now read inverted: the
  // user) - stacked angles: two down (show the filters), two pointing in (collapse), two pointing out (expand)
  foldFilters: `<path d="M3.2 2.6 6 5.2l2.8-2.6M3.2 6.6 6 9.2l2.8-2.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>`,
  foldCollapse: `<path d="M3.2 1.8 6 4.4l2.8-2.6M3.2 10.2 6 7.6l2.8 2.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>`,
  foldExpand: `<path d="M3.2 4.4 6 1.8l2.8 2.6M3.2 7.6 6 10.2l2.8-2.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>`,
  chevronRight: `<path d="M4.6 3.2 7.4 6 4.6 8.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>`,
  compass: `<path d="M3.5 7.4 6 4.3 8.5 7.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>`, // an angle (a chevron), north up (the compass: its N orbits it)
  viewers: `<circle cx="6" cy="3.9" r="2.3" fill="currentColor"/>` + // the pages open (bottom left): a person
    `<path d="M1.6 10.8a4.4 4.4 0 0 1 8.8 0Z" fill="currentColor"/>`,
  tune: `<path d="M1.8 3.6h8.4M1.8 8.4h8.4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>` + // settings: two sliders
    `<circle cx="4.4" cy="3.6" r="1.5" fill="currentColor"/><circle cx="7.6" cy="8.4" r="1.5" fill="currentColor"/>`,
};

export const ICON_NAMES = Object.keys(ICONS);

/** An icon's SVG markup (an unknown name: the question mark). */
export function icon(name, cls = "") {
  return `<svg class="icon${cls ? " " + cls : ""}" viewBox="0 0 12 12" width="1em" height="1em" aria-hidden="true">${ICONS[name] || ICONS.question}</svg>`;
}

/** Fills the static HTML's [data-icon] elements. */
export function applyIcons(root = document) {
  for (const el of root.querySelectorAll("[data-icon]")) el.innerHTML = icon(el.dataset.icon);
}
