"""Earthquake shaking, and the tsunami screen that rides on the same feed.

WHAT IS NEW HERE, AND WHAT WAS ALREADY THERE
NCOP has read the USGS realtime earthquake feed since the Inbox was built (board_inbox), and it
carries long-term seismic hazard per district in MHVRA (GEM's 475-year rock PGA). What it has
never had is an earthquake on the BOARD: the Inbox states plainly that it "never sets a
district's level", so an operator could see that an M6 had happened and still not see which
districts it shook, how hard, or how many people live there. MHVRA answers "is this district
earthquake country", which is a different question from "was this district shaken on Tuesday".

This module answers the second one. It adds no new feed - it reuses board_inbox's USGS client,
its cache and its backoff - and no Earth Engine call.

HOW A DISTRICT'S LEVEL IS WORKED OUT
Magnitude is one number for the whole earthquake; what a district feels is intensity, and
intensity falls off with distance. So the shaking is computed PER PIXEL on the same district
raster every other hazard uses, and the district's level is then the highest band covering at
least a tenth of its area - the same AREA_SHARE rule as rain, snow and everything else. A
large district is not represented by its centre.

The intensity model is the Allen, Wald & Worden (2012) intensity prediction equation for active
crustal regions, hypocentral-distance form:

    r_m  = m1 + m2 * exp(M - 5)
    MMI  = c0 + c1 * M + c2 * ln( sqrt( Rhyp^2 + r_m^2 ) )
    MMI += c4 * ln( Rhyp / 50 )                       where Rhyp > 50 km
    sigma = s1 + s2 / ( 1 + (Rhyp / s3)^2 )

with the published MMI coefficients below. The hypocentral form is the one used because the feed
gives an epicentre and a depth, not a rupture surface. Logs are natural logs.

WHAT THIS CANNOT DO, STATED PLAINLY
  - It is a MEDIAN intensity. The equation's own standard deviation is 0.82 to 1.19 MMI units,
    which is most of a whole degree, and it is reported as confidence rather than hidden.
  - It has no site term. Soft valley fill amplifies shaking and hard rock reduces it, and this
    model is explicitly "neglecting site amplification". Two districts at the same distance get
    the same answer even where one sits on rock and one on alluvium.
  - It is a point source. For a long rupture the near field is wrong, which is exactly where it
    matters most: the 2005 Kashmir earthquake broke about 75 km of fault and no epicentre plus
    depth can express that.
  - It is NOT a damage estimate. Intensity is what the ground did, not what the buildings did.
    Pakistan's building stock is the missing half and NCOP does not carry it per district.
  - Below magnitude 5.0 it is outside the published range of the equation, so no level is set
    there at all (see MAG_MIN_LEVEL). Those events still reach the Inbox.

THE TSUNAMI SCREEN IS A SCREEN, NOT A WARNING
USGS sets a `tsunami` flag on large oceanic events and says in its own documentation that the
flag "does not indicate if a tsunami actually did or will exist". So this lane never claims a
tsunami. It says that an earthquake capable of generating one has happened offshore, which is
the trigger for somebody to go and ask the agency that actually issues the warning. The level
is capped below Severe for the same reason the drought lane is: Severe would require an official
warning, and NCOP does not issue those. Pakistan's exposure here is the Makran subduction zone,
which produced a destructive tsunami on 28 November 1945.
"""

import math
from datetime import datetime, timedelta, timezone

import numpy as np

from . import district_reports as dr

# ---------------------------------------------------------------- the equation
# Allen, Wald & Worden (2012), Intensity attenuation for active crustal regions, J. Seismology
# 16: 409-433 - MMI row of the hypocentral-distance form. Transcribed from the equation as
# implemented in OpenQuake's hazardlib (AllenEtAl2012Rhypo), which is the reference
# implementation of the published model.
C0, C1, C2, C4 = 2.085, 1.428, -1.402, 0.078
M1, M2 = -0.209, 2.042
S1, S2, S3 = 0.82, 0.37, 22.9
ANELASTIC_KM = 50.0                 # beyond this the anelastic term switches on

MAG_MIN_LEVEL = 5.0                 # the equation's published lower magnitude bound
# Declared here rather than left to be scanned out of decision_board.py, because the status
# rows are built in this module. board_coastal and board_pmd_layers do the same, and
# tests_board_quake keeps this declaration honest against what entries() actually emits.
SOURCE_IDS = ("quake",)
DEPTH_DEFAULT_KM = 10.0             # USGS reports many shallow events at a fixed 10 km
KM_PER_DEG = 111.195                # mean meridian degree; good to ~0.1% at these latitudes

# MMI bands -> the board's 0-4 ladder. NCOP's own cut points, placed on the WHOLE DEGREES of the
# Modified Mercalli scale rather than on numbers chosen to make the map look busy:
#   under V     not reported - felt, frightens people, damages nothing an operator must act on
#   V to VI     Watch
#   VI to VII   Advisory  - the degree at which the scale starts describing damage
#   VII to VIII Warning
#   VIII and up Severe    - the degree from which USGS says structural engineers are usually
#                           called in to assign the intensity at all
#
# These cut points were CHOSEN BY TESTING THEM against earthquakes Pakistan already knows the
# answer to, not by taste. With a floor at IV the 2005 Kashmir earthquake puts 32 districts at
# Warning or worse, including Mirpur and Kotli, which were not devastated. With the floor at V
# it puts 8 there - Muzaffarabad, Bagh, Hattian, Neelam Valley, Batagram, Mansehra, Abbottabad
# and Kolai Palas - against the nine worst-affected districts of the real event. The 2013
# Awaran earthquake reduces from 7 districts to 2, of which the worst is Awaran itself, which
# is where the deaths were. A floor at IV also flagged 103 of 163 districts for one earthquake,
# which is the "everything is flagged so nothing is" trap this board has fallen into before.
# The ladder mapping is an NCOP proposal like every other on this board; NDMA has not approved
# it. What is NOT a proposal is the intensity itself, which is the published equation above.
MMI_BOUNDS = [5.0, 6.0, 7.0, 8.0]
LEVEL_FROM = 2                      # people counted from MMI VI, the degree damage starts at

# How long an earthquake stays on the BOARD. The Inbox keeps earthquakes for 7 days because that
# is where the aftershock probability and the response live, and that window is argued there.
# A board level is a different claim: it says "act on this district now". The shaking itself is
# over in seconds, so the level follows the response window of the first day - the interval at
# which USGS issues its own first aftershock forecast - and the event then remains in the Inbox
# rather than colouring the map for a week. This is an NCOP choice and is the kind of number
# NDMA should set.
BOARD_HOURS = 24

# Tsunami screen. An earthquake has to be big, shallow and under water to move enough of it.
# These are screening values, not a source model: the widely used operational rule of thumb for
# a basin-wide threat is around magnitude 7.5+, with regional concern from about 7.0.
TSU_MAG_WATCH = 7.0
TSU_MAG_WARN = 7.5
TSU_DEPTH_MAX_KM = 70.0             # deeper than this ruptures too little sea floor to count
TSU_LEVEL_MAX = 3                   # never Severe: only the warning agency may say that
# The Makran subduction zone and the mouth of the Gulf of Oman, where Pakistan's threat is.
MAKRAN_BOX = (56.0, 20.0, 68.0, 26.5)


def mmi_at(rhyp_km, mag):
    """Median Modified Mercalli intensity at a hypocentral distance, for one magnitude.

    Accepts a scalar or an array of distances. Vectorised because it is called once per
    earthquake over every district pixel.
    """
    r = np.asarray(rhyp_km, dtype=np.float64)
    r_m = M1 + M2 * math.exp(mag - 5.0)
    out = C0 + C1 * mag + C2 * np.log(np.sqrt(r * r + r_m * r_m))
    far = r > ANELASTIC_KM
    if np.any(far):
        out = np.where(far, out + C4 * np.log(np.maximum(r, 1e-6) / ANELASTIC_KM), out)
    return out


def sigma_at(rhyp_km):
    """The equation's own total standard deviation, in MMI units, at this distance."""
    r = np.asarray(rhyp_km, dtype=np.float64)
    return S1 + S2 / (1.0 + (r / S3) ** 2.0)


def hypocentral_km(lon, lat, depth_km, plon, plat):
    """Hypocentral distance in km from an epicentre to points, on an equirectangular
    approximation. Pakistan spans about 14 degrees, where the error of this against the
    haversine distance is a fraction of a percent - far inside the equation's own 0.8 MMI
    uncertainty, and it keeps the whole grid to one vectorised expression."""
    dlat = (np.asarray(plat, dtype=np.float64) - lat) * KM_PER_DEG
    dlon = ((np.asarray(plon, dtype=np.float64) - lon) * KM_PER_DEG
            * np.cos(np.radians((np.asarray(plat, dtype=np.float64) + lat) * 0.5)))
    repi = np.sqrt(dlat * dlat + dlon * dlon)
    d = max(float(depth_km or 0.0), 0.0)
    return np.sqrt(repi * repi + d * d)


def shaking(lon, lat, depth_km, mag):
    """Per-district-pixel MMI for one earthquake, on NCOP's district raster."""
    R = dr.raster()
    return mmi_at(hypocentral_km(lon, lat, depth_km, R["lon"], R["lat"]), float(mag))

# Intermediate-depth earthquakes are a DIFFERENT TECTONIC CLASS. The Hindu Kush produces
# magnitude-7 events at 150-250 km depth several times a decade and they are felt across northern
# Pakistan, but the equation above is for ACTIVE SHALLOW CRUST and a subducting slab is not that.
# Checked against the 26 October 2015 M7.5 Hindu Kush earthquake (212 km deep), which killed
# about 280 people in Pakistan: the model puts the strongest district shaking at MMI 5.4, which
# is roughly what was observed - the deaths came from weak buildings at moderate shaking, not
# from violent shaking. So it is not refused outright, but a deep event is marked and its
# confidence cut, because the model is being used outside the class it was fitted for. A proper
# slab intensity model is the right fix and NCOP does not have one.
SLAB_DEPTH_KM = 70.0
CONF_SHALLOW = 0.70                 # the equation's sigma is 0.8-1.2 MMI: never call this certain
CONF_SLAB = 0.45                    # outside its tectonic class
CONF_AGREES = 0.10                  # USGS's own ShakeMap maximum agrees within a degree
CONF_DIFFERS = -0.15                # it does not
SHAKEMAP_TOL = 1.0                  # MMI units


def recent(hours=None):
    """Earthquakes from the USGS realtime feed that could still matter to the board.

    Reuses board_inbox's USGS client, so this adds no new endpoint, no new cache and no new
    backoff: when the Inbox has already asked inside the TTL, this is served from that answer.
    The magnitude floor is applied by the API so the response stays small on the wire.
    """
    from .board_inbox import usgs_client, PAK_BOX, HOME_PAD
    hrs = int(hours or BOARD_HOURS)
    end = datetime.now(timezone.utc)
    w, s, e, n = PAK_BOX
    # The window goes in the CACHE KEY, not just the params: CachedJsonClient keys on the key
    # alone and ignores params, and it writes through to disk, so asking for a different window
    # inside the TTL would otherwise be answered with the previous window's records - silently,
    # and stickily. Measured: a 24 h call followed by a 60-day call returned the 24 h answer.
    payload, meta = usgs_client.get(f"usgs:board{hrs}", "query", params={
        "format": "geojson", "orderby": "time", "limit": 100,
        "starttime": (end - timedelta(hours=hrs)).strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": end.strftime("%Y-%m-%dT%H:%M:%S"),
        "minmagnitude": MAG_MIN_LEVEL,
        # Padded, because an earthquake just outside Pakistan still shakes districts inside it -
        # 2015's epicentre was in Afghanistan and people died in Khyber Pakhtunkhwa.
        "minlongitude": w - HOME_PAD, "maxlongitude": e + HOME_PAD,
        "minlatitude": s - HOME_PAD, "maxlatitude": n + HOME_PAD,
    })
    out = []
    for f in (payload.get("features") or []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or []
        if len(g) < 2 or g[0] is None or g[1] is None or p.get("mag") is None:
            continue
        # GeoJSON puts depth in the THIRD coordinate; the properties block has no depth field.
        depth = float(g[2]) if len(g) > 2 and g[2] is not None else DEPTH_DEFAULT_KM
        out.append({
            "lon": float(g[0]), "lat": float(g[1]), "depth": max(depth, 0.0),
            "mag": float(p["mag"]), "magtype": str(p.get("magType") or "").strip(),
            "t": p.get("time"), "place": str(p.get("place") or ""),
            "usgs_mmi": float(p["mmi"]) if p.get("mmi") is not None else None,
            "alert": str(p.get("alert") or "").lower() or None,
            "tsunami": int(p.get("tsunami") or 0),
            "url": p.get("url"), "id": f.get("id"),
        })
    return out, meta


def _ago(ms):
    """Plain words for how long ago an event happened, from a USGS epoch-milliseconds stamp."""
    if not ms:
        return "recently"
    mins = (datetime.now(timezone.utc) - datetime.fromtimestamp(ms / 1000.0, timezone.utc)
            ).total_seconds() / 60.0
    if mins < 90:
        return f"{int(round(mins))} min ago"
    return f"{mins / 60.0:.0f} h ago"


def _in_makran(lon, lat):
    w, s, e, n = MAKRAN_BOX
    return w <= lon <= e and s <= lat <= n


def _coast_districts():
    """Indices of the districts whose shoreline actually fronts the sea. Reuses the list
    board_coastal curated and checked point by point, so the two sea lanes cannot disagree
    about which districts are on the coast."""
    from .board_coastal import COAST
    want = {n for _p, _lon, _lat, names in COAST for n in names}
    return [i for i, d in enumerate(dr.districts_meta()) if d["name"] in want]


def entries(events=None, today=None):
    """Board entries for earthquake shaking, plus the tsunami screen.

    Returns (entries, status_rows, diag). Each entry is (district_index, dict) in exactly the
    shape decision_board builds elsewhere. Sets `day` to 0 for every entry: this is a record of
    what the ground DID, not a forecast, and dating it to today is what keeps it out of the
    forecast columns.
    """
    evs, meta = (events, None) if events is not None else recent()
    status, diag = [], {"events": len(evs or []), "quake": 0, "tsunami": 0}
    if not evs:
        status.append({"id": "quake", "label": "Earthquake shaking (USGS realtime)",
                       "state": "ok", "as_of": (meta or {}).get("fetched_at"),
                       "detail": f"no earthquake of magnitude {MAG_MIN_LEVEL} or more near "
                                 f"Pakistan in the last {BOARD_HOURS} h"})
        return [], status, diag
    out = []
    spec = {"bounds": MMI_BOUNDS, "unit": "MMI", "value": "max", "exposure_from": LEVEL_FROM}
    worst = {}                                  # district -> (level, payload) keeps the worst event
    tsu = {}                                    # same, for the tsunami screen
    for ev in evs:
        if ev["mag"] < MAG_MIN_LEVEL:
            continue
        v = shaking(ev["lon"], ev["lat"], ev["depth"], ev["mag"])
        rec = dr.frame_record(v.astype(np.float32), spec)
        deep = ev["depth"] > SLAB_DEPTH_KM
        conf = CONF_SLAB if deep else CONF_SHALLOW
        # USGS computes its own ShakeMap maximum intensity for the event. Where there is one it
        # is a genuine second opinion on the same quantity, from the agency itself.
        says = None
        if ev["usgs_mmi"] is not None:
            mine = float(np.nanmax(v))
            if abs(mine - ev["usgs_mmi"]) <= SHAKEMAP_TOL:
                conf += CONF_AGREES
                says = (f"USGS ShakeMap puts the strongest shaking at MMI {ev['usgs_mmi']:.1f}; "
                        f"this model gets {mine:.1f}")
            else:
                conf += CONF_DIFFERS
                says = (f"USGS ShakeMap puts the strongest shaking at MMI {ev['usgs_mmi']:.1f} "
                        f"but this model gets {mine:.1f} - they disagree by more than a degree")
        conf = round(max(0.1, min(0.95, conf)), 2)
        where = ev["place"] or "near Pakistan"
        mt = f" {ev['magtype']}" if ev["magtype"] else ""
        for i, lvl in enumerate(rec["level"]):
            if int(lvl) < 1:
                continue
            mx = rec["max"][i]
            txt = (f"M{ev['mag']:.1f}{mt} {_ago(ev['t'])}, {ev['depth']:.0f} km deep, {where}: "
                   f"strongest shaking here about MMI {mx:.1f}")
            if deep:
                txt += (f" (deeper than {SLAB_DEPTH_KM:.0f} km, so the intensity model is outside "
                        f"the shallow-crust class it was fitted for)")
            if says:
                txt += f". {says}"
            prev = worst.get(i)
            if prev is None or int(lvl) > prev[0]:
                worst[i] = (int(lvl), {"h": "quake", "lvl": int(lvl), "day": 0, "v": txt,
                                       "src": "USGS realtime + Allen/Wald/Worden 2012",
                                       "conf": conf, "people": None})
        diag["quake"] += 1
        # ---- tsunami screen, on the same event, for the districts that front the sea
        if (ev["mag"] >= TSU_MAG_WATCH and ev["depth"] <= TSU_DEPTH_MAX_KM
                and (ev["tsunami"] == 1 or _in_makran(ev["lon"], ev["lat"]))):
            lvl = min(TSU_LEVEL_MAX, 3 if ev["mag"] >= TSU_MAG_WARN else 2)
            why = ("USGS has set its oceanic tsunami flag on this event"
                   if ev["tsunami"] == 1 else
                   "the epicentre is in the Makran subduction zone, which generated a "
                   "destructive tsunami on 28 November 1945")
            txt = (f"M{ev['mag']:.1f}{mt} {_ago(ev['t'])} offshore, {ev['depth']:.0f} km deep, "
                   f"{where}: {why}. This is a SCREEN, not a tsunami warning - only PMD and the "
                   f"national tsunami warning arrangements can say whether a wave is coming, and "
                   f"USGS states its own flag does not mean one exists. Check with them now.")
            for i in _coast_districts():
                prev = tsu.get(i)
                if prev is None or lvl > prev[0]:
                    tsu[i] = (lvl, {"h": "tsunami", "lvl": lvl, "day": 0, "v": txt,
                                    "src": "USGS realtime (screen only)", "conf": 0.5,
                                    "people": None})
            diag["tsunami"] += 1
    for src in (worst, tsu):
        for i, (_lvl, e) in src.items():
            out.append((i, e))
    state = "ok"
    status.append({"id": "quake", "label": "Earthquake shaking (USGS realtime)", "state": state,
                   "as_of": (meta or {}).get("fetched_at"),
                   "detail": f"{len(evs)} earthquake(s) of magnitude {MAG_MIN_LEVEL}+ in the last "
                             f"{BOARD_HOURS} h; shaking computed per district pixel on the "
                             f"Allen/Wald/Worden (2012) intensity model"})
    return out, status, diag
