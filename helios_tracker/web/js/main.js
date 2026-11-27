// The page's entry point (index.html calls start()). Modules only define things at import time -
// every DOM hookup happens here, in order - so any of them can be imported under Node (the
// offline check imports them all).
import { initKeepAwake } from "./awake.js";
import { connect } from "./data.js";
import { applyI18n } from "./i18n.js";
import { applyIcons } from "./icons.js";
import { initInput } from "./input.js";
import { applyLook, setThemeAttr } from "./look.js";
import { invalidate } from "./scheduler.js";
import { settings } from "./settings.js";
import { COLORS, initColors } from "./shapes.js";
import { initHoverTips } from "./ui/hovertip.js";
import { initInspector } from "./ui/inspector.js";
import { initLayers } from "./ui/layers.js";
import { initMission } from "./ui/mission.js";
import { initListFold } from "./ui/listfold.js";
import { initMissionLog } from "./ui/missionlog.js";
import { initPanel, renderTargets } from "./ui/panel.js";
import { initShops } from "./ui/shops.js";
import { refreshStatus } from "./ui/status.js";
import { initView } from "./view.js";

export function start() {
  applyIcons();
  setThemeAttr(settings.view.theme); // (before the colours are read)
  initColors();
  applyLook(COLORS.bg); // the page's background, as see-through as the map's
  initView();
  initPanel();
  initLayers();
  initMission();
  initMissionLog();
  initListFold();
  initShops();
  initInspector();
  initHoverTips();
  initInput();
  initKeepAwake();
  applyI18n();
  renderTargets();
  refreshStatus();
  document.documentElement.classList.add("ready"); // (its words in: the panels shown - base.css)
  connect();
  invalidate();
}
