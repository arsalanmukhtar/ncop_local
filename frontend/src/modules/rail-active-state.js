/**
 * Right-rail active states — one consistent "this tool is on" signal.
 *
 * The rail buttons come from many modules and mark themselves active in
 * different ways (active-wind, active-gee, terrain-active, active-geocoder …),
 * and the panel buttons (basemap, projection, layer order, layer info, user,
 * tour, story) mark nothing at all. This module only READS that existing state
 * and mirrors it onto each button as:
 *   - class `rail-on`            → styled once, theme-aware, in _rail-states.css
 *   - aria-pressed / aria-expanded → screen readers announce the state too
 * No existing toggle logic is changed or called.
 *
 * Cost: one MutationObserver on the rail (class changes of its buttons) and
 * one per known panel (class/style), all funnelled into one batched sync.
 */

// Buttons whose state is "their panel is open" (class-toggled panels)
const PANEL_OF = {
  userToggle: ["userPanel", "user-panel-visible"],
  geocoderToggle: ["geocoderPanel", "visible"],
  basemapToggle: ["basemapPanel", "visible"],
  projectionSwitch: ["projectionPanel", "visible"],
  layerOrderToggle: ["layerOrderPanel", "visible"],
  layerStyleToggle: ["layerStylePanel", "visible"],
  layerInfoToggle: ["layerInfoPanel", "visible"],
  weatherReportToggle: ["weatherReportPanel", "visible"],
  ncopTourToggle: ["ncopTourPanel", "visible"],
  gisExportToggle: ["gisExportPanel", "visible"],
  floodModelToggle: ["floodModelPanel", "visible"],
};
// Buttons whose panel opens with inline display (not a class)
const FLOAT_OF = { geeChat: "gee-chat-modal", geoglowsForecast: "geoglows-forecast-panel", storyBtn: "story-modal", decisionBoardToggle: "decisionBoardModal" };
// Existing per-module active classes (anything named active / active-* / terrain-active)
const ACTIVE_CLASS = /(^|\s)(active|active-[a-z0-9-]+|terrain-active)(?=\s|$)/;

const observed = new WeakSet();
let rail = null, raf = 0, panelObserver = null;

function floatOpen(el) {
  if (!el || !el.isConnected) return false;
  const d = el.style.display || getComputedStyle(el).display;
  return d !== "none" && d !== "";
}

function isOn(btn) {
  if (ACTIVE_CLASS.test(btn.className)) return true;
  const panel = PANEL_OF[btn.id];
  if (panel) {
    const el = document.getElementById(panel[0]);
    return Boolean(el && el.classList.contains(panel[1]));
  }
  if (FLOAT_OF[btn.id]) return floatOpen(document.getElementById(FLOAT_OF[btn.id]));
  return false;
}

function watchPanels() {
  for (const id of [...Object.values(PANEL_OF).map((p) => p[0]), ...Object.values(FLOAT_OF)]) {
    const el = document.getElementById(id);
    if (el && !observed.has(el)) {
      observed.add(el);
      panelObserver.observe(el, { attributes: true, attributeFilter: ["class", "style"] });
    }
  }
}

function sync() {
  raf = 0;
  if (!rail || !rail.isConnected) return;
  watchPanels();                                     // panels created later get picked up here
  for (const btn of rail.querySelectorAll(":scope > .rail-btn")) {
    if (btn.classList.contains("nav-toggle-btn")) continue;
    const on = isOn(btn);
    if (btn.classList.contains("rail-on") !== on) btn.classList.toggle("rail-on", on);
    // panel openers announce expanded/collapsed; on/off tools announce pressed
    const attr = PANEL_OF[btn.id] || FLOAT_OF[btn.id] ? "aria-expanded" : "aria-pressed";
    const val = on ? "true" : "false";
    if (btn.getAttribute(attr) !== val) btn.setAttribute(attr, val);
  }
}
// Coalesce bursts of mutations into one pass that still runs before the next paint.
const schedule = () => { if (!raf) { raf = 1; queueMicrotask(sync); } };

function start() {
  rail = document.querySelector(".map-right-rail");
  if (!rail) return false;
  panelObserver = new MutationObserver(schedule);
  // class changes on the rail's own buttons (ignore our own rail-on / aria flips: sync is idempotent)
  new MutationObserver(schedule).observe(rail, { subtree: true, attributes: true, attributeFilter: ["class"], childList: true });
  // panels closed from inside (close buttons, Esc) also reach here via their class/style observers;
  // a click anywhere is a cheap extra nudge for panels created after start-up
  document.addEventListener("click", () => setTimeout(schedule, 0), true);
  schedule();
  return true;
}

// The rail is assembled by dashboard.js after the map loads — wait for it.
(function waitForRail(tries = 0) {
  if (start() || tries > 240) return;               // ~2 min at 500 ms
  setTimeout(() => waitForRail(tries + 1), 500);
})();
