# GCOP — Highways & Motorways Layers: Data, Serving, and NCOP Integration

How GCOP's `highways` and `motorways` infrastructure layers are sourced,
modeled, served, and wired into the Mapbox GL JS sidebar — and how to
reproduce the same pattern in another Django + Mapbox GL JS app ("NCOP"),
plus better/fresher free open-source Pakistan road datasets than whatever
originally seeded GCOP's own tables.

---

## 1. What's actually in GCOP today

### 1.1 Data model (read-only, unmanaged — PostGIS already holds the data)
`ncop/models.py`:
```python
class Highways(models.Model):
    geom = models.MultiLineStringField(blank=True, null=True)
    route = models.CharField(max_length=50, blank=True, null=True)
    name = models.CharField(max_length=50, blank=True, null=True)
    type = models.CharField(max_length=50, blank=True, null=True)
    class Meta:
        managed = False
        db_table = 'infrastructure_global"."highways'

class Motorways(models.Model):
    geom = models.MultiLineStringField(blank=True, null=True)
    name = models.CharField(max_length=10, blank=True, null=True)
    route = models.CharField(max_length=50, blank=True, null=True)
    length = models.FloatField(blank=True, null=True)
    class Meta:
        managed = False
        db_table = 'infrastructure_global"."motorways'
```
Both live in the `infrastructure_global` PostGIS schema, `managed = False`
— Django never created these tables or owns their schema; they were
pre-loaded from an external GIS source directly into Postgres. There's
also a broader `OsmRoads` model in the same file/schema (generic OSM
`highway=*` tagged roads, name/name_en/highway fields) sitting alongside
these two more specific national-highway/motorway tables.

### 1.2 How they're served: **not through Django at all**
Unlike most of GCOP's layers (which go through a Django Ninja endpoint),
highways/motorways bypass the Django API entirely:

```js
source: {
  id: "highways",
  type: "vector",
  scheme: "tms",
  tiles: [`${geoServerProdURL}/gwc/service/tms/1.0.0/infrastructure_global:highways@EPSG:900913@pbf/{z}/{x}/{y}.pbf`],
},
```
GeoServer (fronting the same PostGIS schema) publishes each table as a
`workspace:layer` pair (`infrastructure_global:highways`,
`infrastructure_global:motorways`) and GeoWebCache (GWC) serves
pre-tiled/cached vector tiles over the TMS protocol, `EPSG:900913`
(= Web Mercator, GeoServer's legacy alias for 3857), format `pbf`
(Mapbox Vector Tiles). The browser's Mapbox GL JS instance adds this as a
plain `vector` source and never talks to Django for this data — Django
only serves the page shell and the sidebar toggle wiring.

### 1.3 Full layer definition (`gcop-i-map-layers.js`)
```js
{
  source: { id: "highways", type: "vector", scheme: "tms", tiles: [...] },
  layers: [
    {
      id: "highways_outline", type: "line", source: "highways", "source-layer": "highways",
      layout: { visibility: "none" },
      paint: { "line-opacity": 1, "line-color": "red", "line-width": 0.8 },
    },
    {
      id: "highways_label", type: "symbol", source: "highways", "source-layer": "highways",
      layout: { visibility: "none", "text-field": "{name}", "text-size": 14, "text-offset": [0, 0], "text-anchor": "center" },
      paint: { "text-color": "#000000" },
    },
  ],
}
```
Motorways is the identical shape (`motorways_outline` / `motorways_label`),
just `"line-width": 2` instead of `0.8` (motorways drawn thicker than
regular highways) — otherwise same red line + black text-label styling,
both toggled off by default (`visibility: "none"`) until the sidebar
switch turns them on.

### 1.4 Sidebar wiring (what you pasted)
```html
<div class="ncop-side-bar-new-layer-switcher">
  <span class="">
    <label class="switch">
      <input type="checkbox" aria-label="Toggle Highways" data-layergroup="infrastructure"
             title="Highways" data-layertype="layer" data-layername="highways"
             data-layerlegend="false" data-popup="true" data-filter="true" />
      <span class="slider round"></span>
    </label>
    Highways
  </span>
  <span class="ncop-lyr-ctrl-btn" data-layername="highways"></span>
</div>
```
This is a plain checkbox with `data-*` attributes read by GCOP's generic
layer-toggle JS (`layer-controls.js`/`gcop-i-map.js`) — `data-layername`
must match the layer-config object's `source.id` (and the layer ids'
shared prefix) above; `data-layergroup="infrastructure"` just controls
which sidebar accordion section it's grouped under; `data-popup="true"`
enables the generic click-to-popup handler (reads whatever properties
come back from the vector tile — `route`/`name`/`type` for highways,
`route`/`name`/`length` for motorways); `data-layerlegend="false"` means
no legend swatch is shown (a plain line layer, not a choropleth);
`data-filter="true"` opts it into GCOP's generic attribute-filter UI.

---

## 2. How to integrate this same pattern into NCOP (or any other Django + Mapbox GL JS app)

You have two real options depending on what NCOP already has:

### Option A — NCOP already has (or will have) a GeoServer in front of PostGIS
This is the lowest-effort path and exactly what GCOP does:
1. Load the roads data into a PostGIS table (see §3 for where to get fresh
   data) in whatever schema NCOP uses for infrastructure.
2. Publish that table as a GeoServer layer (`<workspace>:<table>`), enable
   GeoWebCache tile caching on it with `EPSG:900913` (or `EPSG:3857`,
   whichever your GeoServer's gridset uses) and `pbf` as an output format.
3. In your Mapbox GL JS layer-config array, add a `vector` source pointing
   at `{geoserverBaseURL}/gwc/service/tms/1.0.0/{workspace}:{layer}@{gridset}@pbf/{z}/{x}/{y}.pbf`
   with `scheme: "tms"`, then a `line` layer (+ optional `symbol` label
   layer) exactly like §1.3 above, `"source-layer"` set to the bare table
   name.
4. Add a sidebar checkbox with the same `data-layername`/`data-layergroup`/
   `data-layertype="layer"` attributes, matching whatever generic
   toggle-handling convention NCOP's own JS uses (GCOP's happens to be
   `layer-controls.js` — NCOP will have its own equivalent; the contract is
   just "checkbox id/data-attrs ↔ a layer-config object with a matching
   `source.id`").

### Option B — NCOP has no GeoServer, serves everything through Django
If NCOP's convention is "every layer is a Django view returning GeoJSON"
(common for smaller/simpler layers in GCOP too — just not these two),
the equivalent is:
1. Same PostGIS table + `managed = False` Django model as §1.1.
2. A Django Ninja (or DRF) view that does
   `Highways.objects.all()` → `django.core.serializers.serialize("geojson", qs, geometry_field="geom")`
   → `JsonResponse`. For a Pakistan-wide roads layer this can be a *lot*
   of geometry — consider a bbox filter (`geom__intersects=<viewport bbox>`)
   or precomputed vector tiles (e.g. `django.contrib.gis` + a tile-serving
   library, or just periodically exporting to `.pmtiles`/`.mbtiles` and
   serving those as static files) rather than one giant GeoJSON response,
   or you'll reproduce the exact kind of "why is this endpoint slow/huge"
   problem GeoServer+GWC's tile caching exists to avoid.
3. In Mapbox GL JS, add it as a `type: "geojson"` source hitting that
   endpoint instead of a `type: "vector"` tile source — same `line`/
   `symbol` layer shapes as §1.3 otherwise.

**Recommendation**: if NCOP is expected to grow beyond a handful of
small layers, Option A (GeoServer + GWC) scales much better for
linear/polygon infrastructure data like road networks — this is exactly
why GCOP itself uses it for these two layers specifically, while still
using plain Django GeoJSON endpoints for lighter-weight point layers
elsewhere in the same app.

---

## 3. Fresher / better free open-source Pakistan road datasets

GCOP's existing `highways`/`motorways` tables are a one-time static load
of unknown vintage (no ingestion script or source citation survives in
this codebase) — treat them as stale. For a new integration, use one of
these instead, all free, all genuinely open-license, roughly ranked by
freshness/ease for a Pakistan-specific extract:

1. **Geofabrik Pakistan extract** (recommended first stop) —
   `download.geofabrik.de/asia/pakistan.html`. Daily-updated `.osm.pbf`
   and Shapefile extracts of the full OpenStreetMap dataset clipped to
   Pakistan, already split into `roads`/`railways`/etc. layers
   (`gis_osm_roads_free_1.shp`). License: ODbL (OpenStreetMap's own),
   free, no account needed, direct download. This is the standard,
   most-used "give me this country's OSM roads as a file" source.
2. **HOT OSM Export Tool** — `export.hotosm.org`, draw/select Pakistan,
   choose the "Roads" preset, export as Shapefile/GeoJSON/GeoPackage/
   PMTiles directly. Same underlying OSM data as Geofabrik but lets you
   pick an exact bbox/feature-tag selection and export format on demand,
   including **PMTiles** — directly useful if you want to skip GeoServer
   entirely and serve vector tiles as a static file (a `.pmtiles` file
   can be served by Mapbox GL JS's own `pmtiles://` protocol with the
   `pmtiles` JS library, no tile server needed at all).
3. **Overture Maps Foundation — Transportation theme** —
   `overturemaps.org`, free, open (CDLA Permissive 2.0), released monthly,
   global coverage including Pakistan, pre-cleaned/deduplicated/topology-
   corrected from multiple sources (OSM + commercial contributions) —
   generally higher positional/attribute quality than raw OSM in regions
   where OSM coverage is uneven. Downloadable as Parquet (via their S3/Azure
   release) or queryable directly; needs a conversion step (e.g. via
   `duckdb`'s spatial extension or `ogr2ogr`) into PostGIS/GeoJSON, but
   worth it for a "latest and most reliable" dataset if you can afford that
   one extra processing step.
4. **HDX — Pakistan Roads (Logistics Cluster / WFP)** —
   `data.humdata.org`, search "Pakistan Roads" — a humanitarian-logistics-
   focused roads dataset (primary/secondary road network, bridge/
   condition attributes in some versions), useful specifically if you
   want road **condition/accessibility** attributes a plain OSM extract
   won't have, at the cost of being updated far less frequently than OSM.
5. **OpenStreetMap via Overpass API directly** — if you want to pull a
   live, right-now snapshot instead of a periodic extract (e.g.
   `overpass-api.de`, query `way["highway"~"motorway|trunk|primary"]`
   in Pakistan's bounding box), good for a one-off refresh or a scheduled
   nightly pull, but respect Overpass's public-instance rate limits for
   anything recurring — self-host an Overpass instance if this becomes a
   regular ingestion job.

**For a direct swap into GCOP's own schema shape** (`geom`, `name`,
`route`, `type`/`length`): a Geofabrik or HOT-export Shapefile/GeoPackage
of OSM roads, filtered to `highway IN ('motorway','trunk')` for the
motorways table and the broader primary/secondary/tertiary set for
highways, loaded via `ogr2ogr -f PostgreSQL ... -nln infrastructure_global.highways`,
is the most direct like-for-like replacement — same license lineage (OSM/
ODbL) as whatever likely originally seeded these tables, just current.
