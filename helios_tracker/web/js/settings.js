// Everything the page remembers, as one object in localStorage ("helios.settings", JSON):
//   layers: { <layer id>: { on, names, floors, size, range, ... } }   (model.js: LAYERS, LAYER_SETTINGS;
//           gear per rarity: "loot.common", "loot.rare"...; pickups per kind: "pickup.ammo"...)
//   view:   the map (zoom, follow, rotate, who, movement)
//   ui:     the page (language, open tabs, open layer panels, collapsed categories, what the drawer shows)
// Loading validates every value against the defaults (unknown / invalid ones are dropped), so the
// shape can change without breaking saved settings. Never throws: private mode, blocked storage
// or Node (the offline check) just get the defaults.
import { KEEP } from "./damage/store.js";
import { LAYERS, LAYER_SETTINGS } from "./model.js";

const KEY = "helios.settings";

// The view's numbers (the Settings tab's sliders): [min, max, step] - their one place (the sliders: ui/panel.js; where
// they're read, clamped through inRange: look.js, view.js; Keep hits for: damage/store.js KEEP, its own)
export const RANGES = { followLow: [0, 90, 5], heightScale: [0, 200, 5], bgOpacity: [0, 100, 5], mapOpacity: [0, 100, 5],
  markerScale: [50, 200, 10], panelOpacity: [20, 100, 5], uiScale: [70, 200, 10], keepHits: [KEEP.min, KEEP.max, 1] };

export function layerDefaults(layer) {
  const out = layer.toggle === false ? {} : { on: layer.on };
  for (const k of layer.settings) out[k] = layer.defaults?.[k] ?? LAYER_SETTINGS[k].def;
  return out;
}

export function defaults() {
  return {
    layers: Object.fromEntries(LAYERS.filter((l) => !l.folder).map((l) => [l.id, layerDefaults(l)])), // folders: no settings
    view: {
      zoom: 0, // 0: never zoomed, fit the map
      follow: false, rotate: false,
      followLow: 0, // following: the player that far below the free area's centre, % of its half-height (0-90: view.js)
      // Tilt (a checkbox, "threeD"): the map tilted (an orthographic camera), markers at their height (tilt3d, 0 = from
      // above). Right-drag / Shift+drag turns the map (spin, degrees, on top of its own turn - 2D or tilted: the compass
      // button / N turns it back) and, tilted, tilts it
      threeD: false, tilt3d: 50, spin: 0,
      heightScale: 100, // tilted: the heights (markers above / below the plane) stretched, % (0-200: view.js)
      coords: false, // the world X / Y by the cursor (tooltip.js)
      target: "me", // "Who": "me" (the host) or a player's name
      // Movement: 0 = only redraw on a change (markers jump), a number = interpolated at most that
      // many fps, "smooth" = every frame. 30 by default: smooth enough, and lighter next to the game
      // (the compositor, the GPU) than the monitor's rate
      motion: 30,
      // how see-through the map's background / the map image / the panels are, % (look.js)
      bgOpacity: 100, mapOpacity: 50, panelOpacity: 90,
      uiScale: 100, // the interface size, % (70-200: look.js)
      markerScale: 100, // every map marker's size (and its label, bars), % (50-200: look.js)
      theme: "default", // the page's colours (look.js THEMES; themes.css)
      mapColors: "theme", // the map images: "theme" (its tint, --map-filter) or "game" (the game's blue: draw.js)
      // the map images smoothed at any zoom (the canvas' bilinear: draw.js); off, its texels as squares - zoomed out,
      // thin lines dropped
      smoothMap: true,
      keepHits: KEEP.def, // the damage log's hits kept on the page, minutes (damage/store.js KEEP; its totals: the session)
    },
    ui: { lang: "auto", panelTab: "info", inspectorTab: "info", openLayers: [], closedGroups: [], showLockedMissions: false,
      missionGroup: "chain", missionGoal: "xp",
      // the mission / damage log's chevron, a cycle (ui/listfold.js): "plain" (the list, its filters folded away),
      // "filters" (the list and its filters), "collapsed" (the list alone, the counts hidden, the drawer half the page)
      missionFold: "filters", damageFold: "filters",
      damageQuery: "", missionQuery: "", layerQuery: "", // the searches (query.js) kept: often a preference, not a passing filter (the user)
      panelCollapsed: false, // the left panel folded (its title row and the level only)
      closedInfo: [], // the Info tab's sections folded (their data-sec: "mission", "shops", "players")
      settingsTab: "who", // the Settings tab's own tab: a group of ui/panel.js GROUPS ("who", "map", "panels", "perf")
      shopTab: "weapons", // the vending machines' tab (a machine kind: shops.py KINDS)
      damageTab: "realtime", // the damage log's tab in the drawer: "realtime" / "recap" / "log" (damage/view.js)
      skillTab: 0, // the Skills tab's tree, by its place (0 left, 1 middle, 2 right) - the last picked (ui/skills.js)
      recapTab: "enemies", // the Recap's own tab: "enemies", "me" or a player's name (ids are a session's - damage/recap.js)
      damageFrom: 0, damageTo: 1, // Recap's and Log's time range: its ends as shares of the track (Keep hits for), the last picked (damage/window.js)
      // what the drawer shows, reopened on a refresh (ui/drawer.js): {} (closed), { k: "player", name },
      // { k: "mission", id } ("": the list), { k: "shops", id } ("": no machine first), { k: "detail", kind, id },
      // { k: "damage" } (the damage log)
      drawer: {} },
  };
}

const VIEW_DEFAULTS = defaults().view;
/** A view number in its range (RANGES), its default when it isn't a number. */
export function inRange(key, v) {
  const [lo, hi] = RANGES[key];
  return typeof v === "number" && isFinite(v) ? Math.min(hi, Math.max(lo, v)) : VIEW_DEFAULTS[key];
}

/** A layer setting's value, if valid for its schema (else undefined). */
function validSetting(key, v) {
  const s = LAYER_SETTINGS[key];
  if (key === "on" || s.type === "bool") return typeof v === "boolean" ? v : undefined;
  if (s.type === "choice") return s.options.includes(v) ? v : undefined;
  if (s.type === "range") return typeof v === "number" && isFinite(v) ? Math.min(s.max, Math.max(s.min, v)) : undefined;
  return undefined;
}

/** Saved settings (any shape) merged over the defaults: only known keys, only valid values. */
export function merge(saved) {
  const out = defaults();
  if (!saved || typeof saved !== "object") return out;
  for (const [id, cfg] of Object.entries(out.layers)) {
    const src = saved.layers?.[id];
    if (!src || typeof src !== "object") continue;
    for (const k of Object.keys(cfg)) {
      const v = validSetting(k, src[k]);
      if (v !== undefined) cfg[k] = v;
    }
  }
  for (const group of ["view", "ui"]) {
    for (const [k, def] of Object.entries(out[group])) {
      const v = saved[group]?.[k];
      if (v === undefined || v === null) continue;
      if (Array.isArray(def) ? Array.isArray(v) : typeof v === typeof def || (k === "motion" && ["number", "string"].includes(typeof v))) {
        out[group][k] = Array.isArray(def) ? v.filter((x) => typeof x === "string") : v;
      }
    }
  }
  return out;
}

/** The old one-key-per-setting storage ("helios.<key>"), read through get(key, default). */
export function fromLegacy(get) {
  const layers = {};
  const labels = get("labels", false), height = get("height", true);
  for (const l of LAYERS) {
    const cfg = layers[l.id] = {};
    const on = get("layer." + (l.legacy || l.id), null); // the old single Loot layer: every rarity
    if (typeof on === "boolean") cfg.on = on;
    if (labels && l.id !== "player") cfg.names = true; // the old global Names
    if (!height) cfg.floors = "show"; // the old global "Dim other floors" off
  }
  return {
    layers,
    view: {
      zoom: get("zoom", 0), follow: !!get("follow", false), rotate: !!get("rotate", false), target: get("target", "me"),
      motion: get("motion", get("smooth", true) ? "smooth" : 0),
    },
    ui: { lang: get("lang", null), panelTab: get("ptab", null), inspectorTab: get("tab", null) }, // only what was saved (null: the new default)
  };
}

function load() {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw !== null) return merge(JSON.parse(raw));
    const get = (k, d) => { const v = localStorage.getItem("helios." + k); return v === null ? d : JSON.parse(v); };
    return merge(fromLegacy(get));
  } catch {
    return defaults();
  }
}

export const settings = load();

let saveTimer = 0;
/** Writes the settings (debounced: sliders and zoom change many times a second). */
export function saveSettings() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch { /* private mode */ }
  }, 250);
}

/** A layer's settings (the live object: change it, then saveSettings()). */
export const layerCfg = (id) => settings.layers[id];
