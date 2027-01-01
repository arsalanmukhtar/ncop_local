"""
Dense fog over the Punjab plains: the Fog Stability Index, from ECMWF IFS, checked against GFS.

Fog is the hazard that is in season as this module is written, and it is the one Pakistan's
operations rooms act on most often in December and January - not because it kills directly, but
because it closes the M-2, M-3, M-4 and M-11 motorways and fills hospital beds with road-trauma
cases. NCOP had no fog hazard at all before this.

WHAT IS COMPUTED
The Fog Stability Index, in its original Air Weather Service form:

    FSI = 4*T_sfc - 2*(T_850 + Td_sfc) + W_850

with temperatures in degrees Celsius and the 850 hPa wind speed in knots. Published class edges:

    FSI > 55          low chance of radiation fog
    31 <= FSI <= 55   moderate
    FSI < 31          high

The index is a sum of three physical statements, which is why it is worth more than a bare
humidity threshold: the (T - Td) term asks how far the air has to cool before it saturates, the
(T - T_850) term asks whether the lower atmosphere is stable enough to keep the moisture near
the ground instead of mixing it away, and the wind term asks whether the night will stay calm.
Note that the AWS form above is algebraically the same as the 2(T-Td) + 2(T-T_850) + W_850 form
that appears in the European literature - the coefficient on the dewpoint depression is 2, not
4, and a version with 4 there is a transcription error, not a variant.

WHEN IT IS EVALUATED
Radiation fog forms overnight and is thickest around sunrise, so for each local day the index is
read at the IFS steps nearest local dawn (00 and 03 UTC, which is 05:00 and 08:00 Pakistan time)
and the LOWEST - most fog-favourable - of those is kept. A daily mean would wash the signal out
completely, because by afternoon the same air column is nowhere near saturation.

THE SECOND OPINION, AND WHY IT IS GFS
The board's rule is that no hazard rests on one model where another can be read. For fog, GFS is
not a token second vote - it supplies something IFS cannot. The IFS open-data collection carries
no cloud-cover field, and radiation fog needs clear skies to form, so IFS alone cannot check the
most basic precondition. GFS publishes total cloud cover, 2 m relative humidity and 10 m wind
directly, so it is asked the classic radiation-fog question - humid, calm and clear - and its
answer raises or lowers confidence. It cannot be asked for FSI itself: the GEE GFS collection
has surface fields only, with no 850 hPa level.

WHAT THIS CANNOT TELL YOU
It is not a visibility forecast. FSI says the air column is favourable for radiation fog, not
that visibility will fall below any particular distance, and the motorway closures that matter
operationally are triggered by measured visibility, not by an index. It is built for RADIATION
fog - a clear, calm, cooling night - and says nothing useful about advection fog rolling in off
the sea at Karachi. Its class edges were set for Germany and for US Air Force stations in the
late 1970s and have never been calibrated for the Indo-Gangetic plain, where fog is thickened by
crop-residue and vehicle smoke that no meteorological index can see; a Korean study at Incheon
had to re-fit both the coefficients and the thresholds for its own site. And a 25 km grid cannot
resolve the river valleys where fog sits deepest.
"""

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
DAYS = 5                       # today .. today+4; FSI has no skill beyond that and the steps coarsen
DAWN_UTC = (0, 3)              # 05:00 and 08:00 Pakistan time: the hours fog is thickest
FSI_HIGH = 31.0                # published: below this, high chance of radiation fog
FSI_MODERATE = 55.0            # published: below this, moderate
# The saturation gate, and the reason it exists.
#
# FSI's published class edges were fitted in Germany and at US Air Force stations in the late
# 1970s, and measured against Pakistan they do not discriminate. On 7 December 2026, with the
# dawn index read over the 141 districts where it applies, FSI put 138 of them in its "high
# chance" class. It caught all 9 districts where a station was actually measuring fog - recall
# was perfect - but a rule that flags 98% of the country has told the room nothing it can act on.
# The reason is physical rather than a fault in the index: FSI is a SUM, so a strong inversion
# (a warm 850 hPa over a cold surface) drives it below 31 on its own, whether or not the air is
# anywhere near saturated. A Pakistani winter morning almost always has that inversion.
#
# So saturation is required separately, as the gate, and FSI only grades what passes it. The
# threshold is measured, not borrowed: against the same morning's 57 visibility-reporting
# stations, a dawn relative humidity of 94% or more (the same thing as a dewpoint depression of
# 1 degC or less) caught 8 of the 9 observed-fog districts while flagging 53 of 143 instead of
# 138. The one it missed was Shaheed Benazir Abad, measuring 1.0 km in mist - the weakest case
# in the set, and a mist rather than a fog.
RH_GATE = 94.0                 # % dawn relative humidity needed before fog is forecast at all
RH_GATE_DD_C = 1.0             # the same gate as a dewpoint depression, for the value text
AREA_SHARE = 0.10              # as everywhere else in NCOP
MS_TO_KNOTS = 1.943844
P850_HPA = 850                 # the pressure level FSI's stability term is read at ...
P_MARGIN_HPA = 10              # ... and the margin above it the surface must be, to be below it
NODATA = 9999.0                # sentinel for "the 850 hPa level is underground here"
NODATA_MIN = 9000.0            # anything at or above this is the sentinel, not an index value
CACHE_S = 3 * 3600

# GFS is read for ONE field: total cloud cover, which the IFS open-data collection does not
# publish at all, and which radiation fog cannot form without - the ground has to be able to
# radiate heat away to a clear sky. It is deliberately NOT asked about humidity, and that is a
# measurement rather than a preference. Checked against 57 Pakistani stations reporting
# visibility at 08:00 PKT on 7 December 2026, a morning with widespread observed fog across the
# Punjab plains (Bahawalpur 0.0 km, Bahawal Nagar 0.2 km, Dera Ghazi Khan 0.2 km, Multan,
# Okara and Faisalabad 0.5 km), the stations measured 94-100% relative humidity. IFS gave
# 85-90% for the same districts and hour; GFS gave 40-52%, roughly 4.8 g/kg of water vapour
# against IFS's 7.4 g/kg. Both models are internally consistent, so this is a real low-level
# moisture disagreement over the Indo-Gangetic plain, and the observations settle it against
# GFS. Letting a dry-biased model vote on humidity would have suppressed correct fog warnings,
# so it does not get a vote on humidity.
GFS_CLOUD = 25.0               # % total cloud cover: radiation fog needs the sky to open for cooling
CLOUD_CLEAR_UP = 1.10          # confidence multiplier where GFS agrees the sky is clear
CLOUD_OVERCAST_DOWN = 0.80     # ... and where it is overcast, which suppresses radiation fog

# ---- observed fog, which outranks any index -------------------------------------------------
# WMO defines fog as visibility below 1 km; the finer categories are the operational ones used
# across the Indo-Gangetic plain. Pakistan measures this directly, every ten minutes at airports
# and hourly at PMD's own stations, so the board should never guess at fog that is being watched.
OBS_BANDS = ((0.2, 4), (0.5, 3), (1.0, 2), (2.0, 1))     # visibility in km, upper bound -> level
OBS_CONF = 0.95                # a measured visibility is not a forecast
FOG_WORDS = ("fog", "mist")                              # present weather that confirms fog
# Smoke, haze and dust cut visibility without being fog at all. In Pakistan that distinction is
# not academic: this is smog season, and Lahore reporting 3 km in smoke at 59% humidity is an AIR
# POLLUTION event, which the board's `air` hazard already covers. Counting it as fog would double
# count the same morning under two hazards and send the wrong advice with it.
NOT_FOG_WORDS = ("smoke", "haze", "dust")
NOT_FOG_MAX_RH = 90.0          # ... unless the air is this humid, in which case fog is also present
# Fog is condensed water, so a station claiming reduced visibility in dry air is not reporting
# fog whatever word it used. Karachi airport reported 1.3 km in "mist" at 50% humidity on
# 7 December 2026: that is the city's smog, and the air hazard owns it.
OBS_MIN_RH = 80.0
OBS_MAX_AGE_S = 3 * 3600

_S = {"doc": None, "at": 0.0, "building": False, "error": None}
_lock = threading.Lock()


def _today():
    return datetime.now(PKT).date()


def pixel_levels(fsi, rh):
    """Per-pixel fog level from the index and the humidity: 2 high, 1 moderate, 0 none, -1 no data.

    Saturation comes first and the index only grades what passes it - air that is not near
    saturated gets no fog level however stable the column is. See RH_GATE for the measurement
    behind that ordering.
    """
    fsi = np.asarray(fsi, np.float32)
    rh = np.asarray(rh, np.float32)
    wet = np.isfinite(rh) & (rh >= RH_GATE)
    return np.where(~np.isfinite(fsi), -1,
                    np.where(~wet, 0,
                             np.where(fsi < FSI_HIGH, 2,
                                      np.where(fsi <= FSI_MODERATE, 1, 0)))).astype(np.int16)


def district_levels(fsi_px, rh_px):
    """District fog level from per-pixel index and humidity: THE place the rule lives.

    Extracted so the board's 3-hourly series (board_hourly) grades a step by exactly the
    rule a day is graded by, rather than a second copy of it that could drift. Takes RAW
    pixel values - the sentinel cleaning is part of the rule, not of the caller - and
    returns (level, cumulative shares, per-pixel level, cleaned fsi, cleaned rh).
    """
    fsi = np.asarray(fsi_px, np.float32)
    rh = np.asarray(rh_px, np.float32)
    fsi = np.where(fsi >= NODATA_MIN, np.nan, fsi)        # sentinel -> genuinely missing
    rh = np.where(rh <= -NODATA_MIN, np.nan, rh)
    level_px = pixel_levels(fsi, rh)
    lvl, cum = _area_levels(level_px, 3)
    # Fog is a point-and-corridor hazard, not an area one, and the 10% area rule that suits
    # rain systematically misses it - see the measurement in _build's own comment. Where the
    # gate passes somewhere in the district but not over a tenth of it, the district still
    # gets a Watch rather than silence.
    starts = dr.raster()["starts"]
    wet_anywhere = (np.fmax.reduceat(np.where(np.isfinite(rh), rh, np.nan), starts) >= RH_GATE)
    fsi_anywhere = (np.fmin.reduceat(np.where(np.isfinite(fsi), fsi, np.nan), starts) < FSI_HIGH)
    lvl = np.where((lvl == 0) & wet_anywhere & fsi_anywhere, 1, lvl).astype(np.int16)
    return lvl, cum, level_px, fsi, rh


def _pack_px(level_px):
    """One day's per-pixel fog level (0/1/2) as two packed bit planes."""
    a = np.asarray(level_px)
    return np.packbits(a >= 1), np.packbits(a == 2)


def unpack_px(packed, n):
    """The per-pixel fog level back out of _pack_px, as int8 over n pixels."""
    a1 = np.unpackbits(packed[0], count=n).astype(np.int8)
    a2 = np.unpackbits(packed[1], count=n).astype(np.int8)
    return a1 + a2


def _area_levels(level_px, n_levels):
    """District level from per-pixel levels: the highest level covering at least AREA_SHARE."""
    share = dr.district_level_share(level_px, n_levels)
    cum = np.cumsum(share[:, ::-1], axis=1)[:, ::-1]
    lvl = np.zeros(share.shape[0], np.int16)
    for k in range(1, n_levels):
        lvl = np.where(cum[:, k] >= AREA_SHARE, k, lvl)
    return lvl, cum


def _fsi_images(ee, run_dt, days):
    """Per day, two images - the FSI and the dawn relative humidity - computed inside Earth
    Engine so only the two numbers travel back instead of six raw fields."""
    col = ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER").filter(
        ee.Filter.eq("creation_time", int(run_dt.timestamp() * 1000)))
    out = []
    for day in days:
        per_step = []
        for hh in DAWN_UTC:
            want = datetime(day.year, day.month, day.day, hh, tzinfo=timezone.utc)
            h = int(round((want - run_dt).total_seconds() / 3600))
            if h < 0:
                continue
            per_step.append(step_fsi_rh(ee, col, h))
        if not per_step:
            out.append(None)
            continue
        # The most fog-favourable hour of the dawn window, not the average of them: lowest FSI
        # and highest humidity. Steps where the ground sits above 850 hPa carry the sentinel, so
        # they must not win either reduction - mask them out, then restore the sentinel if no
        # step survives.
        fsis = ee.ImageCollection([f.updateMask(f.lt(NODATA_MIN)) for f, _ in per_step])
        rhs = ee.ImageCollection([r.updateMask(r.gt(-NODATA_MIN)) for _, r in per_step])
        out.append((fsis.min().unmask(NODATA), rhs.max().unmask(-NODATA)))
    return out


def step_fsi_rh(ee, col, h):
    """The Fog Stability Index and the relative humidity at ONE IFS lead hour.

    Every term is an INSTANTANEOUS field, so the index is computable at any step the run
    publishes - the dawn restriction above is a meteorological choice about when radiation
    fog forms, not a limit of the data. That is what lets board_hourly step this lane
    three-hourly through a rolling window, reading fog form overnight and clear by mid
    morning, using this same function.
    """
    im = ee.Image(col.filter(ee.Filter.eq("forecast_hours", int(h))).first())
    t2 = im.select("temperature_2m_sfc")                    # already deg C in this collection
    td = im.select("dewpoint_temperature_2m_sfc")
    t850 = im.select("temperature_pl850")
    u = im.select("u_component_of_wind_pl850")
    v = im.select("v_component_of_wind_pl850")
    w = u.hypot(v).multiply(MS_TO_KNOTS)
    fsi = t2.multiply(4).subtract(t850.add(td).multiply(2)).add(w)
    # FSI is only meaningful where the 850 hPa level is genuinely ABOVE the ground.
    # Over the Karakoram and Hindu Kush the surface sits far above 850 hPa, so the
    # model's 850 hPa temperature there is an extrapolation into rock, and the
    # (T_sfc - T_850) stability term becomes nonsense - it made every mountain
    # district read as near-certain fog on the first run of this module, with the
    # Karakoram scoring "most favourable" in the country. Masking to where surface
    # pressure exceeds 860 hPa is the same guard the cloud-cover layer already uses
    # (ews_layers.build_cloud: sp.gt(level + 10)), and it confines fog to the plains
    # and the lower valleys, which is where Pakistan's fog hazard actually lives.
    sp = im.select("surface_pressure_sfc").divide(100)
    # NOT updateMask: ee.data.computePixels returns ZERO for a masked pixel, not NaN, and
    # zero is a perfectly good FSI - it reads as "high chance of fog". Masking the
    # Karakoram this way made every mountain district score 0.0 and flagged the whole
    # range as near-certain fog. An explicit out-of-range sentinel is the only safe way
    # to carry "no valid ground here" through computePixels.
    fsi = fsi.where(sp.lte(P850_HPA + P_MARGIN_HPA), NODATA)
    # Relative humidity from the same two fields, by the Magnus form NCOP already uses
    # (ews_layers.rh_from_dewpoint). Clamped at 100: where the model carries a dewpoint a
    # hair above the temperature, Magnus returns a little over 100%, which is a numerical
    # artefact and not supersaturated air.
    rh = (td.multiply(17.625).divide(td.add(243.04)).exp()
          .divide(t2.multiply(17.625).divide(t2.add(243.04)).exp()).multiply(100).min(100))
    rh = rh.where(sp.lte(P850_HPA + P_MARGIN_HPA), -NODATA)
    return fsi.rename("fsi"), rh.rename("rh")


def _gfs_images(ee, days):
    """Share of the dawn window GFS calls clear enough for radiation fog to form."""
    col = ee.ImageCollection("NOAA/GFS0P25")
    out = []
    for day in days:
        per_step = []
        for hh in DAWN_UTC:
            want = datetime(day.year, day.month, day.day, hh, tzinfo=timezone.utc)
            sel = col.filter(ee.Filter.eq("forecast_time", int(want.timestamp() * 1000)))
            newest = sel.aggregate_max("creation_time")
            im = ee.Image(sel.filter(ee.Filter.eq("creation_time", newest)).first())
            clear = im.select("total_cloud_cover_entire_atmosphere").lte(GFS_CLOUD)
            per_step.append(clear.rename("clear").toFloat())
        # Clear at EITHER dawn hour is enough for the night to have cooled.
        out.append(ee.ImageCollection(per_step).max() if per_step else None)
    return out


def _vis_level(vis_km):
    for upper, lvl in OBS_BANDS:
        if vis_km < upper:
            return lvl
    return 0


def observed(wait=False):
    """Fog being measured right now, per district, from PMD SYNOP and airport METAR visibility.

    Observation-first, the same way the board puts the Flood Forecasting Division ahead of its
    own flood model: a measured visibility of 200 m is not a probability to be weighed against
    an index, it is fog, and the index only matters for the days nobody has measured yet.
    """
    from . import pmd_live as pl
    try:
        doc = pl.stations(wait=wait)
    except Exception as e:                       # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:120]}", "by_district": {}, "n": 0}
    feats = (doc or {}).get("features") or []
    by, seen, skipped = {}, 0, 0
    for f in feats:
        p = f.get("properties") or {}
        # The feed keeps a silent station for 26 hours. Last night's fog is not fog now.
        if p.get("fresh") is False:
            continue
        vis, rh = p.get("visibility"), p.get("humidity")
        if vis is None:
            continue
        seen += 1
        word = str(p.get("weather") or "").strip().lower()
        is_fog = any(w in word for w in FOG_WORDS)
        is_not = any(w in word for w in NOT_FOG_WORDS)
        # Smog, not fog: cut visibility reported as smoke/haze/dust in air that is not near
        # saturation belongs to the air-pollution hazard instead.
        if is_not and not is_fog and (rh is None or rh < NOT_FOG_MAX_RH):
            skipped += 1
            continue
        if not is_fog and rh is not None and rh < OBS_MIN_RH:
            skipped += 1
            continue
        if is_fog and rh is not None and rh < OBS_MIN_RH:
            skipped += 1                          # the word says fog, the air says otherwise
            continue
        lvl = _vis_level(float(vis))
        if lvl < 1:
            continue
        try:
            lon, lat = (f.get("geometry") or {}).get("coordinates")[:2]
        except (TypeError, ValueError, IndexError):
            continue
        i = _district_of_point(float(lon), float(lat))
        if i is None:
            continue
        cur = by.get(i)
        if cur is None or lvl > cur["lvl"] or (lvl == cur["lvl"] and float(vis) < cur["vis"]):
            by[i] = {"lvl": lvl, "vis": float(vis), "rh": rh, "station": p.get("name"),
                     "word": p.get("weather"), "at": p.get("date_time"),
                     "source": p.get("source")}
    # "No stations at all" and "stations, but none reporting visibility" are different states.
    # The first is a cold feed the board should come back to sooner; the second is a fact about
    # the weather. Saying "no station reported visibility" for a cold cache reads like a fault.
    return {"by_district": by, "n": seen, "stations": len(feats), "smog_skipped": skipped,
            "warming": not feats,
            "error": None if feats else "station feed still loading"}


def _district_of_point(lon, lat):
    """District index of the nearest district-raster pixel, or None if the point is outside."""
    R = dr.raster()
    k = int(np.argmin((R["lon"] - lon) ** 2 + (R["lat"] - lat) ** 2))
    if (R["lon"][k] - lon) ** 2 + (R["lat"][k] - lat) ** 2 > 0.05 ** 2:
        return None
    return int(R["d"][k])


def _build():
    from . import ews_layers as ews
    ee = ews._ee()
    run_dt, _ = ews.ifs_run(ee)
    start = _today()
    days = [start + timedelta(days=k) for k in range(DAYS)]
    imgs = _fsi_images(ee, run_dt, days)
    live = [(d, pair) for d, pair in zip(days, imgs) if pair is not None]
    if not live:
        raise RuntimeError("no IFS steps at the dawn hours for any day in range")
    flat = []
    for _, (f, r) in live:
        flat.extend([f, r])
    stacked = dr._compute_stack(ee, flat)
    grids = [(stacked[2 * k], stacked[2 * k + 1]) for k in range(len(live))]
    g = dr._EC
    idx = dr.cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
    # GFS is a second opinion only: if it fails, fog still reports, with a note saying so.
    clear_share, gfs_error = {}, None
    try:
        gimgs = _gfs_images(ee, [d for d, _ in live])
        ggrids = dr._compute_stack(ee, [im for im in gimgs if im is not None])
        for (d, _), grid in zip(live, ggrids):
            v = dr.pixel_values(grid, idx)
            mean, _mx, _cov = dr.district_mean_max(v)
            clear_share[d.isoformat()] = [None if not np.isfinite(x) else round(float(x), 3) for x in mean]
    except Exception as e:                       # noqa: BLE001 - never let the cross-check break the hazard
        gfs_error = f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("fog: GFS cross-check unavailable", exc_info=True)

    dates = {}
    px_packed = {}                 # per day, the per-pixel level as two bit planes (see _pack_px)
    for (d, _), (fgrid, rgrid) in zip(live, grids):
        lvl, cum, level_px, v, rh = district_levels(dr.pixel_values(fgrid, idx),
                                                    dr.pixel_values(rgrid, idx))
        px_packed[d.isoformat()] = _pack_px(level_px)
        # Fog is a point-and-corridor hazard, not an area one, and the 10% area rule that suits
        # rain systematically misses it. Measured on 7 December 2026 against the 9 districts where
        # a station was reporting fog, the area rule alone reproduced 6: it missed Bahawalpur,
        # which had saturated air over 4% of a 24,830 km2 district most of which is Cholistan
        # desert, and Multan, which had it over 1%. Both were measuring fog at the time - 0.0 km
        # and 0.5 km visibility - and a motorway closure happens over a 20 km stretch, not over a
        # tenth of a district. So where the gate passes somewhere in the district but not over a
        # tenth of it, the district still gets a Watch rather than silence, and the value text
        # says how small the affected share is so nobody reads it as widespread.
        mean, _mx, cov = dr.district_mean_max(v)
        _rm, rh_dist, _rc = dr.district_mean_max(rh)        # the district's wettest dawn pixel
        # The minimum matters here, not the maximum: the most fog-favourable corner of the district.
        R = dr.raster()
        ok = np.isfinite(v)
        mn = np.fmin.reduceat(np.where(ok, v, np.nan), R["starts"])
        dates[d.isoformat()] = {
            "level": [int(x) for x in lvl],
            "fsi_mean": [None if not np.isfinite(x) else round(float(x), 1) for x in mean],
            "fsi_min": [None if not np.isfinite(x) else round(float(x), 1) for x in mn],
            "area_pct": [int(round(100 * x)) for x in cum[:, 2]],
            "rh_max": [None if not np.isfinite(x) else round(float(x), 0) for x in rh_dist],
            # Share of the district low enough for the index to apply at all. A Karakoram
            # district reads 0 here, and that is reported rather than shown as "no fog".
            "low_ground": [round(float(x), 3) for x in cov],
            # Share of the district GFS expects to be clear enough at dawn to cool.
            "clear_share": clear_share.get(d.isoformat()),
        }
    return {"model": "ECMWF IFS", "run": run_dt.isoformat(), "dates": dates,
            # The per-pixel levels behind those district numbers, kept so the Decision Board can
            # draw WHERE in a district the saturated, stable air sits, and work out which roads and
            # how many people are under it. Two bit planes per day over NCOP's 145,032 in-country
            # fine pixels: 36 kB a day, about 180 kB for the whole five-day run, in memory only and
            # never sent to a browser. Without it the board can only say "this district", which for
            # a hazard that closes a 20 km stretch of the M-2 is the wrong unit.
            "_level_px": px_packed,
            "gfs_error": gfs_error, "has_gfs": bool(clear_share),
            "index": "Fog Stability Index (Air Weather Service form)",
            "thresholds": {"high": FSI_HIGH, "moderate": FSI_MODERATE, "rh_gate": RH_GATE}}


def get(wait=True):
    """(state, doc). Cached for three hours - FSI changes with the IFS run, not faster."""
    now = time.time()
    with _lock:
        doc, at = _S["doc"], _S["at"]
        if doc and now - at < CACHE_S:
            return "ok", doc
        if _S["building"] and not wait:
            return ("ok", doc) if doc else ("preparing", {"error": "building"})
        _S["building"] = True
    try:
        fresh = _build()
        with _lock:
            _S.update(doc=fresh, at=time.time(), error=None)
        return "ok", fresh
    except Exception as e:                       # noqa: BLE001
        msg = f"{type(e).__name__}: {str(e)[:150]}"
        log.warning("fog build failed: %s", msg)
        with _lock:
            _S["error"] = msg
        if _S["doc"]:
            return "stale", _S["doc"]
        return "unavailable", {"error": msg}
    finally:
        with _lock:
            _S["building"] = False


def validate(doc=None, obs=None):
    """Measured skill of the forecast rule against today's station observations.

    This exists because "the index says so" is not a defensible reason to close a motorway. Fog
    is the one hazard in the board where the forecast can be checked against a direct measurement
    the same morning, at 57 stations, so the board reports how the rule actually did rather than
    how its literature says it should do.

    Returns recall only, and that is a deliberate limit: with 57 stations over 141 districts, a
    district with no observed fog may simply have no station in it, so a false-alarm rate cannot
    be computed from this and is not reported. Nothing here is a skill score.
    """
    if doc is None:
        state, doc = get(wait=True)
        if state not in ("ok", "stale"):
            return {"error": doc.get("error")}
    if obs is None:
        obs = observed(wait=True)
    days = sorted(doc.get("dates") or {})
    if not days:
        return {"error": "no forecast days"}
    rec = doc["dates"][days[0]]
    lvl = np.asarray(rec["level"], np.int16)
    low = np.asarray(rec["low_ground"], np.float32)
    seen = {i: o for i, o in (obs.get("by_district") or {}).items() if low[i] > 0.05}
    at2 = [i for i in seen if lvl[i] >= 2]
    at1 = [i for i in seen if lvl[i] >= 1]
    return {
        "day": days[0],
        "districts_in_scope": int((low > 0.05).sum()),
        "excluded_too_high": int((low <= 0.05).sum()),
        "stations_with_visibility": obs.get("n"),
        "station_reports_not_fog": obs.get("smog_skipped"),
        "observed_fog_districts": len(seen),
        "caught_at_advisory": len(at2),
        "caught_at_watch_or_better": len(at1),
        "missed": [int(i) for i in seen if lvl[i] < 1],
        "flagged_advisory_total": int((lvl >= 2).sum()),
        "flagged_watch_total": int((lvl == 1).sum()),
        "note": "Recall only. With 57 stations over 141 districts, a district with no observed fog "
                "may simply have no station, so no false-alarm rate can be computed from this.",
    }
