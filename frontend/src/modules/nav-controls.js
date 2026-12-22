// UserControl.js

// The operator panel reports the boundary layers too, and those are NOT catalogue
// toggles: NCOP adds them at map load and keeps them on. BOUNDARY_SOURCES is their
// registry and boundaryHost() says which of the three tiers is actually serving the
// tiles, which is the one thing about them an operator needs to know.
import { BOUNDARY_SOURCES, boundaryHost } from "./boundary-tiles.js";

/**
 * Handles the top-right user control button and panel visibility.
 */
export class UserControl {
    constructor() {
        this.render();
        this.addEventListeners();
    }

    /**
     * Renders the custom user button HTML.
     */
    render() {
        const mapContainer = document.getElementById("map");
        const userContainer = document.createElement("div");
        userContainer.className = "custom-user-control";
        userContainer.innerHTML = `
            <button id="userToggle" class="custom-user-btn" title="User Info">
                <i data-lucide="user"></i>
            </button>
        `;
        mapContainer.appendChild(userContainer);
        lucide.createIcons();
    }

    /**
     * Adds event listeners for the user button and outside clicks.
     */
    addEventListeners() {
        const userToggle = document.getElementById("userToggle");
        const userPanel = document.getElementById("userPanel");

        if (userToggle && userPanel) {
            userToggle.addEventListener("click", () => {
                userPanel.classList.toggle("user-panel-visible");
            });

            // The panel is also opened and closed by things other than its own button -
            // the guided tour, and the rail manager that shuts every other panel when one
            // opens. So the live rows follow the CLASS, not the click: whoever opens it,
            // the panel is filled, and whoever closes it, the listeners come off.
            new MutationObserver(() => {
                userPanel.classList.contains("user-panel-visible") ? this.watch() : this.unwatch();
            }).observe(userPanel, { attributes: true, attributeFilter: ["class"] });

            document.addEventListener("click", (event) => {
                if (
                    !userPanel.contains(event.target) &&
                    !userToggle.contains(event.target)
                ) {
                    userPanel.classList.remove("user-panel-visible");
                    this.unwatch();
                }
            });
        }
    }

    // ----------------------------------------------------------------- live rows
    // The panel reads state the app already keeps and recomputes NOTHING: the active
    // layers come from sourceLayerControl's own registry (the same ground truth the GIS
    // export uses, rather than the sidebar's checkboxes, which can disagree with the map),
    // the temporal layer from the temporal module's own state, and "switched on" from the
    // rail-on class that rail-active-state.js already mirrors onto every rail button. So
    // this cannot drift from what the map is doing, and it costs nothing to be wrong about.
    //
    // It is wired only WHILE THE PANEL IS OPEN. A closed panel listening to every map
    // move would recompute the layer list on each frame of a pan for nobody to read.
    watch() {
        this.refresh();
        if (this.#onMove) return;                 // already wired: the observer can fire twice for one open
        this.#onMove = () => this.refresh();
        const map = window.ncop_map;
        map?.on?.("moveend", this.#onMove);
        map?.on?.("zoomend", this.#onMove);
        map?.on?.("styledata", this.#onMove);
        // Layers and tool states change without the map moving.
        this.#poll = window.setInterval(() => this.refresh(), 4000);
    }

    unwatch() {
        const map = window.ncop_map;
        if (this.#onMove) {
            map?.off?.("moveend", this.#onMove);
            map?.off?.("zoomend", this.#onMove);
            map?.off?.("styledata", this.#onMove);
            this.#onMove = null;
        }
        window.clearInterval(this.#poll);
        this.#poll = 0;
    }

    refresh() {
        const panel = document.getElementById("userPanel");
        if (!panel || !panel.classList.contains("user-panel-visible")) return;
        const put = (key, text) => {
            const el = panel.querySelector(`[data-ud="${key}"]`);
            if (el && el.textContent !== text) el.textContent = text;
        };

        put("theme", currentThemeName());
        put("basemap", currentBasemapName());
        put("projection", currentProjectionName());

        const layers = activeLayerSummary();
        put("layer-count", String(layers.length));
        const list = panel.querySelector('[data-ud="layers"]');
        if (list) {
            list.innerHTML = layers.length
                ? layers.map((l) => `<li class="up-l${l.kind ? ` up-${l.kind}` : ""}"${l.title ? ` title="${escapeHtml(l.title)}"` : ""}><b>${
                    escapeHtml(l.label)}</b>${l.when ? `<small>${escapeHtml(l.when)}</small>` : ""}</li>`).join("")
                : '<li class="up-empty">No layers on the map. Open the menu on the left to add one.</li>';
            // Only fade the last row when the list actually scrolls (see _user-panel.css).
            list.classList.toggle("up-scrolls", list.scrollHeight > list.clientHeight + 1);
        }

        put("view", mapViewLine());

        const chips = panel.querySelector('[data-ud="whatson"]');
        if (chips) {
            const on = toolsSwitchedOn();
            chips.innerHTML = on.length
                ? on.map((t) => `<span class="up-chip">${escapeHtml(t)}</span>`).join("")
                : '<span class="up-empty">Nothing open besides this panel.</span>';
        }
    }

    #onMove = null;
    #poll = 0;
}

// --------------------------------------------------------------------------
// Readers for the operator panel. Each one is defensive: the panel is a
// convenience and must never be the thing that throws on a half-built map.
// --------------------------------------------------------------------------
function escapeHtml(v) {
    return String(v ?? "").replace(/[&<>"']/g, (c) => (
        { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function titleCase(v) {
    return String(v || "").replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

// Theme Studio writes html[data-ncop-theme]; NCOP's own two write [data-theme].
// Remember that NCOP's "day" theme is the DARK one and "night" is the light one,
// so the names are read from the attribute and never inferred from the palette.
function currentThemeName() {
    const root = document.documentElement;
    const key = root.getAttribute("data-ncop-theme");
    if (key) {
        const hit = (window.__ncopTheme?.presets || []).find((p) => p.id === `preset:${key}`);
        return hit?.name || (key === "custom" ? "Custom theme" : titleCase(key));
    }
    const base = root.getAttribute("data-theme") || document.body.getAttribute("data-theme");
    return base === "night" ? "NCOP Night" : "NCOP Day";
}

function currentBasemapName() {
    try {
        const style = window.ncop_map?.getStyle?.();
        if (style?.name) return style.name;
        const active = document.querySelector("#basemapPanel .basemap-option.active, #basemapPanel .active[data-style]");
        return active?.textContent?.trim() || "\u2014";
    } catch (_) { return "\u2014"; }
}

function currentProjectionName() {
    try {
        const p = window.ncop_map?.getProjection?.();
        return titleCase(typeof p === "string" ? p : p?.name || "mercator");
    } catch (_) { return "\u2014"; }
}

// Ground truth for toggled layers is sourceLayerControl.activeLayers, and for the
// one temporal layer it is the temporal module's own state - the same two sources
// the GIS export reads, for the same reason: the sidebar's checkbox DOM can say a
// layer is on after the map has dropped it.
function activeLayerSummary() {
    const out = [];
    const seen = new Set();
    const add = (label, extra = {}) => {
        const key = String(label).toLowerCase();
        if (!label || seen.has(key)) return;        // a boundary that is ALSO a catalogue toggle is one layer, not two
        seen.add(key);
        out.push({ label, when: "", kind: "", title: "", ...extra });
    };

    // 1. The boundaries NCOP always draws. They are not in the catalogue registry, so a
    //    panel that only read that registry reported "no layers" over a map with the
    //    national and provincial outlines plainly on it. Read from the STYLE instead:
    //    which sources are present and whether anything using them is visible. That is
    //    true however a layer got there, and it survives the tier fallback, which swaps
    //    the tile URL and leaves the source and layer names alone.
    try {
        const map = window.ncop_map;
        const style = map?.getStyle?.();
        const host = boundaryHost?.();
        if (style?.layers) {
            const live = new Set();
            for (const lyr of style.layers) {
                const name = BOUNDARY_SOURCES[lyr.source];
                if (!name) continue;
                if ((lyr.layout?.visibility || "visible") === "none") continue;
                live.add(name);
            }
            for (const name of live) {
                add(titleCase(name), {
                    kind: "boundary",
                    when: host && !host.isPrimary ? "fallback" : "",
                    title: host
                        ? `Served by ${host.label}${host.isPrimary ? "" : " \u2014 the primary GeoServer is not answering. Same geometry, layer names and feature properties; no boundary has been redrawn."}`
                        : "",
                });
            }
        }
    } catch (_) { /* a style still loading is not an error worth showing here */ }

    // 2. Catalogue layers the operator switched on.
    try {
        const slc = window.sourceLayerControl;
        const map = window.ncop_map;
        if (slc?.activeLayers) {
            for (const [key, info] of slc.activeLayers) {
                const ids = (info?.layerIds || []).filter((id) => { try { return !!map?.getLayer(id); } catch (_) { return false; } });
                if (!ids.length) continue;
                add(info?.config?.label || info?.config?.title || titleCase(key), { kind: "catalogue" });
            }
        }
    } catch (_) { /* a half-built map is not an error worth showing here */ }
    try {
        const t = typeof window.getCurrentTemporalState === "function" ? window.getCurrentTemporalState() : null;
        if (t?.layerKey) {
            const found = window.sourceLayerControl?.findLayerConfig?.(t.layerKey);
            add(found?.config?.label || found?.config?.title || titleCase(t.layerKey), {
                kind: "temporal",
                when: t.currentEntry?.date || t.currentEntry?.label || "animated",
                title: "A temporal layer: the time slider is driving it.",
            });
        }
    } catch (_) { /* ditto */ }
    return out;
}

function mapViewLine() {
    try {
        const map = window.ncop_map;
        const c = map?.getCenter?.();
        if (!c) return "\u2014";
        const ns = c.lat >= 0 ? "N" : "S", ew = c.lng >= 0 ? "E" : "W";
        const tilt = Math.round(map.getPitch?.() || 0);
        const turn = Math.round(map.getBearing?.() || 0);
        return `${Math.abs(c.lat).toFixed(2)}\u00b0${ns}, ${Math.abs(c.lng).toFixed(2)}\u00b0${ew} \u00b7 zoom ${
            (map.getZoom?.() || 0).toFixed(1)}${tilt ? ` \u00b7 tilt ${tilt}\u00b0` : ""}${turn ? ` \u00b7 bearing ${turn}\u00b0` : ""}`;
    } catch (_) { return "\u2014"; }
}

// rail-active-state.js already mirrors every "this tool is on" signal - however each
// module spells it - onto the button as `rail-on`. Reading that is why this list can
// never fall behind a new rail button: a tool that marks itself active shows up here
// by itself, labelled with its own tooltip.
function toolsSwitchedOn() {
    const seen = new Set();
    document.querySelectorAll(".map-right-rail .rail-btn.rail-on").forEach((btn) => {
        if (btn.id === "userToggle") return;                 // this panel is not news
        const label = (btn.getAttribute("title") || btn.getAttribute("aria-label") || "").trim();
        if (label && !seen.has(label)) seen.add(label);
    });
    return [...seen];
}

// ===========================================================================
// NCOP guided tour (previously: ncop-tour-control.js)
// ===========================================================================

const TOUR_CONFIG = {
  animationDuration: 260,
  highlightPadding: 8,
  arrowSize: 12,
  tooltipOffset: 18,
  zIndex: 10000,
};

// ---------------------------------------------------------------------------
// TOUR_STEPS
// ---------------------------------------------------------------------------
// Full end-to-end walkthrough — orientation → layer catalogue → every rail
// control → the new analysis features (Split Compare, Weather Report,
// dynamic legends).  Each step is a plain data object:
//
//   target          CSS selector to highlight (or omit + use targetResolver)
//   title           Header shown in the tooltip
//   content         Body text; write as if you are demoing to a new user
//   position        "top" | "bottom" | "left" | "right" — tooltip placement
//   action          Optional prep action executed BEFORE showing the step
//                   (opens sidebar, expands accordion, opens rail panel, …)
//   actionValue     Argument to the action (accordion title, item label, …)
//   targetResolver  For dynamic targets that don't have a static selector
//                   (e.g. accordion header by its title text)
//   targetValue     Argument to the resolver
//
// New actions added below (see NCOPTour.executeAction):
//   openWeatherReportPanel · openLayerStylePanel · activateSplitCompare
// ---------------------------------------------------------------------------
const TOUR_STEPS = [
  // ===============================================================
  //  ORIENTATION
  // ===============================================================
  {
    target: "#ncop-home-top-bar, .ncop-home-top-bar",
    title: "Welcome to NCOP",
    content:
      "This is your NDMA National Common Operating Picture — an operational workspace combining GIS layers, weather forecasts, flood monitoring, air quality, satellite imagery, and side-by-side comparison tools in a single map interface. This tour will walk you through every category, every control, and every advanced feature.",
    position: "bottom",
  },
  {
    target: "#miniglobe-wrapper",
    title: "Overview Mini-Globe",
    content:
      "The mini-globe in the corner keeps you oriented globally. It mirrors the main map's centre and zoom so you always know where you are on Earth while working locally.",
    position: "left",
  },

  // ===============================================================
  //  SIDEBAR — layer catalogue
  // ===============================================================
  {
    target: "#menuToggle, .custom-menu-control",
    title: "Menu Button — open the Layer Catalogue",
    content:
      "This hamburger button on the top-left opens the sidebar layer catalogue. All operational data layers — boundaries, weather forecasts, flood extents, air-quality products — are organized inside it. The button stays visible even in Split-Compare mode so you can add layers to Map A without leaving the split view.",
    position: "right",
  },
  {
    target: "#sidebarPanel.sidebar-panel",
    title: "Sidebar Panel — the Layer Catalogue",
    content:
      "The sidebar groups every layer into four top-level accordions: GIS Layers, Weather Systems, Flood Monitoring, and Air Quality. Each accordion has multiple subcategories, and each subcategory contains either toggleable vector layers or clickable temporal (time-aware) layers.",
    position: "right",
    action: "openSidebar",
  },
  {
    target: "#sidebarSearch, .sidebar-search-container",
    title: "Search Box",
    content:
      "Type any layer name here to filter the whole catalogue instantly — useful when you know the layer you want but don't remember which category it lives in.",
    position: "right",
    action: "openSidebar",
  },

  // ===============================================================
  //  GIS LAYERS accordion — boundaries, infra, hydrology, geology, seismology
  // ===============================================================
  {
    title: "1 · GIS Layers",
    content:
      "The first accordion holds all foundational geographic reference layers — administrative boundaries, critical infrastructure, hydrological network, geological formations, and seismic hazard maps. These are the base context you overlay everything else onto.",
    position: "right",
    action: "openSidebarAccordion",
    actionValue: "GIS Layers",
    targetResolver: "accordionHeaderByTitle",
    targetValue: "GIS Layers",
  },
  {
    title: "Administrative Boundaries",
    content:
      "National, Provincial, District, and Tehsil boundary polygons for Pakistan. Toggle any combination to build the administrative context you need for a specific incident or analysis.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Administrative Boundaries",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Administrative Boundaries",
  },
  {
    title: "Infrastructure",
    content:
      "Point layers for Airports, Schools, and Settlements. Turn them on to see critical facilities that may need evacuation planning, protection, or resource dispatch during an emergency.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Infrastructure",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Infrastructure",
  },
  {
    title: "Hydrological Layers",
    content:
      "Rivers, reservoirs, dams, watershed catchments, AND — new in this release — 20 pre-computed flood-extent polygons for the six major river basins (Upper/Lower Indus, Jhelum, Chenab, Ravi, Sutlej, Kabul), each split into High / Medium / Low severity. All served directly from GeoServer as vector tiles.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Hydrological Layers",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Hydrological Layers",
  },
  {
    title: "Geology",
    content:
      "Two layers new to this release: Geological Formations (40-formation lithology with an RdYlBu colour ramp) and PGA Zones (Peak Ground Acceleration hazard zones for structural risk assessment).",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Geology",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Geology",
  },
  {
    title: "Seismology",
    content:
      "Three layers new to this release: Fault Lines, Seismic Source Zones, and the national Seismic Hazard Map. Together they give you the tectonic context behind any recent quake or forecast risk assessment.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Seismology",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Seismology",
  },

  // ===============================================================
  //  WEATHER SYSTEMS accordion — the big one
  // ===============================================================
  {
    title: "2 · Weather Systems",
    content:
      "The Weather Systems accordion holds all satellite imagery, radar mosaics, numerical weather predictions, and live PMD observations. Every item here is time-aware — click one and the temporal slider (bottom of the map) lights up with playable forecast frames.",
    position: "right",
    action: "openSidebarAccordion",
    actionValue: "Weather Systems",
    targetResolver: "accordionHeaderByTitle",
    targetValue: "Weather Systems",
  },
  {
    title: "Radar Layers",
    content:
      "Real-time radar & satellite imagery: DWD Satellite Infrared (Meteosat IR, refreshed every 15 min) and IMERG Precipitation Rate (14 days of NASA-derived precipitation).",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Radar Layers",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Radar Layers",
  },
  {
    title: "Global Deterministic Prediction System (GDPS)",
    content:
      "Canada's Meteorological Service GDPS provides a full suite of forecast products: humidity, precipitation type, snow density/depth, snowfall, thunderstorm probability, fog probability, and convective precipitation — each on a rolling 7-day forecast window.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Global Deterministic Prediction System (GDPS)",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Global Deterministic Prediction System (GDPS)",
  },
  {
    title: "Temporal Layer — live demo",
    content:
      "As an example, we're activating 'Specific Humidity (2m Above Ground)'. Watch the map: the raster fades in and the temporal slider at the bottom populates with date labels, a play button, a legend, and per-step animation.",
    position: "right",
    action: "activateTemporalItem",
    actionValue: "Specific Humidity (2m Above Ground)",
    targetResolver: "temporalItemByLabel",
    targetValue: "Specific Humidity (2m Above Ground)",
  },
  {
    target: "#temp-slider1",
    title: "Temporal Slider",
    content:
      "This is the animation controller for the active temporal layer. Left group: the play/pause circle and the 1× speed pill (cycle through 0.5×/1×/2×/4×). Middle: the timeline with clickable date labels and the drag-handle. Right: the drag icon lets you move the whole panel. Bottom row: the trash icon removes the active layer, the layer name is shown next to it, then the colour-ramp legend explaining the values, and finally an opacity droplet on the far right.",
    position: "bottom",
  },
  {
    title: "ECMWF Weather Forecast Parameters",
    content:
      "European Centre for Medium-Range Weather Forecasts products: 850 hPa Temperature, Lightning Forecast, and Tropical Cyclone Strike Probability — the go-to global model outputs for severe weather planning.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "ECMWF Weather Forecast Parameters",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "ECMWF Weather Forecast Parameters",
  },
  {
    title: "Meteoblue Forecast",
    content:
      "Meteoblue's NEMS-based products: Weekly & Hourly Precipitation (with a snow emoji when frozen precipitation is expected), Hourly & Weekly Snowfall, CAPE (Convective Available Potential Energy) hourly & weekly, Storm Helicity (0-3 km), Precipitation Radar, and 2-m Air Temperature.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Meteoblue Forecast",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Meteoblue Forecast",
  },
  {
    title: "Live Meteorological Operations",
    content:
      "Live PMD station observations and hazard products: NWFC Weather Observations (HTML-marker icons with weather-condition GIFs), PMD Weather Warnings (with a new 13-hazard-type checkbox filter you'll find above the toggle), and heatwave/cold-wave watch feeds. Every layer here now has a dynamic legend rendered in the Layer Info panel.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Live Meteorological Operations",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Live Meteorological Operations",
  },
  {
    title: "PMD Forecast — new",
    content:
      "The newest subcategory under Weather Systems: nine forecast rasters fetched (authenticated) from PMD Monitor's own /predictions API, colorized server-side via GDAL into PNG frames the temporal slider plays as animated overlays. Precipitation windows in four accumulations (3h / 6h / 12h / 24h) from the Pakistan-tuned WRFPRS model, plus 2m Temperature (WRFPRS), Total Cloud Cover (GDFS — vendor's WRFPRS/TCC feed is currently empty), Relative Humidity (GDFS), and 24h Extreme High / Low Temperature (GDFS/TMAX2M + TMIN2M). Every layer gets its own colour ramp, unit-aware legend, and a live 'current timestep' line inside the slider's variable panel that updates as you scrub. GDFS-backed layers are clipped server-side to a South-Asia bbox so a global-grid raster doesn't balloon Mapbox's GPU texture pool.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "PMD Forecast",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "PMD Forecast",
  },
  {
    title: "NOAA GEFS — 35-Day Outlook — new",
    content:
      "Daily rain and temperature for the next 35 days across South & Southeast Asia, from NOAA's GEFS ensemble (free NOAA Open Data). Two layers, played on the time slider: the first day is always today and every slider label is a real date. Days 1–14 are forecasts; days 15–35 are longer-range guidance — read them as weekly tendencies. Click the map for the value at a point and its 7-day rain total. With either layer on, open the Weather Report to see every district of Pakistan: today's value, a confidence badge, the 35-day trend and a one-click Word / PDF / CSV outlook report.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "NOAA GEFS — 35-Day Outlook",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "NOAA GEFS — 35-Day Outlook",
  },

  // ===============================================================
  //  FLOOD MONITORING accordion
  // ===============================================================
  {
    title: "3 · Flood Monitoring",
    content:
      "The Flood Monitoring accordion combines PMD glacier-related products, FFD's flood forecasting products, and the global GloFAS ensemble — the operational stack for hydrological hazard tracking.",
    position: "right",
    action: "openSidebarAccordion",
    actionValue: "Flood Monitoring",
    targetResolver: "accordionHeaderByTitle",
    targetValue: "Flood Monitoring",
  },
  {
    title: "PMD Glaciers & GLOF — now live",
    content:
      "Pakistan Meteorological Department glacier-lake monitoring. GLOF Stations (live) reads PMD’s Parameters API directly: on 4 December 2026, 178 of 251 stations had reported within 48 hours and 67 of 101 water-level gauges were current. Until now this layer read a relay that returned every reading empty while 147 of its 185 stations still showed an out-of-date “WARNING” — so the lakes were in practice unwatched. Colour is PMD’s own alert state (Normal, Warning, Pre-alarm, Alarm, Error, Inactive) and a white ring marks the stations that actually carry a lake gauge rather than weather-only sites. Three guards stop false alarms: only water level, discharge and the on-site alarm button can raise a level (PMD bands battery voltage too, and a flat battery is not a flood); a reading the sensor cannot physically produce becomes Error; and 48 hours of silence is Inactive whatever PMD last stamped on the station. Silent stations stay on the map in grey so you can see which sensors are down. The static Glacier Lake Inventory (2018–21) complements this — it tells you which lakes sit above a gauge.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "PMD Glaciers & GLOF",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "PMD Glaciers & GLOF",
  },
  {
    title: "Station Readings by Parameter — new",
    content:
      "PMD publishes 42 parameters from this network — stage, discharge, rain, snow depth, air and water temperature, wind, humidity, solar radiation and station health. This layer shows one of them at a time across every station that reports it, water level by default, coloured by PMD’s alert state for that one parameter. Click any station and the popup gives its readings with the age of each, PMD’s own threshold band where it publishes one, and a 7-day trend chart of the reading that matters, drawn from the station’s raw series. A gauge reports a surge that has already started, so it buys the hours the water needs to travel downstream — it is not a forecast, and it speaks for its own valley only.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "PMD Glaciers & GLOF",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "PMD Glaciers & GLOF",
  },
  {
    title: "Flood Forecasting Division (FFD-Data)",
    content:
      "FFD's operational feeds: river gauge readings, flood-alert bulletins, and situation reports. Great context to overlay on the Hydrological Layers flood-extent polygons for an integrated picture.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Flood Forecasting Division (FFD-Data)",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Flood Forecasting Division (FFD-Data)",
  },
  {
    title: "Global Flood Awareness System (GloFAS)",
    content:
      "The Copernicus/ECMWF GloFAS ensemble river-discharge forecast — global 25 km resolution, 30-day outlook, with return-period exceedance overlays for early warning.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Global Flood Awareness System (GloFAS)",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Global Flood Awareness System (GloFAS)",
  },
  {
    title: "IWMI Flood Forecasting — new",
    content:
      "River-flood forecasts for Pakistan through IWMI's service: GloFAS flood alerts by forecast day (on the time slider), GloFAS flood-alert points with a 15-day discharge chart and return-period thresholds, Google Flood Hub AI river gauges (rising / falling, severity) and Flood Hub inundation extent. Click any point or gauge for its hydrograph and a stats panel.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "IWMI Flood Forecasting",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "IWMI Flood Forecasting",
  },

  // ===============================================================
  //  AIR QUALITY accordion
  // ===============================================================
  {
    title: "4 · Air Quality",
    content:
      "The Air Quality accordion covers real-time station observations, atmospheric composition products, and forecast overlays — WAQI stations, CAMS AQI, particulate matter, gases (NO₂, O₃, SO₂, CO, CH₄), aerosols, and desert-dust products.",
    position: "right",
    action: "openSidebarAccordion",
    actionValue: "Air Quality",
    targetResolver: "accordionHeaderByTitle",
    targetValue: "Air Quality",
  },
  {
    title: "Real Time Air Quality Parameters",
    content:
      "Live WAQI-Stations Air Quality (station-level AQI), CAMS AQI hourly & daily forecasts, plus per-pollutant products: PM2.5, PM10, NO₂, O₃, SO₂, CO, dust, methane, sulphate/biomass/sea-salt aerosols, CO₂ at surface & 850 hPa, formaldehyde, and UV Index.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Real Time Air Quality Parameters",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Real Time Air Quality Parameters",
  },
  {
    title: "Hawanama — Pakistan Air Quality — new",
    content:
      "Pakistan's own fine-particle (PM2.5) data from the Hawanama / Pakistan Air Quality Initiative: ground stations, a daily PM2.5 estimate map for the last 30 days (with or without the stations on top), a 72-hour PM2.5 forecast, a 24-hour station nowcast and a crop-fire smoke outlook. Click a station or the map for readings with units, health category and a 7-day chart.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Hawanama — Pakistan Air Quality Initiative",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Hawanama — Pakistan Air Quality Initiative",
  },

  // ===============================================================
  //  AGRICULTURE MONITORING accordion — new
  // ===============================================================
  {
    title: "5 · Agriculture Monitoring — new",
    content:
      "The Agriculture Monitoring accordion (wheat icon) is a new top-level category that combines humanitarian food-security indicators with Pakistan's official crop-production statistics. Two subcategories today — Food Security (IPC/CH) and Crop Production (PBS) — with room for livestock, irrigation, pest, and market-price layers in future releases.",
    position: "right",
    action: "openSidebarAccordion",
    actionValue: "Agriculture Monitoring",
    targetResolver: "accordionHeaderByTitle",
    targetValue: "Agriculture Monitoring",
  },
  {
    title: "Food Security — IPC / CH",
    content:
      "Three country layers driven by IPC Info's official Acute Food Insecurity classification: Pakistan, Afghanistan, and Bangladesh. Each polygon renders in the official 5-phase colour ramp (Minimal → Catastrophe). The layers are fetched through a Django proxy that resolves the LATEST published analysis cycle server-side, so you always see the most recent classification without hard-coded cycle IDs. Click any polygon for a tabular popup and the Open Food Security Panel button, which launches a draggable + resizable IPC Stats Modal with 4 tabs including a Historical Trend chart from the PTT scrape.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Food Security",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Food Security",
  },
  {
    title: "Crop Production — 121 crops · 44 fiscal years",
    content:
      "Two toggleable choropleths — Provincial and District — driven by the Pakistan Bureau of Statistics (PBS) Crop Reporting Service, joined server-side to na.data.gov.pk's polygon file. The 'Filter by crop type' card injected above the toggles is a single-select radio list of all 121 crops with a live search box: pick any crop (Wheat is the default) and BOTH active layers redraw in lock-step with per-crop stops so the colour ramp always spans the crop's real production magnitude. Click any province/district polygon for the full Area / Production / Yield tile and the Open Crop Explorer button, which launches the standalone 6-tab Crop Explorer modal (Time Series · Province Map · Province Table · District Map · District Table · About) pre-selected on the current crop.",
    position: "right",
    action: "openSidebarSubcategory",
    actionValue: "Crop Production",
    targetResolver: "subcategoryHeaderByTitle",
    targetValue: "Crop Production",
  },

  // ===============================================================
  //  UNIFIED RIGHT RAIL — every button, in stack order
  // ===============================================================
  {
    target: ".map-right-rail",
    title: "The Unified Right Rail",
    content:
      "Every action button lives here, in a single vertical stack. Buttons are organised top-to-bottom by workflow: chevron collapse → user & search → layer tools → analysis panels → map tools → view tools → utilities → zoom controls. We'll walk through each one now.",
    position: "left",
  },
  {
    target: "#navToggleBtn",
    title: "Rail Collapse",
    content:
      "The top chevron collapses the entire rail — every other icon slides away, leaving only this toggle so you get a maximally clean map view. Click again to expand.",
    position: "left",
  },
  {
    target: "#userToggle",
    title: "User Panel",
    content:
      "Opens the user account panel with your profile, session info, and account-related settings — kept separate from the map so it never clutters the workspace.",
    position: "left",
  },
  {
    target: "#geocoderToggle, .mapboxgl-ctrl-geocoder",
    title: "Location Search",
    content:
      "Type a place, coordinates, or landmark to fly the map straight to it. Uses Mapbox's global geocoder — Islamabad, 34.1,73.2, and 'Khunjerab Pass' all work.",
    position: "left",
    action: "openGeocoderPanel",
  },
  {
    target: "#layerOrderToggle",
    title: "Layer Order",
    content:
      "Opens the Layer Order panel: every active layer in a draggable list. Drag rows up or down to change which layer draws on top — critical when combining overlays.",
    position: "left",
    action: "openLayerOrderPanel",
  },
  {
    target: "#layerStyleToggle",
    title: "Layer Style — Palette",
    content:
      "Opens the Layer Style panel where you can restyle any active vector layer — change fill colour, opacity, stroke width, and label visibility on-the-fly. Great for quickly recolouring boundaries or making a flood extent stand out.",
    position: "left",
    action: "openLayerStylePanel",
  },
  {
    target: "#layerInfoToggle",
    title: "Layer Info",
    content:
      "Opens the Layer Info panel — descriptions, metadata, and DYNAMIC LEGENDS for every active layer. Newer layers now render swatch/gradient/icon legends automatically so you can read the map without going back to the catalogue.",
    position: "left",
    action: "openLayerInfoPanel",
  },
  {
    target: "#weatherReportToggle",
    title: "Weather Report — new",
    content:
      "Opens the Weather Report panel: a district-by-district summary of whatever weather layer is on the map, plus the PMD Overview tab. With a GEFS 35-day layer on, it lists all 163 districts of Pakistan: the value for the day on the slider, a High / Medium / Low confidence badge (how accurate past forecasts were for that district, season and week — hover for the typical error), a 35-day trend you can click to jump the slider, province filter and search, and Word / PDF / CSV export of a detailed 35-day outlook report. District values are bias-corrected against observations.",
    position: "left",
    action: "openWeatherReportPanel",
  },
  {
    target: "#floodModelToggle",
    title: "Flash-Flood Early Warning — new",
    content:
      "Opens the Flash-Flood Early Warning panel: a real, DEM-derived flood model you can run on demand, not just a fixed set of pre-computed layers. Pick from 6 flash-flood pilots (Nullah Lai, Bhudni Nullah, Karachi Urban, Swat–Mingora, Lasbela–Uthal, Hunza–Karimabad — one per major region) or 31 real riverine gauge/barrage stations across every province, or define your own area by drawing a polygon, uploading a shapefile/GeoJSON/KML, or entering a bbox. Four modes — fixed HAND threshold, rainfall-scenario discharge-driven, AHP susceptibility, and live gauge-driven riverine — each returning a full exposure breakdown (buildings, population, roads, drainage, admin context), a live accuracy check where real ground truth exists, and a one-click GeoJSON download of the result. The Landslide tab in the same panel runs landslide susceptibility and rainfall-triggered early warning for the same areas.",
    position: "left",
  },
  {
    target: "#splitCompareToggle",
    title: "Split Compare View — new",
    content:
      "Toggles the Split Compare View — the flagship new feature. The map splits vertically into Map A (left) and Map B (right), with a draggable divider, synchronised camera, two independent temporal sliders, and a bottom picker to load any temporal layer onto Map B while Map A keeps whatever you had. Perfect for A/B comparing forecasts.",
    position: "left",
  },
  {
    target: "#basemapToggle",
    title: "Basemap",
    content:
      "Opens the basemap picker: switch between streets, hybrid, OSM, outdoors, satellite, day, and night styles. There's also a labels toggle inside so you can hide place names if the map is getting busy.",
    position: "left",
    action: "openBasemapPanel",
  },
  {
    target: "#basemapPanel.visible .labels-toggle",
    title: "Basemap — Labels Toggle",
    content:
      "This switch inside the basemap panel turns place labels on or off — useful when you're presenting and want the map to speak for itself, or when heavy raster overlays make labels illegible.",
    position: "left",
    action: "openBasemapPanel",
  },
  {
    target: "#ncopTourToggle",
    title: "NCOP Guided Tour",
    content:
      "This graduation-cap icon is what you just clicked to start this tour. Click it any time to restart the walkthrough — it will guide you through every element again, useful for training new operators.",
    position: "left",
  },
  {
    target: "#toggle3D",
    title: "3D Toggle",
    content:
      "Switches between standard 2D flat view and a tilted 3D view with terrain relief. Great for visualising mountain flooding, glacial catchments, and topographic hazard exposure.",
    position: "left",
  },
  {
    target: "#projectionSwitch",
    title: "Projection Switch",
    content:
      "Cycles between Mercator (default flat), Globe (spherical), and other Mapbox projections. Globe mode gives you Google Earth-style rotation for a briefing look.",
    position: "left",
  },
  {
    target: "#windParticles",
    title: "Wind Particle Animation",
    content:
      "Toggles GPU-accelerated wind-particle streamlines using the current wind forecast — animated arrows sweeping across the country show flow, speed, and eddies at a glance.",
    position: "left",
  },
  {
    target: "#oceanParticles",
    title: "Ocean Currents Animation",
    content:
      "Toggles animated ocean-current particles for the Arabian Sea and coastal waters — pairs well with the Ocean Surface Currents / Temperature / Salinity temporal layers.",
    position: "left",
  },
  {
    target: "#geoglowsForecast",
    title: "GeoGLOWS Forecast",
    content:
      "Toggles GeoGLOWS river-discharge forecast mode — click any river reach on the map to see its 15-day discharge hydrograph and ensemble spread in a chart popup.",
    position: "left",
  },
  {
    target: "#locate",
    title: "Locate to Islamabad",
    content:
      "Snaps the map to Islamabad — a fast way to return to the operational headquarters view without hunting for the extent.",
    position: "left",
  },
  {
    target: "#localNews",
    title: "Local News Panel",
    content:
      "Opens a scrolling panel of operationally-relevant news headlines — a background awareness ticker that runs alongside your map work.",
    position: "left",
  },
  {
    target: "#geeChat",
    title: "GEE Chatbot",
    content:
      "Opens the Google Earth Engine chatbot — ask natural-language questions about GEE datasets and get guided suggestions for what to query.",
    position: "left",
  },
  {
    target: "#ncopAssistantMascot",
    title: "NCOP Assistant — AI Q&A",
    content:
      "That friendly animated bot floating near the bottom-right of the map is the NCOP Assistant — ask it anything about NCOP: what a layer shows, how a feature works, or where to find something. It's grounded in NCOP's own documentation and live data (current rainfall totals, heatwave alerts), can jump you straight to a layer, category, or control, and can describe what's actually on your map right now — active layers, the current temporal step, all of it. Pick between AI models in its header, and turn on narration to have replies read aloud.",
    position: "left",
  },
  {
    target: "#homeExtent",
    title: "Home Extent — South Asia",
    content:
      "Zooms the map to the default South-Asia regional extent. Use it as a reset when you've drilled deep into a district and want the big picture back.",
    position: "left",
  },
  {
    target: "#storyBtn",
    title: "Story Panel",
    content:
      "Opens the Story panel: five live, cinematic briefings built from real data, each summarised on a card before you pick it — 7-Day Weather Outlook, Dynamic Weather Report (last 24 h and what comes next), National Air Quality Watch (PM2.5 over the past week and next 72 h, causes and health advice), National Flood Watch (river-by-river tour of FFD barrages with their flood limits, GloFAS and Flood Hub outlooks, and a national watch level) and National Food Security & Agriculture Watch (IPC hotspot districts, harvests, market prices and purchasing power, the next 1–2 months, and an operational assessment with actions). Narration is available in English and Urdu. The Flood, Air Quality and Food Security briefings also have an 📄 Export button: a PDF or Word report with maps, charts, tables and references — no need to play the story first.",
    position: "left",
  },
  {
    target: "#decisionBoardToggle",
    title: "Decision Board — who needs attention first",
    content:
      "The Decision Board answers one question: which districts need attention over the next 7 days. It reads 18 sources on the server and puts every one of them on a single 0–4 ladder — Normal, Watch, Advisory, Warning, Severe — so a rainfall forecast, an air-quality reading and a food-security alert can be compared on the same scale. Each district card names the hazard, the level, what was actually measured or forecast, how confident NCOP is, who and what is exposed, and where the number came from. Rain and snow from ECMWF are cross-checked against PMD’s own WRF model, Canada’s GDPS and NOAA’s GEFS: where they agree confidence goes up, where they disagree it goes down, and no other model can raise a district on its own. Switch the map to colour districts by level for any day of the window, or by risk class, and export the whole briefing as PDF, Word or CSV.",
    position: "left",
  },
  {
    target: "#decisionBoardToggle",
    title: "Decision Board — risk, exposure and infrastructure",
    content:
      "Every district also carries a risk profile built the way INFORM and NDMA’s own MHVRA build one: hazard and exposure (river floods, earthquakes, landslides, drought, heat), vulnerability (poverty, young children and older people, how rural it is) and lack of coping capacity (travel time to a city, health facilities, schools, roads). The priority order is scaled by the last two, so the same storm ranks higher where people are poorer and further from help. Open a card’s Risk profile to see the exposure in plain numbers — people in the 1-in-100-year floodplain, kilometres of road and of unpaved road, built-up land, schools, health facilities, bridges and settlements in the affected area. Background lanes such as food security and drought are listed but kept out of the ranking until you ask for them.",
    position: "left",
  },
  {
    target: "#decisionBoardToggle",
    title: "Decision Board — what the weather will actually do",
    content:
      "Beyond levels, the board works out the knock-on effects: which road is blocked by snow and between which two places, where landslides reach a highway, which barrage is nearing the Flood Forecasting Division's own published limit, how much of the day's rain will run off instead of soaking in, and how much lying snow has risen above the freezing level. None of it costs an extra data fetch — it is composed from forecasts and Watches the board already holds. It is equally explicit about what it will not say: no glacial-lake outburst is ever forecast while the GLOF sensors are offline, and snowmelt is read from the forecast's 2 m temperature rather than the 850 hPa level, which lies below the ground over the Karakoram and once showed a false thaw there.",
    position: "left",
  },
  {
    target: "#decisionBoardModal .db-title",

    title: "The board itself \u2014 opened, and reading live",
    content:
      "This is the board, open on your map. It is a dock rather than a full-width window, so the list and the districts it is colouring are both in front of you. Its title line is a status line: how long ago this build finished, how many districts it covers, how many sources went into it, and \u2014 when something is wrong \u2014 a chip saying how many need attention, which the Sources tab then names one by one. Every number anywhere on the board comes from that one build, so nothing on it can disagree with anything else on it.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-grip",

    title: "The grip \u2014 put the board where it suits you",
    content:
      "Drag the board anywhere by these three bars. It stays where you leave it for the rest of the session, so you can park it off the districts you are watching, or push it to a second screen. Nothing about the board depends on its position.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-resize",

    title: "The corner \u2014 how much of it you want to see",
    content:
      "Drag this corner to resize. The lists, the day grid and the charts all reflow to whatever size you give them, and below a certain width the board folds its controls into fewer rows rather than cutting anything off. If you lose it off the edge of the screen, the \u2af2 button in the title bar puts it back to its original size and place.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-refreshing.on",

    title: "The refresh line \u2014 what it is fetching, right now",
    content:
      "While the board is pulling data this line says which of its sources it is on and names the one in hand. It appears only while something is being fetched, so an empty space here means everything is in. The first build after a server restart reads every source and can take about a minute; what you see until then is the checklist it is working through, not a frozen board. A source that came back stale or unavailable is not hidden \u2014 it says so, and the Sources tab says why.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-export",

    title: "Reports \u2014 NDMA\u2019s own three documents",
    content:
      "These write a finished document from exactly what is on screen. <b>Advisory</b> is NDMA letter format covering every hazard the board carries. <b>Weekly</b> is the weekly weather report \u2014 the meteorological parameters alone. <b>Alert</b> is an NDMA District Early Warning sheet about a single hazard in a single region - its heading, wording and map layer follow the hazard you picked, and it frames the map on the provinces that hazard reaches - so it stays disabled until you have picked a hazard. The dropdown chooses the format: PDF opens the print dialogue and is final; Word gives a .doc you can edit with the maps inside the file; Web page gives one self-contained .html you can edit in any editor and print. Each carries the live map image, the tables, the exposure figures and the sources.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-act="refresh"]',
    title: "The three title-bar buttons",
    content:
      "<b>\u21bb</b> rebuilds the board now, rather than waiting for its own refresh \u2014 worth doing when a new model run is due or a warning has just been issued. <b>\u2af2</b> resets the board\u2019s size and position without touching your filters. <b>\u00d7</b> closes it, and closing it keeps every choice you have made: reopen it and your window, hazards, province and tab are exactly as you left them.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-seg="win"]',
    title: "The window \u2014 how far ahead to look",
    content:
      "Today, the next 3, 7, 10 or 15 days. Everything else follows this one choice: the ranking, the map colours, the day columns, the charts and the report. The fortnight is real \u2014 ECMWF publishes out to 360 hours and NCOP reads all of it \u2014 but no hazard may speak further than it has been measured to be trustworthy, and those limits were measured rather than chosen: cold and heat to day 14, rain, wind and landslides to day 9, snow, thunderstorms, snow slides and air quality to day 6. Past day 10, where the WMO\u2019s medium range ends, nothing below Advisory ranks a district at all, because the exact level that far out is a coin flip even where the broad signal is not. So the far end of the window shows fewer, bigger things \u2014 which is what it can honestly show.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-seg="method"]',
    title: "The ordering \u2014 worst first, or by priority",
    content:
      "<b>Worst level first</b> is the plain reading: the highest level anywhere, at the top. <b>Priority</b> scales that by who is in the way \u2014 poverty, the share of young children and older people, and how far a district is from a city, a hospital or a road \u2014 so the same storm ranks higher where people are poorer and further from help. The levels do not change between the two; only the order does. Priority is the one to brief from when you have to decide where to send something.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-ui="province"]',
    title: "Province \u2014 narrow it to your own patch",
    content:
      "Limits the whole board to one province: the list, the day grid, the Outlook wording and the report. The Provinces tab is the opposite view \u2014 all of them at once, rolled up \u2014 so use this when you are briefing for one and that when you are comparing them.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-ui="q"]',
    title: "Find district \u2014 go straight to one",
    content:
      "Type any part of a district\u2019s name to filter the list to it. It searches as you type and works alongside the province filter and the hazard chips, so you can ask a narrow question \u2014 what does the rain do in Chitral over the next ten days \u2014 without scrolling 162 districts.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: '#decisionBoardModal [data-db-act="chips"]',
    title: "Hazards \u2014 nothing is ranked until you choose",
    content:
      "This button opens and closes the hazard row, and says how many you have ticked. It matters more than it looks: the board deliberately ranks nothing and colours nothing until you pick at least one hazard, because a national list of everything at once is not a decision. Pick what this shift is actually watching. The tour has ticked them all for you so the panels ahead have something in them \u2014 it will untick them again when the tour moves on, unless you had already made a choice of your own, which is never overwritten.",
    position: "left",
    action: "openBoardHazards",
  },
  {
    target: "#decisionBoardModal .db-hzrow",

    title: "The eighteen hazard chips",
    content:
      "Rain, snow, heat, cold, wind, thunderstorms, landslides, snow slides, air pollution, fog, fire danger, river floods, glacial-lake floods, PMD warnings, rough seas, seawater in the delta, and two slow ones \u2014 food insecurity and drought. <b>Hover any chip</b> and its tooltip gives the entire rule behind it: the dataset, the thresholds for each of the five levels, which other models are read against it, and what it cannot tell you. That is where to look when you want to know why a district is orange rather than red. The two marked <b>background</b> are off by default because they change over months, not days \u2014 they stay out of the ranking but are always listed inside a district\u2019s card. A chip marked <b>preparing</b> is a source still being fetched and switches itself on when the data lands. <b>select all forecast hazards</b> takes every ready one at once; <b>clear</b> empties the selection.",
    position: "left",
    action: "openBoardHazards",
  },
  {
    target: "#decisionBoardModal .db-switch",

    title: "On map \u2014 paint the districts",
    content:
      "Colours every district on the map by its level, using the same five colours as the list: grey Normal, yellow Watch, orange Advisory, red Warning, purple Severe. Those colours mean the same thing everywhere in NCOP and never change with the day or night theme, so a screenshot taken on one machine reads correctly on another. Turn it off and the board becomes a list over an untouched map. Clicking a district on the map opens its card, and opening a card highlights its district \u2014 the map and the board are always the same selection.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-playrow",
    title: "The day player \u2014 watch the week arrive",
    content:
      "Rather than picking the days one at a time, press <b>\u25b6 Play days</b> and the map steps through every day of your window and starts again, so you can watch a system move across the country. Drag the slider to scrub to any day; the arrows step one day at a time; <b>\u23f9</b> stops and puts the map back to the worst of the whole window. The coloured scale under the slider is the week before you play it \u2014 one tick per day, in the worst level anywhere that day \u2014 and each tick is clickable. Pausing, scrubbing or choosing a day from the dropdown all take the wheel from the player rather than fighting it. Two things it deliberately will not do: it appears only for hazards whose level actually <i>moves</i> from day to day, so a selection of nothing but PMD warnings or river swaths gets no player instead of the same map five times over; and it never offers a day past where the hazards you picked may still set a level \u2014 play a snow selection and the slider stops at day 6, because that is as far as snow is trusted. Every frame is the board document already in your browser, so playing costs no data and can show nothing the board would not stand behind.",
    position: "left",
    action: "openBoardHazards",
  },
  {
    target: '#decisionBoardModal [data-db-ui="mapday"]',
    title: "What the map colours show",
    content:
      "<b>Worst in window</b> paints each district with the worst level it reaches on any day you have asked for. <b>Risk (MHVRA)</b> paints the standing risk class instead \u2014 hazard and exposure, vulnerability, lack of coping capacity \u2014 which does not move with the weather and shows where a given storm would hurt most. Or pick a single named day and step through the window to watch a system travel across the country. The list of days follows your window, so widening the window offers more of them.",
    position: "left",
    action: "openDecisionBoard",
  },
  {
    target: "#decisionBoardModal .db-tabs",

    title: "Nine tabs \u2014 the whole board in one row",
    content:
      "Situation is the ranked list. The days tab is the same districts as a grid, one column per day. Provinces rolls them up. Outlook is the week in words. Inbox is what has already happened. District is one district in full. Sources, Accuracy and Literature are the audit trail. The number on a tab is how much is in it. The last three do not depend on what you have selected and stay usable while you work \u2014 which is deliberate, because the question \u201cwhere did this come from\u201d arrives in the middle of doing something else.",
    position: "left",
    action: "openBoardTab",
    actionValue: "situation",
  },
  {
    target: '#decisionBoardModal [data-db-tab="situation"]',
    title: "Situation \u2014 the ranked list, and what a level means",
    content:
      "Every row is a district and a hazard: the level, what was actually measured or forecast, how confident NCOP is, how many people and what infrastructure are exposed, and where the number came from. Read one card and you have the whole chain. The crucial thing to understand before acting: <b>a level is not a band of the district\u2019s average</b>. It is the worst band covering at least a tenth of the district\u2019s AREA \u2014 so a district with unremarkable mean rainfall still reads Warning when a tenth of it is forecast to be hit hard, which is exactly the case an average hides. Each card says it in those words: the average, then how much of the district is above the threshold.",
    position: "left",
    action: "openBoardTab",
    actionValue: "situation",
  },
  {
    target: '#decisionBoardModal [data-db-tab="week"]',
    title: "The day grid \u2014 when it arrives and when it clears",
    content:
      "The same districts laid out as one column per day of your window, so you can watch a hazard build, peak and pass instead of reading a single worst-case figure. This is the view to use when the question is <i>when</i> rather than <i>where</i> \u2014 when to move something, when a road closes, when it is safe again. Days past a hazard\u2019s own trustworthy horizon are shown as such rather than filled in.",
    position: "left",
    action: "openBoardTab",
    actionValue: "week",
  },
  {
    target: '#decisionBoardModal [data-db-tab="provinces"]',
    title: "Provinces \u2014 the national picture, rolled up",
    content:
      "The same districts grouped by province: which province is worst placed, how many people are affected, and when it starts. For a briefing that opens at provincial level and only then drops into districts. The background lanes stay out of this ranking too, so a province is not pushed up the list by a drought that has been there for months.",
    position: "left",
    action: "openBoardTab",
    actionValue: "provinces",
  },
  {
    target: '#decisionBoardModal [data-db-tab="outlook"]',
    title: "Outlook \u2014 the week as a bulletin",
    content:
      "The board written out in plain language: seven days from today, in PMD\u2019s own cadence, saying what is expected, where, what it will do, and what to do about it. It is deliberately impact-first \u2014 the effect on people and infrastructure before the millimetres \u2014 because that is what the warning research says people act on. It is generated from the same numbers as the list, so it cannot disagree with it. There is a copy button for pasting the week straight into a message, and an auto-scroll tick box for leaving it up on a wall.",
    position: "left",
    action: "openBoardTab",
    actionValue: "outlook",
  },
  {
    target: '#decisionBoardModal [data-db-tab="inbox"]',
    title: "Inbox \u2014 what has already happened",
    content:
      "Everything else on the board is a forecast; this is the opposite. It reads four feeds that overlap on purpose \u2014 the World Natural Disasters aggregator, GDACS and USGS read directly for the primary record, and PMD\u2019s own warnings \u2014 and lists each real-world incident <b>once</b>, naming every source that reported it, because three agencies agreeing is a stronger signal than one feed\u2019s bookkeeping. PMD warnings stay in their own group and are never merged into the events: a warning says what is expected, an event says what happened. How long a row counts as current depends on the hazard \u2014 seven days for an earthquake or a wildfire, fourteen for a cyclone, thirty for a flood \u2014 because an earthquake is over in seconds and the flood it caused is not. This tab has an auto-scroll tick box too.",
    position: "left",
    action: "openBoardTab",
    actionValue: "inbox",
  },
  {
    target: '#decisionBoardModal [data-db-tab="district"]',
    title: "District \u2014 one place, in full",
    content:
      "One district on its own: its week day by day, every number behind every level, its charts, a meteogram from several forecast centres at once, its risk profile, and its exposure in plain counts \u2014 people in the 1-in-100-year floodplain, kilometres of road and of unpaved road, built-up land, schools, health facilities, bridges and settlements. Where tehsil figures exist they can be opened underneath. This is the tab to have in front of you when a deputy commissioner is on the phone.",
    position: "left",
    action: "openBoardTab",
    actionValue: "district",
  },
  {
    target: '#decisionBoardModal [data-db-tab="method"]',
    title: "Sources \u2014 what came back, and what did not",
    content:
      "Every source the build touched, with its state: fresh, stale, preparing or unavailable, and when it last answered. This is what the \u201cneed attention\u201d chip in the title bar points at. It is also where the board admits its limits out loud \u2014 no glacial-lake outburst is ever forecast while the PMD sensors are silent, and a source that failed is named rather than quietly replaced by a zero. Check this tab before you trust a quiet board: quiet because nothing is forecast and quiet because a feed is down look identical in the list and completely different here.",
    position: "left",
    action: "openBoardTab",
    actionValue: "method",
  },
  {
    target: '#decisionBoardModal [data-db-tab="accuracy"]',
    title: "Accuracy \u2014 how often it has actually been right",
    content:
      "The board checking itself against what happened, lane by lane, and it does not flatter itself. Cold comes out strong. Rain carries a false-alarm rate of roughly one in two, which is the honest figure for a rain warning at district scale and the reason a rain Warning is grounds to prepare rather than a certainty. Lanes nobody has verified yet are listed as unchecked rather than quietly assumed good. Read this before you tell anyone how much to trust a number from the other tabs.",
    position: "left",
    action: "openBoardTab",
    actionValue: "accuracy",
  },
  {
    target: '#decisionBoardModal [data-db-tab="lit"]',
    title: "Literature \u2014 every rule, and where it was published",
    content:
      "All 29 datasets and calculations behind the board with the 65 published references behind them: what is measured, from which dataset, by what rule, where that rule was published, and what the number cannot tell you. Rules NCOP set itself are labelled as NCOP\u2019s own rather than dressed up with a citation, and the 0\u20134 ladder is stated as an NCOP proposal that NDMA has not yet approved. That is the whole point of the tab: a board nobody can audit is a board nobody should act on.",
    position: "left",
    action: "openBoardTab",
    actionValue: "lit",
  },
  {
    target: "#decisionBoardToggle",
    title: "Decision Board — every number, and where it came from",
    content:
      "While the board loads it shows the checklist it is working through — grid and exposure, ECMWF, the cross-check models, the Watches, PMD warnings — ticking off one source at a time, so you can see which one is slow and which came back stale. Once open, the Data & literature tab lists all 29 datasets and calculations behind the board with the 65 published references behind them: what is measured, from which dataset, by what rule, where that rule was published, and what the number cannot tell you. Rules NCOP set itself are labelled as such rather than dressed up with a citation, and the 0–4 ladder is an NCOP proposal that NDMA has not yet approved.",
    position: "left",
  },
  {
    target: "#zoomIn",
    title: "Zoom In",
    content:
      "Steps the zoom level up by one — pinch/scroll works too, but this button gives a predictable increment.",
    position: "left",
  },
  {
    target: "#zoomOut",
    title: "Zoom Out",
    content:
      "Steps the zoom level down by one to recover wider regional context.",
    position: "left",
  },
  {
    target: "#resetBearing",
    title: "Reset Bearing & Tilt",
    content:
      "Snaps the map back to north-up, zero-tilt — useful after rotating or tilting the view for a presentation angle.",
    position: "left",
  },

  // ===============================================================
  //  MISCELLANEOUS + WRAP-UP
  // ===============================================================
  {
    target: ".mapboxgl-ctrl-scale",
    title: "Scale Bar",
    content:
      "The scale bar in the bottom-left updates live with your zoom level — an at-a-glance distance reference for anything you're measuring.",
    position: "top",
  },
  {
    target: ".ncop-container.fixed.top-3.left-3.z-50, #themeToggleBtn",
    title: "Theme Toggle",
    content:
      "Switches between day and night themes for the whole interface. Night mode is designed for dark operations rooms and reduces eye strain during long shifts.",
    position: "bottom",
  },
  {
    target: "#sidebarPanel.sidebar-panel",
    title: "Meteoblue layers — metered, so NCOP spends carefully",
    content:
      "The Meteoblue layers (Meteoblue Forecast, the CAMS air-quality grids, the radar and satellite frames, and Meteorological Risks) are paid data: Meteoblue charges 200 credits for every single map tile, against a small daily allowance. They no longer load straight from Meteoblue — every one now goes through NCOP’s own proxy, which keeps the API key on the server and caches each tile against the model run it came from. So panning back over ground you have already looked at costs nothing, and once the day’s budget is spent NCOP stops asking rather than being rate-limited. If a Meteoblue layer ever shows no tiles, the Decision Board’s “Meteoblue credit budget” source row tells you exactly how much is left and why. The same data now feeds the board itself: Meteoblue is a fourth cross-check model on rain, it checks whether snow will fall as snow, it argues against a thunderstorm organising when there is no wind shear, and PMD’s own bulletins arrive here as CAP documents — a second, independent route to PMD that costs no credits at all.",
    position: "right",
    action: "openSidebar",
  },
  {
    target: "#ncopTourToggle",
    title: "That's the full tour",
    content:
      "You now know every category, every rail button, and every new feature — including the Decision Board (18 sources on one 0–4 ladder, multi-model agreement, district risk profiles and exportable briefings), the Meteoblue layers now served through NCOP’s own budgeted, caching proxy and feeding the board as a fourth rain model, a snow-phase and wind-shear check and a second route to PMD’s own CAP bulletins, the rebuilt PMD station and city-forecast layers (PMD’s own SYNOP reports off the WMO network plus airport METARs, and a 50-city forecast in 12-hour steps from the latest ECMWF run, corrected to each city’s height), Split Compare View, Weather Report, dynamic legends, PMD Warnings hazard filter, NWFC HTML weather markers, the Geology + Seismology + expanded Hydrological Layers, the Agriculture Monitoring accordion (IPC/CH Food Security + PBS Crop Production choropleths with 121-crop filter and the 6-tab Crop Explorer modal), the PMD Forecast subcategory with nine authenticated WRFPRS/GDFS forecast rasters (precipitation, temperature, cloud cover, humidity, and 24h extreme highs/lows), each with its own colour ramp, unit-aware legend, and live current-timestep display in the slider, the NCOP Assistant — the animated bot that can answer questions, navigate you anywhere, and describe what's live on your map, the Story panel's five cinematic briefings with English ⇄ Urdu narration (including the new Food Security & Agriculture Watch), the NOAA GEFS 35-day outlook with its district table, confidence badges and outlook report, IWMI flood forecasting, Hawanama air quality, and the Landslide tab of the early-warning panel. Click this graduation-cap icon any time to restart the tour.",
    position: "left",
  },
];

function ensureTourStyles() {
  if (document.getElementById("ncop-tour-control-styles")) return;

  const style = document.createElement("style");
  style.id = "ncop-tour-control-styles";
  style.textContent = `
    .custom-tour-control {
      position: relative;
    }

    .custom-tour-btn {
      width: 32px;
      height: 36px;
      border: none;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }

    .custom-tour-btn.active {
      background: linear-gradient(135deg, #0ea5e9, #2563eb);
      color: #fff;
    }

    /* -----------------------------------------------------------------
       Blinking outline — theme-independent + prominent.
       Uses the highest-specificity selectors we can practically apply so
       we beat the .map-right-rail > .rail-btn baseline in _controls.css
       (which sets border: 1px solid var(--rail-border) !important)
       and both day/night theme rules.
       Colours are hard-coded (not CSS-var) so the pulse looks identical
       in day and night themes. The will-change hint promotes the button
       to its own layer so the box-shadow pulse stays smooth.
       ----------------------------------------------------------------- */
    .map-right-rail > .custom-tour-btn:not(.active),
    .custom-tour-btn:not(.active) {
      animation: ncopTourBlink 1.4s ease-in-out infinite !important;
      will-change: box-shadow, border-color, transform;
      position: relative;
      z-index: 5;
    }

    .map-right-rail > .custom-tour-btn:not(.active) svg,
    .custom-tour-btn:not(.active) svg {
      animation: ncopTourIconBlink 1.4s ease-in-out infinite !important;
    }

    /* Green pulse — emerald-500 (#22c55e / rgb(34, 197, 94)) picked
       because it reads as "start here / go" in every theme and stays
       high-contrast against both light and dark rails.  Hard-coded RGB
       so no CSS variable can dim it. */
    @keyframes ncopTourBlink {
      0%,
      100% {
        border-color: rgba(34, 197, 94, 0.60) !important;
        box-shadow:
          0 0 0 0 rgba(34, 197, 94, 0.55),
          0 0 6px rgba(34, 197, 94, 0.40),
          inset 0 0 4px rgba(34, 197, 94, 0.22) !important;
        transform: scale(1);
      }
      50% {
        border-color: rgba(34, 197, 94, 1) !important;
        box-shadow:
          0 0 0 4px rgba(34, 197, 94, 0.32),
          0 0 20px rgba(34, 197, 94, 0.85),
          inset 0 0 10px rgba(34, 197, 94, 0.45) !important;
        transform: scale(1.06);
      }
    }

    @keyframes ncopTourIconBlink {
      0%,
      100% {
        color: #22c55e !important;
        stroke: #22c55e !important;
        filter: drop-shadow(0 0 2px rgba(34, 197, 94, 0.40));
      }
      50% {
        color: #ffffff !important;
        stroke: #ffffff !important;
        filter: drop-shadow(0 0 6px rgba(34, 197, 94, 0.90));
      }
    }

    /* -----------------------------------------------------------------
       First-load floating tooltip — appears 500 ms after the button is
       rendered, points to it from the left, auto-dismisses after 10 s
       or on any click.  Positioned absolutely relative to the button's
       viewport rect via inline styles set by the JS.
       ----------------------------------------------------------------- */
    .ncop-tour-floating-hint {
      position: fixed;
      z-index: 10005;
      max-width: 260px;
      padding: 12px 14px 12px 14px;
      color: #f8fafc;
      /* Green gradient so the tooltip visually reads as an extension of
         the pulsing button it points to (both use emerald-500 rgb). */
      background:
        linear-gradient(135deg, rgba(22, 163, 74, 0.98), rgba(34, 197, 94, 0.98));
      border: 1px solid rgba(255, 255, 255, 0.30);
      border-radius: 12px;
      box-shadow:
        0 12px 32px rgba(2, 6, 23, 0.55),
        0 0 24px rgba(34, 197, 94, 0.55);
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      font-size: 12.5px;
      font-weight: 500;
      line-height: 1.5;
      letter-spacing: 0.1px;
      opacity: 0;
      transform: translateX(8px) scale(0.95);
      transition:
        opacity 0.28s ease,
        transform 0.28s ease;
      pointer-events: auto;
      cursor: pointer;
    }

    .ncop-tour-floating-hint.visible {
      opacity: 1;
      transform: translateX(0) scale(1);
    }

    .ncop-tour-floating-hint__title {
      display: block;
      font-size: 11px;
      font-weight: 800;
      letter-spacing: 0.8px;
      text-transform: uppercase;
      color: rgba(255, 255, 255, 0.92);
      margin-bottom: 4px;
    }

    .ncop-tour-floating-hint__close {
      position: absolute;
      top: 6px;
      right: 8px;
      width: 18px;
      height: 18px;
      border: none;
      border-radius: 50%;
      background: rgba(0, 0, 0, 0.20);
      color: #fff;
      font-size: 12px;
      line-height: 1;
      cursor: pointer;
      padding: 0;
      display: flex;
      align-items: center;
      justify-content: center;
    }

    .ncop-tour-floating-hint__close:hover {
      background: rgba(0, 0, 0, 0.40);
    }

    /* Arrow pointing from the tooltip's right edge to the button — CSS
       triangle via a rotated square with the same gradient background. */
    .ncop-tour-floating-hint::after {
      content: "";
      position: absolute;
      top: 50%;
      right: -6px;
      width: 12px;
      height: 12px;
      background: rgba(34, 197, 94, 0.98);
      transform: translateY(-50%) rotate(45deg);
      border-right: 1px solid rgba(255, 255, 255, 0.30);
      border-top: 1px solid rgba(255, 255, 255, 0.30);
      border-top-right-radius: 2px;
    }

    .ncop-tour-panel {
      position: absolute;
      top: 0;
      right: calc(100% + 12px);
      width: 280px;
      display: none;
      color: var(--popup-text, #e2e8f0);
      border-radius: var(--ncop-ts-radius, 16px);
      border: 1px solid var(--border-light, rgba(148, 163, 184, 0.22));
      background: var(--popup-bg, linear-gradient(180deg, rgba(15, 23, 42, 0.95), rgba(17, 24, 39, 0.97)));
      background-image: radial-gradient(circle at top left, color-mix(in srgb, var(--ndma-blue) 20%, transparent), transparent 36%);
      box-shadow: var(--popup-shadow, 0 20px 44px rgba(2, 6, 23, 0.34));
      backdrop-filter: blur(12px);
      overflow: hidden;
    }

    .ncop-tour-panel.visible {
      display: block;
    }

    .ncop-tour-panel-inner {
      padding: 14px;
    }

    .ncop-tour-panel-title {
      font-size: 16px;
      font-weight: 800;
      color: var(--popup-text, #f8fafc);
      margin-bottom: 4px;
    }

    .ncop-tour-panel-subtitle {
      font-size: 12px;
      line-height: 1.45;
      color: var(--popup-text-muted, #cbd5e1);
      margin-bottom: 12px;
    }

    .ncop-tour-panel-actions {
      display: flex;
      gap: 8px;
    }

    .ncop-tour-start,
    .ncop-tour-close-panel {
      flex: 1 1 0;
      border: none;
      border-radius: 10px;
      padding: 10px 12px;
      cursor: pointer;
      font-size: 12px;
      font-weight: 700;
      transition: transform 0.18s ease, filter 0.18s ease;
    }

    .ncop-tour-start {
      color: var(--white, #fff);
      background: linear-gradient(135deg, var(--ndma-blue), var(--ncop-ts-accent2, #2563eb));
    }

    .ncop-tour-close-panel {
      color: var(--popup-text, #e2e8f0);
      background: color-mix(in srgb, var(--popup-text, #e2e8f0) 10%, transparent);
      border: 1px solid var(--border-light, rgba(148, 163, 184, 0.18));
    }

    .ncop-tour-start:hover,
    .ncop-tour-close-panel:hover,
    .gcop-tour-btn:hover,
    .gcop-tour-close:hover {
      transform: translateY(-1px);
      filter: brightness(1.04);
    }

    .gcop-tour-overlay {
      position: fixed;
      inset: 0;
      z-index: ${TOUR_CONFIG.zIndex};
      pointer-events: none;
      opacity: 0;
      transition: opacity ${TOUR_CONFIG.animationDuration}ms ease;
      background: radial-gradient(circle at center, rgba(15, 23, 42, 0.04), rgba(15, 23, 42, 0.16));
    }

    .gcop-tour-overlay.active {
      opacity: 1;
    }

    .gcop-tour-highlight {
      position: fixed;
      border-radius: 16px;
      border: 2px solid var(--ndma-blue);
      box-shadow:
        0 0 0 9999px rgba(2, 6, 23, 0.14),
        0 0 0 8px color-mix(in srgb, var(--ndma-blue) 16%, transparent),
        0 10px 30px color-mix(in srgb, var(--ndma-blue) 24%, transparent);
      transition:
        top ${TOUR_CONFIG.animationDuration}ms ease,
        left ${TOUR_CONFIG.animationDuration}ms ease,
        width ${TOUR_CONFIG.animationDuration}ms ease,
        height ${TOUR_CONFIG.animationDuration}ms ease,
        opacity ${TOUR_CONFIG.animationDuration}ms ease;
      opacity: 0;
    }

    .gcop-tour-highlight.active {
      opacity: 1;
    }

    .gcop-tour-tooltip {
      position: fixed;
      width: 320px;
      max-width: calc(100vw - 20px);
      z-index: ${TOUR_CONFIG.zIndex + 1};
      opacity: 0;
      transform: translateY(8px) scale(0.98);
      transition:
        opacity ${TOUR_CONFIG.animationDuration}ms ease,
        transform ${TOUR_CONFIG.animationDuration}ms ease,
        top ${TOUR_CONFIG.animationDuration}ms ease,
        left ${TOUR_CONFIG.animationDuration}ms ease;
      /* Themed, not slate-hardcoded: the tour used to be the one surface that stayed
         dark navy under every NCOP theme, including the two light ones, where it read
         as a foreign window dropped on the map. Popup tokens are the right family -
         this floats over the map exactly as a popup does - and every theme defines
         them, so the step card follows NCOP Day, NCOP Night and all twelve Theme
         Studio themes with no per-theme rule. */
      color: var(--popup-text, #e2e8f0);
      border-radius: var(--ncop-ts-radius, 18px);
      border: 1px solid var(--border-light, rgba(148, 163, 184, 0.22));
      background:
        var(--popup-bg, linear-gradient(180deg, rgba(15, 23, 42, 0.98), rgba(17, 24, 39, 0.98)));
      background-image:
        radial-gradient(circle at top left, color-mix(in srgb, var(--ndma-blue) 18%, transparent), transparent 38%);
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      box-shadow: var(--popup-shadow, 0 24px 60px rgba(2, 6, 23, 0.42));
      overflow: hidden;
    }

    .gcop-tour-tooltip.active {
      opacity: 1;
      transform: translateY(0) scale(1);
    }

    .gcop-tour-tooltip-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
      padding: 16px 16px 12px;
    }

    .gcop-tour-tooltip-header h3 {
      margin: 0;
      font-size: 18px;
      line-height: 1.2;
      color: var(--popup-text, #f8fafc);
    }

    .gcop-tour-close {
      width: 32px;
      height: 32px;
      border: none;
      border-radius: 999px;
      background: color-mix(in srgb, var(--popup-text, #e2e8f0) 12%, transparent);
      color: var(--popup-text, #e2e8f0);
      cursor: pointer;
      font-size: 20px;
      line-height: 1;
      flex: 0 0 auto;
    }

    .gcop-tour-tooltip-content {
      padding: 0 16px 14px;
      font-size: 13px;
      line-height: 1.6;
      color: var(--popup-text-muted, #cbd5e1);
    }

    .gcop-tour-tooltip-content p {
      margin: 0;
    }

    .gcop-tour-tooltip-footer {
      padding: 0 16px 16px;
    }

    .gcop-tour-progress {
      margin-bottom: 12px;
      font-size: 11px;
      font-weight: 700;
      color: var(--popup-text-muted, #94a3b8);
    }

    .gcop-tour-progress-bar {
      width: 100%;
      height: 6px;
      margin-top: 6px;
      border-radius: 999px;
      overflow: hidden;
      background: color-mix(in srgb, var(--popup-text, #fff) 14%, transparent);
    }

    .gcop-tour-progress-fill {
      height: 100%;
      border-radius: inherit;
      background: linear-gradient(90deg, var(--ndma-blue), var(--ncop-ts-accent2, #2563eb));
      transition: width ${TOUR_CONFIG.animationDuration}ms ease;
    }

    .gcop-tour-buttons {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
    }

    .gcop-tour-btn {
      border: none;
      border-radius: 10px;
      padding: 10px 14px;
      cursor: pointer;
      font-size: 12px;
      font-weight: 700;
      color: var(--white, #fff);
      background: linear-gradient(135deg, var(--ndma-blue), var(--ncop-ts-accent2, #2563eb));
    }

    .gcop-tour-btn.gcop-tour-prev {
      color: var(--popup-text, #e2e8f0);
      background: color-mix(in srgb, var(--popup-text, #e2e8f0) 10%, transparent);
      border: 1px solid var(--border-light, rgba(148, 163, 184, 0.18));
    }

    .gcop-tour-arrow {
      position: fixed;
      width: 0;
      height: 0;
      z-index: ${TOUR_CONFIG.zIndex + 1};
      opacity: 0;
      transition:
        opacity ${TOUR_CONFIG.animationDuration}ms ease,
        top ${TOUR_CONFIG.animationDuration}ms ease,
        left ${TOUR_CONFIG.animationDuration}ms ease,
        transform ${TOUR_CONFIG.animationDuration}ms ease;
      border-left: ${TOUR_CONFIG.arrowSize}px solid transparent;
      border-right: ${TOUR_CONFIG.arrowSize}px solid transparent;
      border-bottom: ${TOUR_CONFIG.arrowSize * 1.5}px solid var(--ndma-blue);
      filter: drop-shadow(0 6px 10px color-mix(in srgb, var(--ndma-blue) 32%, transparent));
      pointer-events: none;
    }

    @media (max-width: 768px) {
      .ncop-tour-panel {
        right: auto;
        left: 0;
        top: calc(100% + 10px);
        width: min(280px, calc(100vw - 24px));
      }

      .gcop-tour-tooltip {
        width: min(320px, calc(100vw - 20px));
      }
    }
  `;
  document.head.appendChild(style);
}

function resolveTarget(selector) {
  if (!selector) return null;
  return document.querySelector(selector);
}

function getSidebarPanel() {
  return document.getElementById("sidebarPanel");
}

function getSidebarMenuControl() {
  return document.querySelector(".custom-menu-control");
}

function openSidebarPanel() {
  const sidebar = getSidebarPanel();
  sidebar?.classList.add("visible", "open");
  getSidebarMenuControl()?.classList.add("hidden");
}

function closeSidebarPanel() {
  const sidebar = getSidebarPanel();
  sidebar?.classList.remove("visible", "open");
  getSidebarMenuControl()?.classList.remove("hidden");
}

function openUserPanel() {
  document.getElementById("userPanel")?.classList.add("user-panel-visible");
}

function closeUserPanel() {
  document.getElementById("userPanel")?.classList.remove("user-panel-visible");
}

function closeBasemapPanel() {
  document.getElementById("basemapPanel")?.classList.remove("visible");
}

function closeLayerOrderPanel() {
  document.getElementById("layerOrderPanel")?.classList.remove("visible");
}

function closeLayerInfoPanel() {
  document.getElementById("layerInfoPanel")?.classList.remove("visible");
}

// New rail-panel helpers added for the expanded tour — each mirrors the
// existing pattern: check if the panel is already visible, otherwise
// click its rail toggle to open it.  Closers are called from
// cleanupStepContext when the tour moves off the corresponding step.
function closeWeatherReportPanel() {
  document.querySelector(".weather-report-panel")?.classList.remove("visible");
}

function closeLayerStylePanel() {
  document.getElementById("layerStylePanel")?.classList.remove("visible");
}

// Geocoder needs both the panel AND the button's active class flipped —
// the button owns its own "active-geocoder" flag that the app uses to
// style the rail button + drive the "click-outside to close" behaviour
// (see geocoder-control.js).  Toggle by clicking to keep both in sync.
function closeGeocoderPanel() {
  const panel = document.getElementById("geocoderPanel");
  if (panel?.classList.contains("visible")) {
    document.getElementById("geocoderToggle")?.click();
  }
}

// --------------------------------------------------------------- Decision Board
// The tour explains the board ON the board, so these open it and put it into the
// state a step is about to describe. The dock element is always in the DOM and is
// hidden with display:none, so "is it open" is read off that and never off a class.
const BOARD_SEL = "#decisionBoardModal";

function getBoardEl() {
  return document.querySelector(BOARD_SEL);
}

function isBoardOpen() {
  const el = getBoardEl();
  return !!el && el.style.display !== "none";
}

function openDecisionBoardPanel() {
  if (!isBoardOpen()) document.getElementById("decisionBoardToggle")?.click();
}

function closeDecisionBoardPanel() {
  if (isBoardOpen()) getBoardEl()?.querySelector('[data-db-act="close"]')?.click();
}

// The board rebuilds its whole body on every state change and its first build after
// a server restart reads fourteen sources, so a step must not be pointed at a control
// that is not there yet. Wait for the tab strip - the first thing that exists once the
// document has arrived - and give up rather than hang: showStep() skips a step whose
// target is missing, which is the right outcome for a board still loading.
function waitForBoardReady(timeoutMs = 15000) {
  return new Promise((resolve) => {
    const started = Date.now();
    const tick = () => {
      if (!isBoardOpen()) return resolve(false);
      if (getBoardEl()?.querySelector(".db-tabs")) return resolve(true);
      if (Date.now() - started > timeoutMs) return resolve(false);
      window.setTimeout(tick, 200);
    };
    tick();
  });
}

function openBoardHazardRow() {
  const btn = getBoardEl()?.querySelector('[data-db-act="chips"]');
  if (btn && btn.getAttribute("aria-expanded") !== "true") btn.click();
}

// The ranked list, the day grid and the map colours are all driven by the hazards
// ticked above them, so with none ticked every panel the tour is about to describe
// reads "No hazard selected". Tick them only if the operator has not already chosen
// - their selection is never overwritten - and report whether we were the one that did,
// so the tour can put it back.
function selectBoardHazards() {
  const el = getBoardEl();
  if (!el || el.querySelector(".db-hz.on")) return false;
  const all = el.querySelector('[data-db-act="allhz"]:not([disabled])');
  if (!all) return false;
  all.click();
  return true;
}

function clearBoardHazards() {
  getBoardEl()?.querySelector('[data-db-act="clearhz"]')?.click();
}

function openBoardTab(key) {
  getBoardEl()?.querySelector(`[data-db-tab="${key}"]`)?.click();
}

function getAccordionHeaderByTitle(title) {
  const headers = Array.from(document.querySelectorAll(".accordion-header"));
  return (
    headers.find((header) => {
      const text = header.querySelector(".accordion-title")?.textContent?.trim();
      return text === title;
    }) || null
  );
}

function getSubcategoryHeaderByTitle(title) {
  const headers = Array.from(document.querySelectorAll(".ncop-subcategory-header"));
  return (
    headers.find((header) => {
      const text = header.querySelector("span")?.textContent?.trim();
      return text === title;
    }) || null
  );
}

function expandSubcategoryHeader(title) {
  const header = getSubcategoryHeaderByTitle(title);
  if (!header) return null;

  const itemsContainer = header.nextElementSibling;
  const isExpanded = header.classList.contains("expanded");
  const parentContent = header.closest(".accordion-content");

  parentContent?.querySelectorAll(".ncop-subcategory-header").forEach((other) => {
    if (other !== header) {
      other.classList.remove("expanded");
      other.nextElementSibling?.classList.remove("visible");
    }
  });

  if (!isExpanded) {
    header.click();
  } else {
    header.classList.add("expanded");
    itemsContainer?.classList.add("visible");
  }

  return header;
}

function getTemporalItemByLabel(label) {
  const items = Array.from(document.querySelectorAll(".ncop-item.ncop-item-temporal"));
  return (
    items.find((item) => {
      const text = item.querySelector(".ncop-item-label")?.textContent?.trim();
      return text === label;
    }) || null
  );
}

function toggleTemporalItem(label, shouldActivate) {
  const item = getTemporalItemByLabel(label);
  const image = item?.querySelector(".ncop-item-image");
  if (!item || !image) return null;

  const isSelected = image.classList.contains("selected");
  if ((shouldActivate && !isSelected) || (!shouldActivate && isSelected)) {
    image.click();
  }

  return item;
}

function expandAccordionHeader(title) {
  openSidebarPanel();
  const header = getAccordionHeaderByTitle(title);
  if (!header) return null;

  const content = header.nextElementSibling;
  const isActive = header.classList.contains("active");

  document.querySelectorAll(".accordion-header").forEach((otherHeader) => {
    if (otherHeader !== header) {
      otherHeader.classList.remove("active");
      otherHeader.nextElementSibling?.classList.remove("expanded");
    }
  });

  if (!isActive) {
    header.click();
  } else {
    header.classList.add("active");
    content?.classList.add("expanded");
  }

  return header;
}

function resolveStepTarget(step) {
  if (step.targetResolver === "accordionHeaderByTitle") {
    return getAccordionHeaderByTitle(step.targetValue);
  }
  if (step.targetResolver === "subcategoryHeaderByTitle") {
    return getSubcategoryHeaderByTitle(step.targetValue);
  }
  if (step.targetResolver === "temporalItemByLabel") {
    return getTemporalItemByLabel(step.targetValue);
  }
  return resolveTarget(step.target);
}

class NCOPTour {
  constructor({ onStateChange } = {}) {
    this.currentStep = 0;
    this.isActive = false;
    this.completed = false;
    this.onStateChange = onStateChange;
    // True only while the TOUR's own "select all hazards" click is standing in
    // for an operator who had picked none; see selectBoardHazards().
    this.boardHazardsPickedByTour = false;
    this.elements = {
      overlay: null,
      tooltip: null,
      arrow: null,
      highlight: null,
    };

    this.nextStep = this.nextStep.bind(this);
    this.prevStep = this.prevStep.bind(this);
    this.endTour = this.endTour.bind(this);
    this.handleResize = this.handleResize.bind(this);
    this.handleKeyPress = this.handleKeyPress.bind(this);
  }

  start() {
    if (this.isActive) return;
    this.isActive = true;
    this.currentStep = 0;
    this.completed = false;
    this.createTourElements();
    this.attachEventListeners();
    this.onStateChange?.(true);
    this.showStep(0);
  }

  createTourElements() {
    this.elements.overlay = document.createElement("div");
    this.elements.overlay.className = "gcop-tour-overlay";
    document.body.appendChild(this.elements.overlay);

    this.elements.highlight = document.createElement("div");
    this.elements.highlight.className = "gcop-tour-highlight";
    this.elements.overlay.appendChild(this.elements.highlight);

    this.elements.tooltip = document.createElement("div");
    this.elements.tooltip.className = "gcop-tour-tooltip";
    document.body.appendChild(this.elements.tooltip);

    this.elements.arrow = document.createElement("div");
    this.elements.arrow.className = "gcop-tour-arrow";
    document.body.appendChild(this.elements.arrow);

    requestAnimationFrame(() => {
      this.elements.overlay?.classList.add("active");
    });
  }

  async showStep(stepIndex) {
    if (stepIndex < 0 || stepIndex >= TOUR_STEPS.length) {
      this.endTour();
      return;
    }

    const previousStep = TOUR_STEPS[this.currentStep];
    this.cleanupStepContext(previousStep, TOUR_STEPS[stepIndex]);
    this.currentStep = stepIndex;
    const step = TOUR_STEPS[stepIndex];

    if (step.action) {
      await this.executeAction(step.action);
    }

    const targetEl = resolveStepTarget(step);
    if (!targetEl) {
      this.nextStep();
      return;
    }

    this.updateTooltip(step, targetEl);
    this.updateHighlight(targetEl);
    this.updateArrow(targetEl, step.position);
  }

  async executeAction(action) {
    switch (action) {
      case "openSidebar": {
        openSidebarPanel();
        await this.waitForUISettle(240);
        break;
      }
      case "openSidebarAccordion": {
        const step = TOUR_STEPS[this.currentStep];
        expandAccordionHeader(step.actionValue);
        await this.waitForUISettle(260);
        break;
      }
      case "openSidebarSubcategory": {
        const step = TOUR_STEPS[this.currentStep];
        expandSubcategoryHeader(step.actionValue);
        await this.waitForUISettle(240);
        break;
      }
      case "activateTemporalItem": {
        const step = TOUR_STEPS[this.currentStep];
        toggleTemporalItem(step.actionValue, true);
        await this.waitForUISettle(320);
        break;
      }
      case "openBasemapPanel": {
        const panel = document.getElementById("basemapPanel");
        if (panel && !panel.classList.contains("visible")) {
          document.getElementById("basemapToggle")?.click();
        }
        await this.waitForUISettle(180);
        break;
      }
      case "openUserPanel": {
        openUserPanel();
        await this.waitForUISettle(340);
        break;
      }
      case "openLayerOrderPanel": {
        const panel = document.getElementById("layerOrderPanel");
        if (panel && !panel.classList.contains("visible")) {
          document.getElementById("layerOrderToggle")?.click();
        }
        await this.waitForUISettle(180);
        break;
      }
      case "openLayerInfoPanel": {
        const panel = document.getElementById("layerInfoPanel");
        if (panel && !panel.classList.contains("visible")) {
          document.getElementById("layerInfoToggle")?.click();
        }
        await this.waitForUISettle(180);
        break;
      }
      case "openWeatherReportPanel": {
        const panel = document.querySelector(".weather-report-panel");
        if (!panel || !panel.classList.contains("visible")) {
          document.getElementById("weatherReportToggle")?.click();
        }
        await this.waitForUISettle(220);
        break;
      }
      case "openLayerStylePanel": {
        const panel = document.getElementById("layerStylePanel");
        if (panel && !panel.classList.contains("visible")) {
          document.getElementById("layerStyleToggle")?.click();
        }
        await this.waitForUISettle(180);
        break;
      }
      // The board is a dock, not a panel: opening it is one click, and every board
      // step carries one of these three actions so cleanupStepContext() can tell
      // when the tour has left the board and should shut it again.
      case "openDecisionBoard": {
        openDecisionBoardPanel();
        await this.waitForUISettle(240);
        await waitForBoardReady();
        break;
      }
      case "openBoardHazards": {
        openDecisionBoardPanel();
        await this.waitForUISettle(240);
        if (await waitForBoardReady()) {
          if (selectBoardHazards()) this.boardHazardsPickedByTour = true;
          await this.waitForUISettle(160);
          openBoardHazardRow();
          await this.waitForUISettle(200);
        }
        break;
      }
      case "openBoardTab": {
        const step = TOUR_STEPS[this.currentStep];
        openDecisionBoardPanel();
        await this.waitForUISettle(240);
        if (await waitForBoardReady()) {
          if (selectBoardHazards()) this.boardHazardsPickedByTour = true;
          await this.waitForUISettle(160);
          openBoardTab(step.actionValue);
          await this.waitForUISettle(260);
        }
        break;
      }
      case "openGeocoderPanel": {
        const panel = document.getElementById("geocoderPanel");
        if (!panel || !panel.classList.contains("visible")) {
          document.getElementById("geocoderToggle")?.click();
        }
        await this.waitForUISettle(220);
        break;
      }
      default:
        break;
    }
  }

  waitForUISettle(delay = 180) {
    return new Promise((resolve) => {
      window.setTimeout(() => {
        requestAnimationFrame(() => {
          requestAnimationFrame(resolve);
        });
      }, delay);
    });
  }

  cleanupStepContext(previousStep, nextStep) {
    const sidebarActions = new Set([
      "openSidebar",
      "openSidebarAccordion",
      "openSidebarSubcategory",
      "activateTemporalItem",
    ]);

    // "Sidebar section" = any step that logically belongs to the sidebar/
    // temporal-slider walkthrough.  The temporal-slider step itself uses no
    // `action` (it just highlights #temp-slider1), so if we relied only on
    // `sidebarActions.has(action)` the sidebar would close between the
    // "activateTemporalItem" step and the "#temp-slider1" step — and again
    // when moving from #temp-slider1 to the next category step (ECMWF,
    // Meteoblue, Live Meteorological Operations, …).  We want the sidebar
    // to stay open through ALL of that.  It should close only when we
    // truly leave the catalogue and head into the right-rail section.
    const isSidebarSectionStep = (step) => {
      if (!step) return false;
      if (step.target === "#temp-slider1") return true;
      if (step.action && sidebarActions.has(step.action)) return true;
      return false;
    };

    if (
      isSidebarSectionStep(previousStep) &&
      !isSidebarSectionStep(nextStep)
    ) {
      closeSidebarPanel();
    }

    // Leaving the board walkthrough: put the dock away, and put back the hazard
    // selection if the tour was the one that made it. An operator who had already
    // ticked hazards keeps them - selectBoardHazards() never overwrote them, so
    // boardHazardsPickedByTour is false in that case and nothing is cleared.
    const boardActions = new Set(["openDecisionBoard", "openBoardHazards", "openBoardTab"]);
    const isBoardStep = (step) => !!step?.action && boardActions.has(step.action);

    if (isBoardStep(previousStep) && !isBoardStep(nextStep)) {
      if (this.boardHazardsPickedByTour) {
        clearBoardHazards();
        this.boardHazardsPickedByTour = false;
      }
      closeDecisionBoardPanel();
    }

    if (
      previousStep?.action === "openUserPanel" &&
      nextStep?.action !== "openUserPanel"
    ) {
      closeUserPanel();
    }

    if (
      previousStep?.action === "openBasemapPanel" &&
      nextStep?.action !== "openBasemapPanel"
    ) {
      closeBasemapPanel();
    }

    if (
      previousStep?.action === "openLayerOrderPanel" &&
      nextStep?.action !== "openLayerOrderPanel"
    ) {
      closeLayerOrderPanel();
    }

    if (
      previousStep?.action === "openLayerInfoPanel" &&
      nextStep?.action !== "openLayerInfoPanel"
    ) {
      closeLayerInfoPanel();
    }

    if (
      previousStep?.action === "openWeatherReportPanel" &&
      nextStep?.action !== "openWeatherReportPanel"
    ) {
      closeWeatherReportPanel();
    }

    if (
      previousStep?.action === "openLayerStylePanel" &&
      nextStep?.action !== "openLayerStylePanel"
    ) {
      closeLayerStylePanel();
    }

    if (
      previousStep?.action === "openGeocoderPanel" &&
      nextStep?.action !== "openGeocoderPanel"
    ) {
      closeGeocoderPanel();
    }

    // The demo temporal layer (Specific Humidity 2m) should stay loaded on
    // the map for as long as we're still inside the sidebar section — that
    // way when the user is reading the ECMWF / Meteoblue / Live Met Ops
    // category cards, they can still see the slider + legend + animation
    // context that step 15 introduced.  Only tear it down once we leave
    // the sidebar section entirely.
    if (
      (previousStep?.action === "activateTemporalItem" ||
        previousStep?.target === "#temp-slider1") &&
      !isSidebarSectionStep(nextStep)
    ) {
      toggleTemporalItem("Specific Humidity (2m Above Ground)", false);
    }
  }

  updateTooltip(step, targetEl) {
    const tooltip = this.elements.tooltip;
    if (!tooltip) return;

    tooltip.innerHTML = `
      <div class="gcop-tour-tooltip-header">
        <h3>${step.title}</h3>
        <button class="gcop-tour-close" aria-label="Close tour">&times;</button>
      </div>
      <div class="gcop-tour-tooltip-content">
        <p>${step.content}</p>
      </div>
      <div class="gcop-tour-tooltip-footer">
        <div class="gcop-tour-progress">
          <span>Step ${this.currentStep + 1} of ${TOUR_STEPS.length}</span>
          <div class="gcop-tour-progress-bar">
            <div class="gcop-tour-progress-fill" style="width:${((this.currentStep + 1) / TOUR_STEPS.length) * 100}%"></div>
          </div>
        </div>
        <div class="gcop-tour-buttons">
          ${
            this.currentStep > 0
              ? '<button class="gcop-tour-btn gcop-tour-prev">Previous</button>'
              : ""
          }
          ${
            this.currentStep < TOUR_STEPS.length - 1
              ? '<button class="gcop-tour-btn gcop-tour-next">Next</button>'
              : '<button class="gcop-tour-btn gcop-tour-finish">Finish</button>'
          }
        </div>
      </div>
    `;

    tooltip
      .querySelector(".gcop-tour-close")
      ?.addEventListener("click", () => this.endTour(false));
    tooltip
      .querySelector(".gcop-tour-prev")
      ?.addEventListener("click", this.prevStep);
    tooltip
      .querySelector(".gcop-tour-next")
      ?.addEventListener("click", this.nextStep);
    tooltip
      .querySelector(".gcop-tour-finish")
      ?.addEventListener("click", () => this.endTour(true));

    this.positionTooltip(targetEl, step.position);
    tooltip.classList.add("active");
  }

  positionTooltip(targetEl, position) {
    const tooltip = this.elements.tooltip;
    if (!tooltip) return;
    const rect = targetEl.getBoundingClientRect();
    const tooltipRect = tooltip.getBoundingClientRect();
    const offset = TOUR_CONFIG.tooltipOffset;

    let top = rect.bottom + offset;
    let left = rect.left + (rect.width - tooltipRect.width) / 2;

    switch (position) {
      case "top":
        top = rect.top - tooltipRect.height - offset;
        break;
      case "left":
        top = rect.top + (rect.height - tooltipRect.height) / 2;
        left = rect.left - tooltipRect.width - offset;
        break;
      case "right":
        top = rect.top + (rect.height - tooltipRect.height) / 2;
        left = rect.right + offset;
        break;
      case "bottom":
      default:
        break;
    }

    top = Math.max(10, Math.min(top, window.innerHeight - tooltipRect.height - 10));
    left = Math.max(10, Math.min(left, window.innerWidth - tooltipRect.width - 10));

    tooltip.style.top = `${top}px`;
    tooltip.style.left = `${left}px`;
  }

  updateHighlight(targetEl) {
    const highlight = this.elements.highlight;
    if (!highlight) return;
    const rect = targetEl.getBoundingClientRect();
    const padding = TOUR_CONFIG.highlightPadding;

    highlight.style.top = `${rect.top - padding}px`;
    highlight.style.left = `${rect.left - padding}px`;
    highlight.style.width = `${rect.width + padding * 2}px`;
    highlight.style.height = `${rect.height + padding * 2}px`;
    highlight.classList.add("active");
  }

  updateArrow(targetEl, position) {
    const arrow = this.elements.arrow;
    if (!arrow) return;
    const rect = targetEl.getBoundingClientRect();
    const arrowSize = TOUR_CONFIG.arrowSize;

    let top = rect.bottom + arrowSize;
    let left = rect.left + rect.width / 2;
    let rotation = 0;

    switch (position) {
      case "top":
        top = rect.top - arrowSize * 2.6;
        rotation = 180;
        break;
      case "left":
        top = rect.top + rect.height / 2;
        left = rect.left - arrowSize * 2.4;
        rotation = 90;
        break;
      case "right":
        top = rect.top + rect.height / 2;
        left = rect.right + arrowSize * 1.4;
        rotation = -90;
        break;
      default:
        break;
    }

    arrow.style.top = `${top}px`;
    arrow.style.left = `${left}px`;
    arrow.style.transform = `translate(-50%, -50%) rotate(${rotation}deg)`;
    arrow.style.opacity = "1";
  }

  nextStep() {
    this.showStep(this.currentStep + 1);
  }

  prevStep() {
    this.showStep(this.currentStep - 1);
  }

  endTour(completed = false) {
    if (!this.isActive) return;
    this.isActive = false;
    this.completed = completed;
    this.detachEventListeners();
    this.onStateChange?.(false);
    closeSidebarPanel();
    closeUserPanel();
    closeBasemapPanel();
    closeLayerOrderPanel();
    closeLayerInfoPanel();
    if (this.boardHazardsPickedByTour) {
      clearBoardHazards();
      this.boardHazardsPickedByTour = false;
    }
    closeDecisionBoardPanel();

    this.elements.overlay?.classList.remove("active");
    this.elements.tooltip?.classList.remove("active");
    this.elements.highlight?.classList.remove("active");
    this.elements.arrow && (this.elements.arrow.style.opacity = "0");

    setTimeout(() => {
      this.elements.overlay?.remove();
      this.elements.tooltip?.remove();
      this.elements.arrow?.remove();
      this.elements = {
        overlay: null,
        tooltip: null,
        arrow: null,
        highlight: null,
      };

      if (this.completed) {
        window.location.reload();
      }
    }, TOUR_CONFIG.animationDuration);
  }

  attachEventListeners() {
    window.addEventListener("resize", this.handleResize);
    document.addEventListener("keydown", this.handleKeyPress);
  }

  detachEventListeners() {
    window.removeEventListener("resize", this.handleResize);
    document.removeEventListener("keydown", this.handleKeyPress);
  }

  handleResize() {
    if (!this.isActive) return;
    clearTimeout(this.resizeTimeout);
    this.resizeTimeout = setTimeout(() => {
      this.showStep(this.currentStep);
    }, 100);
  }

  handleKeyPress(event) {
    if (!this.isActive) return;

    if (event.key === "Escape") this.endTour(false);
    if (event.key === "ArrowRight") this.nextStep();
    if (event.key === "ArrowLeft") this.prevStep();
  }
}

export class NCOPTourControl {
  constructor() {
    this.tour = new NCOPTour({
      onStateChange: (active) => {
        this.button?.classList.toggle("active", active);
      },
    });
    ensureTourStyles();
    this.render();
    this.addEventListeners();
  }

  render() {
    const controlsWrapper = document.querySelector(".map-controls-wrapper");
    if (!controlsWrapper || document.querySelector(".custom-tour-control")) return;

    const tourControl = document.createElement("div");
    tourControl.className = "custom-tour-control";
    tourControl.innerHTML = `
      <button id="ncopTourToggle" class="custom-layer-btn custom-tour-btn" title="NCOP Guided Tour">
        <i data-lucide="graduation-cap"></i>
      </button>
      <div id="ncopTourPanel" class="ncop-tour-panel">
        <div class="ncop-tour-panel-inner">
          <div class="ncop-tour-panel-title">NCOP Tour</div>
          <div class="ncop-tour-panel-subtitle">Take a smooth guided walkthrough of the map, controls, layers, and core tools across the application.</div>
          <div class="ncop-tour-panel-actions">
            <button type="button" class="ncop-tour-start">Start Tour</button>
            <button type="button" class="ncop-tour-close-panel">Close</button>
          </div>
        </div>
      </div>
    `;

    controlsWrapper.appendChild(tourControl);
    window.lucide?.createIcons?.();
  }

  addEventListeners() {
    this.button = document.getElementById("ncopTourToggle");
    this.panel = document.getElementById("ncopTourPanel");

    this.button?.addEventListener("click", (event) => {
      event.stopPropagation();
      this.panel?.classList.toggle("visible");
      document.getElementById("basemapPanel")?.classList.remove("visible");
      document.getElementById("layerOrderPanel")?.classList.remove("visible");
      document.getElementById("layerInfoPanel")?.classList.remove("visible");
    });

    this.panel
      ?.querySelector(".ncop-tour-start")
      ?.addEventListener("click", () => {
        this.panel?.classList.remove("visible");
        this.tour.start();
      });

    this.panel
      ?.querySelector(".ncop-tour-close-panel")
      ?.addEventListener("click", () => {
        this.panel?.classList.remove("visible");
      });

    document.addEventListener("click", (event) => {
      if (!this.panel || !this.button) return;
      if (
        !this.panel.contains(event.target) &&
        !this.button.contains(event.target)
      ) {
        this.panel.classList.remove("visible");
      }
    });

    const closeTourPanel = () => this.panel?.classList.remove("visible");
    document
      .getElementById("basemapToggle")
      ?.addEventListener("click", closeTourPanel);
    document
      .getElementById("layerOrderToggle")
      ?.addEventListener("click", closeTourPanel);
    document
      .getElementById("layerInfoToggle")
      ?.addEventListener("click", closeTourPanel);

    // First-load floating hint — appears next to the tour button ~1.2s
    // after mount (giving `buildUnifiedRightRail` time to flatten the
    // button into `.map-right-rail`, otherwise `getBoundingClientRect`
    // returns the wrong position).  Auto-dismisses after 10s or on any
    // click / on start of the tour.
    this.#scheduleFirstLoadHint();
  }

  #scheduleFirstLoadHint() {
    setTimeout(() => this.#showFirstLoadHint(), 1200);
  }

  #showFirstLoadHint() {
    // If the button isn't on-screen yet (e.g. rail hasn't rendered), bail.
    const btn = document.getElementById("ncopTourToggle");
    if (!btn || !btn.getBoundingClientRect().width) return;
    // Never re-show once dismissed in the current session.
    if (document.querySelector(".ncop-tour-floating-hint")) return;

    const hint = document.createElement("div");
    hint.className = "ncop-tour-floating-hint";
    hint.innerHTML = `
      <button class="ncop-tour-floating-hint__close" type="button" aria-label="Dismiss">&times;</button>
      <span class="ncop-tour-floating-hint__title">New here?</span>
      Take the guided tour to learn every control, layer, and feature of NCOP in a few minutes.
    `;
    document.body.appendChild(hint);

    // Position: to the LEFT of the tour button, vertically centred on it.
    const rect = btn.getBoundingClientRect();
    // Measure the hint AFTER it's in the DOM so width/height are known.
    const hintRect = hint.getBoundingClientRect();
    const gap = 14;
    let top  = rect.top + rect.height / 2 - hintRect.height / 2;
    let left = rect.left - hintRect.width - gap;
    // Clamp to viewport.
    top  = Math.max(10, Math.min(top,  window.innerHeight - hintRect.height - 10));
    left = Math.max(10, left);
    hint.style.top  = `${top}px`;
    hint.style.left = `${left}px`;

    // Fade in.
    requestAnimationFrame(() => hint.classList.add("visible"));

    // Auto-dismiss after 10 s.
    const autoHideId = setTimeout(() => this.#dismissFirstLoadHint(hint), 10000);

    // Dismiss on close button, on tap of the hint itself, or on tour start.
    const dismiss = () => {
      clearTimeout(autoHideId);
      this.#dismissFirstLoadHint(hint);
    };
    hint
      .querySelector(".ncop-tour-floating-hint__close")
      ?.addEventListener("click", (e) => { e.stopPropagation(); dismiss(); });
    hint.addEventListener("click", () => {
      dismiss();
      // A click on the body of the tooltip opens the tour panel like the
      // button itself would — a "yes, I want the tour" affordance.
      this.button?.click();
    });
    this.button?.addEventListener("click", dismiss, { once: true });
  }

  #dismissFirstLoadHint(hint) {
    if (!hint || !hint.parentElement) return;
    hint.classList.remove("visible");
    setTimeout(() => hint.parentElement && hint.remove(), 320);
  }
}
