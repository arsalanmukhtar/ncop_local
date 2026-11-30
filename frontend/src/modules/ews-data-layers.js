// ews-data-layers.js
// Early-warning data layers drawn by Earth Engine (backend: ews_layers.py).
//
// Time-slider layers (days that really follow on from each other):
//   heat_index_fc   ECMWF open forecast, daily peak heat index, next 7 days
//   viirs_fires     NOAA-20 VIIRS active fires, last 10 days
//   s5p_no2         Sentinel-5P NO2, last 10 days
//   s5p_aerosol     Sentinel-5P smoke & dust (absorbing aerosol index), last 10 days
// On/off layers (one "latest" map; they change slowly):
//   smap_rootzone   SMAP root-zone soil wetness
//   rain_vs_normal  CHIRPS 90-day rain as % of the 2001-2020 normal
//   vegetation_cond MODIS vegetation condition index (drought stress)
//   open_buildings  Google Open Buildings v3 (zoom 12+)
//
// Nothing is requested until a layer is switched on. Slider layers come as
// one ready-made picture per day (rendered once by Earth Engine and cached on
// the server), so playing the slider makes no live Earth Engine requests.
// On/off layers are Earth Engine tiles via a redirect.
// Colours here must match ews_layers.py.

const API = `${window.location.origin}/api/ews-layers`;
const CACHE_MS = 15 * 60 * 1000;
const OPACITY = 0.85;
// Short source name for the slider's date line; the full credit is in the layer's information text.
const SHORT_SOURCE = { heat_index_fc: "ECMWF IFS", ecmwf_temperature_850hPa: "ECMWF IFS", ecmwf_precip_type: "ECMWF IFS", ecmwf_total_precip: "ECMWF IFS", ecmwf_cloud_cover: "ECMWF IFS", ecmwf_snowfall: "ECMWF IFS", ecmwf_cyclone: "ECMWF IFS", viirs_fires: "NOAA-20 VIIRS", s5p_no2: "Sentinel-5P", s5p_aerosol: "Sentinel-5P" };
// CAMS air-quality layers (backend ews_layers.CAMS): original sidebar entries, frames from here.
export const CAMS_KEYS = ["particulate_matter_25", "particulate_matter_10", "nitrogen_dioxide_850hPa", "ozone", "sulphur_dioxide_850hPa", "carbon_monoxide", "dust", "methane_at_300hPa", "sulphate_aod_550", "biomass_burning_aod_550", "hcho_surface", "sea_salt_aod_550", "uv_index_daily_max"];
for (const k of CAMS_KEYS) SHORT_SOURCE[k] = "CAMS";
// Forecasts open on their first frame; observations on the most recent full day.
const FORECASTS = new Set(["heat_index_fc", "ecmwf_temperature_850hPa", "ecmwf_precip_type", "ecmwf_total_precip", "ecmwf_cloud_cover", "ecmwf_snowfall", "ecmwf_cyclone", ...CAMS_KEYS]);
// These colour every pixel, so roads and labels need to show through a little more.
const FULL_COVER = new Set(["heat_index_fc", "ecmwf_temperature_850hPa", "particulate_matter_25", "particulate_matter_10",
  "ozone", "carbon_monoxide", "methane_at_300hPa", "uv_index_daily_max"]);

// Slider legends of the CAMS layers - same colours and ranges as ews_layers.CAMS.
// stepped: colours per class with the boundaries between them; gradient: colour ramp with tick labels.
const AQI6 = ["#00e400", "#ffff00", "#ff7e00", "#ff0000", "#8f3f97", "#7e0023"];
export const CAMS_LEGENDS = {
  particulate_matter_25: { stepped: AQI6, bounds: [9.1, 35.5, 55.5, 125.5, 225.5], unit: "µg/m³" },
  particulate_matter_10: { stepped: AQI6, bounds: [55, 155, 255, 355, 425], unit: "µg/m³" },
  nitrogen_dioxide_850hPa: { gradient: ["#ffffb2", "#fed976", "#feb24c", "#fd8d3c", "#f03b20", "#bd0026", "#800026"], ticks: ["3", "8", "14", "20 mg/m²"] },
  ozone: { gradient: ["#313695", "#4575b4", "#74add1", "#abd9e9", "#e0f3f8", "#fee090", "#fdae61", "#f46d43", "#d73027"], ticks: ["220", "260", "300", "340 DU"] },
  sulphur_dioxide_850hPa: { gradient: ["#efedf5", "#dadaeb", "#bcbddc", "#9e9ac8", "#807dba", "#6a51a3", "#4a1486"], ticks: ["2", "10", "20", "30 mg/m²"] },
  carbon_monoxide: { gradient: ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"], ticks: ["0.6", "1.0", "1.3", "1.6 g/m²"] },
  dust: { gradient: ["#fff5eb", "#fdd0a2", "#fdae6b", "#f16913", "#d94801", "#8c2d04"], ticks: ["0.05", "0.3", "0.6", "1.0"] },
  methane_at_300hPa: { gradient: ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"], ticks: ["9.5", "10.1", "10.6", "11.2 g/m²"] },
  sulphate_aod_550: { gradient: ["#ffffcc", "#c2e699", "#78c679", "#31a354", "#006837"], ticks: ["0.02", "0.2", "0.35", "0.5"] },
  biomass_burning_aod_550: { gradient: ["#fee5d9", "#fcae91", "#fb6a4a", "#de2d26", "#a50f15", "#67000d"], ticks: ["0.02", "0.2", "0.4", "0.6"] },
  hcho_surface: { gradient: ["#f2f0f7", "#cbc9e2", "#9e9ac8", "#756bb1", "#54278f"], ticks: ["1", "4", "7", "10 mg/m²"] },
  sea_salt_aod_550: { gradient: ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"], ticks: ["0.01", "0.1", "0.2", "0.3"] },
  uv_index_daily_max: { stepped: ["#4eb400", "#f7e400", "#f85900", "#d8001d", "#6b49c8"], bounds: [3, 6, 8, 11], unit: "" },
};

export const EWS_COLORS = {
  heat: ["#4575b4", "#91bfdb", "#d4ecf2", "#cfe8b0", "#ffe873", "#ffb000", "#f2541b", "#a50026"],
  heatBounds: [0, 10, 20, 27, 32, 41, 54],
  fire: ["#fff27a", "#ffb000", "#ff5a00", "#d40000", "#7a0000"],
  fireBounds: [5, 15, 40, 100],
  no2: ["#2c7bb6", "#5fb3cf", "#abd9e9", "#ffffbf", "#fdae61", "#f46d43", "#d73027", "#8b0026"],
  no2Ticks: ["20", "50", "80", "110", "150 µmol/m²"],
  aerosol: ["#fde0c5", "#facba6", "#f8b58b", "#f59e72", "#f2855d", "#ef6a4c", "#eb4a40", "#8b1a1a"],
  aerosolTicks: ["0.5", "1", "2", "3", "4+"],
};

function dayLabel(iso, opts = { weekday: "short", day: "2-digit", month: "short" }) {
  const d = new Date(`${iso}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-GB", { ...opts, timeZone: "UTC" });
}

// Mapbox rejects unknown keys on image sources; the slider still needs `id`, so keep it non-enumerable.
function imageSource(id, url, coordinates) {
  const src = { type: "image", url: `${window.location.origin}${url}`, coordinates };
  Object.defineProperty(src, "id", { value: id, enumerable: false });
  return src;
}

function makeLoader(key) {
  let cache = null;
  let cachedAt = 0;
  return async function loadEwsFrames() {
    if (cache && Date.now() - cachedAt < CACHE_MS) return cache;
    let data;
    try {
      const r = await fetch(`${API}/${key}/`, { credentials: "same-origin" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      data = await r.json();
    } catch (e) {
      console.warn(`[ews-layers] ${key} unavailable:`, e);
      return [];
    }
    const list = data.frames || [];
    const opacity = FULL_COVER.has(key) ? 0.7 : OPACITY;
    const frames = list.map((f, i) => {
      const id = `ews_${key}_${(f.time || f.date).replace(/[^0-9A-Za-z]/g, "")}`;
      const when = f.time
        ? `${dayLabel(f.date, { day: "numeric", month: "short" })} ${f.time.slice(11, 13)} UTC`
        : dayLabel(f.date, { day: "numeric", month: "short" });
      return {
        source: imageSource(id, f.url, data.coordinates),
        layers: [{
          id, type: "raster", source: id, layout: { visibility: "visible" }, metadata: { "ncop:opacity": opacity },
          paint: { "raster-opacity": i === 0 ? opacity : 0, "raster-fade-duration": 250, "raster-resampling": "linear" },
        }],
        date: f.time && f.time.slice(11, 13) !== "00" ? "" : dayLabel(f.date, { day: "2-digit", month: "short" }),
        // e.g. "30 Nov · hottest 30 °C — ECMWF IFS"
        dateFull: `${when}${f.note ? ` · ${f.note}` : ""}${data.stale ? " · last good copy" : ""} — ${SHORT_SOURCE[key] || data.source}`,
      };
    });
    // Forecasts start at the first day; observations start at the most recent full day.
    frames.initialIndex = FORECASTS.has(key) ? 0 : Math.max(0, frames.length - 2);
    cache = frames;
    cachedAt = Date.now();
    return frames;
  };
}

export function registerEwsTemporalLoaders() {
  for (const key of ["heat_index_fc", "ecmwf_precip_type", "ecmwf_total_precip", "ecmwf_cloud_cover", "ecmwf_snowfall", "ecmwf_cyclone", "viirs_fires", "s5p_no2", "s5p_aerosol"]) window[key] = makeLoader(key);
  // ECMWF 850 hPa temperature keeps its original sidebar entry; only its frames now come from here.
  window.ecmwf_temperature_850hPa = makeLoader("ecmwf_temperature_850hPa");
  for (const key of CAMS_KEYS) window[key] = makeLoader(key);
}

// ---------------------------------------------------------------- sidebar items
// `thumbnail` is resolved to an image by map-layers.js (getImage).

export const ewsHeatItems = {
  heat_index_fc: {
    label: "Heat Index Forecast",
    thumbnail: "ews_heat_index_fc.webp",
    type: "raster",
    theme: "slider",
    title: "Peak heat index (feels-like °C, afternoon)",
    information:
      "How hot it will feel in the afternoon (11:00-17:00 PKT) for each of the next 7 days across Pakistan, from the ECMWF open forecast (temperature and humidity), using the NOAA heat index. Blue and green shades (under 27 °C) mean no heat stress; from 27 °C the colours follow the NOAA heat-stress classes: Caution 27-32 °C, Extreme caution 32-41 °C, Danger 41-54 °C, Extreme danger 54 °C and over. The date label gives the hottest value in Pakistan that day. These classes are a reference, not thresholds approved by PMD or health departments. Data: ECMWF IFS open data via Google Earth Engine (CC BY 4.0).",
  },
};

// More ECMWF IFS open-forecast layers, shown under "ECMWF Weather Forecast Parameters".
export const PTYPE_LEGEND = { colors: ["#1a9850", "#d73027", "#4575b4", "#74add1", "#fdae61", "#762a83", "#f46d43"],
  labels: ["Rain", "Freezing rain", "Snow", "Wet snow", "Rain + snow", "Ice pellets", "Freezing drizzle"] };
export const CLOUD_LEGEND = { colors: ["#a3a3a3", "#6fa8dc", "#4f6d8a", "#d9c8f2", "#b9a9c9", "#8e7cc3", "#2c3e50"],
  labels: ["Low", "Middle", "Low + middle", "High", "Low + high", "Middle + high", "All three (deep)"] };
export const SNOW_LEGEND = { colors: ["#deebf7", "#9ecae1", "#6baed6", "#3182bd", "#08519c", "#54278f", "#3f007d"], bounds: [1, 2, 5, 10, 20, 40] };
export const STORM_LEGEND = { colors: ["#fdd49e", "#fc8d59", "#d7301f", "#990000", "#4a0018"], bounds: [89, 118, 150, 180] };
export const ewsEcmwfItems = {
  ecmwf_precip_type: {
    label: "Precipitation Type",
    thumbnail: "ews_ecmwf_precip_type.webp",
    type: "raster",
    theme: "slider",
    title: "Precipitation type (where it is falling)",
    information:
      "What kind of precipitation is falling at each time, every 6 hours for the next 5 days over South & Southeast Asia, from the ECMWF IFS open forecast (0.25°): rain, snow, wet snow, rain and snow mixed, freezing rain, freezing drizzle or ice pellets. Blank where nothing falls. Useful for snow on the northern passes and roads, and for telling rain from snow in the mountains. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_total_precip: {
    label: "Total Precipitation (daily)",
    thumbnail: "ews_ecmwf_total_precip.webp",
    type: "raster",
    theme: "slider",
    title: "Total precipitation (mm/day)",
    information:
      "Total rain and snow (as water) expected each day (UTC) for the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast (0.25°). Same colour classes as the GEFS precipitation outlook, so the two models can be compared; under 0.5 mm/day is blank. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_cloud_cover: {
    label: "Cloud Types (low / middle / high)",
    thumbnail: "ews_ecmwf_cloud_cover.webp",
    type: "raster",
    theme: "slider",
    title: "Cloud layers by height",
    information:
      "Which cloud layers are expected, every 6 hours for the next 5 days over South & Southeast Asia, from the ECMWF IFS open forecast: low cloud (fog, stratus; about 0.8-1.5 km), middle cloud (about 3-5.5 km), high cloud (cirrus; about 7-10 km), and where they stack up. Dark blue-grey where all three are present marks deep cloud, usually rain or snow. Clear sky is see-through. ECMWF's own low/medium/high cloud fields are only in a compressed file format NCOP cannot read without an extra library, so the layers are worked out from the same forecast's humidity: a layer counts as cloudy where the air is close to saturation (low 90%, middle 80%, high 75% relative humidity); levels below the ground over the mountains are skipped. This shows where cloud is, not how thick or what fraction of the sky it covers. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_snowfall: {
    label: "Snowfall (daily)",
    thumbnail: "ews_ecmwf_snowfall.webp",
    type: "raster",
    theme: "slider",
    title: "Snowfall, water equivalent (mm/day)",
    information:
      "Snow expected each day (UTC) for the next 10 days, as melted water (1 mm of water is roughly 1 cm of fresh snow). ECMWF's own snowfall field is only in a compressed file format NCOP cannot read without an extra library, so it is estimated from the same ECMWF IFS forecast: each 6-hour precipitation total counts as snow where ECMWF's precipitation type is snow or wet snow, and half where it is rain mixed with snow. Under 0.5 mm is blank. Useful for passes, roads and avalanche-prone valleys in Gilgit-Baltistan, Chitral and Kashmir. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
};

export const ewsSmogItems = {
  viirs_fires: {
    label: "Active Fires (VIIRS) — last 10 days",
    thumbnail: "ews_viirs_fires.webp",
    type: "raster",
    theme: "slider",
    title: "Active fires by strength (fire radiative power, MW)",
    information:
      "Fires detected each day by the VIIRS sensor on NOAA-20 at 375 m, over Pakistan, Indian Punjab/Haryana and eastern Afghanistan. In October-December most are crop-residue burning, a main source of the Punjab smog. Each fire is drawn a few pixels wide so it stays visible when zoomed out. Colour shows strength (fire radiative power): yellow under 5 MW to dark red over 100 MW. Data: NASA LANCE / FIRMS via Google Earth Engine.",
  },
  s5p_no2: {
    label: "NO₂ from Satellite (Sentinel-5P) — last 10 days",
    thumbnail: "ews_s5p_no2.webp",
    type: "raster",
    theme: "slider",
    title: "Tropospheric NO₂ (µmol/m²)",
    information:
      "Nitrogen dioxide in the lower air, measured each day by Sentinel-5P TROPOMI (about 5 km). It comes mainly from traffic, industry, brick kilns and power plants, and helps explain smog over Lahore and other cities. Cloudy readings (over 30% cloud) are removed, so some days have gaps. This is the amount in the whole air column, not what people breathe at street level. Data: Copernicus Sentinel-5P near-real-time via Google Earth Engine.",
  },
  s5p_aerosol: {
    label: "Smoke & Dust Index (Sentinel-5P) — last 10 days",
    thumbnail: "ews_s5p_aerosol.webp",
    type: "raster",
    theme: "slider",
    title: "Absorbing aerosol index (smoke and dust)",
    information:
      "Shows smoke and dust in the air each day, from Sentinel-5P TROPOMI's absorbing aerosol index. Values over about 1 mean noticeable smoke or dust; over 2-3 a thick plume. Use it with the fires layer to see where crop-burning smoke drifts, and to spot dust storms. Data: Copernicus Sentinel-5P near-real-time via Google Earth Engine.",
  },
};

function staticItem(key, cfg) {
  return {
    label: cfg.label,
    thumbnail: `ews_${key}.webp`,
    type: "raster",
    theme: null,
    source: {
      id: `ews_${key}_source`,
      type: "raster",
      tileSize: 256,
      ...(cfg.minzoom ? { minzoom: cfg.minzoom } : {}),
      tiles: [`${API}/${key}/tile/{z}/{x}/{y}`],
    },
    layers: [{
      id: `ews_${key}_raster`,
      type: "raster",
      ...(cfg.minzoom ? { minzoom: cfg.minzoom } : {}),
      paint: { "raster-opacity": cfg.opacity ?? OPACITY, "raster-fade-duration": 0 },
    }],
    dynamicLegend: cfg.legend,
    information: cfg.information,
  };
}

export const ewsDroughtItems = {
  rain_vs_normal: staticItem("rain_vs_normal", {
    label: "Rain vs Normal — last 90 days (CHIRPS)",
    legend: {
      title: "Rain in the last 90 days, % of the 2001-2020 average",
      entries: [
        { swatch: "#8c2d04", label: "Under 25%" }, { swatch: "#d94801", label: "25-50%" },
        { swatch: "#fdae6b", label: "50-75%" }, { swatch: "#f0f0f0", label: "75-125% (near normal)" },
        { swatch: "#6baed6", label: "125-200%" }, { swatch: "#08519c", label: "Over 200%" },
      ],
    },
    information:
      "Rain over the last 90 days compared with the average for the same days in 2001-2020. Brown means drier than normal, an early sign of drought; blue means wetter. Areas that normally get under 10 mm in this period (true desert) are left blank, because percentages there mean little. CHIRPS is published about a month late, so the 90 days end around a month ago. Data: CHIRPS v3 (UCSB Climate Hazards Center) via Google Earth Engine.",
  }),
  vegetation_cond: staticItem("vegetation_cond", {
    label: "Vegetation Condition — drought stress (MODIS)",
    legend: {
      title: "Vegetation condition index (VCI)",
      entries: [
        { swatch: "#67000d", label: "Extreme stress (under 0.1)" }, { swatch: "#cb181d", label: "Severe (0.1-0.2)" },
        { swatch: "#fb6a4a", label: "Moderate (0.2-0.35)" }, { swatch: "#fcbba1", label: "Mild (0.35-0.5)" },
        { swatch: "transparent", label: "Blank: normal or better, or no crops/vegetation" },
      ],
    },
    information:
      "How green crops and vegetation are now, compared with the worst and best seen for the same 16 days in 2001-2020 (vegetation condition index). Red areas are greener than only a small share of past years: a sign of drought or crop stress. Bare desert and mountains are left blank. Updated every 16 days. Data: NASA MODIS Terra NDVI 1 km (MOD13A2) via Google Earth Engine.",
  }),
  smap_rootzone: staticItem("smap_rootzone", {
    label: "Soil Wetness — root zone, latest (SMAP)",
    opacity: 0.75,
    legend: {
      title: "Root-zone soil wetness (0 = dry, 1 = saturated)",
      entries: [
        { swatch: "#8c510a", label: "Very dry (0.1)" }, { swatch: "#dfc27d", label: "Dry (0.3)" },
        { swatch: "#f6e8c3", label: "Moderate (0.45)" }, { swatch: "#80cdc1", label: "Wet (0.6)" },
        { swatch: "#01665e", label: "Very wet (0.9)" },
      ],
    },
    information:
      "How wet the soil is down to about 1 m, for the latest day (NASA SMAP Level-4, about 9 km). Dry soil signals drought and crop stress. Wet soil means the same rain is more likely to cause floods and landslides, so check it alongside rain forecasts in the monsoon. Data: NASA SMAP L4 v8 via Google Earth Engine.",
  }),
};

export const ewsExposureItems = {
  open_buildings: staticItem("open_buildings", {
    label: "Building Footprints (Google Open Buildings)",
    minzoom: 12,
    opacity: 0.9,
    legend: { title: "Buildings (shown from zoom 12)", entries: [{ swatch: "#f59e0b", label: "Building footprint (confidence 0.75+)", shape: "square" }] },
    information:
      "Outlines of buildings detected from satellite images by Google (Open Buildings v3), covering rural Pakistan much better than OpenStreetMap. Use it to see which homes and villages lie in a flood plain, a landslide area or near a fire. Shown only when zoomed in to town level (zoom 12 and closer), to keep the map fast. Data: Google Open Buildings v3 (CC BY 4.0) via Google Earth Engine.",
  }),
};
