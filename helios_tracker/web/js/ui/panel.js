// The left panel: its tabs, the Settings tab (built from GROUPS), the Info tab's folding. The Layers tab is layers.js.
import { $, esc } from "../dom.js";
import { renderLevel } from "../data.js";
import { damageInfoChanged } from "../damage/info.js";
import { THEMES, applyLook, setThemeAttr, themeName } from "../look.js";
import { COLORS, initColors } from "../shapes.js";
import { CATALOG, langPref, setLanguage, t } from "../i18n.js";
import { icon } from "../icons.js";
import { invalidate } from "../scheduler.js";
import { RANGES, inRange, saveSettings, settings } from "../settings.js";
import { S } from "../state.js";
import { centerOnTarget, resetSpin, stopFollow } from "../view.js";
import { renderInspector } from "./inspector.js";
import { renderLayers } from "./layers.js";
import { renderMission } from "./mission.js";
import { patternTiming, renderPlayers } from "./players.js";
import { refreshStatus } from "./status.js";
import { renderViewers } from "./viewers.js";

const MOTIONS = [0, 5, 10, 15, 20, 30, 60, "smooth"];

// The Settings tab, built from this - its one place: a tab of its own per group (its heading's word; AGENTS.md: Who = the
// tracked player, Map = how the map is drawn, Panels = the interface - the last picked kept: settings.ui.settingsTab),
// a row per setting of settings.view (lang: settings.ui's). A row: its kind -
// "box" (a checkbox on the right, its key's letter by it), "range" (its label and value, the slider under them, full
// width - its range: settings.js RANGES), "seg" (a few choices side by side), "select" (full width, under its label if
// it has one) -, its label and tooltip (keys), "needs": a box it only means something with (indented under it, hidden
// while it's off), "id": its element's when not its key, "onRelease": applied when the slider is let go, not while it
// moves. The defaults: settings.js defaults()
const GROUPS = [
  { key: "who", head: "h.who", rows: [
    { kind: "select", key: "target" },
    { kind: "box", key: "follow", label: "view.follow", hotkey: "F" },
    { kind: "box", key: "rotate", label: "view.rotate", hotkey: "R", needs: "follow" },
    // (Lower: only turned to the heading - what's above the player is then ahead of them; the user)
    { kind: "range", key: "followLow", label: "view.followLow", tip: "view.followLowTip", needs: "rotate" },
  ] },
  { key: "map", head: "h.map", tip: "h.mapTip", rows: [
    { kind: "seg", key: "mapColors", label: "view.mapColors", tip: "view.mapColorsTip", options: ["theme", "game"] },
    { kind: "box", key: "smoothMap", label: "view.smoothMap", tip: "view.smoothMapTip" },
    { kind: "range", key: "mapOpacity", label: "view.mapOpacity" },
    { kind: "range", key: "markerScale", label: "view.markerScale", tip: "view.markerScaleTip" },
    { kind: "box", key: "coords", id: "coords-on", label: "view.coords", hotkey: "C" },
    { kind: "box", key: "threeD", label: "view.threeD", tip: "view.threeDTip", hotkey: "T" },
    { kind: "range", key: "heightScale", label: "view.heightScale", tip: "view.heightScaleTip", needs: "threeD" },
  ] },
  { key: "panels", head: "h.panels", tip: "h.panelsTip", rows: [
    { kind: "select", key: "theme", label: "view.theme" },
    { kind: "range", key: "panelOpacity", label: "view.panelOpacity" },
    // (the size: on release - resizing the panel while dragging moves the slider under the pointer)
    { kind: "range", key: "uiScale", label: "view.uiScaleLabel", tip: "view.uiScaleTip", onRelease: true },
    { kind: "select", key: "lang", label: "view.language" },
  ] },
  // what the page costs (the user): its redraws, the damage log's memory; and the page's background (OBS)
  { key: "perf", head: "h.performance", foot: () => aboutHtml(), rows: [
    { kind: "select", key: "motion", label: "view.motionLabel", tip: "view.motionTip" },
    // (the page around the map: 0 % for OBS - the user's place for it, in Perf)
    { kind: "range", key: "bgOpacity", label: "view.bgOpacity", tip: "view.bgOpacityTip" },
    // the damage log's (shown with the session's "damage" feature: damage/info.js, its rowId) - a minute a step, up to
    // 2 h (the user); on release (lowered, the hits past it are dropped: not at each step of a drag)
    { kind: "range", key: "keepHits", label: "view.keepHits", tip: "view.keepHitsTip", unit: "unit.minutes", onRelease: true,
      rowId: "keepHitsRow", hidden: true },
  ] },
];
const ROWS = GROUPS.flatMap((g) => g.rows);
const rowOf = (key) => ROWS.find((r) => r.key === key);
/** A row's setting means something now: the box it needs on, and that box's own (Lower: Rotate, while following). */
const rowOn = (r) => !r.needs || (!!settings.view[r.needs] && rowOn(rowOf(r.needs)));
/** How deep a row sits under the boxes it needs (its indent). */
const depth = (r) => (r.needs ? 1 + depth(rowOf(r.needs)) : 0);
const elId = (r) => r.id || r.key;
const LOOK_KEYS = ["bgOpacity", "mapOpacity", "panelOpacity", "uiScale", "markerScale"];

// What a change does beyond saving it and redrawing (the frame: invalidate)
const EFFECTS = {
  target: () => renderPlayers(),
  motion: () => patternTiming(settings.view.motion, S.hz),
  // the page's colours (themes.css); the canvas' and the layer icons' read again
  theme: () => { setThemeAttr(settings.view.theme); initColors(); applyLook(COLORS.bg); renderLayers(); },
  keepHits: () => damageInfoChanged(),
  ...Object.fromEntries(LOOK_KEYS.map((k) => [k, () => applyLook(COLORS.bg)])),
};

function rowHtml(r) {
  const tip = r.tip ? ` data-i18n-title="${r.tip}"` : "", id = elId(r);
  const label = r.label ? `<span class="slabel" data-i18n="${r.label}"></span>` : "";
  const cls = `srow s${r.kind}${r.needs ? " ssub" : ""}`, indent = (depth(r) > 1 ? ` style="--depth:${depth(r)}"` : "") +
    (r.rowId ? ` id="${r.rowId}"` : "") + (r.hidden ? " hidden" : "");
  if (r.kind === "box") {
    return `<label class="${cls}"${tip}${indent}>${label}${r.hotkey ? `<kbd>${r.hotkey}</kbd>` : ""}<input type="checkbox" id="${id}"></label>`;
  }
  if (r.kind === "range") {
    const [min, max, step] = RANGES[r.key];
    return `<div class="${cls}"${tip}${indent}>${label}<span class="sval" id="${id}Val"></span>` +
      `<input type="range" id="${id}" min="${min}" max="${max}" step="${step}"></div>`;
  }
  if (r.kind === "seg") {
    return `<div class="${cls}"${tip}${indent}>${label}<span class="seg" id="${id}">` +
      r.options.map((o) => `<button data-value="${o}" data-i18n="${r.key}.${o}"></button>`).join("") + `</span></div>`;
  }
  return `<div class="${cls}"${tip}${indent}>${label}<select id="${id}"></select></div>`;
}

const tabsHtml = () => GROUPS.map((g) => `<button data-stab="${g.key}"${g.tip ? ` data-i18n-title="${g.tip}"` : ""}></button>`).join("");
/** A tab's word: its group's heading (in capitals in the catalogs) as a word - "WHO": "Who". */
const tabWord = (g) => { const w = t(g.head).toLocaleLowerCase(); return w.charAt(0).toLocaleUpperCase() + w.slice(1); };
const pagesHtml = () => GROUPS.map((g) => `<div class="spage" data-stab="${g.key}">${g.rows.map(rowHtml).join("")}${g.foot?.() || ""}</div>`).join("");

// Perf's foot (the user): "v0.3.0 · About", a quiet link to the site (the page about the mod) (the level message's: renderVersion - empty until the game's first)
const SITE = "https://helios-tracker.zoolsmith.com/";
const aboutHtml = () => `<div class="sabout"><a id="setAbout" href="${SITE}" target="_blank" rel="noopener" title="${SITE}">` +
  `<span id="setVersion"></span><span data-i18n="about.link">${esc(t("about.link"))}</span></a></div>`;
export function renderVersion(v) { $("setVersion").textContent = v ? `v${v} · ` : ""; }

/** The Settings tab's own tab shown: the one picked (settings.ui.settingsTab), Who if it's not one. */
function showSettingsTab(key = settings.ui.settingsTab) {
  const btn = (k) => document.querySelector(`#setTabs [data-stab="${k}"]`);
  if (!btn(key)) key = "who";
  else if (key !== settings.ui.settingsTab) { settings.ui.settingsTab = key; saveSettings(); }
  for (const el of document.querySelectorAll("#setTabs button, #settingsTab .spage")) el.classList.toggle("on", el.dataset.stab === key);
}

export function renderMotion() {
  const box = $("motion");
  box.innerHTML = MOTIONS.map((m) => `<option value="${m}">${esc(
    m === 0 ? (S.hz ? t("motion.updatesRate", { n: S.hz }) : t("motion.updates"))
      : m === "smooth" ? t("motion.smooth") : t("motion.fps", { n: m }))}</option>`).join("");
  box.value = String(settings.view.motion);
}

export function renderTargets() { // "Who": the mod's player ("me"), then the others (by name: ids change per level)
  // By name, the host marked: anyone may be looking at the page ("you" would mean nothing)
  const box = $("target"), target = settings.view.target;
  const label = (p) => (p.host ? t("who.host", { name: p.n }) : p.n);
  const others = S.players.filter((p) => !p.local), self = S.players.find((p) => p.local);
  const names = others.map((p) => p.n);
  const saved = target !== "me" && !names.includes(target) ? [target] : []; // saved, not here now
  box.innerHTML = `<option value="me">${esc(self ? label(self) : t("who.player"))}</option>` +
    others.map((p) => `<option value="${esc(p.n)}">${esc(label(p))}</option>`).join("") +
    saved.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  box.value = target;
}

/** A select's options, in the page's language (Who and Refresh rate: their own). */
function renderOptions(r) {
  if (r.key === "target") return renderTargets();
  if (r.key === "motion") return renderMotion();
  const opts = r.key === "theme" ? THEMES.map((n) => [n, t("theme." + n)])
    : [["auto", t("lang.auto")], ...Object.keys(CATALOG).map((c) => [c, CATALOG[c]["lang.name"] || c])];
  $(elId(r)).innerHTML = opts.map(([v, text]) => `<option value="${v}">${esc(text)}</option>`).join("");
}

const rangeText = (r, n) => t(r.unit || "unit.percent", { n });
/** A slider's filled part, up to its handle (css: --f, a share - panel.css .srow input[type="range"]). */
const fillRange = (el) => el.style.setProperty("--f", String((el.value - el.min) / (el.max - el.min)));

/** A row showing its setting's value (as used: a slider's in its range). */
function syncRow(r) {
  const el = $(elId(r));
  if (r.kind === "box") el.checked = !!settings.view[r.key];
  else if (r.kind === "range") {
    const n = Math.round(inRange(r.key, settings.view[r.key]));
    el.value = n;
    fillRange(el);
    $(elId(r) + "Val").textContent = rangeText(r, n);
  } else if (r.kind === "seg") {
    const v = r.options.includes(settings.view[r.key]) ? settings.view[r.key] : r.options[0];
    for (const b of el.querySelectorAll("button")) b.classList.toggle("on", b.dataset.value === v);
  } else if (r.key === "lang") el.value = CATALOG[langPref] ? langPref : "auto";
  else if (r.key === "theme") el.value = themeName(settings.view.theme);
  else if (r.key !== "target") el.value = String(settings.view[r.key]); // (Who: renderTargets)
}

/** Every row again: its options' text, its value (a language change). */
function renderSettings() {
  for (const g of GROUPS) document.querySelector(`#setTabs [data-stab="${g.key}"]`).textContent = tabWord(g);
  for (const r of ROWS) { if (r.kind === "select") renderOptions(r); syncRow(r); }
  syncOff();
}

/** The settings that only mean something with another on, hidden otherwise (a row's "needs": Rotate while following,
 *  Lower turned to the heading, Heights tilted - the user: not grayed out). */
export function syncOff() {
  for (const r of ROWS) {
    const el = r.needs && $(elId(r));
    if (!el) continue;
    el.disabled = !rowOn(r);
    el.closest(".srow").hidden = el.disabled;
  }
}

function change(r, v) {
  if (r.key === "lang") { setLanguage(v); languageChanged(); return; }
  // (Follow off: through stopFollow - Rotate's turn kept, no jump; a drag / the fit key go the same way)
  if (r.key === "follow" && !v) { stopFollow(); invalidate(); return; }
  settings.view[r.key] = v;
  saveSettings();
  EFFECTS[r.key]?.();
  if (r.key === "follow") centerOnTarget();
  syncRow(r);
  syncOff();
  invalidate();
}

function initSettings() {
  $("setTabs").innerHTML = tabsHtml();
  $("settingsTab").innerHTML = pagesHtml();
  $("setTabs").onclick = (e) => { const b = e.target.closest("button"); if (b) showSettingsTab(b.dataset.stab); };
  showSettingsTab();
  for (const r of ROWS) {
    const el = $(elId(r));
    if (r.kind === "box") el.onchange = () => change(r, el.checked);
    else if (r.kind === "range") {
      if (r.onRelease) {
        el.oninput = () => { fillRange(el); $(elId(r) + "Val").textContent = rangeText(r, +el.value); };
        el.onchange = () => change(r, +el.value);
      } else el.oninput = () => change(r, +el.value);
    } else if (r.kind === "seg") {
      el.onclick = (e) => { const b = e.target.closest("button"); if (b) change(r, b.dataset.value); };
    } else el.onchange = () => change(r, r.key === "motion" && el.value !== "smooth" ? +el.value : el.value);
  }
  renderSettings();
  patternTiming(settings.view.motion, S.hz);
  $("north").onclick = resetSpin; // (the compass on the map: shown once it's turned, or turning with the heading)
  languageRenders = () => { renderSettings(); damageInfoChanged(); refreshStatus(); renderViewers(); renderLevel(); renderPlayers(); renderLayers(); renderInspector(); renderMission(); invalidate(); };
}

const TO_TOP_AFTER = 150; // px down a tab's content before the "back to top" button shows
const tabScroll = {}; // each tab's scroll, kept across tab switches (a hidden tab loses its own)

/** What scrolls in the shown tab: its content (the tabs and Layers' buttons stay above). */
const panelScroller = () => document.querySelector(".ptab.on .pscroll");

/** The panel's "back to top" button: shown once down the tab's content a bit, over its top right. */
function syncPanelToTop() {
  const list = panelScroller(), btn = $("pToTop");
  const show = !!list && !$("panel").classList.contains("collapsed") && list.scrollTop > TO_TOP_AFTER;
  if (btn.classList.contains("on") !== show) btn.classList.toggle("on", show);
  if (show) btn.style.top = `${list.offsetTop + 6}px`;
}

export function showPanelTab(name) {
  if (!document.querySelector(`.ptab[data-ptab="${name}"]`)) name = "info";
  const was = panelScroller();
  if (was) tabScroll[settings.ui.panelTab] = was.scrollTop;
  settings.ui.panelTab = name;
  saveSettings();
  for (const el of document.querySelectorAll("#ptabs button, .ptab")) el.classList.toggle("on", el.dataset.ptab === name);
  const now = panelScroller();
  if (now) now.scrollTop = tabScroll[name] || 0;
  syncPanelToTop();
}

// The page shown again in another language (the Language box, or the game's on "Auto": data.js) - set by initPanel
let languageRenders = () => {};
export function languageChanged() { languageRenders(); }

export function initPanel() {
  initSettings();

  // The Info tab's sections (Mission, Shops, Players): a click on the heading folds / unfolds one (its buttons do their own
  // thing) - remembered, like the Layers tab's categories
  const foldSection = (sec) => {
    const closed = settings.ui.closedInfo.includes(sec.dataset.sec);
    sec.classList.toggle("closed", closed);
    sec.querySelector(".isfold").innerHTML = icon(closed ? "chevronRight" : "chevronDown");
  };
  for (const sec of document.querySelectorAll(".isec")) {
    foldSection(sec);
    sec.querySelector(".ishead").addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      const key = sec.dataset.sec, list = settings.ui.closedInfo;
      settings.ui.closedInfo = list.includes(key) ? list.filter((k) => k !== key) : [...list, key];
      saveSettings();
      foldSection(sec);
    });
  }

  // Tabs, collapse
  for (const b of $("ptabs").querySelectorAll("button")) b.onclick = () => showPanelTab(b.dataset.ptab);
  showPanelTab(settings.ui.panelTab);
  // Folded or not: remembered (a refresh keeps it)
  const fold = (collapsed) => {
    $("panel").classList.toggle("collapsed", collapsed);
    $("collapse").innerHTML = icon(collapsed ? "chevronRight" : "chevronDown");
  };
  fold(!!settings.ui.panelCollapsed);
  $("collapse").onclick = () => {
    settings.ui.panelCollapsed = !settings.ui.panelCollapsed;
    saveSettings();
    fold(settings.ui.panelCollapsed);
    syncPanelToTop();
  };
  // The tab's content scrolling (scroll doesn't bubble: caught on the way down): its "back to top" button
  $("panel").addEventListener("scroll", (e) => { if (e.target.classList.contains("pscroll")) syncPanelToTop(); }, true);
  $("pToTop").onclick = () => { const list = panelScroller(); if (list) list.scrollTo({ top: 0, behavior: "smooth" }); };
}
