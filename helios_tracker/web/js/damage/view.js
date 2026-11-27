// The damage log in the drawer (the Info tab's Damage section's "All", as Mission's / Shops'), laid out as the mission
// log: on top its tabs, then the tab's own filters, then its list, scrolling alone. Three tabs, one job each
// (settings.ui.damageTab - design.md "The rework"):
// - Realtime: what's being done to the enemies now - a card each, its bar split by who (realtime.js);
// - Recap: who did what over a stretch - the enemies' bars and what they took, a tab per player (recap.js);
// - Log: every line, newest first - each hit (who -> whom, how much, what with, its element, crit, killing blow,
//   a heal...) and what happened outside a hit (an effect applied by a splash, one ended, a player bled out / back up,
//   a map change).
// Recap and Log share their filters: a search (search.js) and the time range (window.js - clock times; the user: one
// fight recapped, then its lines).
// Built once (the search keeps its focus: the players' updates redraw the drawer); its list and the range's handles
// drawn again from the frames (draw.js), throttled, the DOM written only when the text changed; Realtime's cards
// glide every frame. The Log a window over the store (logindex.js - no pages: a long session's hundreds of thousands
// of hits cost no more than a fight's), a virtual list (vlist.js: following the new lines at the top, the reader's
// line kept in place further down). A "back to top" button once down the list (the mission log's): the Log's after
// ~100 lines (the user: not for a few), the Recap's after 150 px as the others.
import { $, esc } from "../dom.js";
import { num, t } from "../i18n.js";
import { saveSettings, settings } from "../settings.js";
import { S } from "../state.js";
import { saveDrawer } from "../ui/drawer.js";
import { tipSections } from "../ui/hovertip.js";
import { openDetail } from "../ui/detail.js";
import { renderInspector } from "../ui/inspector.js";
import { queryHtml, showFold } from "../ui/listfold.js";
import { renderPlayers } from "../ui/players.js";
import { icon } from "../icons.js";
import { amountText, amountWidth, isShortened } from "./amount.js";
import { LogIndex, eventKey } from "./logindex.js";
import { animateRealtime, buildRealtime, updateRealtime } from "./realtime.js";
import { bindRecap, recapHtml } from "./recap.js";
import { TAGS, actorHtml, actorName, actorOnMap, clockText, defName, pathSection, watchIcons, whatIcons } from "./parts.js";
import { NO_QUERY } from "../query.js";
import { eventMatches, hitMatches, searchQuery } from "./search.js";
import { FLAG, damageStore } from "./store.js";
import { virtualList } from "./vlist.js";
import { bindRange, rangeHtml, refreshRange, windowSpan } from "./window.js";

const VIEWS = ["realtime", "recap", "log"];
const EVERY_MS = 250;
const TO_TOP_LINES = 100; // the Log's lines down before its "back to top" shows (the user: 50-200)
const TO_TOP_AFTER = 150; // px down the Recap before it shows (the mission log's)

let lastAt = -Infinity, builtKey = "", listShown = "", vlist = null;
const logIndex = new LogIndex(damageStore);

/** Opens the damage log (`state`: as it was - back from a panel opened from it). */
export function openDamageLog(state = null) {
  S.damageView = state || { query: settings.ui.damageQuery, tab: settings.ui.recapTab || "enemies", more: new Set() }; // (tab, more: the Recap's - recap.js)
  S.inspect = null;
  S.detail = null;
  S.missionView = null;
  S.shopView = null;
  $("inspector").classList.add("open");
  saveDrawer();
  renderPlayers();
  renderInspector(true);
}

const viewOf = () => (VIEWS.includes(settings.ui.damageTab) ? settings.ui.damageTab : "realtime");

export function renderDamageView(resetScroll) {
  const body = $("ibody"), store = damageStore, view = viewOf();
  $("itabs").style.display = "none";
  $("iwho").textContent = t("dmg.title");
  showQuery(); // (no "N hits kept" - the user: pointless)
  body.classList.add("mlistview"); // (the list scrolls alone, under the search and the views: the mission log's)
  const key = `${view}|${t("dmg.view.log")}`; // (built again for another view, another language)
  if (key !== builtKey || !$("dmList")) {
    builtKey = key;
    const tabs = `<div class="mtools"><span class="seg">` + VIEWS.map((v) =>
      `<button data-dmview="${v}" class="${v === view ? "on" : ""}">${esc(t("dmg.view." + v))}</button>`).join("") + `</span></div>`;
    const filters = view === "realtime" ? ""
      : `<input type="search" id="dmSearch" class="msearch" placeholder="${esc(t("dmg.search"))}" title="${esc(t("search.tip"))}"` +
        ` value="${esc(S.damageView.query || "")}">${rangeHtml()}`;
    body.innerHTML = `<div class="mfilters">${tabs}${filters}</div><div id="dmList" class="damage"></div>` +
      `<button class="mtotop" id="dmToTop" title="${esc(t("mlog.toTop"))}">${icon("chevronUp")}</button>`;
    $("dmList").addEventListener("scroll", syncToTop, { passive: true });
    $("dmList").addEventListener("click", locate);
    $("dmToTop").onclick = () => {
      if (vlist) vlist.toTop(); // (at once: a smooth scroll over thousands of lines, the new ones moving it meanwhile)
      else $("dmList").scrollTo({ top: 0, behavior: "smooth" });
    };
    for (const b of body.querySelectorAll("[data-dmview]")) {
      b.onclick = () => { settings.ui.damageTab = b.dataset.dmview; saveSettings(); renderDamageView(true); };
    }
    if (view !== "realtime") {
      $("dmSearch").oninput = (e) => { S.damageView.query = settings.ui.damageQuery = e.target.value; saveSettings(); showQuery(); drawList(true); };
      bindRange(body.querySelector("[data-dmrange]"), store, () => drawList(false));
    }
    listShown = "";
    watchIcons($("dmList"));
    vlist = view === "log" ? virtualList($("dmList")) : null;
    if (view === "recap") bindRecap($("dmList"), S.damageView, () => drawList(false));
    if (view === "realtime") buildRealtime($("dmList"));
  }
  showFold("damageFold", body.querySelector(".mfilters")); // (the views and filters folded away or not: listfold.js)
  drawList(resetScroll);
}

/** A name still on the map clicked (parts.js actorOnMap - checked again: it may have died since the line was drawn):
 *  its panel - the map's brackets around it, a line to it from the tracked player (draw.js) -, a back button to the
 *  log as it was (the user: click the living ones to see where they are). */
let backBound = false;
function locate(e) {
  const el = e.target instanceof Element ? e.target.closest("[data-dmloc]") : null;
  if (!el) return;
  const at = actorOnMap(damageStore, Number(el.dataset.dmloc));
  if (!at) { el.classList.remove("loc"); return; }
  e.stopPropagation();
  if (!backBound) {
    backBound = true;
    $("inspector").addEventListener("click", (ev) => {
      const back = ev.target instanceof Element ? ev.target.closest("[data-detail-back]") : null;
      if (back && S.detail?.back?.k === "damage") openDamageLog(S.detail.back.state);
    });
  }
  openDetail(at.kind, at.id);
}

/** Under the title: the search while the filters are folded away (Realtime has none). */
const showQuery = () => {
  $("isub").innerHTML = viewOf() === "realtime" ? "" : queryHtml("damageFold", S.damageView.query || "");
};

/** The view's list as the window and the search are now. */
function drawList(resetScroll) {
  const list = $("dmList");
  if (!list) return;
  const store = damageStore;
  if (viewOf() === "realtime") { updateRealtime(store); return; }
  const [t1, t2] = windowSpan(store), query = searchQuery(S.damageView.query || "");
  list.style.setProperty("--dmamt", amountWidth(store.maxHit)); // (as wide as the biggest hit yet: amount.js)
  if (vlist) {
    const rows = logIndex.sync(query).window(t1, t2);
    if (rows.total) vlist.set(rows.total, (i) => itemHtml(store, rows.row(i)), { reset: resetScroll, key: rows.key, find: rows.find });
    else vlist.set(1, () => emptyHtml(store, query), { reset: resetScroll });
  } else {
    const html = recapHtml(store, t1, t2, query, S.damageView);
    if (html !== listShown) { listShown = html; list.innerHTML = html; }
    if (resetScroll) list.scrollTop = 0;
  }
  syncToTop();
}

/** The "back to top" button: shown once down the list a bit, over the list's top right (placed at the list's top: the
 *  filters above can change height - the mission log's). */
function syncToTop() {
  const list = $("dmList"), btn = $("dmToTop");
  if (!list || !btn) return;
  const show = list.scrollTop > (vlist ? TO_TOP_LINES * vlist.rowPx() : TO_TOP_AFTER);
  if (btn.classList.contains("on") !== show) btn.classList.toggle("on", show);
  if (show) btn.style.top = `${list.offsetTop + 6}px`;
}

/** From draw.js' frame: the window's handles (live: it slides) and the list. */
export function refreshDamageView(now) {
  if (!S.damageView) return;
  animateRealtime(now); // (every frame: the cards' glide - the Refresh rate's)
  if (now - lastAt < EVERY_MS) return;
  lastAt = now;
  if (!$("dmList")) return;
  const range = document.querySelector("#ibody [data-dmrange]");
  if (range) refreshRange(range, damageStore); // (its times slide with the game: window.js)
  drawList(false);
}

/** A hit's line: who -> whom, its tags, what with (icons), the amount; the details in its tooltip (the page's own -
 *  hovertip.js: what with, who -> whom, when; the element, health / shield). */
function hitHtml(store, h) {
  const el = store.elements.get(h.e);
  const tags = TAGS.filter(([bit]) => h.f & bit).map(([, key, cls]) => `<span class="dmtag ${cls}">${esc(t(key))}</span>`).join("") +
    (h.f & FLAG.FOLDED ? `<span class="dmtag">×${num(h.c)}</span>` : "");
  const tip = tipSections(defName(store.whats.get(h.w)) || actorName(store, h.a), [
    { kind: "meta", lines: [`${actorName(store, h.a)} → ${actorName(store, h.v)}`, clockText(store, h.t)] },
    { kind: "stats", lines: [isShortened(h.h + h.s) ? num(Math.round(h.h + h.s)) : "", el?.eln || "",
      h.h && h.s ? t("dmg.split", { h: num(Math.round(h.h)), s: num(Math.round(h.s)) }) : h.s ? t("dmg.shield") : ""] },
    pathSection(store, h.w),
  ]);
  return `<div class="dmrow${h.f & FLAG.KILL ? " kill" : ""}"${tip}>` +
    `<span class="dmwho">${actorHtml(store, h.a)}<span class="dmarrow">→</span>${actorHtml(store, h.v)}</span>` +
    `<span class="dmtags">${tags}</span>${whatIcons(store, h.w, h.e) || "<span></span>"}` +
    `<span class="dmamt${h.f & FLAG.HEAL ? " heal" : h.s && !h.h ? " shield" : ""}">${esc(amountText(h.h + h.s))}</span></div>`;
}

/** What happened outside a hit: who (<- by whom), what it was; an effect's name in its tooltip. */
function eventHtml(store, e) {
  let who = e.kind === "level" ? `<span class="nm">${esc(e.rest[0] || "")}</span>` : actorHtml(store, e.actor);
  if (e.other) who += `<span class="dmarrow">←</span>${actorHtml(store, e.other)}`;
  const fx = e.kind === "fx+" || e.kind === "fx-";
  const tip = tipSections(t(eventKey(e)), [
    { kind: "meta", lines: [fx ? defName(store.whats.get(e.rest[1])) : "", clockText(store, e.t)] },
    fx ? pathSection(store, e.rest[1]) : null,
  ]);
  return `<div class="dmrow ev ${esc(e.kind.replace(/\W/g, ""))}"${tip}><span class="dmwho">${who}</span>` +
    `<span class="dmtags"><span class="dmtag">${esc(t(eventKey(e)))}</span></span><span></span><span class="dmamt"></span></div>`;
}

/** A log row's HTML (logindex.js: a second's heading, a hit, an event; none - a line come in since the count: an empty
 *  row, the next drawing has it). */
export const itemHtml = (store, item) => (!item ? `<div class="dmrow"></div>`
  : item.head != null ? `<div class="dmtime">${esc(clockText(store, item.head * 1000 - store.t0))}</div>`
  : item.hit ? hitHtml(store, item.hit) : eventHtml(store, item.event));

const emptyHtml = (store, query) =>
  `<div class="note">${esc(t(!query.empty ? "dmg.noMatch" : store.count ? "dmg.quietWindow" : "dmg.none"))}</div>`;

/** The log's first `rows` rows as one HTML (the tests'). */
export function linesHtml(store, rows, t1 = -Infinity, t2 = Infinity, query = NO_QUERY) {
  const win = new LogIndex(store).sync(query).window(t1, t2);
  let html = "";
  for (let i = 0; i < Math.min(rows, win.total); i++) html += itemHtml(store, win.row(i));
  return html || emptyHtml(store, query);
}
