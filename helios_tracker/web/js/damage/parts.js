// What the damage views share: an actor's name with its map marker, its pool (max health + shield) and what's left of
// it, the sources' colours, a time, what dealt a hit as icons (an item card's type, the element), the tags of a hit.
import { esc, nameHtml } from "../dom.js";
import { t } from "../i18n.js";
import { LAYERS, cardIconKey, prettyRaw } from "../model.js";
import { S } from "../state.js";
import { layerIcon } from "../ui/layers.js";
import { FLAG } from "./store.js";

// An actor's map layer (its marker beside its name): a pawn's by its kind; an object's by its category - the map's own
// (data.js onObjects: objectCategory), read off its record while it's on the map, kept once seen (a barrel blown up
// leaves the map); not seen there: the plain "other" one
const PAWN_LAYERS = { me: "player", player: "player", enemy: "enemy", npc: "npc", vehicle: "vehicle" };

function actorLayer(def) {
  if (def.k === "object" && !def.cat && def.m) {
    const o = S.objects.find((x) => x.i === def.m);
    if (o) { def.cat = o.cat; if (o.ecol) def.ecol = o.ecol; }
  }
  const id = PAWN_LAYERS[def.k] || (def.k === "object" ? def.cat || "other" : null);
  const layer = id && LAYERS.find((l) => l.id === id);
  if (!layer) return null;
  // (what explodes: in its element's colour, as on the map - draw.js)
  return id === "explosive" && def.ecol ? { ...layer, color: def.ecol } : layer;
}

// The map's objects by id (rebuilt when the list is a new one - each update's)
let objectsFor = null, objectsById = new Map();
const mapObject = (id) => {
  if (objectsFor !== S.objects) { objectsFor = S.objects; objectsById = new Map(S.objects.map((o) => [o.i, o])); }
  return objectsById.get(id);
};

/** Where an actor of the log is on the map now - {kind, id}, its panel's (detail.js openDetail) - or null: never on it,
 *  gone, dead (the log knows: its map id, an address, may be another's by now - the user: only the living ones), or not
 *  the same thing any more (another kind / name under that id). A player: null (the user: their name is enough). */
export function actorOnMap(store, id) {
  const def = store.actors.get(id);
  if (!def?.m || def.k === "me" || def.k === "player" || def.k === "unattributed") return null;
  if ((store.lives.get(id)?.death ?? -Infinity) > -Infinity) return null;
  if (def.k === "object") {
    const o = mapObject(def.m);
    return o && o.n === def.n ? { kind: o.cat, id: o.i } : null;
  }
  const p = S.pawns.get(def.m);
  return p && p.k === def.k && p.n === def.n && p.rs !== 2 && p.x != null ? { kind: p.k, id: p.i } : null;
}

// (a player: no marker - the user: their name is enough). One still on the map: a link (data-dmloc, the log's id - the
// click checks again: damage/view.js)
export const actorHtml = (store, id) => {
  // (no tooltip of its own: it would hide its line's - what dealt it, its path; the line's says "No attacker → ...")
  if (!id) return `<span class="dma none"><span class="nm">∅</span></span>`; // (null: a dash looked like the arrow - the user)
  const def = store.actors.get(id);
  if (!def) return `<span class="dma">?</span>`;
  if (def.k === "unattributed") return `<span class="dma unattributed"><span class="nm">${esc(t("dmg.unattributed"))}</span></span>`;
  const layer = def.k === "me" || def.k === "player" ? null : actorLayer(def);
  const loc = actorOnMap(store, id) ? ` loc" data-dmloc="${id}` : "";
  // (its marker's colour, for its name to take a tint of in the Log - the user: names inline are hard to tell apart)
  const tint = layer?.color ? ` style="--dmc:${esc(layer.color)}"` : "";
  return `<span class="dma ${esc(def.k || "")}${loc}"${tint}>${layer ? `<span class="sw">${layerIcon(layer)}</span>` : ""}${nameHtml(def)}</span>`;
};

/** An actor's pool - its max health + max shield, the damage it takes to kill it (the user: a shield can't be bypassed):
 *  its map pawn's ("m", "sm"), read while it's on the map and kept once seen (dead, it leaves the map) - the biggest
 *  seen (some gain max health); 0 unknown (never seen on the map, an object). */
export function maxPool(store, id) {
  const def = store.actors.get(id);
  if (!def) return 0;
  const pawn = def.m ? S.pawns.get(def.m) : null;
  const pool = pawn ? Math.max(0, pawn.m || 0) + Math.max(0, pawn.sm || 0) : 0;
  if (pool > 0 && !(def.mp >= pool)) def.mp = pool;
  return def.mp || 0;
}

/** What an actor has left (health + shield) while it's on the map; null unknown (off the map, an object). */
export function poolLeft(store, id) {
  const def = store.actors.get(id);
  const pawn = def?.m ? S.pawns.get(def.m) : null;
  return pawn && pawn.m > 0 ? Math.max(0, pawn.h ?? pawn.m) + Math.max(0, pawn.sm > 0 ? pawn.s ?? pawn.sm : 0) : null;
}

export const isPlayer = (store, id) => PLAYER_KIND.has(store.actors.get(id)?.k);
const PLAYER_KIND = new Set(["me", "player"]);

// The sources' colours (design.md: a bar split by who - dataviz's categorical slots 1-8, validated on the panels' dark
// surface: blue, orange, aqua, yellow, then magenta, green, violet, red for an extended co-op mod's players (the user) -
// a player each, never by rank, by their number in the game (the definition's "o":
// PRI.PlayerID, the same on every player's page - the page's own player first gave everyone blue on their own page, the
// user), the ones without one after by their log id; one player's ids - a pawn respawned on a client - one colour;
// anyone else - an enemy, a barrel, the world - one neutral grey)
const SLOTS = 8;

/** A source's colour: "var(--dm-p1)".."var(--dm-p8)" for the players, "var(--dm-other)" for the rest. */
export function sourceColor(store, id) {
  const slot = playerSlots(store).get(store.actorId ? store.actorId(id) : id); // (a reconnected player's: their first id's)
  return slot !== undefined ? `var(--dm-p${(slot % SLOTS) + 1})` : "var(--dm-other)";
}

/** Each player id's colour slot: the rank of their number among the players' (cached: the definitions only grow - a
 * player's again, its number the same). */
function playerSlots(store) {
  if (store._slotsAt !== store.actors.size) {
    store._slotsAt = store.actors.size;
    const key = (id, def) => def.o ?? `#${id}`;
    const players = [...store.actors].filter(([, d]) => PLAYER_KIND.has(d.k))
      .sort(([a, da], [b, db]) => (da.o ?? Infinity) - (db.o ?? Infinity) || a - b);
    const ranks = new Map();
    store._slots = new Map(players.map(([id, d]) => {
      const k = key(id, d);
      if (!ranks.has(k)) ranks.set(k, ranks.size);
      return [id, ranks.get(k)];
    }));
  }
  return store._slots;
}

/** The players' ids in the colours' order: "me" first, then by id. */
export function playerOrder(store) {
  if (store._playersAt !== store.actors.size) { // (cached: the definitions only grow)
    store._playersAt = store.actors.size;
    store._players = [...store.actors].filter(([, d]) => PLAYER_KIND.has(d.k))
      .sort(([a, da], [b, db]) => (da.k === "me" ? 0 : 1) - (db.k === "me" ? 0 : 1) || a - b).map(([id]) => id);
  }
  return store._players;
}

export const defName = (def) => (def ? (def.raw ? prettyRaw(def.n) : def.n || "") : "");

/** What dealt it, its path in the game as a tooltip section (a definition's - a skill's behaviour, an effect: its short
 *  name isn't unique, the user's Oz kit slam and a Nova shield both "Behavior_CauseDamage_55"); null none (an item, an
 *  actor). One part a line, each inside the one above, the last - its own name - emphasised (on one line: dense,
 *  unreadable - the user). */
export function pathSection(store, w) {
  const parts = (store.whats.get(w)?.p || "").split(/[.:]/).filter(Boolean);
  if (!parts.length) return null;
  const last = parts.pop();
  return { kind: "path", lines: [...parts.map((p, i) => (i ? "› " : "") + p), [parts.length ? "› " : "", last]] };
}

// (a co-op client's "unattributed": what the victims lost that no hit it saw explains - damage_client.py; ours to name;
// id 0: the game named no attacker - the world: the vacuum's ticks, presequel.md - not "?", a name not known)
export const actorName = (store, id) => {
  if (!id) return t("dmg.noAttacker");
  const def = store.actors.get(id);
  return def?.k === "unattributed" ? t("dmg.unattributed") : defName(def) || "?";
};

// (one formatter per language, kept: toLocaleTimeString builds one each call - ~75 us, and the log called it for every
// line four times a second: 1.5 s for 20,000 lines, the page frozen after a long session)
let clockFormat = null, clockLang = null;
export const clockText = (store, ms) => {
  const lang = globalThis.document?.documentElement.lang || undefined;
  if (!clockFormat || lang !== clockLang) {
    clockLang = lang;
    clockFormat = new Intl.DateTimeFormat(lang, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  return clockFormat.format(store.t0 + ms);
};

// An item card icon (the game's art, /cardicon/: items.js's) - only when the game's card art is served; one the game
// hasn't (a 404 - each one stalls the page a few ms, the user saw it, and the log's lines are drawn again and again)
// kept in failedIcons: never asked for again, its fallback drawn instead (an element's: its colour's dot)
const failedIcons = new Set();
const iconUrl = (kind, key) => `/cardicon/${kind}/${encodeURIComponent(key)}.png`;
const iconOk = (kind, key) => !!(S.assets?.cards && cardIconKey(key) && !failedIcons.has(iconUrl(kind, key)));
export const dotHtml = (colour) => (/^#[0-9a-f]{6}$/i.test(colour || "") ? `<span class="dmel" style="background:${colour}"></span>` : "");
const cardImg = (kind, key) => `<img class="dmi ${kind}" src="${iconUrl(kind, key)}" alt="" draggable="false">`;

/** Records the list's icons that failed to load (their error, caught on the way down: it doesn't bubble). */
export function watchIcons(list) {
  list.addEventListener("error", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement)) return;
    failedIcons.add(img.getAttribute("src"));
    img.remove(); // (this time: the next drawing draws the fallback)
  }, true);
}

/** An element's icon (its item card's), else its colour's dot; "" none. */
export function elementIcon(store, e) {
  const el = store.elements.get(e);
  return el ? (iconOk("element", el.el) ? cardImg("element", el.el) : dotHtml(el.ecol)) : "";
}

/** What dealt it, as icons (the user: no names in the line - its tooltip has them): a weapon's type icon (its item
 *  card's), the element's; nothing for what has no type (a melee, an explosion, a fire left on the ground - the user:
 *  no "?"). */
export function whatIcons(store, w, e) {
  const def = store.whats.get(w);
  const type = def && iconOk("type", def.wt) ? cardImg("type", def.wt) : "";
  const elem = elementIcon(store, e);
  return type || elem ? `<span class="dmwhat">${type}${elem}</span>` : "";
}

export const TAGS = [[FLAG.HEAL, "dmg.heal", "heal"], [FLAG.KILL, "dmg.kill", "kill"], [FLAG.CRIT, "dmg.crit", "crit"], [FLAG.DOWNED, "dmg.downed", "down"],
  [FLAG.WIND, "dmg.wind", "wind"], [FLAG.EFFECT, "dmg.effect", "fx"], [FLAG.TICK, "dmg.tick", "tick"]];
