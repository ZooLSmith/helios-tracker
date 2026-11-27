// The Log tab's lines (view.js) as a window over the store, never a copy of it (design.md "The Log over a long
// session"): newest first, a time heading each time the second changes, the hits and what happened outside a hit (an
// event inside a hit is its tag). It keeps a count per second of what matches the search (none: everything), brought
// up to date from what the store added since (the hits' serials, the events' - a late one lands in its own second);
// a window [t1, t2] is then its seconds, newest first (a heading + their lines each), and the lines of the few seconds
// in view read off the store when drawn (the two at the window's edges counted that way too). Nothing to drop: what
// left the window (its start slides with the game) or the store (expired: always before the window's start) simply
// isn't between t1 and t2 any more. Built again from the whole store only for another search, language or session,
// or when the store's safety cap dropped hits.
import { lang, t } from "../i18n.js";
import { eventMatches, hitMatches } from "./search.js";

const EVENT_KEYS = { "fx+": "dmg.fxOn", "fx-": "dmg.fxOff", down: "dmg.downed", wind: "dmg.wind", dead: "dmg.bledOut",
  died: "dmg.died", level: "dmg.level" };

/** An event's name (its key in the catalogs). */
export const eventKey = (e) => (e.kind === "up" ? (e.rest[0] === "respawn" ? "dmg.respawned" : "dmg.revived") : EVENT_KEYS[e.kind] || e.kind);

export class LogIndex {
  constructor(store) {
    this.store = store;
    this.built = null; // what the counts were built for (another: built again)
  }

  /** The second (wall clock: the headings') a log time is in. */
  sec(ms) { return Math.floor((this.store.t0 + ms) / 1000); }

  /** The counts brought up to date for a query (search.js searchQuery's). */
  sync(query) {
    const s = this.store;
    const key = `${s.generation}|${s.t0}|${s.capDrops}|${lang}|${query.key}`;
    if (key !== this.built) {
      this.built = key;
      this.query = query;
      this.counts = new Map(); // second -> lines matching in it
      this.memo = new Map(); // a hit's who / whom / what with / element / flags -> matches (the search's, per hit: costly)
      this.hitSerial = 0; this.eventSerial = 0; // the next ones not counted yet
      this.prunedAt = -Infinity;
    }
    for (const b of s.blocks) {
      if (b.maxSerial < this.hitSerial) continue;
      const c = b.cols;
      for (let i = 0; i < b.n; i++) if (c.serial[i] >= this.hitSerial && this.hitOk(b, i)) this.bump(c.t[i]);
    }
    this.hitSerial = s.serial;
    // (the new events: inserted in time order near the end - from there back, until they're all found)
    let left = s.eventSerial - this.eventSerial;
    for (let i = s.events.length - 1; i >= 0 && left > 0; i--) {
      const e = s.events[i];
      if (e.n < this.eventSerial) continue;
      left--;
      if (this.eventOk(e)) this.bump(e.t);
    }
    this.eventSerial = s.eventSerial;
    // (seconds older than the time kept: never in a window again - their counts dropped now and then)
    const now = this.sec(s.now());
    if (now - this.prunedAt >= 60) {
      this.prunedAt = now;
      const oldest = this.sec(s.now() - s.keepMs) - 1;
      for (const sec of this.counts.keys()) if (sec < oldest) this.counts.delete(sec);
    }
    return this;
  }

  bump(ms) { const sec = this.sec(ms); this.counts.set(sec, (this.counts.get(sec) || 0) + 1); }

  hitOk(b, i) {
    if (this.query.empty) return true;
    const c = b.cols, key = `${c.a[i]}|${c.v[i]}|${c.w[i]}|${c.e[i]}|${c.f[i]}`;
    let ok = this.memo.get(key);
    if (ok === undefined) this.memo.set(key, ok = hitMatches(this.query, this.store, b.hit(i)));
    return ok;
  }

  eventOk(e) { return e.hit < 0 && eventMatches(this.query, this.store, e, t(eventKey(e))); }

  /** A second's lines from t1 to t2, newest first ({hit} | {event}; a hit before an event at the same time). */
  lines(sec, t1, t2) {
    const s = this.store, from = Math.max(t1, sec * 1000 - s.t0), to = Math.min(t2, sec * 1000 - s.t0 + 999);
    const hits = [];
    if (from <= to) {
      s.eachHitBack(from, to, (h) => {
        if (this.query.empty || hitMatches(this.query, s, h)) hits.push(h); // (the memo is for the counts' many)
      });
    }
    const events = [], ev = s.events;
    let lo = 0, hi = ev.length; // (the first event past `to`)
    while (lo < hi) { const mid = (lo + hi) >> 1; if (ev[mid].t > to) hi = mid; else lo = mid + 1; }
    for (let i = lo - 1; i >= 0 && ev[i].t >= from; i--) if (this.eventOk(ev[i])) events.push(ev[i]);
    const out = [];
    let a = 0, b = 0;
    while (a < hits.length || b < events.length) {
      const isHit = b >= events.length || (a < hits.length && hits[a].t >= events[b].t);
      out.push(isHit ? { hit: hits[a++] } : { event: events[b++] });
    }
    return out;
  }

  /** The window [t1, t2] (sync first): { total (its rows: headings and lines), row(i), key(i), find(key) } - row(i)
   *  {head: second} | {hit} | {event}, newest first; key(i) a row's identity, find(key) its row now (-1: gone - the
   *  list keeps the reader's place with them: vlist.js). */
  window(t1, t2) {
    const s = this.store, span = s.span();
    let first = span ? span[0] : Infinity, last = span ? span[1] : -Infinity;
    if (s.events.length) { first = Math.min(first, s.events[0].t); last = Math.max(last, s.events.at(-1).t); }
    const secs = [], starts = [], cache = new Map();
    let total = 0;
    const linesOf = (sec) => {
      let out = cache.get(sec);
      if (!out) cache.set(sec, out = this.lines(sec, t1, t2));
      return out;
    };
    if (first <= last) {
      const lo = this.sec(Math.max(t1, first)), hi = this.sec(Math.min(t2, last));
      for (let sec = hi; sec >= lo; sec--) {
        // (the edges: only part of the second is in the window - counted from its lines)
        const n = sec === hi || sec === lo ? linesOf(sec).length : this.counts.get(sec) || 0;
        if (!n) continue;
        secs.push(sec); starts.push(total);
        total += n + 1;
      }
    }
    const at = (i) => { // (the second a row is in: its index in secs)
      let a = 0, b = secs.length - 1;
      while (a < b) { const mid = (a + b + 1) >> 1; if (starts[mid] <= i) a = mid; else b = mid - 1; }
      return a;
    };
    const row = (i) => {
      if (i < 0 || i >= total) return null;
      const k = at(i), r = i - starts[k];
      return r === 0 ? { head: secs[k] } : linesOf(secs[k])[r - 1] || null; // (null: a line come in since the count)
    };
    const key = (i) => {
      const item = row(i);
      if (!item) return "";
      return item.head != null ? `${item.head}|h` : item.hit ? `${this.sec(item.hit.t)}|s${item.hit.serial}`
        : `${this.sec(item.event.t)}|e${item.event.n}`;
    };
    const find = (id) => {
      const [secText, what] = id.split("|"), sec = Number(secText);
      const k = secs.indexOf(sec);
      if (!what || k < 0) return -1;
      if (what === "h") return starts[k];
      const n = Number(what.slice(1)), isHit = what[0] === "s";
      const j = linesOf(sec).findIndex((x) => (isHit ? x.hit?.serial === n : x.event?.n === n));
      return starts[k] + 1 + Math.max(0, j); // (gone from its second: its heading)
    };
    return { total, row, key, find };
  }
}
