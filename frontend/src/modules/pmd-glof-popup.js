// ---------------------------------------------------------------------------
// Popup for PMD's glacier-lake / GLOF stations.
//
// Two layers share it: the merged station view (pmd_glof_obs) and the
// one-parameter view (pmd_glof_params). Both come from PMD's Parameters API
// through NCOP: /api/pmd/glof/stations/ and /api/pmd/glof/parameter/.
//
// It exists because the generic attribute table renders a station's readings —
// an array of objects — as "[object Object], [object Object]". An operator
// needs the readings themselves, how old each one is, and the trend behind the
// one that matters, which is the "click a station → see its trend" feature of
// PMD's own dashboard (PMD_PARAMETERS_API.md §2.3, §5.2).
// ---------------------------------------------------------------------------

import Chart from "chart.js/auto";
import { getPmdGlofTrend } from "./gcop-api-cache.js";

// PMD's six states. Hazard colours: never themed. (PMD_PARAMETERS_API.md §3)
const STATE = {
  normal:   { label: "Normal",    color: "#22c55e" },
  warning:  { label: "Warning",   color: "#facc15" },
  prealarm: { label: "Pre-alarm", color: "#f97316" },
  alarm:    { label: "Alarm",     color: "#dc2626" },
  error:    { label: "Error",     color: "#6b7280" },
  inactive: { label: "Inactive",  color: "#9ca3af" },
};

// What each state means in words, so the colour is never the only explanation.
const MEANS = {
  normal:   "Reporting, and inside the bands PMD set for this gauge.",
  warning:  "PMD's first alert step for this gauge (its state 40–69).",
  prealarm: "PMD's step below a full alarm (its state 70–89).",
  alarm:    "PMD's highest state for this gauge (90 or above).",
  error:    "The sensor is faulty or its reading is not usable, so it raises nothing.",
  inactive: "Nothing has arrived for over 48 hours. A silent gauge is not a calm one — "
          + "this valley is unwatched, whatever state PMD last stamped on the station.",
};

const chartInstances = {};
let seq = 0;

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** Mapbox hands nested properties back as objects or as JSON strings. Take either. */
function parsed(v, fallback) {
  if (v == null) return fallback;
  if (typeof v === "object") return v;
  try {
    const out = JSON.parse(v);
    return out ?? fallback;
  } catch {
    return fallback;
  }
}

function num(v) {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** "3.2 h ago" / "just now" — relative age from the station's own reading time. */
function ageWords(ageH) {
  const a = num(ageH);
  if (a == null) return "no reading time";
  if (a < 0.2) return "just now";
  if (a < 1) return `${Math.round(a * 60)} min ago`;
  if (a < 48) return `${a.toFixed(1)} h ago`;
  return `${Math.floor(a / 24)} days ago`;
}

function fmt(val, unit) {
  const n = num(val);
  if (n == null) return "—";
  const digits = Math.abs(n) >= 100 ? 0 : Math.abs(n) >= 10 ? 1 : 3;
  return `${Number(n.toFixed(digits))}${unit ? ` ${unit}` : ""}`;
}

function stateOf(props) {
  const key = String(props.state || "inactive").toLowerCase();
  return { key, ...(STATE[key] || STATE.inactive) };
}

/**
 * Which series to chart. On the station view it is the element that set the
 * station's state, else its water level; on the parameter view it is that parameter.
 */
function trendElement(props) {
  if (props.element) return String(props.element);
  if (props.state_from) return String(props.state_from);
  const els = parsed(props.elements, []);
  if (Array.isArray(els) && els.some((e) => e && e.name === "Water Level")) return "Water Level";
  return Array.isArray(els) && els.length ? String(els[0].name) : "Water Level";
}

export function buildGlofPopupContent(props) {
  const popupId = `glof-${++seq}`;
  const st = stateOf(props);
  const els = parsed(props.elements, []);
  const thr = parsed(props.crossed_threshold, null);
  const element = trendElement(props);
  const isParamView = !!props.element;

  // The headline number: the chosen parameter on the parameter view, otherwise the
  // reading that set the station's state, otherwise its water level.
  let headVal = null, headUnit = null, headName = null;
  if (isParamView) {
    headVal = props.value; headUnit = props.unit; headName = String(props.element);
  } else if (Array.isArray(els) && els.length) {
    const pick = els.find((e) => e && e.name === (props.state_from || "Water Level"))
              || els.find((e) => e && e.name === "Water Level")
              || els.find((e) => e && e.val != null);
    if (pick) { headVal = pick.val; headUnit = pick.unit; headName = pick.name; }
  }

  const role = props.role ? String(props.role) : null;
  const fault = props.fault ? String(props.fault) : null;
  const raw = num(props.raw_value) ?? num(props.raw_val);

  const primary = `
    <div class="ncop-popup__header">
      <div class="ncop-popup__title-block">
        <div class="ncop-popup__title popup-label">${esc(props.name || "PMD station")}</div>
        <div class="ncop-popup__subtitle">
          ${esc(props.city || "")}${props.city && props.station_type ? " · " : ""}${esc(props.station_type || "")}
          ${role ? ` · ${esc(role)}` : ""}
        </div>
      </div>
    </div>
    <div class="glof-pop">
      <div class="glof-pop__state" style="--glof-color:${st.color}">
        <span class="glof-pop__dot" style="background:${st.color}"></span>
        <span class="glof-pop__state-label">${esc(st.label)}</span>
        <span class="glof-pop__age">${esc(ageWords(props.age_h))}</span>
      </div>
      ${headName ? `
        <div class="glof-pop__value">
          <span class="glof-pop__num">${esc(fmt(headVal, headUnit))}</span>
          <span class="glof-pop__what">${esc(headName)}</span>
        </div>` : ""}
      <p class="glof-pop__means">${esc(MEANS[st.key] || "")}</p>
      ${fault ? `<p class="glof-pop__warn">Reading not used: ${esc(fault)}${
        raw != null ? ` (the sensor sent ${esc(String(raw))})` : ""}. This is a sensor fault, not a flood.</p>` : ""}
      ${thr && thr.label ? `
        <p class="glof-pop__band">PMD's own band for this value: <b>${esc(thr.label)}</b>${
          thr.condition ? ` (${esc(thr.condition)})` : ""}</p>` : ""}
      ${props.battery_low === true || props.battery_low === "true" ? `
        <p class="glof-pop__note">Battery low${
          num(props.battery_v) != null ? ` (${esc(fmt(props.battery_v, "V"))})` : ""
        } — the station needs servicing. Battery state never raises a flood alert.</p>` : ""}
      <div class="glof-pop__chart">
        <div class="glof-pop__chart-head">
          <span>${esc(element)} — last 7 days</span>
          <span class="glof-pop__chart-state" id="${popupId}-status">loading…</span>
        </div>
        <canvas id="${popupId}-canvas" height="110"></canvas>
      </div>
      <p class="glof-pop__caveat">
        A gauge reports a surge that has already started: it buys the hours the water takes to
        travel downstream, and cannot say a lake is about to burst. It speaks for its own valley only.
      </p>
    </div>`;

  const rows = (Array.isArray(els) ? els : [])
    .slice()
    .sort((a, b) => String(a?.name).localeCompare(String(b?.name)))
    .map((e) => {
      const s = STATE[String(e?.state || "inactive").toLowerCase()] || STATE.inactive;
      return `<tr>
        <td class="attr-key">${esc(e?.name)}</td>
        <td class="attr-value">${esc(e?.val == null ? "—" : fmt(e.val, e.unit))}</td>
        <td class="attr-value"><span class="glof-chip" style="background:${s.color}22;color:${s.color};border-color:${s.color}66">${esc(s.label)}</span></td>
        <td class="attr-value">${esc(e?.obs_time || "—")}</td>
      </tr>`;
    });

  const drawer = rows.length
    ? `<table class="ncop-popup__table popup-attributes">
         <thead><tr><th>Reading</th><th>Value</th><th>PMD state</th><th>Taken (PKT)</th></tr></thead>
         <tbody>${rows.join("")}</tbody>
       </table>
       <p class="glof-pop__source">
         PMD station ${esc(props.station_id || props.id || "")}, refreshed every 10 minutes upstream.
         Only water level, discharge and the on-site alarm button set the station's state.
       </p>`
    : `<p class="glof-pop__source">
         ${esc(props.element || "This parameter")} at PMD station ${esc(props.station_id || props.id || "")}.
         Readings refresh every 10 minutes upstream.
       </p>`;

  return { popupId, primary, drawer, drawerTitle: "Station readings", element };
}

/** Fetch the series and draw it. Called after the popup is in the document. */
export function hydrateGlofPopup(popupId, props, element) {
  const canvas = document.getElementById(`${popupId}-canvas`);
  const status = document.getElementById(`${popupId}-status`);
  if (!canvas) return;
  const sid = props.station_id || props.id;
  if (!sid) {
    if (status) status.textContent = "no station id";
    return;
  }
  const el = element || trendElement(props);

  getPmdGlofTrend(el, sid, 7)
    .then((doc) => {
      const pts = (doc && doc.points) || [];
      if (!pts.length) {
        if (status) status.textContent = doc && doc.detail ? String(doc.detail) : "no readings in this window";
        return;
      }
      const vals = pts.map((p) => num(p.value));
      const shown = vals.filter((v) => v != null);
      if (status) {
        const chg = num(doc.change);
        status.textContent = shown.length
          ? `${pts.length} readings` + (chg != null
              ? ` · ${chg > 0 ? "+" : ""}${chg} ${doc.unit || ""} over the window`.trimEnd()
              : "")
          : "no numeric readings";
      }
      if (chartInstances[popupId]) chartInstances[popupId].destroy();
      chartInstances[popupId] = new Chart(canvas.getContext("2d"), {
        type: "line",
        data: {
          labels: pts.map((p) => String(p.ts || "").slice(5, 16).replace("T", " ")),
          datasets: [{
            data: vals,
            borderColor: stateOf(props).color,
            backgroundColor: `${stateOf(props).color}22`,
            borderWidth: 1.6,
            pointRadius: 0,
            tension: 0.25,
            fill: true,
            spanGaps: false,          // a gap in the record is drawn as a gap
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (c) => `${c.parsed.y == null ? "no reading" : c.parsed.y} ${doc.unit || ""}`.trim(),
              },
            },
          },
          scales: {
            x: { ticks: { maxTicksLimit: 5, font: { size: 9 } }, grid: { display: false } },
            y: { ticks: { maxTicksLimit: 4, font: { size: 9 } },
                 title: { display: !!doc.unit, text: doc.unit || "", font: { size: 9 } } },
          },
        },
      });
    })
    .catch((e) => {
      if (status) status.textContent = `trend unavailable (${e && e.message ? e.message : "error"})`;
    });
}

/** Release a popup's chart when it closes, so Chart.js instances do not pile up. */
export function destroyGlofChart(popupId) {
  if (chartInstances[popupId]) {
    chartInstances[popupId].destroy();
    delete chartInstances[popupId];
  }
}
