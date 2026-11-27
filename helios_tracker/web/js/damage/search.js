// The damage log's search: a query (query.js - terms by commas, any of them; "-word" left out) over a line's text - its
// actors' names, what with, the element's name, its tags (crit, kill...) as shown -, case and accents ignored. Reusable
// by any damage view: searchQuery(text) once, then hitMatches / eventMatches / nameMatches per line.
import { prettyRaw } from "../model.js";
import { foldText, parseQuery, queryMatches } from "../query.js";
import { t } from "../i18n.js";
import { FLAG } from "./store.js";

/** The search box's text, parsed (query.js; empty: everything matches). */
export const searchQuery = (text) => parseQuery(text);

const defText = (def) => (def ? (def.raw ? prettyRaw(def.n) : def.n || "") : "");

// (the words of a hit's tags: their names as shown)
const TAG_KEYS = [[FLAG.HEAL, "dmg.heal"], [FLAG.KILL, "dmg.kill"], [FLAG.CRIT, "dmg.crit"], [FLAG.DOWNED, "dmg.downed"], [FLAG.WIND, "dmg.wind"],
  [FLAG.EFFECT, "dmg.effect"], [FLAG.TICK, "dmg.tick"]];

/** An actor's name (folded): one def -> its text, cached per definition object. */
const folded = new WeakMap();
function nameOf(def) {
  if (!def) return "";
  let s = folded.get(def);
  if (s === undefined) folded.set(def, s = foldText(defText(def)));
  return s;
}

export function nameMatches(q, def) { return q.empty || queryMatches(q, nameOf(def)); }

export function hitMatches(q, store, h) {
  if (q.empty) return true;
  const el = store.elements.get(h.e);
  const text = [nameOf(store.actors.get(h.a)), nameOf(store.actors.get(h.v)), nameOf(store.whats.get(h.w)),
    foldText(store.whats.get(h.w)?.p || ""), foldText(el?.eln || ""), ...TAG_KEYS.filter(([bit]) => h.f & bit).map(([, key]) => foldText(t(key)))].join(" ");
  return queryMatches(q, text);
}

export function eventMatches(q, store, e, label) {
  if (q.empty) return true;
  const text = [nameOf(store.actors.get(e.actor)), nameOf(store.actors.get(e.other)),
    e.kind === "fx+" || e.kind === "fx-" ? nameOf(store.whats.get(e.rest[1])) : "", e.kind === "level" ? foldText(e.rest[0]) : "",
    foldText(label)].join(" ");
  return queryMatches(q, text);
}
