// road-layers.js
// Road network layers for the sidebar's Infrastructure section.
//
//   gcop_motorways / gcop_highways — GCOP's national motorway (M-) and highway
//     (N-) tables, served exactly as GCOP does: GeoServer
//     infrastructure_global:* on 172.18.7.21 -> GeoWebCache TMS -> Mapbox
//     Vector Tiles (scheme "tms", EPSG:900913). Never touches Django.
//   osm_roads — the full, current road network from OpenStreetMap through
//     OpenFreeMap's free vector tiles (OpenMapTiles schema, rebuilt weekly, no
//     key, CORS open, cached for years by the browser). The TileJSON URL
//     always points at the newest weekly build. Carries each road's class,
//     surface (paved / unpaved — the only road-condition field OSM keeps
//     consistently) and bridges, which matter in floods.
//
// Data colours here are map data and are never themed.

// Exact layer extents from GeoServer 172.18.7.21 WMS capabilities: Mapbox only asks
// GeoWebCache for tiles inside them (tiles outside answer 400/404).
const BOUNDS = {
  highways: [61.4056, 24.0655, 75.6817, 36.9403],
  motorways: [66.9106, 24.8708, 74.2622, 34.1264],
};
const GWC = "http://172.18.7.21:8080/geoserver/gwc/service/tms/1.0.0";

// One palette for every road layer (GCOP and OpenStreetMap), so a road class has the same
// colour whichever layer draws it. Hue steps from the most to the least important class.
export const ROAD_COLORS = {
  motorway: "#15803d",   // green — Pakistan motorway signs are green
  trunk: "#dc2626",      // red — national highways (N-), GCOP's highway colour
  primary: "#f97316",    // orange
  secondary: "#f59e0b",  // amber
  tertiary: "#eab308",   // yellow
  minor: "#94a3b8",      // grey (zoom 13+)
  track: "#a16207",      // brown (zoom 14)
};
const MOTORWAY = ROAD_COLORS.motorway;
const HIGHWAY = ROAD_COLORS.trunk;

function gcopRoad(key, layerName, color, widths, labelProp, minLabelZoom, information, legendLabel) {
  const src = `${key}-source`;
  return {
    label: key === "gcop_motorways" ? "Motorways (NHA, GCOP)" : "National Highways (NHA, GCOP)",
    theme: null,
    geometry: "line",
    source: {
      id: src,
      type: "vector",
      scheme: "tms",
      bounds: BOUNDS[layerName],
      tiles: [`${GWC}/infrastructure_global:${layerName}@EPSG:900913@pbf/{z}/{x}/{y}.pbf`],
      maxzoom: 14,               // GeoWebCache tiles exist deeper, but z14 geometry is already exact; Mapbox overzooms
    },
    layers: [
      {
        id: `${key}-casing`, type: "line", source: src, "source-layer": layerName,
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": "#ffffff", "line-opacity": 0.55,
          "line-width": ["interpolate", ["linear"], ["zoom"], 4, widths[0] + 1.2, 8, widths[1] + 2, 12, widths[2] + 2.5],
        },
      },
      {
        id: `${key}-line`, type: "line", source: src, "source-layer": layerName,
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": color,
          "line-width": ["interpolate", ["linear"], ["zoom"], 4, widths[0], 8, widths[1], 12, widths[2]],
        },
      },
      {
        id: `${key}-label`, type: "symbol", source: src, "source-layer": layerName, minzoom: minLabelZoom,
        layout: {
          "text-field": ["coalesce", ["get", labelProp], ""],
          "text-font": ["Open Sans Bold", "Arial Unicode MS Bold"],
          "text-size": 11,
          "symbol-placement": "line",
          "symbol-spacing": 420,
        },
        paint: { "text-color": color, "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
      },
    ],
    popup: true,
    information,
    dynamicLegend: { title: legendLabel, entries: [{ swatch: color, shape: "line", label: legendLabel }] },
  };
}

// ------------------------------------------------------------- OSM network
const OSM_CLASSES = ["motorway", "trunk", "primary", "secondary", "tertiary", "minor", "track"];
const OSM_COLORS = ROAD_COLORS;
const BRIDGE = "#0f172a";
const CASING = "#ffffff";
const isClass = ["match", ["get", "class"], OSM_CLASSES, true, false];
const colorByClass = ["match", ["get", "class"], ...Object.entries(OSM_COLORS).flat(), "#64748b"];
const byClass = (mw, tr, pr, se, te, mi, tk) => ["match", ["get", "class"], "motorway", mw, "trunk", tr, "primary", pr, "secondary", se, "tertiary", te, "minor", mi, tk];
// Line width by zoom and class; `extra` widens every stop (bridge outline). Mapbox only allows
// ["zoom"] as the input of a top-level interpolate, so the outline is its own interpolate.
const WIDTHS = [[5, [1.3, 1.1, 0.8, 0.5, 0.4, 0.3, 0.3]], [9, [2.6, 2.2, 1.8, 1.3, 1.0, 0.7, 0.6]],
  [13, [5, 4.4, 3.8, 3, 2.4, 1.6, 1.2]], [16, [10, 9, 8, 6.5, 5, 3.5, 2.5]]];
const widthExpr = (extra = 0) => ["interpolate", ["exponential", 1.5], ["zoom"],
  ...WIDTHS.flatMap(([z, w]) => [z, byClass(...w.map((x) => x + extra))])];
const roadWidth = widthExpr();
const unpaved = ["==", ["get", "surface"], "unpaved"];
const isMajor = ["match", ["get", "class"], ["motorway", "trunk", "primary"], true, false];
// Draw order inside a layer: motorways on top of everything else where roads cross.
const rank = byClass(7, 6, 5, 4, 3, 2, 1);

export const roadToggleItems = {
  gcop_motorways: gcopRoad("gcop_motorways", "motorways", MOTORWAY, [1.6, 3, 5], "name", 6,
    "Pakistan's motorways (M-1 to M-11 and their sections) from GCOP's national road table (NHA network), drawn as GCOP draws them: GeoServer layer infrastructure_global:motorways on 172.18.7.21, served as cached vector tiles. Click a motorway for its number, route and length. The table is a one-time load of unknown date, so newly opened sections may be missing; the OpenStreetMap road network layer below is current.",
    "Motorway (M-)"),
  gcop_highways: gcopRoad("gcop_highways", "highways", HIGHWAY, [0.9, 1.8, 3.5], "route", 6,
    "Pakistan's national highways (N-5, N-25, N-35, N-55 and the rest) from GCOP's national road table (NHA network): GeoServer layer infrastructure_global:highways on 172.18.7.21, served as cached vector tiles. Click a highway for its number and route. The table is a one-time load of unknown date; for the current full network use the OpenStreetMap road network layer.",
    "National highway (N-)"),
  osm_roads: {
    label: "Road Network & Surface (OpenStreetMap, weekly)",
    theme: null,
    geometry: "line",
    source: {
      id: "osm_roads-source",
      type: "vector",
      url: "https://tiles.openfreemap.org/planet",   // TileJSON -> newest weekly build
      attribution: '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> © <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">OpenMapTiles</a> Data © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
    },
    layers: [
      // Light casing under motorways, trunks and primaries keeps the class colours apart from the
      // basemap and from each other (bridges get the dark outline below instead).
      {
        id: "osm_roads-casing", type: "line", source: "osm_roads-source", "source-layer": "transportation", minzoom: 5,
        filter: ["all", isMajor, ["!=", ["get", "brunnel"], "bridge"]],
        layout: { "line-join": "round", "line-cap": "round", "line-sort-key": rank },
        paint: { "line-color": CASING, "line-opacity": 0.6, "line-width": widthExpr(1.6) },
      },
      // Bridges, wider and dark, so the road drawn on top shows an outline.
      {
        id: "osm_roads-bridge", type: "line", source: "osm_roads-source", "source-layer": "transportation", minzoom: 5,
        filter: ["all", isClass, ["==", ["get", "brunnel"], "bridge"]],
        layout: { "line-join": "round", "line-cap": "butt" },
        paint: { "line-color": BRIDGE, "line-width": widthExpr(2.5) },
      },
      {
        id: "osm_roads-paved", type: "line", source: "osm_roads-source", "source-layer": "transportation", minzoom: 5,
        filter: ["all", isClass, ["!", unpaved]],
        layout: { "line-join": "round", "line-cap": "round", "line-sort-key": rank },
        paint: {
          "line-color": colorByClass,
          "line-width": roadWidth,
          // The tiles carry surface only from zoom 12 (roads are merged below it). From there:
          // recorded as paved = full strength, surface not recorded = lighter.
          "line-opacity": ["step", ["zoom"], 1, 12, ["case", ["==", ["get", "surface"], "paved"], 1, 0.62]],
        },
      },
      {
        id: "osm_roads-unpaved", type: "line", source: "osm_roads-source", "source-layer": "transportation", minzoom: 5,
        filter: ["all", isClass, unpaved],
        // Unpaved keeps its class colour (class stays readable) and is drawn dashed.
        layout: { "line-join": "round", "line-cap": "butt", "line-sort-key": rank },
        paint: { "line-color": colorByClass, "line-width": roadWidth, "line-dasharray": [2, 1.4] },
      },
      {
        id: "osm_roads-label", type: "symbol", source: "osm_roads-source", "source-layer": "transportation_name", minzoom: 7,
        filter: ["match", ["get", "class"], ["motorway", "trunk", "primary"], true, false],
        layout: {
          "text-field": ["coalesce", ["get", "ref"], ["get", "name:en"], ["get", "name_en"], ["get", "name"], ""],
          "text-font": ["Open Sans Bold", "Arial Unicode MS Bold"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 7, 10, 12, 12],
          "symbol-placement": "line",
          "symbol-spacing": 380,
        },
        paint: { "text-color": ["match", ["get", "class"], "motorway", MOTORWAY, "trunk", HIGHWAY, "#9a3412"], "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
      },
    ],
    popup: true,
    information:
      "Pakistan's whole road network as mapped in OpenStreetMap, from OpenFreeMap's free vector tiles (rebuilt every week, so new roads and repairs mapped in OSM appear within days). Colour shows the road class, the same colours as the GCOP motorway and highway layers: green motorway, red trunk (national highway), then orange primary, amber secondary, yellow tertiary, grey minor and brown track; minor roads and tracks appear as you zoom in, and motorways are drawn above smaller roads where they cross. Road condition (from zoom 12, about city scale, where the tiles keep it): OSM's surface tag — solid = paved, dashed (in the road's own colour) = unpaved (earth, gravel, sand), lighter = surface not recorded. Roads on bridges have a dark outline: bridges are where floods most often cut a route. Click a road for its class, surface, bridge, one-way and toll details. Data © OpenStreetMap contributors (ODbL), tiles © OpenMapTiles / OpenFreeMap.",
    dynamicLegend: {
      title: "Road network (OpenStreetMap)",
      entries: [
        { swatch: OSM_COLORS.motorway, shape: "line", label: "Motorway (M-)" },
        { swatch: OSM_COLORS.trunk, shape: "line", label: "Trunk / national highway (N-)" },
        { swatch: OSM_COLORS.primary, shape: "line", label: "Primary" },
        { swatch: OSM_COLORS.secondary, shape: "line", label: "Secondary" },
        { swatch: OSM_COLORS.tertiary, shape: "line", label: "Tertiary" },
        { swatch: OSM_COLORS.minor, shape: "line", label: "Minor (zoom 13+)" },
        { swatch: OSM_COLORS.track, shape: "line", label: "Track (zoom 14)" },
        { swatch: "#6b7280", shape: "line", label: "Dashed = unpaved surface (any class)" },
        { swatch: BRIDGE, shape: "line", label: "Bridge (dark outline)" },
      ],
      note: "Surface (condition) shows from zoom 12: faded line = surface not recorded in OSM. OSM has no consistent pothole / damage field, so condition is shown as paved vs unpaved.",
    },
  },
};

// ----------------------------------------------------------------- popups
/**
 * The OpenStreetMap network as another panel needs to draw it: the same vector source, the same
 * class filter, the same colours and the same widths the sidebar layer uses. Exported rather than
 * copied so the Decision Board and the sidebar can never disagree about which road is which.
 *
 * NCOP holds no local-road GEOMETRY of its own - `osm_roads.py` reads the 160 MB country extract
 * once a month and keeps only kilometres per pixel, never the lines - so this source is the only
 * place the other routes exist, and it costs NCOP nothing: the tiles come from OpenFreeMap
 * straight to the browser, for the viewport only.
 */
export const osmRoadSpec = {
  source: roadToggleItems.osm_roads.source,
  sourceLayer: "transportation",
  isClass,
  isMajor,
  unpaved,
  colorByClass,
  roadWidth,
  widthExpr,
  rank,
  casing: CASING,
};

const CLASS_NAMES = { motorway: "Motorway", trunk: "Trunk road (national highway)", primary: "Primary road", secondary: "Secondary road",
  tertiary: "Tertiary road", minor: "Minor road", track: "Track" };

/** Plain-language property list for a clicked road feature, or null when it is not a road layer. */
export function roadPopupProperties(sourceId, props = {}) {
  if (sourceId === "osm_roads-source") {
    const out = {
      "Road class": CLASS_NAMES[props.class] || props.class || "–",
      Surface: props.surface === "paved" ? "Paved" : props.surface === "unpaved" ? "Unpaved (earth, gravel, sand)" : "Not recorded in OSM",
    };
    if (props.subclass && props.subclass !== props.class) out.Type = String(props.subclass).replace(/_/g, " ");
    if (props.brunnel) out.Structure = props.brunnel === "bridge" ? "Bridge" : props.brunnel === "tunnel" ? "Tunnel" : props.brunnel === "ford" ? "Ford (crosses water at road level)" : props.brunnel;
    if (props.ramp) out.Ramp = "Slip road / ramp";
    if (props.oneway) out["One-way"] = "Yes";
    if (props.toll) out.Toll = "Yes";
    if (props.expressway) out.Expressway = "Yes";
    if (props.access) out.Access = props.access;
    out.Source = "OpenStreetMap via OpenFreeMap (weekly)";
    return out;
  }
  if (sourceId === "gcop_motorways-source") {
    return { Motorway: props.name || "–", Route: props.route || "–", ...(props.length != null ? { "Length (km)": props.length } : {}),
      Source: "GCOP national road table (infrastructure_global:motorways)" };
  }
  if (sourceId === "gcop_highways-source") {
    return { Highway: props.route || "–", Route: props.name || "–", Source: "GCOP national road table (infrastructure_global:highways)" };
  }
  return null;
}
