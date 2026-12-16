// BasemapPanel.js
import { MapControls } from "./map-controls.js";

import streetsLogo from "@assets/images/basemap_images/streets.webp";
import hybridLogo from "@assets/images/basemap_images/hybrid.webp";
import osmLogo from "@assets/images/basemap_images/osm.webp";
import outdoorsLogo from "@assets/images/basemap_images/outdoors.webp";
import satelliteLogo from "@assets/images/basemap_images/satellite.webp";
import lightLogo from "@assets/images/basemap_images/light.webp";
import darkLogo from "@assets/images/basemap_images/dark.webp";
import digitalTerrainLogo from "@assets/images/basemap_images/digital_terrain.webp";
import moonlightLogo from "@assets/images/basemap_images/moonlight.webp";
import neonGlowLogo from "@assets/images/basemap_images/neon_glow.webp";

/**
 * Module-level basemap registry. Exported so `dashboard.js` can resolve the
 * persisted basemap id to a URL at map-construction time — which avoids the
 * expensive setStyle rebuild that happens when we boot on one style and then
 * switch to another.
 */
export const BASEMAP_STYLES = [
    { id: "streets-v12", name: "Streets", image: streetsLogo },
    { id: "stadia/stamen_satellite", name: "Hybrid", image: hybridLogo, url: "https://tiles.stadiamaps.com/styles/alidade_satellite.json" },
    { id: "stadia/stamen_streets", name: "Open Street Map", image: osmLogo, url: "https://tiles.stadiamaps.com/styles/osm_bright.json" },
    { id: "carto/positron", name: "CARTO Positron", image: lightLogo, url: "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json" },
    { id: "carto/voyager", name: "CARTO Voyager", image: streetsLogo, url: "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json" },
    { id: "carto/dark-matter", name: "CARTO Dark Matter", image: darkLogo, url: "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json" },
    { id: "openfreemap/liberty", name: "OpenFreeMap Liberty", image: streetsLogo, url: "https://tiles.openfreemap.org/styles/liberty" },
    { id: "openfreemap/bright", name: "OpenFreeMap Bright", image: osmLogo, url: "https://tiles.openfreemap.org/styles/bright" },
    { id: "openfreemap/positron", name: "OpenFreeMap Positron", image: lightLogo, url: "https://tiles.openfreemap.org/styles/positron" },
    { id: "stadia/alidade_smooth", name: "Alidade Smooth", image: lightLogo, url: "https://tiles.stadiamaps.com/styles/alidade_smooth.json" },
    { id: "stadia/alidade_smooth_dark", name: "Alidade Smooth Dark", image: darkLogo, url: "https://tiles.stadiamaps.com/styles/alidade_smooth_dark.json" },
    { id: "outdoors-v12", name: "Outdoors", image: outdoorsLogo },
    // Public Mapbox Studio styles (account "junaidazizkhan", also used by GCOP), loaded with
    // NCOP's own Mapbox token. Owned by that account: if it unpublishes or deletes a style, the
    // switcher's existing load-failure fallback returns the map to Streets.
    { id: "studio/digital-terrain", name: "Digital Terrain", image: digitalTerrainLogo, url: "mapbox://styles/junaidazizkhan/cmw1nlsuo00kl01s8g0441q5l" },
    { id: "studio/moonlight", name: "MoonLight", image: moonlightLogo, url: "mapbox://styles/junaidazizkhan/cmw1n3cf900ev01r165yp0hak" },
    // Sets the globe projection with fog; a projection the user picked in NCOP still takes precedence.
    { id: "studio/neon-glow", name: "Neon Glow", image: neonGlowLogo, url: "mapbox://styles/junaidazizkhan/cmw1mv79h00ic01qzh4pk6o6z" },
    { id: "satellite-v9", name: "Satellite", image: satelliteLogo },
    { id: "navigation-day-v1", name: "Day", image: lightLogo },
    { id: "navigation-night-v1", name: "Night", image: darkLogo },
];

/**
 * Resolve a persisted basemap id (e.g. "navigation-day-v1", "carto/positron")
 * to a style URL usable by `mapboxgl.Map({ style })` or `map.setStyle(...)`.
 * Unknown / missing ids fall back to the Mapbox streets-v12 default.
 */
export function resolveBasemapUrl(id) {
    const found = BASEMAP_STYLES.find((s) => s.id === id);
    if (found?.url) return found.url;
    if (found) return `mapbox://styles/mapbox/${found.id}`;
    return "mapbox://styles/mapbox/streets-v12";
}

/**
 * Handles the top-right basemap/style and labels control.
 */
export class BasemapPanel {
    #map;
    #mapControls;
    #basemapStyles = BASEMAP_STYLES;
    #currentStyle = "streets-v12";
    #labelsEnabled = true;

    /**
     * @param {mapboxgl.Map} mapInstance
     * @param {MapControls} mapControlsInstance
     */    constructor(mapInstance, mapControlsInstance) {
        this.#map = mapInstance;
        this.#mapControls = mapControlsInstance;
        this.render();
        this.addEventListeners();
    }

    render() {
        const mapContainer = document.getElementById("map");
        const basemapContainer = document.createElement("div");
        basemapContainer.className = "custom-basemap-control";
        basemapContainer.innerHTML = `
            <button id="basemapToggle" class="custom-basemap-btn" title="Change Basemap">
                <i data-lucide="layers"></i>
            </button>
            <div id="basemapPanel" class="basemap-panel">
                <div class="labels-toggle">
                    <span class="labels-toggle-text">Show Labels</span>
                    <div class="toggle-switch ${this.#labelsEnabled ? "active" : ""
            }" id="labelsToggle">
                        <div class="toggle-slider"></div>
                    </div>
                </div>                <div class="basemap-list" id="basemapList">
                    ${this.#basemapStyles
                .map(
                    (style) => `
                        <div class="basemap-item ${style.id === this.#currentStyle ? "active" : ""
                        }" data-style="${style.id}">
                            <div class="basemap-image">
                                <img src="${style.image}" alt="${style.name}" />
                            </div>
                            <span class="basemap-name">${style.name}</span>
                        </div>
                    `
                )
                .join("")}
                </div>
            </div>
        `;
        mapContainer.appendChild(basemapContainer);
        lucide.createIcons();
    }

    addEventListeners() {
        const basemapToggle = document.getElementById("basemapToggle");
        const basemapPanel = document.getElementById("basemapPanel");
        const labelsToggle = document.getElementById("labelsToggle");
        const basemapList = document.getElementById("basemapList");

        basemapToggle?.addEventListener("click", (e) => {
          e.stopPropagation();
          basemapPanel.classList.toggle("visible");
          // Hide layer order panel
          document
            .getElementById("layerOrderPanel")
            ?.classList.remove("visible");
          // Hide layer info panel
          document
            .getElementById("layerInfoPanel")
            ?.classList.remove("visible");
        });

        labelsToggle?.addEventListener(
            "click",
            this.#handleLabelsToggle.bind(this)
        );
        basemapList?.addEventListener(
            "click",
            this.#handleBasemapSelection.bind(this)
        );
        document.addEventListener("click", this.#handleOutsideClick.bind(this));

        const userPanel = document.getElementById("userPanel");
        if (userPanel) {
            this.#observeUserPanel(userPanel);
        }
    }

    #handleLabelsToggle() {
        this.#labelsEnabled = !this.#labelsEnabled;
        const labelsToggle = document.getElementById("labelsToggle");
        labelsToggle.classList.toggle("active", this.#labelsEnabled);

        this.#mapControls.toggleMapLabels(this.#labelsEnabled);
    }    #handleBasemapSelection(event) {
        const basemapItem = event.target.closest(".basemap-item");
        if (!basemapItem) return;

        const newStyle = basemapItem.dataset.style;
        const basemapPanel = document.getElementById("basemapPanel");
        const styleConfig = this.#basemapStyles.find((style) => style.id === newStyle);
        // Stadia / CARTO styles carry their own URL; Mapbox styles are addressed by id.
        const styleUrl = styleConfig && styleConfig.url ? styleConfig.url : `mapbox://styles/mapbox/${newStyle}`;

        const setActive = (id) => {
            document.querySelectorAll(".basemap-item").forEach((item) => item.classList.remove("active"));
            document.querySelector(`.basemap-item[data-style="${id}"]`)?.classList.add("active");
        };

        const fallbackToStreets = (reason) => {
            console.warn(`${reason}, falling back to streets-v12`);
            setActive("streets-v12");
            try {
                this.#map.setStyle("mapbox://styles/mapbox/streets-v12", { diff: false });
                this.#currentStyle = "streets-v12";
            } catch (fallbackError) {
                console.error("Critical error: Cannot load fallback basemap", fallbackError);
            }
        };

        // A basemap is only PERMANENTLY unavailable when Mapbox says so: the style does not exist
        // (404) or the token was refused (401/403). Everything else - a dropped connection, an
        // HTTP/2 socket closed under us, a slow tile server - is transient, and the right answer is
        // to ask again rather than throw away what the operator chose. ERR_CONNECTION_CLOSED on
        // api.mapbox.com happens often enough on this network that treating it as fatal silently
        // reverted Night to Streets, and the Aurora theme fought the map every time it did.
        const isPermanent = (e) => {
            const msg = String(e?.error?.message || e?.message || "");
            const status = e?.error?.status ?? e?.status;
            return status === 404 || status === 401 || status === 403
                || /(404|401|403)|Not Found|Unauthorized|Forbidden/.test(msg);
        };

        const MAX_TRIES = 3, RETRY_MS = 900, LOAD_TIMEOUT_MS = 15000;
        let settled = false, tries = 0, timer = null;

        const cleanup = () => {
            clearTimeout(timer);                 // every exit path clears it: an error used to leave
            timer = null;                        // the 15s timer armed, so it fired a SECOND
            this.#map.off("error", onError);     // fallback a quarter-minute later and stomped on
            this.#map.off("styledata", onStyleData);   // whatever the operator had picked since.
            this.#map.off("style.load", onLoaded);
            this.#map.off("idle", onLoaded);
        };

        const succeed = () => {
            if (settled) return;
            settled = true;
            cleanup();
            setActive(newStyle);
            this.#currentStyle = newStyle;
            if (!this.#labelsEnabled) {
                this.#mapControls.toggleMapLabels(false);
            }
        };

        // Success is whichever of three signals arrives FIRST, because no single one is reliable
        // here. `styledata` fires while isStyleLoaded() is still false - NCOP is re-adding its own
        // sources and layers at that moment - and then may not fire again, so waiting for
        // isStyleLoaded() inside it can wait for ever. `style.load` is the event that actually
        // means "the new style is in", and `idle` is the backstop for the case where neither has
        // been seen but the map has gone quiet. Settling early costs nothing; never settling cost
        // the operator their basemap.
        const onLoaded = () => succeed();
        const onStyleData = () => { if (this.#map.isStyleLoaded()) succeed(); };

        const onError = (e) => {
            if (settled) return;
            // Tile and source errors carry a sourceId. They are about a layer on top of the
            // basemap, not the basemap itself, and must never change which basemap is shown -
            // the old handler took the first error of ANY kind as proof the style had failed.
            if (e?.sourceId) return;
            console.error("Basemap loading error:", e);
            if (!isPermanent(e) && tries < MAX_TRIES) {
                clearTimeout(timer);
                console.warn(`[NCOP] basemap '${newStyle}' attempt ${tries} of ${MAX_TRIES} failed (looks transient); retrying`);
                timer = setTimeout(attempt, RETRY_MS);
                return;
            }
            settled = true;
            cleanup();
            fallbackToStreets(`Failed to load basemap style: ${newStyle}`);
        };

        const attempt = () => {
            if (settled) return;
            tries += 1;
            clearTimeout(timer);
            timer = setTimeout(() => {
                if (settled) return;
                // Never fail a style that is in fact loaded. If the map is sitting there with the
                // new style on screen, a missed event is OUR bug, not a failed download.
                if (this.#map.isStyleLoaded()) return succeed();
                if (tries < MAX_TRIES) {
                    console.warn(`[NCOP] basemap '${newStyle}' attempt ${tries} of ${MAX_TRIES} timed out; retrying`);
                    attempt();
                    return;
                }
                settled = true;
                cleanup();
                fallbackToStreets(`Timeout loading basemap style: ${newStyle}`);
            }, LOAD_TIMEOUT_MS);
            try {
                // diff: false - these are whole-basemap switches between styles with different
                // sprites, which Mapbox cannot diff anyway ("Unimplemented: setSprite.. Rebuilding
                // the style from scratch"). Saying so up front skips the attempt and the warning.
                this.#map.setStyle(styleUrl, { diff: false });
            } catch (error) {
                settled = true;
                cleanup();
                fallbackToStreets(`Synchronous error setting basemap style: ${newStyle}`);
            }
        };

        setActive(newStyle);                     // optimistic: the panel follows the click at once
        this.#map.on("error", onError);          // on(), not once() - a retry needs it to survive
        this.#map.on("styledata", onStyleData);
        this.#map.on("style.load", onLoaded);
        this.#map.on("idle", onLoaded);
        attempt();

        basemapPanel.classList.remove("visible");
    }

    #handleOutsideClick(event) {
        const basemapToggle = document.getElementById("basemapToggle");
        const basemapPanel = document.getElementById("basemapPanel");
        if (
            !basemapPanel.contains(event.target) &&
            !basemapToggle.contains(event.target)
        ) {
            basemapPanel.classList.remove("visible");
        }
    }

    #observeUserPanel(userPanel) {
        const basemapContainer = document.querySelector(".custom-basemap-control");
        const basemapPanel = document.getElementById("basemapPanel");

        const observer = new MutationObserver((mutations) => {
            mutations.forEach((mutation) => {
                if (
                    mutation.type === "attributes" &&
                    mutation.attributeName === "class"
                ) {
                    if (userPanel.classList.contains("user-panel-visible")) {
                        basemapContainer.classList.add("panel-open");
                        basemapPanel.classList.remove("visible");
                    } else {
                        basemapContainer.classList.remove("panel-open");
                    }
                }
            });
        });
        observer.observe(userPanel, { attributes: true });
    }
}

// ===========================================================================
// Projection panel (previously: projection-panel.js)
// ===========================================================================

/**
 * Handles the logic for the map projection selection panel.
 */
export class ProjectionPanel {
    #map;
    #mapControls;
    #panel;

    /**
     * @param {mapboxgl.Map} mapInstance
     * @param {MapControls} mapControlsInstance
     */
    constructor(mapInstance, mapControlsInstance) {
        this.#map = mapInstance;
        this.#mapControls = mapControlsInstance;
        this.render();
        this.addEventListeners();
    }

    /**
     * Renders the projection panel HTML.
     */
    render() {
        const mapContainer = document.getElementById("map");
        const savedProjection = "mercator";

        const projections = [
            {
                key: "mercator",
                name: "Mercator",
                desc: "Standard web map projection",
                emoji: "🌍",
            },
            { key: "globe", name: "Globe", desc: "3D globe view", emoji: "🌐" },
            {
                key: "albers",
                name: "Albers",
                desc: "Equal-area conic projection",
                emoji: "🗺️",
            },
            {
                key: "equalEarth",
                name: "Equal Earth",
                desc: "Equal-area pseudocylindrical",
                emoji: "🌎",
            },
            {
                key: "naturalEarth",
                name: "Natural Earth",
                desc: "Compromise pseudocylindrical",
                emoji: "🌏",
            },
            {
                key: "winkelTripel",
                name: "Winkel Tripel",
                desc: "Modified azimuthal projection",
                emoji: "🗺️",
            },
        ];

        this.#panel = document.createElement("div");
        this.#panel.id = "projectionPanel";
        this.#panel.className = "projection-panel";
        this.#panel.innerHTML = `
            <div class="projection-header">
                <h3>Map Projections</h3>
                <button id="projectionClose" class="projection-close-btn"><i data-lucide="x"></i></button>
            </div>
            <div class="projection-list">
                ${projections
                .map(
                    (p) => `
                    <div class="projection-item ${p.key === savedProjection ? "active" : ""
                        }" data-projection="${p.key}">
                        <div class="projection-preview">${p.emoji}</div>
                        <div class="projection-info">
                            <div class="projection-name">${p.name}</div>
                            <div class="projection-desc">${p.desc}</div>
                        </div>
                    </div>
                `
                )
                .join("")}
            </div>
        `;

        mapContainer.appendChild(this.#panel);
        lucide.createIcons();
    }

    addEventListeners() {
        document
            .getElementById("projectionClose")
            ?.addEventListener("click", () => {
                this.#panel.classList.remove("visible");
            });

        this.#panel.querySelectorAll(".projection-item").forEach((item) => {
            item.addEventListener(
                "click",
                this.#handleProjectionSelection.bind(this, item)
            );
        });

        document.addEventListener("click", this.#handleOutsideClick.bind(this));
    }

    #handleProjectionSelection(item) {
        const projection = item.dataset.projection;
        this.#mapControls.changeMapProjection(projection);

        this.#panel
            .querySelectorAll(".projection-item")
            .forEach((i) => i.classList.remove("active"));
        item.classList.add("active");

        setTimeout(() => {
            this.#panel.classList.remove("visible");
        }, 500);
    }

    updateActiveProjection() {
        const currentProjection = "mercator";

        this.#panel.querySelectorAll(".projection-item").forEach((item) => {
            item.classList.remove("active");
            if (item.dataset.projection === currentProjection) {
                item.classList.add("active");
            }
        });
    }

    /**
     * Toggles the visibility of the projection panel.
     */
    togglePanel() {
        if (this.#panel) {
            if (!this.#panel.classList.contains("visible")) {
                this.updateActiveProjection();
            }
            this.#panel.classList.toggle("visible");
        }
    }

    #handleOutsideClick(event) {
        const projectionSwitchBtn = document.getElementById("projectionSwitch");
        if (
            !this.#panel.contains(event.target) &&
            !projectionSwitchBtn.contains(event.target)
        ) {
            this.#panel.classList.remove("visible");
        }
    }
}
