// A virtual list (the user: thousands of log lines as as many divs - only the ones in view are): a scrolling element
// holds a spacer as tall as every line, and in it the lines in view (a few more each side) at their place. Every line
// the same height - one line measured once drawn (the interface size changes it). Drawn again on a scroll (the
// browser's event: no timer) or new lines; the DOM written only when what's in view changed.
// New lines come in on top (newest first - design.md "The Log over a long session"): at the top, the list follows them
// (it stays at the top: "at the top" is where the last scroll left it, within half a line - not worked out again from
// the new lines); scrolled down, the line at the top of the view keeps its
// place (its key found again among the new rows), what comes in above it pushing nothing; gone (its time left the
// window), the oldest line instead. Opening the list, a new search or range: back to the top, following.
const OVERSCAN = 10;

/** A list in `scroller` (emptied): returns { set(count, render, opts), redraw(), toTop(), rowPx() } - render(i) a
 *  line's HTML; opts {reset (back to the top), key(i) a row's identity, find(key) its row now (-1: gone)}. */
export function virtualList(scroller) {
  scroller.innerHTML = `<div class="vspace"><div class="vrows"></div></div>`;
  const space = scroller.firstElementChild, rows = space.firstElementChild;
  let count = 0, render = () => "", keyOf = null, rowPx = 0, shown = "", following = true;
  const px = () => rowPx || 20;
  function redraw() {
    const top = scroller.scrollTop, height = scroller.clientHeight || 600;
    const first = Math.max(0, Math.floor(top / px()) - OVERSCAN), last = Math.min(count, Math.ceil((top + height) / px()) + OVERSCAN);
    space.style.height = `${count * px()}px`;
    let html = "";
    for (let i = first; i < last; i++) html += render(i);
    const key = `${first}|${html}`;
    if (key !== shown) {
      shown = key;
      rows.style.transform = `translateY(${first * px()}px)`;
      rows.innerHTML = html;
    }
    // (the height a line takes, measured: then drawn again on it)
    const measured = rows.firstElementChild?.offsetHeight || 0;
    if (measured && measured !== rowPx) { rowPx = measured; shown = ""; redraw(); }
  }
  // (the list's own moves too: kept in place, the reader is still down; brought back to 0, at the top - both right)
  scroller.addEventListener("scroll", () => {
    following = scroller.scrollTop < px() / 2;
    redraw();
  }, { passive: true });
  const scrollTo = (top) => {
    top = Math.max(0, Math.round(top));
    if (Math.round(scroller.scrollTop) !== top) scroller.scrollTop = top;
  };
  return {
    set(n, fn, opts = {}) {
      let anchor = null;
      if (opts.reset) following = true;
      else if (!following && keyOf && count) { // (the reader's line, before the rows change)
        const top = scroller.scrollTop, i = Math.min(count - 1, Math.floor(top / px()));
        anchor = { key: keyOf(i), offset: top - i * px() };
      }
      count = n;
      render = fn;
      keyOf = opts.key || null;
      space.style.height = `${count * px()}px`; // (before the scroll: room for it)
      if (following) scrollTo(0);
      else if (anchor?.key && opts.find) {
        const i = opts.find(anchor.key);
        scrollTo(i >= 0 ? i * px() + anchor.offset : (count - 1) * px()); // (gone: the oldest line)
      }
      redraw();
    },
    redraw,
    /** Back to the top, following again. */
    toTop() { following = true; scrollTo(0); redraw(); },
    rowPx: px,
  };
}
