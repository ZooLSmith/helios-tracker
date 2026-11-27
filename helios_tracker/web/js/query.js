// A search box's query - every search's (the damage log's, the mission log's, the Layers tab's): the same syntax, the
// same tooltip (search.tip). Parsed once, matched per line.
// Commas separate terms, a line matching any of them (OR); a term's words must all be in it (AND); a word starting with
// "-" excludes the lines that have it, whichever term they matched ("rakk, bullymong, -crit": Rakk's or Bullymong's
// lines, not the crits; "-fire": everything but). Case and accents ignored (foldText). A query of exclusions only
// keeps everything else; an empty one, everything.

/** Text folded for searching: lower case, accents dropped ("Ménage" -> "menage"). */
export function foldText(s) {
  return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

/** { any: [[word...]...], none: [word...], empty, key } - key: the same for the same query (a cache's). */
export function parseQuery(text) {
  const any = [], none = [];
  for (const term of String(text || "").split(",")) {
    const words = foldText(term).split(/\s+/).filter((w) => w && w !== "-");
    const keep = words.filter((w) => !w.startsWith("-"));
    none.push(...words.filter((w) => w.startsWith("-")).map((w) => w.slice(1)));
    if (keep.length) any.push(keep);
  }
  return { any, none, empty: !any.length && !none.length, key: JSON.stringify([any, none]) };
}

/** Everything a query can match (its empty one: no need to build a line's text). */
export const NO_QUERY = parseQuery("");

/** A line's text (folded: foldText) matches the query. */
export function queryMatches(q, text) {
  if (q.none.some((w) => text.includes(w))) return false;
  return !q.any.length || q.any.some((words) => words.every((w) => text.includes(w)));
}
