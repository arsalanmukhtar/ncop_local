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
const SHORT_SOURCE = { heat_index_fc: "ECMWF IFS", ecmwf_temperature_850hPa: "ECMWF IFS", ecmwf_precip_type: "ECMWF IFS", ecmwf_total_precip: "ECMWF IFS", ecmwf_cloud_cover: "ECMWF IFS", ecmwf_snowfall: "ECMWF IFS", ecmwf_cyclone: "ECMWF IFS", ecmwf_accum_precip: "ECMWF IFS", ecmwf_cape: "ECMWF IFS", ecmwf_runoff: "ECMWF IFS", ecmwf_soil_moisture: "ECMWF IFS", ecmwf_min_temp: "ECMWF IFS", ecmwf_temp_2m: "ECMWF IFS", viirs_fires: "NOAA-20 VIIRS", s5p_no2: "Sentinel-5P", s5p_aerosol: "Sentinel-5P" };
// CAMS air-quality layers (backend ews_layers.CAMS): original sidebar entries, frames from here.
export const CAMS_KEYS = ["particulate_matter_25", "particulate_matter_10", "nitrogen_dioxide_850hPa", "ozone", "sulphur_dioxide_850hPa", "carbon_monoxide", "dust", "methane_at_300hPa", "sulphate_aod_550", "biomass_burning_aod_550", "hcho_surface", "sea_salt_aod_550", "uv_index_daily_max"];
for (const k of CAMS_KEYS) SHORT_SOURCE[k] = "CAMS";
// Forecasts open on their first frame; observations on the most recent full day.
const FORECASTS = new Set(["heat_index_fc", "ecmwf_temperature_850hPa", "ecmwf_precip_type", "ecmwf_total_precip", "ecmwf_cloud_cover", "ecmwf_snowfall", "ecmwf_cyclone",
  "ecmwf_accum_precip", "ecmwf_cape", "ecmwf_runoff", "ecmwf_soil_moisture", "ecmwf_min_temp", "ecmwf_temp_2m", ...CAMS_KEYS]);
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
  for (const key of ["heat_index_fc", "ecmwf_precip_type", "ecmwf_total_precip", "ecmwf_cloud_cover", "ecmwf_snowfall", "ecmwf_cyclone",
    "ecmwf_accum_precip", "ecmwf_cape", "ecmwf_runoff", "ecmwf_soil_moisture", "ecmwf_min_temp", "ecmwf_temp_2m",
    "viirs_fires", "s5p_no2", "s5p_aerosol"]) window[key] = makeLoader(key);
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
// Five further ECMWF IFS parameters (ews_layers.py). Bounds here are the boundaries BETWEEN
// colours, so each list is one shorter than its colours — the same shape as the legends above.
export const ACC_LEGEND = { colors: ["#e0f3db", "#ccebc5", "#a8ddb5", "#7bccc4", "#4eb3d3", "#2b8cbe", "#0868ac", "#084081", "#6a51a3", "#9e3ab5", "#d13c9a", "#e7298a", "#67000d"],
  bounds: [5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 400, 500] };
export const CAPE_LEGEND = { colors: ["#ffeda0", "#feb24c", "#f03b20", "#7a0177"], bounds: [1000, 2500, 4000] };
export const RUNOFF_LEGEND = { colors: ["#f7fcf0", "#bae4bc", "#7bccc4", "#43a2ca", "#0868ac", "#084081"], bounds: [5, 10, 25, 50, 100] };
export const SOIL_LEGEND = { colors: ["#8c510a", "#d8b365", "#f6e8c3", "#80cdc1", "#01665e"], bounds: [0.15, 0.25, 0.35, 0.45] };
export const COLD_LEGEND = { colors: ["#c6dbef", "#6baed6", "#3182bd", "#08519c", "#54278f"], bounds: [0, -5, -10, -15] };
export const TEMP_LEGEND = { colors: ["#3b0f70", "#54278f", "#3182bd", "#6baed6", "#c6dbef", "#ffffcc", "#fee391", "#fec44f", "#fe9929", "#ec7014", "#cc4c02", "#8c2d04", "#4d1500"],
  bounds: [-15, -10, -5, 0, 5, 10, 15, 20, 25, 30, 35, 40] };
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
  ecmwf_accum_precip: {
    label: "Accumulated Precipitation (total so far)",
    thumbnail: "ews_ecmwf_accum_precip.webp",
    type: "raster",
    theme: "slider",
    title: "Precipitation accumulated since the forecast run (mm)",
    information:
      "The running total of rain and snow (as water) from the start of the forecast up to the end of each day, for the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast (0.25°). Where the daily layer answers \"how much on Tuesday\", this answers \"how much altogether by Tuesday\" — the number that matters for soaked ground, filling reservoirs and river response, because it is the whole event and not one day of it. Classes run from 1 mm to over 500 mm. Each frame is the model's own accumulation, so no rounding builds up across days. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_cape: {
    label: "Thunderstorm Fuel (CAPE)",
    thumbnail: "ews_ecmwf_cape.webp",
    type: "raster",
    theme: "slider",
    title: "Most-unstable CAPE (J/kg)",
    information:
      "How much energy is available to a developing thunderstorm, every 6 hours for the next 5 days over South & Southeast Asia, from the ECMWF IFS open forecast. CAPE is the fuel, NOT a forecast of a storm: a storm also needs something to set it off, and needs wind shear to organise and last. High CAPE with no rain forecast usually means nothing happens; high CAPE WITH rain forecast is the combination to watch, and that is how the Decision Board uses it. Classes follow the severe-storm literature: marginal 300–1,000, moderate 1,000–2,500, strong 2,500–4,000, extreme over 4,000 J/kg (Rasmussen & Blanchard 1998; Craven & Brooks 2004). Below 300 J/kg is blank. Shown every 6 hours rather than as a daily figure because instability peaks in the afternoon and collapses overnight. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_runoff: {
    label: "Surface Runoff (daily)",
    thumbnail: "ews_ecmwf_runoff.webp",
    type: "raster",
    theme: "slider",
    title: "Surface runoff (mm/day)",
    information:
      "Water the ground cannot absorb, each day (UTC) for the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast. This is the part of the rain and snowmelt that runs off the surface and reaches streams, drains and low ground — so it separates rain that soaks away from rain that becomes a flood. It comes from the forecast model's land-surface scheme (H-TESSEL, Balsamo et al. 2009); it is water arriving, NOT a river-flow forecast. Routed river flow is a different question, and NCOP answers it with GloFAS and the Flood Forecasting Division's barrage readings in the Flood Watch. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_soil_moisture: {
    label: "Soil Wetness (top 7 cm, forecast)",
    thumbnail: "ews_ecmwf_soil_moisture.webp",
    type: "raster",
    theme: "slider",
    title: "Volumetric soil moisture, 0–7 cm (m³/m³)",
    information:
      "How wet the top 7 cm of soil is forecast to be at midday UTC on each of the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast. It matters twice over: wet ground turns the next rainfall into runoff instead of absorbing it, and a slope that is already saturated fails under rain it would otherwise shrug off (Brocca et al. 2010; Bogaard & Greco 2016). Brown is dry, blue-green is wet. This is the forecast of the coming days; NCOP's \"Soil Wetness (root zone)\" layer from NASA SMAP is the deeper, measured present, and the two answer different questions. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_temp_2m: {
    label: "Air Temperature (daily average)",
    thumbnail: "ews_ecmwf_temp_2m.webp",
    type: "raster",
    theme: "slider",
    title: "Average 2 m air temperature over the day (°C)",
    information:
      "The average air temperature 2 m above the ground over each day (UTC) for the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast. This is the field the Decision Board reads for two things: its Cold levels, and how much lying snow is above the freezing level. It is a real surface field everywhere, which the 850 hPa layer is not — over the Karakoram the 850 hPa level lies below the ground, and on 3 December 2026 it read +8.8 °C over Hunza while this layer read −14.4 °C. The daily average (rather than the afternoon peak) is used because that is what the degree-day method for snowmelt takes (Braithwaite 1995; Hock 2003). Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
  },
  ecmwf_min_temp: {
    label: "Frost & Cold (daily minimum)",
    thumbnail: "ews_ecmwf_min_temp.webp",
    type: "raster",
    theme: "slider",
    title: "Lowest 2 m temperature of the day (°C)",
    information:
      "The coldest the air is forecast to get each day (UTC) for the next 10 days over South & Southeast Asia, from the ECMWF IFS open forecast. NCOP already forecasts the hot side with the Heat Index; this is the cold side, which in Pakistan damages standing crops and kills people without heating. Shown from +4 °C downwards, because sheltered ground and hollows can already be at freezing while a thermometer in a screen reads +4 °C (Snyder & de Melo-Abreu, FAO 2005). Above +4 °C is blank. This is the free air temperature, not a frost forecast for a particular field: local shelter, slope and ground cover change it by several degrees. Data: ECMWF IFS open data (CC BY 4.0) via Google Earth Engine.",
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

// Pakistan's coast (ews_layers.build_coastal_*). Three questions the Decision Board's
// rough-seas and seawater-intrusion chips cannot answer on their own: where the sea is
// warm enough to fuel a cyclone, how low the coast lies, and what natural defence is
// left in front of it. The wave forecast itself is a point product, not a raster, so it
// stays in the board rather than appearing here.
export const ewsCoastalItems = {
  coastal_sst: staticItem("coastal_sst", {
    label: "Sea Temperature — cyclone fuel (Arabian Sea)",
    opacity: 0.8,
    legend: {
      title: "Sea-surface temperature (°C)",
      entries: [
        { swatch: "#2c7bb6", label: "20-22 °C" },
        { swatch: "#74add1", label: "22-24" },
        { swatch: "#c7e3f0", label: "24-26.5 — too cool to form a cyclone" },
        { swatch: "#fee090", label: "26.5-28 — warm enough to fuel one" },
        { swatch: "#fdae61", label: "28-29" },
        { swatch: "#e8513f", label: "29-30" },
        { swatch: "#a50026", label: "30 °C and above" },
      ],
      note: "26.5 °C is the empirical threshold below which tropical cyclones do not form. Warm water is fuel, not a forecast.",
    },
    information:
      "How warm the sea is across the Arabian Sea, updated daily. The important line is 26.5 °C: below it a tropical cyclone cannot form, above it the sea can feed one. Warm water on its own is not a warning — a storm also needs light winds high up, moist air in the middle of the atmosphere and a spin to start from — so read this as fuel on the ground, not a forecast. The water off Pakistan is above 26.5 °C for most of the year (26.9 °C on 6 December 2026), which is why NCOP does not put a hazard level on sea temperature. For where a storm's winds are actually expected, use the Cyclone & Storm Winds layer, and for the sea off the coast read the rough-seas rows on the Decision Board. About 3 days behind real time. Data: NOAA Optimum Interpolation SST v2.1 (0.25°) via Google Earth Engine.",
  }),
  coastal_lowland: staticItem("coastal_lowland", {
    label: "Coast Near Sea Level — within 10 m",
    opacity: 0.8,
    legend: {
      title: "Ground height above sea level",
      entries: [
        { swatch: "#67000d", label: "Under 1 m" },
        { swatch: "#cb181d", label: "1-2 m" },
        { swatch: "#fb6a4a", label: "2-5 m" },
        { swatch: "#fcbba1", label: "5-10 m" },
      ],
      note: "Ground height only. Not a flood map and not a forecast.",
    },
    information:
      "How low Pakistan's coast lies. Darker red is closer to sea level and so easier for a storm surge, a high tide or a rising sea to reach. About 62% of the Indus delta sits within 5 m of sea level and about half of it within 2 m. The Makran coast west of Karachi rises steeply and so barely shows. Rivers, creeks and the sea itself are left blank. This is fixed ground height, NOT a flood forecast: it tells you which land is low, not which land will be wet. Sea level at Karachi has been rising about 1-2 mm a year over the long record and about 3.6 mm a year by satellite, with the ground itself sinking by a similar amount, so low land is slowly becoming lower. Data: FABDEM terrain model 30 m (Hawker et al. 2022, built from Copernicus DEM with buildings and trees removed), permanent water removed using the JRC Global Surface Water record, via Google Earth Engine.",
  }),
  coastal_mangroves: staticItem("coastal_mangroves", {
    label: "Mangroves — coastal defence (year 2000)",
    opacity: 0.85,
    legend: {
      title: "Mangrove forest",
      entries: [{ swatch: "#00703c", shape: "square", label: "Mangrove forest (mapped in 2000)" }],
      note: "A year-2000 baseline, not current extent.",
    },
    information:
      "Where mangrove forest grew along Pakistan's coast, as mapped for the year 2000 — about 506 km² of it in the Indus delta, the largest arid-climate mangrove system in the world. Mangroves matter for safety, not just for nature: they take the force out of a storm surge, hold the shoreline together against erosion and shelter the fish nursery that delta fishing depends on. Where they have been cleared, the coast and the villages behind it are more exposed, and salt moves inland more easily. Read this alongside the Coast Near Sea Level layer: low land with mangroves in front of it is better protected than low land without. This is a year-2000 baseline and NOT current extent — a newer survey is not available in NCOP's Earth Engine catalogue, so treat it as where mangroves were, and expect losses since. Data: Global mangrove forests 30 m (Giri et al. 2011) via Google Earth Engine.",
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
