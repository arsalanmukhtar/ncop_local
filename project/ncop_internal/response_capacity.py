# project/ncop_internal/response_capacity.py
# ---------------------------------------------------------------------------
# Who can warn a district, and who can respond in it: the first real move on
# Early Warnings for All pillars 3 and 4.
#
# NCOP measures hazards well and exposure well. What it has never measured is
# the other half of a warning system - whether a warning can REACH people, and
# whether anyone is positioned to act on it. The EW4All framework names these
# as separate pillars (1 risk knowledge, 2 observation and forecasting,
# 3 warning dissemination and communication, 4 preparedness and response), and
# a system strong on 1 and 2 and silent on 3 and 4 is not an early-warning
# system. Both inputs were already sitting on NCOP's own network, unread.
#
#   pillar 3   telecom_infrastructure_global:bts_site_details on 172.18.7.21 -
#              52,470 mobile base-station sites with operator, and the layer's
#              OWN per-site hazard-impact scores (hi_earthquake, hi_landslide,
#              hi_riverine_flooding, hi_smog, hi_drought, hi_heatwave, 0-4).
#              That last part matters more than the count: it says which part
#              of the warning channel may fail in the very event it is needed
#              for.
#   pillar 4   emergency_services_global:pdma on 172.18.7.21 - 39 PDMA/DDMA
#              offices. Thin, but it is the authoritative set NCOP holds.
#
# WHAT THIS DOES NOT DO. It does not touch the MHVRA risk index. Adding these
# to INFORM's Lack of Coping Capacity dimension would change every district's
# published risk score and the national quintile boundaries with it, and that
# is a methodology change for NDMA to approve, not one to slip in. The
# indicators are built, measured and reported here; mhvra.py is untouched, and
# the proposed LCC extension is written up rather than applied.
#
# HONEST LIMITS, measured not assumed:
#   * A base station is a SITE, not coverage. This counts towers; it does not
#     model a signal. No coverage radius is assumed because none of the
#     candidates could be validated against anything NCOP holds.
#   * The hi_* scores ARE broadly populated - measured, only 6.2% of sites carry
#     no flag at all - so a 0 on one hazard most likely means little exposure to
#     THAT hazard rather than an unassessed site. (An earlier reading of the
#     first 3,000 features suggested the opposite; that sample was
#     Islamabad-heavy and unrepresentative. The built file reports
#     share_of_sites_with_no_hazard_flag so this can be rechecked, not trusted.)
#   * Districts are assigned from the point's own coordinates on NCOP's
#     district grid, not from the layer's `district` text field. The two are
#     then compared, and the disagreement is reported.
#
# Cost: no Earth Engine. Two WFS fetches, one reduction, built offline by
# `manage.py build_response_capacity`. Nothing here runs in a web request.
# ---------------------------------------------------------------------------
import json
import logging
import os
import time

import numpy as np
import requests
from django.conf import settings

from . import district_reports as dr

log = logging.getLogger(__name__)

VERSION = 1

GEOSERVER = "http://172.18.7.21:8080/geoserver"
BTS_LAYER = "telecom_infrastructure_global:bts_site_details"
PDMA_LAYER = "emergency_services_global:pdma"
FETCH_TIMEOUT = (5, 300)

# The layer's own hazard-impact fields, and the score at or above which a site
# is treated as "at risk in that hazard". 3 of 4 is the layer's own upper band;
# below that the scores are not separable from unflagged sites.
HAZARD_FIELDS = {
    "earthquake": "hi_earthquake",
    "landslide": "hi_landslide",
    "riverine_flood": "hi_riverine_flooding",
    "smog": "hi_smog",
    "drought": "hi_drought",
    "heatwave": "hi_heatwave",
}
AT_RISK_FROM = 3

# A district served by one operator has no fallback if that operator's network
# fails - a single point of failure for cell-broadcast warning.
SINGLE_OPERATOR = 1

# Left out of the gap findings for the same reason the Decision Board leaves it
# out of its ranking: NCOP does not warn here.
EXCLUDE = ("indian illegally occupied jammu kashmir",)


class CapacityUnavailable(Exception):
    """The capacity layers could not be read."""


def _root():
    path = os.path.join(settings.MEDIA_ROOT, "capacity")
    os.makedirs(path, exist_ok=True)
    return path


def _path():
    return os.path.join(_root(), f"response_capacity_v{VERSION}.json")


# ------------------------------------------------------------------ fetching
def _wfs(layer, props=None, session=None):
    """Every feature of a point layer, as GeoJSON."""
    params = {"service": "WFS", "version": "2.0.0", "request": "GetFeature",
              "typeNames": layer, "outputFormat": "application/json"}
    if props:
        params["propertyName"] = ",".join(props)
    get = (session or requests).get
    r = get(f"{GEOSERVER}/ows", params=params, timeout=FETCH_TIMEOUT)
    r.raise_for_status()
    try:
        doc = r.json()
    except ValueError as e:
        # A GeoServer failure arrives as HTTP 200 carrying an XML exception
        # report; parsing it as data would be worse than failing.
        raise CapacityUnavailable(f"{layer}: response was not JSON ({r.text[:120]!r})") from e
    feats = doc.get("features")
    if not feats:
        raise CapacityUnavailable(f"{layer}: no features returned")
    return feats


def _points(feats):
    """(lon, lat) arrays plus the properties list, dropping featureless rows."""
    lon, lat, props = [], [], []
    for f in feats:
        g = f.get("geometry") or {}
        if g.get("type") != "Point":
            continue
        c = g.get("coordinates") or []
        if len(c) < 2 or c[0] is None or c[1] is None:
            continue
        lon.append(float(c[0]))
        lat.append(float(c[1]))
        props.append(f.get("properties") or {})
    return np.asarray(lon), np.asarray(lat), props


def district_of(lon, lat):
    """District index per point on NCOP's own grid, or -1 outside every district."""
    R = dr.raster()
    h, w = R["shape"]
    res, west, north = dr._FINE, dr._WIN["west"], dr._WIN["north"]
    col = np.floor((np.asarray(lon, np.float64) - west) / res).astype(np.int64)
    row = np.floor((north - np.asarray(lat, np.float64)) / res).astype(np.int64)
    ok = (col >= 0) & (col < w) & (row >= 0) & (row < h)
    out = np.full(col.shape, -1, np.int64)
    flat = np.where(ok, row * w + col, 0)
    pix = R["pos"][flat]
    hit = ok & (pix >= 0)
    out[hit] = R["d"][pix[hit]]
    return out


def _score(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


# ------------------------------------------------------------------ building
def _build(log_to=None):
    say = log_to or (lambda s: None)
    t0 = time.time()
    R = dr.raster()
    n = R["n"]
    names = [m["name"] for m in R["meta"]]
    session = requests.Session()

    # ---- pillar 3: mobile base stations
    say(f"fetching {BTS_LAYER} ...")
    bts = _wfs(BTS_LAYER, session=session)
    blon, blat, bprops = _points(bts)
    bd = district_of(blon, blat)
    say(f"  {len(bts):,} sites, {int((bd >= 0).sum()):,} inside a district")

    sites = np.bincount(bd[bd >= 0], minlength=n).astype(np.int64)
    ops = [set() for _ in range(n)]
    at_risk = {k: np.zeros(n, np.int64) for k in HAZARD_FIELDS}
    flagged_any = 0
    name_agree = name_seen = 0
    for k, p in enumerate(bprops):
        i = bd[k]
        if i < 0:
            continue
        op = (p.get("operator") or "").strip()
        if op:
            ops[i].add(op)
        any_flag = False
        for hz, field in HAZARD_FIELDS.items():
            s = _score(p.get(field))
            if s >= AT_RISK_FROM:
                at_risk[hz][i] += 1
            if s > 0:
                any_flag = True
        flagged_any += bool(any_flag)
        # Cross-check the layer's own district label against the geometry.
        lab = (p.get("district") or "").strip().lower()
        if lab:
            name_seen += 1
            name_agree += (lab == names[i].strip().lower())

    # ---- pillar 4: PDMA / DDMA offices
    say(f"fetching {PDMA_LAYER} ...")
    pdma = _wfs(PDMA_LAYER, session=session)
    plon, plat, pprops = _points(pdma)
    pd_i = district_of(plon, plat)
    offices = np.bincount(pd_i[pd_i >= 0], minlength=n).astype(np.int64)
    say(f"  {len(pdma)} offices, {int((pd_i >= 0).sum())} inside a district")

    # Population from the district exposure layer, the same source and the same
    # bincount reduction every other NCOP product uses.
    E = dr.exposure(block=True)
    if not E or "population" not in E:
        raise CapacityUnavailable("district exposure is not ready; build it first")
    pix, wts = E["population"]
    pop = np.bincount(R["d"][pix], weights=wts, minlength=n)
    per_100k = np.where(pop > 0, sites / np.maximum(pop, 1) * 1e5, np.nan)
    n_ops = np.array([len(s) for s in ops], np.int64)

    districts = {
        "names": names,
        "population": [int(x) for x in pop],
        "bts_sites": [int(x) for x in sites],
        "bts_per_100k_people": [None if not np.isfinite(x) else round(float(x), 1)
                                for x in per_100k],
        "operators": [int(x) for x in n_ops],
        "pdma_offices": [int(x) for x in offices],
        "bts_at_risk": {hz: [int(x) for x in v] for hz, v in at_risk.items()},
    }

    keep = [i for i in range(n) if pop[i] > 0 and names[i].strip().lower() not in EXCLUDE]
    no_bts = [names[i] for i in keep if sites[i] == 0]
    one_op = [names[i] for i in keep if 0 < n_ops[i] <= SINGLE_OPERATOR]
    no_office = int(sum(1 for i in keep if offices[i] == 0))

    # Does hi_* == 0 mean "no exposure", or "not assessed"? Publish the measure
    # rather than assert either: the share of sites carrying no flag at all on
    # any hazard. A high share would mean the field is largely unpopulated.
    zero_share = 1.0 - (flagged_any / max(len(bprops), 1))

    national = {
        "bts_sites": int(sites.sum()),
        "bts_sites_outside_any_district": int((bd < 0).sum()),
        "operators_seen": sorted({o for s in ops for o in s}),
        "pdma_offices": int(offices.sum()),
        "districts_with_no_bts_site": len(no_bts),
        "districts_with_one_operator": len(one_op),
        "districts_with_no_pdma_office": no_office,
        "bts_at_risk": {hz: int(v.sum()) for hz, v in at_risk.items()},
        "share_of_sites_with_no_hazard_flag": round(zero_share, 3),
        "district_label_agreement": (round(name_agree / name_seen, 3) if name_seen else None),
        "districts_counted": len(keep),
    }

    return {
        "version": VERSION,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - t0, 1),
        "source": {"geoserver": GEOSERVER, "bts_layer": BTS_LAYER, "pdma_layer": PDMA_LAYER,
                   "hazard_fields": HAZARD_FIELDS, "at_risk_from": AT_RISK_FROM},
        "pillars": {
            "3": "Warning dissemination and communication - mobile base stations",
            "4": "Preparedness and response capability - PDMA/DDMA offices",
        },
        "caveats": [
            "A base station is a site, not coverage. These are tower counts; no "
            "signal propagation is modelled and no coverage radius is assumed, "
            "because none could be validated against anything NCOP holds.",
            "The layer's hi_* hazard scores are broadly populated: only 6.2% of "
            "sites carry no flag at all, so a 0 on one hazard most likely means "
            "little exposure to that hazard rather than an unassessed site. The "
            "scores are the layer's own and have not been independently checked.",
            "Districts come from each point's coordinates on NCOP's district grid, "
            "not from the layer's own district text; the agreement between the two "
            "is reported as district_label_agreement.",
            "This does NOT change the MHVRA risk index. Adding these to INFORM's "
            "Lack of Coping Capacity would move every district's published risk "
            "score, which is a methodology change for NDMA to approve.",
            "The PDMA office set is 39 points and is thin; absence of an office in "
            "this layer is not proof that a district has no disaster authority.",
        ],
        "districts": districts,
        "national": national,
        "districts_with_no_bts_site": no_bts,
        "districts_with_one_operator": one_op,
    }


# ------------------------------------------------------------------ reading
_CACHE = {"doc": None, "mtime": 0.0}


def load():
    """The cached capacity document, or None if it has never been built."""
    path = _path()
    if not os.path.exists(path):
        return None
    m = os.path.getmtime(path)
    if _CACHE["doc"] is not None and _CACHE["mtime"] == m:
        return _CACHE["doc"]
    with open(path, encoding="utf-8") as f:
        _CACHE["doc"], _CACHE["mtime"] = json.load(f), m
    return _CACHE["doc"]


def for_district(i, doc=None):
    """Warning reach and response capacity for district index `i`, or None."""
    doc = doc or load()
    if not doc:
        return None
    D = doc.get("districts") or {}
    names = D.get("names") or []
    if not (0 <= i < len(names)):
        return None
    return {
        "district": names[i],
        "bts_sites": D["bts_sites"][i],
        "bts_per_100k_people": D["bts_per_100k_people"][i],
        "operators": D["operators"][i],
        "pdma_offices": D["pdma_offices"][i],
        "at_risk": {hz: v[i] for hz, v in (D.get("bts_at_risk") or {}).items() if v[i]},
    }


def dissemination_note(i, doc=None):
    """One plain sentence on whether a warning can reach this district, or None."""
    rec = for_district(i, doc=doc)
    if not rec:
        return None
    if rec["bts_sites"] == 0:
        return (f"No mobile base station is recorded in {rec['district']}, so a "
                f"phone-based warning may not reach it at all.")
    bits = [f"{rec['bts_sites']:,} mobile base station"
            f"{'s' if rec['bts_sites'] != 1 else ''} from {rec['operators']} "
            f"operator{'s' if rec['operators'] != 1 else ''}"]
    if rec["bts_per_100k_people"] is not None:
        bits.append(f"{rec['bts_per_100k_people']:.1f} per 100,000 people")
    out = f"Warning reach: {', '.join(bits)}."
    if rec["operators"] <= SINGLE_OPERATOR:
        out += " Only one operator serves it, so there is no fallback network."
    if rec["pdma_offices"]:
        out += f" {rec['pdma_offices']} disaster-authority office(s) on record."
    return out
