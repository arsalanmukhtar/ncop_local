// ecmwf-plain.js
// Plain-English wording for the ECMWF IFS district reports — shared by the
// Weather Report panel (district-hazard-report.js) and the exported report
// (ecmwf-report-export.js) so both always say the same thing.
//
// Rules: short sentences, everyday words, a unit on every number. Level
// thresholds come from the server (district_reports.py); only the words are
// here. Advice follows standard public-safety guidance (NDMA / PDMA, PMD,
// NHA / Motorway Police, WHO heat-health, US NWS / FHWA road-weather).

export const PLAIN = {
  ecmwf_snowfall: {
    title: "Snow forecast",
    what: "How much new snow falls in a day. 1 cm of new snow is about 1 mm of water when it melts.",
    unitLong: "cm of new snow",
    val: (v) => cm(v),
    levels: ["Little or no snow", "Light snow", "Moderate snow", "Heavy snow", "Very heavy snow"],
    roadLevels: ["Road clear", "Slippery", "Slow — chains or 4x4 needed", "Likely closed on high stretches", "Blocked by snow"],
    roadMeaning: [
      "",
      "A thin layer of snow. Cars slide more easily; traffic moves slower.",
      "Snow builds up on the road. Ordinary cars need tyre chains or four-wheel drive; long delays.",
      "Deep snow on passes and roads above about 2,000 m. These stretches are usually closed until machines clear them.",
      "Snow buries the road. Nothing can pass until it is cleared, which can take one to several days.",
    ],
    advice: {
      "People and travellers": [
        "Do not cross the high passes (Babusar, Lowari, Shandur, Khunjerab, Burzil) on the days marked below unless you really must.",
        "If you must travel: go in daylight, carry tyre chains, warm clothes, blankets, food, water, a full fuel tank and a charged phone. Tell someone your route.",
        "Never stop or park under steep snowy slopes or at the bottom of gullies — that is where snow slides (avalanches) come down.",
        "If snow traps your car: stay with it, run the engine only for 10 minutes each hour and keep the exhaust pipe clear of snow. A blocked exhaust fills the car with deadly gas (carbon monoxide).",
        "At home, never sleep with a gas heater or coal fire burning in a closed room — the same gas kills.",
      ],
      "Road teams (NHA, FWO, C&W)": [
        "Move snow-clearing machines and crews to the stretches listed below before the snow starts.",
        "Spread salt or grit on bridges, bends and slopes; they freeze first.",
        "Stop traffic early at the check posts below the passes instead of letting vehicles get stuck on top.",
        "Keep snow-slide (avalanche) stretches closed until a team has checked them after the snow stops.",
      ],
      "District offices (DDMA / PDMA, Rescue 1122)": [
        "Stock food, fuel, medicines and animal fodder for one to two weeks in valleys that may be cut off.",
        "Warn families living under steep slopes or in snow-slide paths; move them if heavy snow goes on for days.",
        "Keep electricity and phone repair teams ready: heavy, wet snow brings down trees and power lines.",
        "Keep rescue teams and vehicles near the passes.",
      ],
      "Schools and health centres": [
        "Close schools in places marked \"Heavy\" or \"Very heavy\" snow; check heaters and chimneys.",
        "Health centres in these areas: stock medicines and fuel for generators.",
      ],
      "Farmers and herders": ["Bring animals inside, store fodder, and clear snow from roofs of animal sheds before it gets too heavy."],
    },
  },
  ecmwf_total_precip: {
    title: "Rain forecast",
    what: "How much rain (and melted snow) falls in a day, in millimetres. 25 mm in a day is heavy rain.",
    unitLong: "mm of rain",
    val: (v) => mm(v),
    levels: ["Little or no rain", "Moderate rain", "Heavy rain", "Very heavy rain", "Extremely heavy rain"],
    roadLevels: ["Normal", "Wet — drive slower", "Water on the road in places", "Floods and landslides likely on steep stretches", "Many roads cut"],
    roadMeaning: [
      "",
      "Wet roads; cars take longer to stop.",
      "Water collects in dips, underpasses and where streams cross the road.",
      "Flash floods in streams and nullahs; stones and mud can fall on mountain roads.",
      "Very heavy rain: floods and landslides can cut many roads at once.",
    ],
    advice: {
      "People and travellers": [
        "Avoid mountain roads during heavy rain and for one day after it — most landslides happen then.",
        "Never drive or walk through moving water: 30 cm of fast water can carry away a car.",
        "Watch for small stones rolling onto the road; a bigger slide often follows. Turn back.",
        "Stay away from river banks and stream beds — water can rise within minutes.",
      ],
      "Road teams (NHA, FWO, C&W)": [
        "Keep excavators and crews at known slide spots on the roads listed below.",
        "Clear drains and culverts before the rain.",
        "Close stretches marked \"high landslide danger\" while it rains.",
      ],
      "District offices (DDMA / PDMA, Rescue 1122)": [
        "Move families living at the foot of steep slopes or on river banks where the danger is high.",
        "Keep pumps ready for flooded streets and underpasses in towns.",
      ],
      "Schools and health centres": ["Close schools where children must cross streams or travel on mountain roads in very heavy rain."],
      "Farmers and herders": ["Move animals and stored grain to higher ground near streams."],
    },
  },
  ecmwf_precip_type: {
    title: "What will fall — rain, snow or ice",
    what: "What is falling from the sky every 6 hours: rain, snow, slush, or freezing rain that turns to ice on the ground.",
    unitLong: "",
    levels: ["Nothing falling", "Rain", "Slush (rain and snow mixed, or wet snow)", "Snow or ice pellets", "Freezing rain (turns to ice)"],
    roadLevels: ["Dry", "Wet", "Slushy", "Snow on the road", "Ice on the road — very slippery"],
    roadMeaning: [
      "",
      "Wet road; cars take longer to stop.",
      "Slushy road; it freezes into ice at night.",
      "Snow on the road; chains or four-wheel drive needed on slopes.",
      "A thin, clear layer of ice you cannot see (\"black ice\"). The most dangerous road surface.",
    ],
    advice: {
      "People and travellers": [
        "Where freezing rain is shown: do not drive if you can avoid it. If you must, drive very slowly and never brake hard.",
        "Bridges and shaded bends freeze first.",
      ],
      "Road teams (NHA, FWO, C&W)": ["Spread salt or grit before freezing rain or snow arrives; close steep icy stretches."],
      "District offices (DDMA / PDMA, Rescue 1122)": ["Warn of power cuts: ice and wet snow make lines and branches heavy."],
    },
  },
  heat_index_fc: {
    title: "Heat forecast",
    what: "How hot it will feel in the afternoon (temperature and humidity together), in °C.",
    unitLong: "°C (feels like)",
    val: (v) => deg(v),
    levels: ["Comfortable", "Warm — take care", "Hot — take extra care", "Dangerous heat", "Extremely dangerous heat"],
    advice: {
      "People": [
        "Drink water often, even if you are not thirsty. Stay out of the sun from 11 am to 4 pm.",
        "Never leave a child or an animal in a parked car.",
        "Check on old people, babies and sick people twice a day.",
      ],
      "District offices and employers": [
        "Open cooling centres and water points; move outdoor work to the early morning.",
        "Hospitals: prepare for heat stroke (cold water, ice, oral rehydration salts).",
      ],
    },
  },
  ecmwf_cyclone: {
    title: "Strong wind forecast",
    what: "The strongest wind gust of the day, in km/h. Over 89 km/h can break trees and damage roofs.",
    unitLong: "km/h",
    val: (v) => `${Math.round(v)} km/h`,
    levels: ["Breezy or calm", "Strong gale", "Storm winds", "Cyclone-strength winds", "Extreme winds"],
    advice: {
      "People": [
        "Stay indoors in strong winds. Keep away from trees, signboards, electricity poles and weak walls.",
        "Fishermen and boats: stay in port when storm winds are forecast at sea.",
      ],
      "District offices": ["Tie down or remove loose signboards and roofing; keep electricity repair teams ready."],
    },
  },
  ecmwf_cloud_cover: {
    title: "Cloud forecast",
    what: "Which cloud layers are in the sky every 6 hours: low cloud (also fog), middle cloud, high cloud, or deep cloud with all three — the kind that brings rain or snow.",
    unitLong: "",
    levels: ["Clear", "Some cloud", "Deep rain or snow cloud"],
    advice: {
      "People and travellers": ["Low cloud in the plains in winter often means fog: drive slowly with low-beam lights; motorways may close in thick fog."],
    },
  },
  ecmwf_temperature_850hPa: {
    title: "Upper-air temperature",
    what: "The air temperature about 1.5 km above sea level, in °C. Forecasters use it to see warm and cold air coming in, without the daytime heating of the ground.",
    unitLong: "°C",
    val: (v) => deg(v),
    levels: [],
    advice: {
      "Forecasters": ["A rise of several °C over a few days warns of a coming heatwave; a sharp fall warns of a cold wave or a western weather system."],
    },
  },
};

export const ADVISORY_WORDS = ["", "possible", "high"];

export function cm(v) {
  if (v == null || !Number.isFinite(v)) return "–";
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} cm`;
}
export function mm(v) {
  if (v == null || !Number.isFinite(v)) return "–";
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} mm`;
}
export function deg(v) {
  if (v == null || !Number.isFinite(v)) return "–";
  return `${v.toFixed(0)} °C`;
}
export function km(v) {
  return `${Math.round(v || 0).toLocaleString("en-GB")} km`;
}
export function metres(v) {
  return v == null ? "–" : `${Math.round(v).toLocaleString("en-GB")} m`;
}
export function count(n, one, many) {
  const k = Math.round(n || 0);
  return `${k.toLocaleString("en-GB")} ${k === 1 ? one : many}`;
}
export function people(n) {
  const k = Math.round(n || 0);
  if (!k) return "no people";
  if (k >= 1e6) return `${(k / 1e6).toFixed(k >= 1e7 ? 0 : 1)} million people`;
  if (k >= 1e3) return `about ${(Math.round(k / 1e3) * 1000).toLocaleString("en-GB")} people`;
  return `${k} people`;
}

/** Value with its unit, for any ECMWF layer. */
export function valueText(key, v, spec) {
  const p = PLAIN[key];
  if (p?.val) return p.val(v);
  if (v == null || !Number.isFinite(v)) return "–";
  return `${v.toFixed(1)}${spec?.unit ? ` ${spec.unit}` : ""}`;
}

/** Plain level name. */
export function levelName(key, k, spec) {
  return PLAIN[key]?.levels?.[k] || spec?.labels?.[k] || "";
}

/** The range of a level in plain words with its unit, e.g. "5–10 cm". */
export function levelRange(key, k, spec) {
  const b = spec?.bounds;
  if (!b) return "";
  const u = key === "ecmwf_snowfall" ? "cm" : key === "ecmwf_total_precip" ? "mm" : spec.unit || "";
  if (key === "ecmwf_precip_type" || key === "ecmwf_cloud_cover") return "";
  if (k === 0) return `under ${b[0]} ${u}`.trim();
  if (k >= b.length) return `${b[b.length - 1]} ${u} or more`.trim();
  return `${b[k - 1]}–${b[k]} ${u}`.trim();
}

export function roadLevelName(key, k, rs) {
  return PLAIN[key]?.roadLevels?.[k] || rs?.labels?.[k] || "";
}
