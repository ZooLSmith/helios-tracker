// The damage log's Recap tab (view.js - design.md "The rework", the user's ideas): who did what over a stretch of time
// (the range shared with the Log tab). Its own tabs: Enemies, then one per player.
// - Enemies: a card per enemy / object damaged in the range (each its own - six Psychos, six cards), the biggest pool
//   first (max health + shield: parts.js maxPool), then the latest hit. Its bar (bars.js): as wide as its pool against
//   the biggest listed (the user: a boss the whole width, a quarter of it a quarter), filled by what each source took
//   off it in the range - a contribution (store.js): a killing blow's overkill out, slag's share of a hit its slagger's.
//   Under it what it took (the Overview's, which this replaces): a row per who / what with / element / hit or tick, the
//   latest first, no weapon names (icons; the tooltip has it); the ticks of an attacker with an effect still going on
//   it pinned on top; rows under 2 % folded in "+ N more"; the killing blow marked. The search filters the hits.
// - A player: their numbers as tiles in three groups, every tile always there (an empty one a dim dash - the user,
//   2026-11-27: each player's card the same shape): offense (damage dealt - every hit's full amount, overkill in: the
//   weapons' numbers -, their contribution, the slag they brought to others' hits, kills, crits of their hits), survival
//   (taken, downed, second winds, bled out, revived), support (healing given, received). Then a row per weapon /
//   element / hits or ticks: the amount, its share, hits, crits, kills. Then their healing (the user: like Realtime's
//   card - in the player's tab, healing being about players, not enemies): a row per healer > healed pair they're
//   in, given or received, the biggest first. Then their downs (who / what downed them, how it ended: a second wind -
//   its kill in the tooltip -, revived, bled out, still down) and the revives they're in (the user: its own section) -
//   who revived them when the event says (damage.py: a revive by another player not read yet - notes.md).
// One's own damage on oneself left out everywhere (the user); a heal in no damage total.
import { esc } from "../dom.js";
import { hasFeature } from "../game.js";
import { num, t } from "../i18n.js";
import { saveSettings, settings } from "../settings.js";
import { tipSections } from "../ui/hovertip.js";
import { amountText, isShortened } from "./amount.js";
import { barHtml, partLabel, percentText } from "./bars.js";
import { eventKey } from "./logindex.js";
import { actorHtml, actorName, clockText, defName, elementIcon, isPlayer, maxPool, pathSection, playerOrder, sourceColor, whatIcons } from "./parts.js";
import { NO_QUERY } from "../query.js";
import { eventMatches, hitMatches } from "./search.js";
import { FLAG, contribution, damageStore, isHeal } from "./store.js";

const ACTORS = 100; // cards at most
const FOLD_SHARE = 0.02; // a row under this share of what its actor took: folded (design.md: ~2 %, to tune)
const MIN_WIDTH = 0.04; // a bar's track never narrower than this share (a Psycho beside a boss: still a bar)

/** The effects still going on, now: victim -> Set(who applied them). Applied and not ended (the events), but the events
 *  alone leave some on for good (the user: "Still going" kept effects over long ago) - an end can come without the
 *  instigator its start had (ticks from "?" right after an "effect ended" - the user's log, Tork): an end without one
 *  closes the oldest still open of that effect on that victim. And only with proof it's on: a tick from them on it in
 *  the last RUNNING_MS (a tick every ~0.33 s - notes.md), the victim not dead. */
const RUNNING_MS = 2000;
function runningEffects(store) {
  const open = new Map(); // victim|effect -> [who applied it, ...], oldest first
  for (const e of store.events) {
    if (e.kind !== "fx+" && e.kind !== "fx-") continue;
    const key = `${e.actor}|${e.rest[1]}`;
    let list = open.get(key);
    if (e.kind === "fx+") { if (!list) open.set(key, list = []); list.push(e.other); continue; }
    if (!list) continue;
    const i = e.other ? list.indexOf(e.other) : 0;
    list.splice(i >= 0 ? i : 0, 1); // (an instigator not among them: the oldest closed - the same reason)
    if (!list.length) open.delete(key);
  }
  const now = store.now(), ticking = new Set();
  store.eachHitBack(now - RUNNING_MS, now, (h) => { if (h.f & FLAG.TICK) ticking.add(`${h.v}|${h.a}`); });
  const out = new Map();
  for (const [key, list] of open) {
    const victim = Number(key.split("|")[0]);
    if ((store.lives.get(victim)?.death ?? -Infinity) > -Infinity) continue;
    for (const by of list) {
      if (!ticking.has(`${victim}|${by}`)) continue;
      if (!out.has(victim)) out.set(victim, new Set());
      out.get(victim).add(by);
    }
  }
  return out;
}

const addRow = (rows, key, init, h, amount) => {
  let r = rows.get(key);
  if (!r) rows.set(key, r = { ...init, amount: 0, n: 0, crits: 0, kills: 0, last: -Infinity });
  r.amount += amount;
  r.n += h.f & FLAG.FOLDED ? h.c : 1;
  if (h.f & FLAG.CRIT) r.crits++;
  if (h.f & FLAG.KILL) r.kills++;
  r.last = Math.max(r.last, h.t);
};

/** What happened in [t1, t2]: the victims (not players) and the players, each with their numbers and rows. */
export function gatherRecap(store, t1, t2, query = NO_QUERY) {
  const victims = new Map(), players = new Map();
  const victim = (id) => {
    let x = victims.get(id);
    if (!x) victims.set(id, x = { id, taken: 0, parts: new Map(), rows: new Map(), last: -Infinity, death: -Infinity });
    return x;
  };
  const player = (id) => {
    let x = players.get(id);
    if (!x) players.set(id, x = { id, dealt: 0, contrib: 0, slag: 0, kills: 0, shots: 0, crits: 0, healed: 0, received: 0, taken: 0,
      downed: 0, winds: 0, bled: 0, revived: 0, rows: new Map(), heals: new Map(), downs: [], revives: [] });
    return x;
  };
  for (const id of playerOrder(store)) player(id); // (every player a tab, whatever they did)
  const wanted = playerStates(store, t1, t2, query, players); // (the hits the downs name: serial -> hit, filled below)
  store.forEachHit(t1, t2, (h) => {
    if (wanted.has(h.serial)) wanted.set(h.serial, h);
    if (h.a === h.v || !hitMatches(query, store, h)) return; // (on oneself: not counted - the user)
    const amount = h.h + h.s, tick = h.f & FLAG.TICK ? 1 : 0;
    if (isHeal(h)) {
      if (h.a && isPlayer(store, h.a)) player(h.a).healed += amount;
      if (h.v && isPlayer(store, h.v)) player(h.v).received += amount;
      for (const id of [h.a, h.v]) { // (a row in the healer's tab and in the healed one's)
        if (!id || !isPlayer(store, id)) continue;
        const heals = player(id).heals, key = `${h.a}|${h.v}`;
        const r = heals.get(key) || heals.set(key, { a: h.a, v: h.v, amount: 0, n: 0 }).get(key);
        r.amount += amount;
        r.n++;
      }
      return;
    }
    if (h.a && isPlayer(store, h.a)) {
      const p = player(h.a);
      p.dealt += amount;
      if (h.f & FLAG.KILL) p.kills++;
      if (!tick) { p.shots += h.f & FLAG.FOLDED ? h.c : 1; if (h.f & FLAG.CRIT) p.crits++; } // (crits: of the hits, not the ticks)
      addRow(p.rows, `${h.w}|${h.e}|${tick}`, { w: h.w, e: h.e, tick }, h, amount);
    }
    if (!h.v) return;
    if (isPlayer(store, h.v)) player(h.v).taken += amount;
    contribution(store, h, (source, kind, part) => {
      if (isPlayer(store, source)) { const p = player(source); p.contrib += part; if (kind === 2) p.slag += part; }
      if (isPlayer(store, h.v)) return;
      const v = victim(h.v);
      let p = v.parts.get(source);
      if (!p) v.parts.set(source, p = [0, 0, 0]);
      p[kind] += part;
    });
    if (isPlayer(store, h.v)) return;
    const v = victim(h.v);
    v.taken += amount;
    v.last = Math.max(v.last, h.t);
    if (h.f & FLAG.KILL) v.death = Math.max(v.death, h.t);
    addRow(v.rows, `${h.a}|${h.w}|${h.e}|${tick}`, { a: h.a, w: h.w, e: h.e, tick }, h, amount);
  });
  for (const e of store.events) { // (dead outside a hit too: a fall)
    if (e.t > t2) break;
    if (e.kind === "died" && victims.has(e.actor)) victims.get(e.actor).death = Math.max(victims.get(e.actor).death, e.t);
  }
  return { victims, players, hits: wanted };
}

/** The players' downs and revives in [t1, t2] (the events: "down" by whom - its hit what with -, then how it ended: a
 *  "wind" - its hit the kill that gave it -, a "dead" - bled out, back by a respawn -, or an "up" revive - by whom, its
 *  other, when the game says), counted on each player; the search filters them as the Log's lines. Returns the hits
 *  they name (serial -> null, filled by the caller's pass over the hits). */
function playerStates(store, t1, t2, query, players) {
  const wanted = new Map(), open = new Map(); // (a player's down waiting for its end)
  for (const e of store.events) {
    if (e.t > t2 && !open.size) break;
    const p = players.get(e.actor);
    if (!p || !(e.kind === "down" || e.kind === "wind" || e.kind === "dead" || e.kind === "up")) continue;
    const counted = e.t >= t1 && e.t <= t2 && eventMatches(query, store, e, t(eventKey(e)));
    if (e.kind === "down") {
      if (e.t > t2) { open.delete(e.actor); continue; }
      const d = { t: e.t, by: e.other, hit: e.hit, end: "", kill: -1, reviver: 0 };
      open.set(e.actor, counted ? d : null);
      if (!counted) continue;
      p.downed++;
      p.downs.push(d);
      if (d.hit >= 0) wanted.set(d.hit, null);
      continue;
    }
    const d = open.get(e.actor);
    if (e.kind === "wind") {
      if (counted) p.winds++;
      if (d && !d.end) { d.end = "wind"; d.kill = e.hit; if (e.hit >= 0) wanted.set(e.hit, null); }
      open.delete(e.actor);
    } else if (e.kind === "dead") {
      if (counted) p.bled++;
      if (d && !d.end) d.end = "dead"; // (still open: the respawn's "up" closes it)
    } else {
      if (e.rest[0] === "revive") {
        if (d && !d.end) { d.end = "revive"; d.reviver = e.other; }
        if (counted) {
          p.revived++;
          const r = { t: e.t, a: e.other, v: e.actor };
          p.revives.push(r);
          if (e.other && e.other !== e.actor) players.get(e.other)?.revives.push(r);
        }
      }
      open.delete(e.actor);
    }
  }
  return wanted;
}

const countText = (r) => (r.tick ? (r.n === 1 ? t("dmg.oneTick") : t("dmg.nTicks", { n: r.n }))
  : r.n === 1 ? t("dmg.oneHit") : t("dmg.nHits", { n: r.n }));

/** A row of what an enemy took: who > what with (icons - the user: no weapon names, its tooltip has it), how many, the
 *  amount. */
function takenRowHtml(store, victimId, r) {
  const what = defName(store.whats.get(r.w)), el = store.elements.get(r.e);
  const tip = tipSections(what || actorName(store, r.a), [
    { kind: "meta", lines: [`${actorName(store, r.a)} → ${actorName(store, victimId)}`] },
    { kind: "stats", lines: [isShortened(r.amount) ? num(Math.round(r.amount)) : "", el?.eln || "",
      r.crits ? t("dmg.critsN", { n: r.crits }) : ""] },
    pathSection(store, r.w),
  ]);
  const kill = r.kills > 0;
  return `<div class="dmsrow${kill ? " kill" : ""}"${tip}><span class="dmwho">${actorHtml(store, r.a)}` +
    // (its "›" only before something: a melee, no element - nothing to point at)
    `${(icons => (icons ? `<span class="dmarrow">›</span>${icons}` : ""))(whatIcons(store, r.w, r.e))}</span>` +
    `<span class="dmtags">${kill ? `<span class="dmtag kill">${esc(t("dmg.dead"))}</span>` : ""}</span>` +
    `<span class="dmcount">${esc(countText(r))}</span><span class="dmamt">${esc(amountText(r.amount))}</span></div>`;
}

const byLast = (a, b) => b.last - a.last;

/** An enemy's rows: the effects still going on (pinned), the others, the small ones folded. */
function takenRowsHtml(store, x, running, more) {
  const from = running.get(x.id) || new Set(), rows = [...x.rows.values()];
  const pinned = rows.filter((r) => r.tick && from.has(r.a)).sort(byLast);
  const rest = rows.filter((r) => !pinned.includes(r)).sort(byLast);
  let small = rest.filter((r) => !r.kills && r.amount < FOLD_SHARE * x.taken);
  if (small.length < 2) small = []; // (one row folded in a "+ 1 more": no shorter)
  const shown = rest.filter((r) => !small.includes(r)), open = more.has(x.id);
  let html = "";
  if (pinned.length) {
    html += `<div class="dmpinned"><div class="dmsubhead">${esc(t("dmg.running"))}</div>` +
      pinned.map((r) => takenRowHtml(store, x.id, r)).join("") + `</div>`;
  }
  html += shown.map((r) => takenRowHtml(store, x.id, r)).join("");
  if (small.length) {
    if (open) html += small.map((r) => takenRowHtml(store, x.id, r)).join("");
    const sum = small.reduce((s, r) => s + r.amount, 0);
    html += `<button class="islink dmmore" data-dmmore="${x.id}">` +
      `${esc(open ? t("dmg.less") : t("dmg.more", { n: small.length, amount: amountText(sum) }))}</button>`;
  }
  return `<div class="dmrows">${html}</div>`;
}

/** The Enemies tab's head, in the legend's place (the user: each player to their colour's left; the enemies' tab not
 *  made taller - "don't pollute"): a short row per player who dealt some - their colour and name, a thin bar of
 *  their share of the contribution on the window's enemies (split hits / ticks / slag as the enemies' bars, a segment's
 *  tooltip saying which), the share, the amount, their kills; a click opens their tab (bindRecap). The others (enemies
 *  on each other, barrels, the world) left out - the user. Alone: their contribution and kills, for the tabs' bar. */
function playersHtml(store, data) {
  const ids = playerOrder(store);
  if (!ids.length) return "";
  const parts = new Map(ids.map((id) => [id, [0, 0, 0]]));
  for (const x of data.victims.values()) {
    for (const [id, p] of x.parts) {
      const mine = parts.get(id);
      if (mine) for (let k = 0; k < 3; k++) mine[k] += p[k];
    }
  }
  const sum = (p) => p[0] + p[1] + p[2];
  const total = [...parts.values()].reduce((s, p) => s + sum(p), 0);
  // (what it is - the user: not obvious -, its exact number when shortened)
  const exactTip = (x) => tipSections(t("dmg.contribution"), [{ kind: "meta", lines: [t("dmg.contributionTip")] },
    { kind: "stats", lines: [isShortened(x) ? num(Math.round(x)) : ""] }]);
  const stat = (label, text, tip = "") => `<span class="dmstat"${tip}><span class="dmstatl">${esc(label)}</span>${esc(text || "–")}</span>`;
  if (ids.length === 1) { // (alone: their amount and kills only - no bar, no name -, right of the tabs: the user)
    const kills = data.players.get(ids[0])?.kills || 0;
    return `<span class="dmsolo">` + stat(t("dmg.dmgShort"), total ? amountText(total) : "", exactTip(total)) +
      stat(t("dmg.kills"), kills ? num(kills) : "") + `</span>`;
  }
  // (those who took nothing off an enemy in the window: no row - the user, as the legend had them)
  const rows = ids.filter((id) => sum(parts.get(id)) > 0);
  if (!rows.length) return "";
  return `<div class="dmplayers">` + rows.map((id) => {
    const p = parts.get(id), mine = sum(p), kills = data.players.get(id)?.kills || 0;
    return `<div class="dmprow" data-dmrecap="${id}">` +
      `<span class="dmkey"><i style="--c:${sourceColor(store, id)}"></i>${esc(actorName(store, id))}</span>` +
      barHtml(store, new Map([[id, p]]), total > 0 ? mine / total : 0) +
      `<span class="dmpct">${esc(percentText(mine, total))}</span>` +
      `<span class="dmamt"${exactTip(mine)}>${esc(amountText(mine))}</span>` + stat(t("dmg.kills"), kills ? num(kills) : "") + `</div>`;
  }).join("") + `</div>`;
}

/** The Enemies tab's HTML. */
function enemiesHtml(store, data, query, more) {
  const running = runningEffects(store);
  const list = [...data.victims.values()].map((x) => ({ ...x, pool: maxPool(store, x.id), total: [...x.parts.values()]
    .reduce((s, p) => s + p[0] + p[1] + p[2], 0) }));
  list.sort((a, b) => b.pool - a.pool || b.last - a.last);
  const shown = list.slice(0, ACTORS);
  if (!shown.length) return `<div class="note">${esc(t(!query.empty ? "dmg.noMatch" : "dmg.quietWindow"))}</div>`;
  // (an unknown pool - never seen on the map, an object: what it took stands for it)
  const sizeOf = (x) => x.pool || x.total;
  const biggest = Math.max(...shown.map(sizeOf), 1);
  return (playerOrder(store).length > 1 ? playersHtml(store, data) : "") + `<div class="dmcards">` + shown.map((x) => {
    const dead = x.death > -Infinity, size = sizeOf(x);
    const from = running.get(x.id), fx = from ? [...new Set([...x.rows.values()]
      .filter((r) => r.tick && from.has(r.a)).map((r) => r.e))].map((e) => elementIcon(store, e)).join("") : "";
    const filled = dead ? 1 : size > 0 ? Math.min(1, x.total / size) : 0;
    return `<div class="dmcard${dead ? " dead" : ""}"><div class="dmentry open"><span class="dmwho">${actorHtml(store, x.id)}</span>` +
      `<span class="dmstate">${fx}${dead && ![...x.rows.values()].some((r) => r.kills) ? `<span class="dmtag kill">${esc(t("dmg.dead"))}</span>` : ""}</span>` +
      `<span class="dmstats"><span class="dmstat taken"><span class="dmstatl">${esc(t("dmg.taken"))}</span>${esc(amountText(x.taken))}</span></span></div>` +
      barHtml(store, x.parts, filled, Math.max(MIN_WIDTH, size / biggest)) + takenRowsHtml(store, x, running, more) + `</div>`;
  }).join("") + `</div>`;
}

/** A player's tab (the tab says whose: no card of theirs around it - the user): a card per section, each its tiles -
 *  always all of them, an empty one a dim dash: every player's tab the same shape (the user, 2026-11-27) - and its
 *  lists: offense (dealt, contribution, slag, kills, crits; a row per weapon), survival (taken, downed, second wind,
 *  bled out, revived; the downs), the revives (when there are), healing (given, received; a row per healer > healed). */
function playerHtml(store, data, id) {
  const p = data.players.get(id);
  if (!p) return `<div class="note">${esc(t("dmg.quietWindow"))}</div>`;
  const count = (x) => (x ? num(x) : "");
  // (an amount: shortened - 1.8M -, its exact number in the tooltip, as the rows')
  const amount = (label, x, cls = "", note = "") => [label, x ? amountText(x) : "", cls,
    note || (x && isShortened(x)) ? tipSections(label, [{ kind: "meta", lines: [note] },
      { kind: "stats", lines: [x && isShortened(x) ? num(Math.round(x)) : ""] }]) : ""];
  const card = (key, tiles, lists) => `<div class="dmcard dmsec"><div class="dmsubhead">${esc(t(key))}</div>` + (!tiles.length ? lists
    : `<div class="dmtrow">` + tiles.map(([label, text, cls = "", tip = ""]) => `<span class="dmtile${text ? (cls ? ` ${cls}` : "") : " none"}"${tip}>` +
      `<b>${esc(text || "–")}</b><span class="dmstatl">${esc(label)}</span></span>`).join("") + `</div>${lists}`) + `</div>`;
  return `<div class="dmcards">` + card("dmg.offense", [amount(t("dmg.dealt"), p.dealt, "", t("dmg.dealtTip")),
    amount(t("dmg.contribution"), p.contrib, "", t("dmg.contributionTip")),
    // (slag's tile in a game with slag only - the Pre-Sequel's, the original's have none: game.js, games SLAG)
    ...(hasFeature("slag") ? [amount(partLabel(store, 2), p.slag)] : []), [t("dmg.kills"), count(p.kills)], [t("dmg.crits"), p.shots ? percentText(p.crits, p.shots) : ""]], weaponRowsHtml(store, p)) +
    card("dmg.survival", [amount(t("dmg.taken"), p.taken), [t("dmg.downed"), count(p.downed), "bad"],
      [t("dmg.wind"), count(p.winds), "heal"], [t("dmg.bledOut"), count(p.bled), "bad"], [t("dmg.revived"), count(p.revived)]],
    downRowsHtml(store, p, data.hits)) +
    // (the revives: a card of their own - the user -, only when there are: no tiles to keep the shape of)
    (p.revives.length ? card("dmg.revives", [], reviveRowsHtml(store, p)) : "") +
    card("dmg.healed", [amount(t("dmg.given"), p.healed, "heal"), amount(t("dmg.received"), p.received, "heal")], healRowsHtml(store, p)) +
    `</div>`;
}

/** A player's weapons: a row each (what with - its icons, its name -, its share of what they dealt, hits, amount). */
function weaponRowsHtml(store, p) {
  const rows = [...p.rows.values()].sort((a, b) => b.amount - a.amount);
  if (!rows.length) return "";
  return `<div class="dmrows"><div class="dmsubhead">${esc(t("dmg.weapons"))}</div>` + rows.map((r) => {
    const what = defName(store.whats.get(r.w)), el = store.elements.get(r.e);
    const tip = tipSections(what || "?", [{ kind: "stats", lines: [isShortened(r.amount) ? num(Math.round(r.amount)) : "",
      el?.eln || "", r.crits ? t("dmg.critsN", { n: r.crits }) : "", r.kills ? `${t("dmg.kills")}: ${num(r.kills)}` : ""] }, pathSection(store, r.w)]);
    return `<div class="dmsrow${r.kills ? " kill" : ""}"${tip}><span class="dmwho">${whatIcons(store, r.w, r.e) || `<span class="dmwhat"></span>`}` +
      `<span class="nm">${esc(what || "?")}</span></span><span class="dmtags"><span class="dmtag">${esc(percentText(r.amount, p.dealt))}</span></span>` +
      `<span class="dmcount">${esc(countText(r))}</span><span class="dmamt">${esc(amountText(r.amount))}</span></div>`;
  }).join("") + `</div>`;
}

/** A player's downs, the latest first: who / what downed them, how it ended (a second wind - the kill in its tooltip -,
 *  revived - by whom when the game says -, bled out, or still down), when ("" none). */
function downRowsHtml(store, p, hits) {
  if (!p.downs.length) return "";
  const ENDS = { wind: ["dmg.wind", "heal"], revive: ["dmg.revived", "heal"], dead: ["dmg.bledOut", "kill"], "": ["dmg.stillDown", "down"] };
  return `<div class="dmrows"><div class="dmsubhead">${esc(t("dmg.downs"))}</div>` + [...p.downs].reverse().map((d) => {
    const hit = hits.get(d.hit), kill = hits.get(d.kill), by = d.by || hit?.a || 0;
    const icons = hit ? whatIcons(store, hit.w, hit.e) : "";
    const [key, cls] = ENDS[d.end];
    const end = d.end === "revive" && d.reviver ? t("dmg.revivedBy", { name: actorName(store, d.reviver) }) : t(key);
    const tip = tipSections(t("dmg.downed"), [{ kind: "meta", lines: [by ? `${actorName(store, by)} → ${actorName(store, p.id)}` : "",
      kill ? t("dmg.windKill", { name: actorName(store, kill.v) }) : ""] }]);
    return `<div class="dmsrow"${tip}><span class="dmwho">${by ? actorHtml(store, by) : ""}` +
      `${icons ? `${by ? `<span class="dmarrow">›</span>` : ""}${icons}` : ""}</span>` +
      `<span class="dmtags"><span class="dmtag ${cls}">${esc(end)}</span></span>` +
      `<span class="dmcount">${esc(clockText(store, d.t))}</span><span class="dmamt"></span></div>`;
  }).join("") + `</div>`;
}

/** The revives a player is in, the latest first: who revived whom (the reviver when the game says), when ("" none). */
function reviveRowsHtml(store, p) {
  if (!p.revives.length) return "";
  return `<div class="dmrows">` + [...p.revives].reverse().map((r) =>
    `<div class="dmsrow"><span class="dmwho">${r.a ? `${actorHtml(store, r.a)}<span class="dmarrow">›</span>` : ""}${actorHtml(store, r.v)}</span>` +
    `<span class="dmtags"><span class="dmtag heal">${esc(t("dmg.revived"))}</span></span>` +
    `<span class="dmcount">${esc(clockText(store, r.t))}</span><span class="dmamt"></span></div>`).join("") + `</div>`;
}

/** A player's healing: a row per healer > healed pair they're in (given or received), the biggest first ("" none). */
function healRowsHtml(store, p) {
  if (!p.heals.size) return "";
  const rows = [...p.heals.values()].sort((a, b) => b.amount - a.amount);
  return `<div class="dmrows">` + rows.map((r) =>
    `<div class="dmsrow"><span class="dmwho">${actorHtml(store, r.a)}<span class="dmarrow">›</span>${actorHtml(store, r.v)}</span>` +
    `<span class="dmtags"></span>` +
    `<span class="dmamt heal">${esc(amountText(r.amount))}</span></div>`).join("") + `</div>`;
}

/** The Recap's HTML. `state`: {tab: "enemies" or a player's id, more: Set(ids whose small rows are shown)}. */
export function recapHtml(store, t1, t2, query = NO_QUERY, state = { tab: "enemies", more: new Set() }) {
  const data = gatherRecap(store, t1, t2, query);
  const ids = playerOrder(store);
  const tab = ids.includes(state.tab) ? state.tab : savedTab(store, ids, state.tab);
  const tabs = `<div class="mtools dmrecaptabs"><span class="seg">` +
    `<button data-dmrecap="enemies" class="${tab === "enemies" ? "on" : ""}">${esc(t("dmg.enemies"))}</button>` +
    ids.map((id) => `<button data-dmrecap="${id}" class="${tab === id ? "on" : ""}">${esc(actorName(store, id))}</button>`).join("") +
    `</span>${tab === "enemies" && ids.length === 1 ? playersHtml(store, data) : ""}</div>`;
  return tabs + (tab === "enemies" ? enemiesHtml(store, data, query, state.more) : playerHtml(store, data, tab));
}

/** A tab as saved (settings.ui.recapTab - "enemies", "me", a player's name: a session's ids aren't the next's) -> its
 *  id now ("enemies" when that player isn't in the log). */
function savedTab(store, ids, key) {
  if (key === "me") return ids.find((id) => store.actors.get(id)?.k === "me") ?? "enemies";
  return ids.find((id) => store.actors.get(id)?.k !== "me" && actorName(store, id) === key) ?? "enemies";
}

/** The Recap's clicks (on its list, delegated): its tabs, "+ N more" shows / hides an enemy's small rows. */
export function bindRecap(list, state, changed) {
  list.onclick = (e) => {
    const more = e.target.closest("[data-dmmore]"), tab = e.target.closest("[data-dmrecap]");
    if (more) {
      const id = Number(more.dataset.dmmore);
      if (state.more.has(id)) state.more.delete(id); else state.more.add(id);
    } else if (tab) {
      state.tab = tab.dataset.dmrecap === "enemies" ? "enemies" : Number(tab.dataset.dmrecap);
      // (kept for the next time - the user: as the other tabs are; by what lasts - "me", a name -, not by id)
      const def = state.tab === "enemies" ? null : damageStore.actors.get(state.tab);
      settings.ui.recapTab = !def ? "enemies" : def.k === "me" ? "me" : actorName(damageStore, state.tab);
      saveSettings();
    } else return;
    changed();
  };
}
