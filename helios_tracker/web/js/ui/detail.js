// The detail panel: a clicked object (not a player), in the inspector's drawer.
import { $, esc, nameHtml } from "../dom.js";
import { UU_PER_METER } from "../geo.js";
import { num, t } from "../i18n.js";
import { icon } from "../icons.js";
import { cardIconKey, isGear, nameText, rarity, shownHealth, shownMaxHealth } from "../model.js";
import { S, findDetail, isTrackedPlayer, itemById, onSale, pawnPos, trackedPawn } from "../state.js";
import { saveDrawer } from "./drawer.js";
import { bindItems, openInspector, renderInspector } from "./inspector.js";
import { itemHtml, pickupAmount, pickupIconHtml, priceText, rarityName } from "./items.js";
import { drawBars } from "./playerinfo.js";
import { renderPlayers } from "./players.js";
import { oddsHtml } from "./odds.js";
import { machineStockHtml } from "./shops.js";
import { foldText, missionItemNotYet, missionsById } from "../missions.js";

/** Opens an object's / marker's panel. From the vending machines' list: a back button to it (`back`: that machine
 *  first on return - shops.js); from the damage log: to it, as it was (its state - damage/view.js). */
export function openDetail(kind, id) {
  S.detail = { kind, id, back: S.shopView ? { k: "shops", id } : S.damageView ? { k: "damage", state: S.damageView } : null };
  S.inspect = null;
  S.missionView = null;
  S.shopView = null;
  S.damageView = null;
  $("inspector").classList.add("open");
  saveDrawer();
  renderPlayers();
  renderInspector(true);
}

/** Opens what a link names (data-open-detail + data-kind: the Nearby list, the Layers tab's search): a player, their
 *  inspector; anything else, its panel. */
export function openThing(kind, id) {
  if (kind === "me" || kind === "player") openInspector(id);
  else openDetail(kind, id);
}

/** A link to a mission in the mission log (the drawer's delegated click: missionlog.js). */
const missionLink = (id, name) => `<a class="mlink" data-open-mission="${esc(id)}">${nameHtml(name)}</a>`;
/** A quest giver's listed mission ({i, n, end}): its link, "to hand in" after it for one ready. */
const listedLink = (e) => missionLink(e.i, e) + (e.end ? ` <span class="muted">· ${esc(t("detail.handIn"))}</span>` : "");

/** Who a quest giver's "!" is on (its "by": an NPC or an object, e.g. the bounty board) and the kind its
 *  panel opens as, or null (not known here). */
function giverOf(id) {
  const pawn = S.pawns.get(id);
  if (pawn) return { item: pawn, kind: pawn.k };
  const obj = S.objects.find((o) => o.i === id);
  return obj ? { item: obj, kind: obj.cat } : null;
}

const AT_UU = 300; // an objective point "at" an object / NPC: within 3 m of it

/** What an objective point sits on (a teleporter, a chest, an NPC...): the nearest object / non-player
 *  pawn within AT_UU, as giverOf, or null. */
function objectiveAt(mk) {
  let best = null, bestD = AT_UU;
  const consider = (item, kind) => {
    const d = Math.hypot(item.x - mk.x, item.y - mk.y, item.z - mk.z);
    if (d < bestD) { best = { item, kind }; bestD = d; }
  };
  for (const o of S.objects) consider(o, o.cat);
  for (const p of S.pawns.values()) if (p.k === "npc" || p.k === "vehicle") consider(p, p.k);
  return best;
}

/** A link opening an NPC's / object's panel (the drawer's delegated click: missionlog.js). */
const detailLink = (at) => `<a class="mlink" data-open-detail="${esc(at.item.i)}" data-kind="${esc(at.kind)}">${nameHtml(at.item)}</a>`;

/** What a map thing is, as its panel's header says it: a pickup's rarity and class, else its kind ("Big chest"). */
function kindText(kind, it) {
  if (it.boss) return t("tip.boss"); // (its AI class's bBoss)
  if (kind !== "loot") return t("tip." + kind, null, kind);
  return (isGear(it.c) ? rarityName(it.q) + " · " : "") + nameText({ n: String(it.c || "Pickup"), raw: 1 });
}

// The Nearby list: what's this close to the shown thing - across (on the map: the user's "1 m or so") and in height
// (apart: a quest marker floats above its NPC's head, a pawn's position is its middle - measured in 3D, Marcus under
// his "!" was out; the user saw it). Another floor stays out.
const NEAR_UU = 1.5 * UU_PER_METER, NEAR_HEIGHT_UU = 3 * UU_PER_METER;

const openedCards = new Set(); // ground items whose card was opened once for them (then as the user leaves it)

/** Everything on the map with a panel: objects, loot, pawns (not respawning: their position means nothing), point
 *  objectives / quest givers - [{ item, kind }]. */
export function mapThings() {
  const out = [];
  for (const o of S.objects) out.push({ item: o, kind: o.cat });
  for (const p of S.pickups) out.push({ item: p, kind: "loot" });
  for (const p of S.pawns.values()) if (p.rs !== 2) out.push({ item: p, kind: p.k });
  for (const mk of S.missions.markers) if (!mk.rad) out.push({ item: mk, kind: mk.k });
  return out.filter(({ item }) => item.x != null);
}

/** Where a map thing is now (a pawn: interpolated). */
const thingPos = (item, now) => (item.fx !== undefined ? pawnPos(item, now) : item);

/** What names a map thing (an objective point / a quest giver: its objective or mission). */
const thingNamed = (item, kind) => (kind === "objective" || kind === "directive" ? item.objective || item.mission : item);

/** Everything on the map within NEAR_UU across (and NEAR_HEIGHT_UU in height) of `it` (mapThings; not itself), the
 *  closest first: [{ item, kind, d }] - the markers stacked there, one click away (the map's click picks one). */
function nearby(it) {
  const now = performance.now(), at = thingPos(it, now), out = [];
  for (const { item, kind } of mapThings()) {
    if (item === it) continue;
    const pos = thingPos(item, now);
    const d = Math.hypot(pos.x - at.x, pos.y - at.y);
    if (d <= NEAR_UU && Math.abs(pos.z - at.z) <= NEAR_HEIGHT_UU) out.push({ item, kind, d });
  }
  return out.sort((a, b) => a.d - b.d);
}

/** The map things whose name holds every word of `query` (case and accents ignored: missions.js foldText), with their
 *  distance across from `at` (a position; none: d null), the closest first, then by name: [{ item, kind, d }] - the
 *  Layers tab's search. */
export function findThings(things, query, at) {
  const words = foldText(query).split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const now = performance.now();
  return things.map(({ item, kind }) => ({ item, kind, name: foldText(nameText(thingNamed(item, kind))) }))
    .filter(({ name }) => words.every((w) => name.includes(w)))
    .map(({ item, kind, name }) => {
      const pos = thingPos(item, now);
      return { item, kind, name, d: at ? Math.hypot(pos.x - at.x, pos.y - at.y) : null };
    })
    .sort((a, b) => (a.d ?? 0) - (b.d ?? 0) || a.name.localeCompare(b.name))
    .map(({ item, kind, d }) => ({ item, kind, d }));
}

/** A map thing's row: its name (a link to its panel), its kind, how far (d: none, left out). */
export function thingRowHtml({ item, kind, d }) {
  const color = kind === "loot" && isGear(item.c) ? ` style="color:${rarity(item.q || 0)[1]}"` : "";
  const far = d == null ? "" : " · " + t("unit.meters", { n: num(d / UU_PER_METER, 1) });
  return `<div class="nbrow"><a class="mlink" data-open-detail="${esc(item.i)}" data-kind="${esc(kind)}"${color}>` +
    `${nameHtml(thingNamed(item, kind))}</a><span class="nbkind">${esc(kindText(kind, item) + far)}</span></div>`;
}

/** The Nearby list: each one's name (a link to its panel), its kind, how far. */
function nearbyHtml(it) {
  const list = nearby(it);
  if (!list.length) return "";
  return `<div class="group">${esc(t("detail.nearby"))} · ${num(list.length)}</div><div class="nblist">` +
    list.map(thingRowHtml).join("") + `</div>`;
}

/** Its values that change by themselves (the game's state, many a second - never a redraw of the panel): its distance
 *  from the tracked player, where it is - texts by key (absent: no row) -, its shield and health as bars (the players'
 *  - the user: as the players', the damage log's), [[cls, label, value, fraction]...] (playerinfo.js drawBars). */
function liveValues(it) {
  const out = { bars: [] }, now = performance.now();
  const at = it.fx !== undefined ? pawnPos(it, now) : it; // (a pawn: where it's drawn, its bars as they slide)
  const me = trackedPawn(); // the tracked player
  if (me && me !== it) {
    const from = pawnPos(me, now);
    out.distance = t("unit.meters", { n: num(Math.hypot(at.x - from.x, at.y - from.y, at.z - from.z) / UU_PER_METER, 0) });
  }
  if (it.sm > 0) {
    const s = Math.max(0, at.s ?? it.sm);
    out.bars.push(["sh", t("detail.shield"), `${num(Math.round(s))} / ${num(Math.round(it.sm))}`, s / it.sm]);
  }
  if (it.m > 0) {
    const h = Math.max(0, at.h ?? it.m);
    out.bars.push(["hp", t("detail.health"), `${num(shownHealth(h))} / ${num(shownMaxHealth(it.m))}`, h / it.m]);
  }
  if (at.x != null) out.position = ["X", "Y", "Z"].map((k) => `${k} ${num(Math.round(at[k.toLowerCase()]))}`).join(" · ");
  return out;
}

/** A live value's cell (refreshDetail writes it again). */
const liveHtml = (key, text) => `<span data-live="${key}">${esc(text)}</span>`;

const LIVE_MS = 250;
let liveAt = -Infinity;

/** From draw.js' frame (throttled, the Refresh rate's): the open panel's live values (liveValues), each cell written
 *  only when its text changed - the user: its distance, health... didn't follow the game. */
export function refreshDetail(now) {
  if (!S.detail || now - liveAt < LIVE_MS) return;
  liveAt = now;
  const cells = $("ibody").querySelectorAll("[data-live]");
  if (!cells.length) return;
  const it = findDetail();
  if (!it) return;
  const values = liveValues(it);
  for (const cell of cells) {
    if (cell.dataset.live === "bars") { drawBars(cell, values.bars); continue; }
    const text = values[cell.dataset.live] ?? "";
    if (cell.textContent !== text) cell.textContent = text;
  }
}

export function renderDetail(resetScroll) {
  const body = $("ibody"), scroll = body.scrollTop;
  $("itabs").style.display = "none";
  const it = findDetail(), kind = S.detail.kind;
  if (!it) {
    $("iwho").textContent = "";
    $("isub").textContent = "";
    body.innerHTML = `<div class="note">${esc(t("detail.gone"))}</div>`;
    return;
  }
  const mission = kind === "objective" || kind === "directive";
  const back = S.detail.back ? `<button class="mback" data-detail-back title="${esc(t("shops.back"))}">${icon("back")}</button>` : "";
  const gear = kind === "loot" && isGear(it.c);
  // (gear's name in its rarity's colour, as the game's card)
  const whoName = mission ? nameHtml(it.objective || it.mission) : nameHtml(it);
  $("iwho").innerHTML = back + (gear ? `<span style="color:${rarity(it.q || 0)[1]}">${whoName}</span>` : whoName);
  $("isub").textContent = [kindText(kind, it), it.l && (kind !== "loot" || gear) ? t("insp.level", { n: it.l }) : ""]
    .filter(Boolean).join(" · ");
  const rows = [], live = liveValues(it); // (its live cells: refreshDetail)
  if (live.distance) rows.push([t("detail.distance"), null, liveHtml("distance", live.distance)]);
  if (kind === "loot" && !gear && it.am) rows.push([t("detail.amount"), pickupAmount(it)]); // money / ammo: how much
  // an object that explodes (a barrel): its element - the item cards' icon, the game's name (collector.py: its explosion's)
  if (it.xp && (it.el || it.eln)) {
    const elIcon = cardIconKey(it.el) ? `<img class="dpelement" src="/cardicon/element/${it.el}.png" ` +
      `crossorigin="anonymous" alt="" draggable="false" onerror="this.remove()"> ` : "";
    rows.push([t("detail.element"), it.eln || "", elIcon + esc(it.eln || "")]);
  }
  if (mission) {
    // its mission(s): links to them in the mission log (a quest giver can have several: "list" - the ones
    // to hand in marked); a quest giver's: who gives them, a link to their panel
    if (it.list && it.list.length > 1) rows.push([t("detail.missions"), null, it.list.map(listedLink).join("<br>")]);
    else rows.push([t("detail.mission"), null, it.list ? listedLink(it.list[0]) : it.mi ? missionLink(it.mi, it.mission) : nameHtml(it.mission)]);
    const by = kind === "directive" && it.by ? giverOf(it.by) : null;
    if (by) rows.push([t("detail.giver"), null, detailLink(by)]);
    const at = kind === "objective" && !it.rad ? objectiveAt(it) : null; // (a point, not an area)
    if (at) rows.push([t("detail.at"), null, detailLink(at)]);
    if (it.rad) rows.push([t("detail.area"), t("unit.meters", { n: num(it.rad / UU_PER_METER, 0) })]);
    rows.push([t("detail.tracked"), t(it.tracked ? "detail.yes" : "detail.no")]);
  }
  // an NPC / object giving missions (its quest-giver markers): links to them in the mission log
  const gives = kind === "directive" || kind === "objective" ? []
    : S.missions.markers.filter((m) => m.k === "directive" && m.by === it.i && m.mi).flatMap((m) => m.list || [{ i: m.mi, ...m.mission }]);
  if (gives.length) rows.push([t("detail.missions"), null, gives.map(listedLink).join("<br>")]);
  // the objective points on it ("Speak to...": within AT_UU): the objective, a link to its mission
  const on = kind === "directive" || kind === "objective" || kind === "loot" ? []
    : S.missions.markers.filter((m) => m.k === "objective" && !m.rad && Math.hypot(m.x - it.x, m.y - it.y, m.z - it.z) < AT_UU);
  if (on.length) rows.push([t("detail.objectives"), null, on.map((m) => (m.objective ? nameHtml(m.objective) + " · " : "") +
    (m.mi ? missionLink(m.mi, m.mission) : nameHtml(m.mission))).join("<br>")]);
  if (it.ms) { // a mission item: the mission it gives / is for - a link to it in the mission log
    rows.push([t(it.ms.k === "gives" ? "detail.givesMission" : "detail.forMission"), null,
      `<a class="mlink" data-open-mission="${esc(it.ms.i)}">${esc(it.ms.n)}</a>` + (it.ms.o ? ` · ${esc(it.ms.o)}` : "")]);
    // one for later (Mission items: Upcoming): why it can't be used yet - the missions it waits on, links to them
    const notYet = missionItemNotYet(it.ms, missionsById(S.log));
    if (notYet) {
      const byId = missionsById(S.log);
      const needs = (notYet.needs || []).map((i) => `<a class="mlink" data-open-mission="${esc(i)}">${esc(byId.get(i)?.n || i)}</a>`);
      rows.push([t("detail.notYet"), null, esc(t("detail.notYet." + notYet.why)) + (needs.length ? " " + needs.join(", ") : "")]);
    }
  }
  // a vending machine: its stock, a link to it in the Shops list (shops.js)
  const shop = kind === "vendor" && S.shops ? S.shops.machines.find((m) => m.i === it.i) : null;
  if (shop) {
    const n = shop.items.length + (shop.feat ? 1 : 0);
    rows.push([t("detail.stock"), null, `<a class="mlink" data-open-shop="${esc(shop.i)}">${esc(t("detail.stockItems", { n: num(n) }))}</a>`]);
  }
  // something on sale on it (a Moxxtail's drink, a pickup you pay for): its price
  const sale = kind !== "loot" ? onSale(it) : undefined;
  if (sale && priceText(sale.cost)) rows.push([t("detail.price"), priceText(sale.cost)]);
  if (it.lootable) rows.push([t("detail.status"), t(it.looted ? "detail.looted" : "detail.unlooted")]);
  if (it.lc && it.found != null) rows.push([t("detail.discovered"), t(it.found ? "detail.yes" : "detail.no")]); // (a Vault symbol: as the tooltip)
  if (it.slots) rows.push([t("detail.slots"), num(it.slots)]);
  // the technical rows (its loot lists, class, definition): folded away at the bottom ("Details", like an item's - the
  // user's call: debug more than information), as the game names them - exact, not prettified (WillowInteractiveObject,
  // the definition's full path)
  const tech = [];
  if (it.lists && it.lists.length) tech.push([t("detail.lists"), it.lists.join(", ")]);
  if (it.c) tech.push([t("item.class"), String(it.c)]);
  if (it.d) tech.push([t("detail.definition"), it.dp || it.d]);
  // where it is, in the game's units (the cursor's coordinates: tooltip.js) - a pawn's where it's drawn
  if (live.position) tech.push([t("detail.position"), null, liveHtml("position", live.position)]);
  const kvHtml = (list) => `<div class="kv">` + list.map(([k, v, h]) => `<span>${esc(k)}</span><span>${h ?? esc(v)}</span>`).join("") + `</div>`;
  // a fold (its header: the title, a count), closed until opened - remembered per object (S.itemFolds, as items')
  const fold = (key, title, count, inner) => `<div class="ifold${S.itemFolds.has(`${it.i}:${key}`) ? " open" : ""}" data-fold="${key}" ` +
    `data-id="${esc(it.i)}"><div class="ifhead">${esc(title)}<span class="ifcount">${esc(num(count))}</span></div>${inner}</div>`;
  // gear on the ground: its item's card (stats, parts - the collector's, like a backpack's: the same item by id), open
  // the first time it's shown; not read yet (a few per update): a note
  let itemCard = "";
  if (gear) {
    const card = itemById(it.it);
    if (card && !openedCards.has(card.i)) { openedCards.add(card.i); S.expanded.add(card.i); }
    const level = (S.players.find(isTrackedPlayer) || {}).lvl || 0; // (above it: marked, like a backpack's)
    itemCard = card ? itemHtml(card, level) : `<div class="note">${esc(t("detail.itemPending"))}</div>`;
  }
  // (right under its rows: what's stacked with it - the map's click may have picked a neighbour)
  // a pickup's own icon (the game's: cash, eridium, health, an ammo type), big, above its rows
  const bigIcon = kind === "loot" && !gear ? pickupIconHtml(it, "dpicon") : "";
  // its shield and health: the players' bars, above its rows (filled below: drawBars, then refreshDetail)
  const bars = live.bars.length ? `<div class="dpvit" data-live="bars"></div>` : "";
  let html = (bigIcon ? `<div class="dpicons">${bigIcon}</div>` : "") + bars + (rows.length ? kvHtml(rows) : "") + itemCard + nearbyHtml(it);
  // what it can hold: its chances when the collector worked them out (odds.js), else the pools' names
  const pools = it.odds && it.odds.length ? oddsHtml(it)
    : (it.loot || []).map((n) => `<div>${nameHtml({ n: String(n).replace(/^Pool_/, ""), raw: 1 })}</div>`).join("");
  const poolCount = it.odds && it.odds.length ? it.odds.length : (it.loot || []).length;
  if (kind === "vendor") {
    // a vending machine: what it sells, right here (the shops payload has it) - as in the vending list; the pools it
    // rolls from are technical next to that: folded away at the bottom, like an item's parts
    html += machineStockHtml(it.i);
    if (pools) html += fold("pools", t("detail.contents"), poolCount, `<div class="plist">${pools}</div>`);
  } else if (pools) { // every pool its loot is rolled from, one per line (a container: the only hint of what it drops)
    html += `<div class="group">${esc(t("detail.contents"))}</div><div class="plist">${pools}</div>`;
  }
  if (tech.length) html += fold("tech", t("item.details"), tech.length, kvHtml(tech));
  body.innerHTML = html;
  const vit = body.querySelector(".dpvit");
  if (vit) drawBars(vit, live.bars);
  bindItems(body); // (its items' cards: open / close)
  for (const fold of body.querySelectorAll(":scope > .ifold")) { // (its own folds: the pools, the details)
    fold.querySelector(".ifhead").onclick = () => {
      const key = `${fold.dataset.id}:${fold.dataset.fold}`;
      if (S.itemFolds.has(key)) S.itemFolds.delete(key); else S.itemFolds.add(key);
      fold.classList.toggle("open");
    };
  }
  body.scrollTop = resetScroll ? 0 : scroll;
}
