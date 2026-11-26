// The pages open on the map from other devices (bottom left: index.html #viewers): the server's list - "viewers":
// [[address, pages], ...], this PC's own pages left out - counted here, on every page. The addresses in its tooltip on
// this PC's localhost page only: it asks for them (data.js: /events?viewers=1), the server sends them to that page only
// (server.py MASKED: blanked for any other).
import { $ } from "../dom.js";
import { t } from "../i18n.js";

const LOCAL = /^(?:localhost|127\.0\.0\.1|\[::1\])$/;
let viewers = []; // [[address ("": a tunnel passing none), pages], ...]

/** Whether this page asks for the list: on a localhost address only. */
export function viewersWanted() { return LOCAL.test(location.hostname); }

/** The "viewers" channel: {ips: [[address, pages], ...]}. */
export function onViewers(msg) { viewers = msg.ips || []; renderViewers(); }

export function renderViewers() {
  const el = $("viewers");
  if (!el) return;
  const count = viewers.reduce((sum, [, pages]) => sum + pages, 0);
  el.hidden = !count;
  $("viewersN").textContent = String(count);
  el.dataset.tipTitle = t("viewers.title", { n: count });
  el.dataset.tip = !viewersWanted() ? "" : viewers.map(([address, pages]) => {
    const who = address || t("viewers.unknown");
    return pages > 1 ? `${who} ${t("unit.times", { n: pages })}` : who;
  }).join("\n");
}
