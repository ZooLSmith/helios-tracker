// A search box's query - every search's (the damage log's, the mission log's, the Layers tab's): the same syntax, the
// same tooltip (search.tip). Parsed once, matched per line.
// Commas separate terms, a line matching any of them (OR); a term's words must all be in it (AND); a word starting with
// "-" excludes the lines that have it, whichever term they matched ("rakk, bullymong, -crit": Rakk's or Bullymong's
// lines, not the crits; "-fire": everything but). A word matches inside others ("crit": "critical" too); quotes match
// whole words, as written ('"lv 4"': not Lv 14, not Lv 40 - '-"lv 4"' excludes it; a comma inside quotes is theirs; an
// unclosed quote runs to the end). Case and accents ignored (foldText). A query of exclusions only keeps everything
// else; an empty one, everything.

/** Text folded for searching: lower case, accents dropped ("Ménage" -> "menage"). */
export function foldText(s) {
  return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

/** A quoted phrase as a matcher: its words in a row, not part of longer ones (letters / digits either side). */
function phrase(text) {
  const words = foldText(text).split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  const body = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
  return new RegExp(`(?<![\\p{L}\\p{N}])${body}(?![\\p{L}\\p{N}])`, "u");
}

/** Splits on the commas outside quotes. */
function terms(text) {
  const out = [];
  let cur = "", quoted = false;
  for (const c of text) {
    if (c === '"') quoted = !quoted;
    if (c === "," && !quoted) { out.push(cur); cur = ""; } else cur += c;
  }
  out.push(cur);
  return out;
}

/** { any: [[match...]...], none: [match...], empty, key } - a match: a word (found inside the text) or a phrase's
 *  RegExp; key: the same for the same query (a cache's). */
export function parseQuery(text) {
  const any = [], none = [];
  for (const term of terms(String(text || ""))) {
    const keep = [];
    for (const [, neg, quoted, word] of term.matchAll(/(-?)"([^"]*)"?|(\S+)/g)) {
      const m = quoted !== undefined ? phrase(quoted) : foldText(word);
      if (!m || m === "-") continue;
      if (quoted === undefined && m.startsWith("-")) none.push(m.slice(1));
      else (neg ? none : keep).push(m);
    }
    if (keep.length) any.push(keep);
  }
  const key = JSON.stringify([any, none], (k, v) => (v instanceof RegExp ? v.source : v));
  return { any, none, empty: !any.length && !none.length, key };
}

/** Everything a query can match (its empty one: no need to build a line's text). */
export const NO_QUERY = parseQuery("");

const has = (text, m) => (typeof m === "string" ? text.includes(m) : m.test(text));

/** A line's text (folded: foldText) matches the query. */
export function queryMatches(q, text) {
  if (q.none.some((m) => has(text, m))) return false;
  return !q.any.length || q.any.some((ms) => ms.every((m) => has(text, m)));
}
