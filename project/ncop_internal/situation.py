"""
Situation awareness for the Decision Board: what the weather will plausibly DO, to WHAT, and WHEN.

A rainfall band or a snowfall band is not yet a decision. What an operations room needs is the next
link in the chain: this much snow, on that road, above that height, closes it the day after tomorrow;
this much rain, on ground already past its landslide threshold, cuts that stretch; this inflow, at
that barrage, is this far below its low flood limit.

Design: this module computes NOTHING new. Every number here is already in a document NCOP has built
for another purpose - the ECMWF district reports (which already carry per-road impacts with named
stretches, avalanche and landslide advisories and terrain), and the National Flood Watch (which
already carries FFD barrage readings against their flood limits, reservoir freeboard, GloFAS and
Flood Hub). It reads those, applies the chain rules below, and writes plain sentences. So it adds
no Earth Engine call, no download, no file and no thread: it runs inside the board build that was
happening anyway, in a few milliseconds.

What it will NOT say:
  - it never invents a consequence a source cannot support (no GLOF prediction from offline sensors,
    no flood wave on a river whose model NCOP has not validated);
  - it never upgrades a level; the ladder stays the Decision Board's. A signal carries the level of
    the evidence it is built on, and says when the evidence is weak or the feed is stale.

Chain rules, all from thresholds already defined elsewhere in NCOP:
  snow on roads        district_reports.ROAD_SPECS["ecmwf_snowfall"] bands 1/5/10/20 mm w.e. a day,
                       and its `high_from` (level 2+ above 2,000 m)
  avalanche on roads   AV_POOR_MM 10 / AV_CRITICAL_MM 30 over 3 days on avalanche terrain (EAWS/NVE)
  landslide on roads   the intensity-duration thresholds in _id_thresholds_mm (Dahal & Hasegawa,
                       Guzzetti, Caine) on landslide-prone ground
  ice on roads         precipitation type = freezing rain or drizzle (NWS ice-storm criteria)
  barrages             FFD's own low / medium / high / very high / exceptional flood limits
  reservoirs           remaining freeboard in feet against the inflow outlook
  runoff               ECMWF surface runoff over RUNOFF_WATCH_MM in a day (H-TESSEL), with the
                       forecast soil wetness as context: water arriving, never routed river flow
  snowmelt             lying snow below the freezing level, from the forecast's 2 m temperature
                       (the degree-day method's daily mean) carried to each snow height band at
                       the ICAO 6.5 degC/km lapse rate - never from 850 hPa, which is below
                       ground over the mountains and shows a false thaw there
"""

import logging

log = logging.getLogger(__name__)

# ---- how close to a flood limit is worth saying out loud -------------------
OF_LOW_WATCH = 0.70            # 70% of the low flood limit: worth watching
OF_LOW_ALERT = 0.90            # 90%: worth acting on
RESERVOIR_ROOM_FT = 15.0       # less freeboard than this, with inflow rising, is worth saying

# ---- snowmelt --------------------------------------------------------------
# Melt is read from the forecast's 2 m temperature, NOT from 850 hPa. The 850 hPa surface stands
# about 1,460 m up, so over higher ground it is below the surface and the model reports an
# extrapolated, unphysical value: on 3 Dec 2026 it gave +8.8 degC over Hunza while the 2 m field
# gave -14.4 degC. Reading melt off 850 hPa invented a thaw in the Karakoram. The 2 m field is a
# real surface field everywhere, so melt can now be judged at any height.
#
# Method: the degree-day approach, which is what glaciology uses to turn temperature into melt
# (Braithwaite 1995, J. Glaciol. 41, 153; Hock 2003, J. Hydrol. 282, 104). It takes the DAILY MEAN
# temperature, which is why district_reports.TEMP2M averages the day rather than taking its peak.
# A district's average temperature belongs at its average ground height, so it is carried to each
# snow height band with the ICAO standard lapse rate before asking which bands are above freezing.
# NCOP stops at "this much snow is above freezing": turning that into cubic metres needs a
# degree-day factor calibrated per basin, which Pakistan does not have published.
LAPSE_C_PER_KM = 6.5           # ICAO standard atmosphere
# MODIS's 8-day maximum snow extent takes bright ground for snow: it put 112 km2 of "snow" in
# Bahawalnagar, a Punjab desert district at about 150 m, on 3 Dec 2026. Snow does not lie below
# 1,000 m in Pakistan outside an exceptional event, so that is where melt starts being counted.
MELT_MIN_ELEV_M = 1000
# MOD10A2 is an 8-day composite and reaches NCOP several days after its window closes, so the snow
# being melted was mapped a week or more ago and some of it has already gone. The age is therefore
# stated in every melt signal and lowers its confidence; past MELT_SNOW_MAX_AGE_D the map is too
# old to support the claim at all and nothing is said.
MELT_SNOW_FRESH_D = 8
MELT_SNOW_MAX_AGE_D = 21
MELT_KM2_MIN = 25.0            # ignore slivers: MODIS cells are ~1.6 km and 8 days old
MELT_KM2_BIG = 200.0           # this much melting at once is worth the second level

# Road impact levels that mean the road is actually affected (ROAD_SPECS labels).
SNOW_BLOCKED, SNOW_HARD = 4, 3
KM_MIN = 1.0                   # ignore stretches under a kilometre: inside the sampling step's noise


def _km(rec, lvl):
    """km of a road at exactly this impact level, 0 when the record does not reach it."""
    km = rec.get("km") or []
    return float(km[lvl]) if len(km) > lvl else 0.0


def _days_since(iso_date):
    """Whole days from an ISO date to today, or None when it cannot be read."""
    if not iso_date:
        return None
    try:
        from datetime import date, datetime as _dt
        return (date.today() - _dt.fromisoformat(str(iso_date)[:10]).date()).days
    except (ValueError, TypeError):
        return None


def _snow_below(hist, bin_m, cap_m):
    """km2 of snow-covered ground below cap_m, from the 500 m height bands in the snow report.
    The band the cap falls inside is shared pro rata rather than counted whole or dropped."""
    total = 0.0
    for b, km2 in enumerate(hist or []):
        try:
            km2 = float(km2)
        except (TypeError, ValueError):
            continue
        low, high = b * bin_m, (b + 1) * bin_m
        if cap_m >= high:
            total += km2
        elif cap_m > low:
            total += km2 * (cap_m - low) / bin_m
    return total


def _stretch_txt(stretches, unit=""):
    """'24 km between Jukulgar and Shimshal (up to 2,785 m)' for the worst two stretches."""
    out = []
    for s in (stretches or [])[:2]:
        if (s.get("km") or 0) < KM_MIN:
            continue
        where = ""
        a, b = s.get("from"), s.get("to")
        if a and b and a != b:
            where = f" between {a} and {b}"
        elif a or b:
            where = f" at {a or b}"
        high = f", up to {s['elev_max']:,} m" if s.get("elev_max") else ""
        out.append(f"{s['km']:,.0f} km{where}{high}")
    return "; ".join(out)


def _road_name(road_list, key):
    try:
        r = road_list[int(key)]
    except (ValueError, IndexError, TypeError):
        return None
    name = r.get("name") or r.get("code") or None
    kind = (r.get("kind") or "").strip()
    return f"{name} ({kind})" if name and kind and kind.lower() not in (name or "").lower() else name


def _lead_days(doc, lead_of):
    """[(frame index, lead in days)] for frames inside the board's window."""
    out = []
    for fi, f in enumerate(doc.get("frames") or []):
        lead = lead_of(f["date"])
        if lead is not None and 0 <= lead <= 6:
            out.append((fi, lead))
    return out


# ====================================================================== roads
def _roads(docs, lead_of):
    """Signals for roads: blocked by snow, avalanche onto the road, landslide or rockfall, ice.

    Everything comes from the `road_impact` block the ECMWF district reports already build, so each
    signal can name the stretch, the districts and the height without touching a map or a dataset."""
    out = []
    plans = (
        ("ecmwf_snowfall", "snow_road", 0.95),
        ("ecmwf_total_precip", "landslide_road", 0.95),
        ("ecmwf_precip_type", "ice_road", 0.9),
    )
    for key, kind, conf_scale in plans:
        doc = docs.get(key)
        if not doc:
            continue
        road_list = doc.get("road_list") or []
        for fi, lead in _lead_days(doc, lead_of):
            try:
                roads = ((doc["records"][fi].get("road_impact") or {}).get("roads")) or {}
            except (IndexError, KeyError, TypeError):
                continue
            for rkey, rec in roads.items():
                name = _road_name(road_list, rkey)
                if not name:
                    continue
                for sig in _road_signals(kind, rec, name, lead, conf_scale):
                    out.append(sig)
    return out


def _road_signals(kind, rec, name, lead, conf_scale):
    """The chain statements for one road on one day."""
    out = []
    where = [w for w in (rec.get("where") or []) if w]
    if kind == "snow_road":
        blocked, hard = _km(rec, SNOW_BLOCKED), _km(rec, SNOW_HARD)
        high = float(rec.get("km_high") or 0)
        if blocked >= KM_MIN or hard >= KM_MIN:
            lvl = 4 if blocked >= KM_MIN else 3
            what = (f"{name}: {blocked:,.0f} km likely blocked by snow" if blocked >= KM_MIN
                    else f"{name}: {hard:,.0f} km passable only with chains or 4x4")
            if blocked >= KM_MIN and hard >= KM_MIN:
                what += f", a further {hard:,.0f} km hard going"
            why = f"up to {rec.get('max')} mm of snow as water in a day"
            if high >= KM_MIN:
                why += f"; {high:,.0f} km of it above 2,000 m"
            out.append(_sig("snow_road", lvl, lead, what, where, why,
                            _stretch_txt(rec.get("stretches")), 0.9 * conf_scale,
                            mag=max(blocked, hard)))
        av_warn, av_watch = float(rec.get("km_av_warning") or 0), float(rec.get("km_av_watch") or 0)
        if av_warn >= KM_MIN or av_watch >= KM_MIN:
            lvl = 3 if av_warn >= KM_MIN else 2
            km = av_warn if av_warn >= KM_MIN else av_watch
            word = "likely" if av_warn >= KM_MIN else "possible"
            out.append(_sig("avalanche_road", lvl, lead,
                            f"{name}: snow slides onto the road {word} along {km:,.0f} km", where,
                            "new snow over 3 days on avalanche terrain (30 cm critical, 10 cm in poor conditions)",
                            _stretch_txt(rec.get("danger_stretches")), 0.75 * conf_scale, mag=km))
    elif kind == "landslide_road":
        ls_warn, ls_watch = float(rec.get("km_ls_warning") or 0), float(rec.get("km_ls_watch") or 0)
        if ls_warn >= KM_MIN or ls_watch >= KM_MIN:
            lvl = 3 if ls_warn >= KM_MIN else 2
            km = ls_warn if ls_warn >= KM_MIN else ls_watch
            word = "likely" if ls_warn >= KM_MIN else "possible"
            extra = []
            if float(rec.get("km_rockfall") or 0) >= KM_MIN:
                extra.append(f"{rec['km_rockfall']:,.0f} km also prone to rockfall")
            if float(rec.get("km_unstable") or 0) >= KM_MIN:
                extra.append(f"{rec['km_unstable']:,.0f} km on slopes already marginal")
            ratio = rec.get("id_ratio")
            why = f"rain reaches {ratio:.0%} of the landslide threshold for this ground" if ratio else "rain on landslide-prone ground"
            if extra:
                why += "; " + ", ".join(extra)
            out.append(_sig("landslide_road", lvl, lead,
                            f"{name}: landslides {word} along {km:,.0f} km", where, why,
                            _stretch_txt(rec.get("danger_stretches")), 0.75, mag=km))
        flood_km = _km(rec, 3) + _km(rec, 4)
        if flood_km >= KM_MIN:
            out.append(_sig("water_road", 3 if _km(rec, 4) >= KM_MIN else 2, lead,
                            f"{name}: {flood_km:,.0f} km with water over the road or washouts likely", where,
                            f"up to {rec.get('max')} mm of rain in a day",
                            _stretch_txt(rec.get("stretches")), 0.85, mag=flood_km))
    elif kind == "ice_road":
        ice = _km(rec, 4)
        if ice >= KM_MIN:
            out.append(_sig("ice_road", 3, lead, f"{name}: {ice:,.0f} km of ice glaze likely - the most slippery case",
                            where, "freezing rain or freezing drizzle forecast (NWS ice-storm criteria)",
                            _stretch_txt(rec.get("stretches")), 0.7, mag=ice))
    return out


# ================================================================== fog on the roads
# The ONE road signal that does not come from a district report. Snow, snow slides, landslides
# and ice all ride on ROAD_SPECS + road_impacts(), which the ECMWF reports already build; the fog
# lane has no report of its own, so board_susceptibility.fog_road_summary() prepares the numbers
# (both networks, every district, every forecast day, 0.09 s) and this turns them into sentences.
# Nothing is measured here, exactly as nothing is measured anywhere else in this module.
#
# WHY THE TWO NETWORK FIGURES ARE NEVER ADDED
# OpenStreetMap's trunk/primary/secondary set COVERS the national corridors - the N-5 appears in
# it as "Grand Trunk Road" - so the two counts overlap. osm_road_points.py keeps them apart on
# purpose ("a card must be able to say which it is quoting"), and so does the wording below: the
# named national stretch leads, because that is the one with an official code and an operator who
# can be called, and the wider figure follows as its own count.
#
# WHY A MODERATE-CHANCE ROW IS WRITTEN BUT RARELY READ
# It is filed at level 1, and board_outlook quotes nothing under level 2. That is deliberate and
# matches the board's own fog lane, which raises an Advisory on the high-chance class and only a
# Watch on the weaker evidence. Measured on the 28 Dec 12Z run, the moderate class carried 0 km
# on all five days of either network, so this costs a row almost no reader will ever see rather
# than a claim the lane would not make.
FOG_ROAD_HIGH, FOG_ROAD_MODERATE = 2, 1        # hazard_fog.pixel_levels' own per-pixel classes
FOG_ROAD_CONF = 0.7                            # the index is a FORECAST of conditions, not a sighting
FOG_ROAD_WIDER = "trunk, primary and secondary road"
# Worth a SENTENCE, which is not the same as worth counting. KM_MIN (1 km) is the sampling step's
# noise floor and is right for the totals the card shows. A sentence has to be locatable, and the
# fog index is computed on the IFS's 25 km cell: under about ten kilometres the honest answer is
# "somewhere in this district", which the sentence already says by naming the district. Without
# this the outlook quoted "2 km of trunk, primary and secondary road likely to have low
# visibility" on a day when 333 km of it was flagged a few districts away.
FOG_ROAD_SAY_KM = 10.0


def _fog_roads(rows, gate_rh=None, fsi_high=None):
    """Signals for roads likely to be in fog, from prepared per-district rows."""
    out = []
    for r in rows or []:
        cls = int(r.get("cls") or 0)
        if cls not in (FOG_ROAD_HIGH, FOG_ROAD_MODERATE):
            continue
        nat = float(r.get("national_km") or 0)
        loc = float(r.get("local_km") or 0)
        if max(nat, loc) < FOG_ROAD_SAY_KM:
            continue
        # "likely" / "possible" are the board's own two words for these two classes, and the noun
        # is visibility rather than closure: NCOP has no road-closure feed and never asserts one.
        word = "likely" if cls == FOG_ROAD_HIGH else "possible"
        nat_roads = [x for x in (r.get("national_roads") or []) if x]
        loc_roads = [x for x in (r.get("local_roads") or []) if x]
        if nat >= KM_MIN:
            lead_txt = (f"{nat_roads[0]}: {nat:,.0f} km" if nat_roads
                        else f"{nat:,.0f} km of national highway")
            what = (f"{lead_txt} {word} to have low visibility"
                    if cls == FOG_ROAD_HIGH else f"{lead_txt} with low visibility {word}")
            if loc >= KM_MIN:
                what += f"; {loc:,.0f} km on the wider {FOG_ROAD_WIDER} network"
        else:
            # The usual case in the fog belt, and the reason the wider network is read at all:
            # Narowal, Sialkot, Mandi Bahauddin and Bhimber carry no national road point at all.
            where_txt = f", mostly {_listed(loc_roads)}" if loc_roads else ""
            what = (f"{loc:,.0f} km of {FOG_ROAD_WIDER} {word} to have low visibility{where_txt}"
                    if cls == FOG_ROAD_HIGH
                    else f"{loc:,.0f} km of {FOG_ROAD_WIDER} with low visibility {word}{where_txt}")
        why = (f"dawn humidity at {gate_rh:g}% or more with a fog index in the published "
               f"{'high' if cls == FOG_ROAD_HIGH else 'moderate'}-chance class"
               f"{f' (under {fsi_high:g} is high chance)' if fsi_high else ''}"
               if gate_rh else "saturated, stable air at dawn over the road")
        if nat >= KM_MIN and loc >= KM_MIN:
            why += "; the two networks overlap and are counted separately, so the figures are not added"
        detail = _listed(nat_roads + [x for x in loc_roads if x not in nat_roads][:2]) or None
        out.append(_sig("fog_road", 2 if cls == FOG_ROAD_HIGH else 1, r.get("day"),
                        what, [r.get("district")], why, detail, FOG_ROAD_CONF,
                        mag=max(nat, loc)))
    return out


def _listed(items):
    """'A and B', 'A, B and C' - the same joining the outlook uses."""
    xs = [str(x) for x in items if x]
    if not xs:
        return ""
    if len(xs) == 1:
        return xs[0]
    return f"{', '.join(xs[:-1])} and {xs[-1]}"


def _sig(kind, lvl, day, what, where, why, detail, conf, mag=None):
    """One signal. `mag` is HOW BIG it is in its own unit - kilometres for a road, left out where
    a kind has no size - and exists so that a consumer picking one signal of a kind can pick the
    worst rather than the first it happens to meet. See board_outlook._records."""
    sig = {"k": kind, "lvl": int(lvl), "day": day, "what": what, "where": list(where or []),
           "why": why, "detail": detail or None, "conf": round(float(conf), 2)}
    if mag is not None:
        sig["mag"] = round(float(mag), 1)
    return sig


# ====================================================================== water
def _water(flood):
    """Barrages against FFD's own flood limits, reservoir freeboard, and the two assisting models.

    FFD is the authority on river flows, so nothing here re-derives a flow: it reads the reading and
    compares it with the limit FFD publishes for that site."""
    out = []
    if not flood:
        return out
    tiers = flood.get("levels") or ["NORMAL", "ELEVATED", "ALERT", "WARNING", "SEVERE"]
    for s in flood.get("stations") or []:
        name, river = s.get("name"), s.get("river")
        limits, of_low, tier = s.get("limits"), s.get("of_low"), s.get("tier")
        districts = [d for d in (s.get("districts") or []) if d]
        q = s.get("q") if s.get("q") is not None else s.get("inflow")
        if not name or q is None:
            continue
        if not limits:
            continue                                  # 3 of 25 FFD sites publish no flood limits
        if tier and int(tier) >= 1:                    # already over a published flood limit
            label = tiers[min(int(tier), len(tiers) - 1)]
            out.append((districts, _sig("barrage", min(int(tier) + 1, 4), 0,
                                        f"{name} on the {river}: {label.lower()} flood - {q:,.0f} cusecs",
                                        districts, f"past its published limit of {limits.get('low'):,.0f} cusecs",
                                        f"trend {str(s.get('trend') or '').lower() or 'unknown'}", 0.9)))
        elif of_low is not None and float(of_low) >= OF_LOW_WATCH:
            frac = float(of_low)
            lvl = 2 if frac >= OF_LOW_ALERT else 1
            out.append((districts, _sig("barrage", lvl, 0,
                                        f"{name} on the {river}: {q:,.0f} cusecs, {frac:.0%} of its low flood limit",
                                        districts,
                                        f"low flood starts at {limits.get('low'):,.0f} cusecs",
                                        f"trend {str(s.get('trend') or '').lower() or 'unknown'}", 0.9)))
        # FFD's own skilful short outlook for this site, where it has one
        for lead in (s.get("outlook") or {}).get("leads") or []:
            if lead.get("status") != "ok" or lead.get("q") is None or not limits.get("low"):
                continue
            frac = float(lead["q"]) / float(limits["low"])
            if frac >= OF_LOW_WATCH:
                out.append((districts, _sig("barrage", 2 if frac >= OF_LOW_ALERT else 1, int(lead.get("lead") or 0),
                                            f"{name} on the {river}: {lead['q']:,.0f} cusecs expected, {frac:.0%} of its low flood limit",
                                            districts, "FFD site outlook", None, 0.7)))
    for r in flood.get("reservoirs") or []:
        room, name = r.get("room_ft"), r.get("name")
        if room is None or not name:
            continue
        rising = ((r.get("inflow_outlook") or {}).get("pct") or 0) > 100
        if float(room) <= RESERVOIR_ROOM_FT:
            out.append(([], _sig("reservoir", 2 if rising else 1, 0,
                                 f"{name}: {float(room):,.1f} ft of freeboard left",
                                 [], f"inflow {r.get('inflow'):,.0f} cusecs against outflow {r.get('outflow'):,.0f} cusecs"
                                 + (" and the inflow outlook is above normal" if rising else ""), None, 0.85)))
    g = flood.get("glofas") or {}
    if g.get("status") == "valid" and (g.get("above") or 0) > 0:
        out.append(([], _sig("glofas", 2, None,
                             f"GloFAS: {g['above']} river points above their flood threshold within {g.get('days_ahead')} days",
                             [], f"run {g.get('run')}, assists FFD - it does not override it", None, 0.6)))
    fh = flood.get("floodhub") or {}
    if fh.get("status") == "valid" and ((fh.get("counts") or {}).get("flooding") or fh.get("flooding")):
        n = (fh.get("counts") or {}).get("flooding") or fh.get("flooding")
        out.append(([], _sig("floodhub", 2, None, f"Google Flood Hub: flooding flagged at {n} point(s)",
                             [], "assists FFD - it does not override it", None, 0.6)))
    return out


# ====================================================================== snow and ice melt
def _melt(docs, flood, lead_of, meta):
    """Lying snow plus air temperature above freezing -> meltwater into the streams below.

    This is deliberately modest. NCOP can say that snow is lying, that the air at mountain level is
    above freezing and that the rivers below are rising - all measured or forecast. It still does not
    claim a glacial lake outburst from melt conditions alone: melt says a lake is being fed, not that
    it is about to break out. What it can now do is check those conditions against the gauges, which
    report again through PMD's Parameters API (`pmd_params`) after the GCOP relay went silent."""
    out = []
    # Said first, and on its own terms: how much of the glacial-lake network is watching does not
    # depend on whether today's snow or temperature forecast happens to have arrived.
    glof = (flood or {}).get("glof") or {}
    gauges = (glof.get("water_level") or {}) if isinstance(glof.get("water_level"), dict) else {}
    n_gauge, reporting = gauges.get("stations") or 0, gauges.get("reporting") or 0
    if glof.get("stations") and not glof.get("online"):
        out.append((None, _sig("glof_blind", 1, None,
                               f"No glacial-lake sensor is reporting: 0 of {glof['stations']} are online",
                               [], "melt conditions cannot be checked against lake levels, and a "
                                   "glacial-lake flood would arrive with no warning from these gauges",
                               None, 0.9)))
    elif n_gauge and reporting < 0.6 * n_gauge:
        # Partly blind is its own state, and worth saying: the gauges that are reporting cover only
        # their own valleys, so a quiet network is not the same as a quiet mountain.
        out.append((None, _sig("glof_blind", 1, None,
                               f"Only {reporting} of {n_gauge} glacial-lake gauges are reporting",
                               [], f"the other {n_gauge - reporting} have sent nothing for over "
                                   f"{glof.get('inactive_after_hours', 48)} hours, so their valleys are "
                                   "unwatched; a gauge that is silent is not a gauge that is calm",
                               None, 0.8)))
    t2m = docs.get("ecmwf_temp_2m")
    snow_doc = docs.get("ecmwf_snowfall")
    cover = ((snow_doc or {}).get("snow_cover") or {}) if snow_doc else {}
    by_elev, bin_m = cover.get("by_elev") or {}, float(cover.get("elev_bin_m") or 0)
    elev_mean = cover.get("elev_mean") or {}
    if not t2m or not by_elev or not bin_m or not elev_mean:
        return out
    age_d = _days_since(cover.get("modis_to"))
    if age_d is not None and age_d > MELT_SNOW_MAX_AGE_D:
        return out
    first = {}                                   # district -> earliest frame that melts, and how much
    for fi, lead in _lead_days(t2m, lead_of):
        try:
            rec = t2m["records"][fi]
        except (IndexError, KeyError, TypeError):
            continue
        vals = rec.get("mean") or []             # district average of the day's mean temperature
        for i, hist in by_elev.items():
            try:
                idx, t = int(i), vals[int(i)]
                base = float(elev_mean[i])
            except (ValueError, TypeError, IndexError, KeyError):
                continue
            if t is None or idx in first:
                continue
            # The district average belongs at the district's average ground height; carry it to
            # each snow band with the standard lapse rate and count the bands above freezing.
            zero = base + (float(t) / LAPSE_C_PER_KM) * 1000.0
            km2 = _snow_below(hist, bin_m, zero) - _snow_below(hist, bin_m, MELT_MIN_ELEV_M)
            if km2 < MELT_KM2_MIN:
                continue
            first[idx] = (lead, km2, float(t), zero, base)
    for idx, (lead, km2, t, zero, base) in first.items():
        out.append((idx, _sig("snowmelt", 2 if km2 >= MELT_KM2_BIG else 1, lead,
                              f"About {km2:,.0f} km² of lying snow is below the freezing level - "
                              f"meltwater will add to the streams below",
                              [meta[idx]["name"]] if idx < len(meta) else [],
                              f"freezing level near {zero:,.0f} m: the day averages {t:.0f} °C at 2 m "
                              f"over ground averaging {base:,.0f} m, carried up at 6.5 °C per km. "
                              f"Snow from MODIS's 8-day maximum extent to {cover.get('modis_to')}"
                              + (f", {age_d} days ago - some of it will already have gone"
                                 if age_d and age_d > MELT_SNOW_FRESH_D else "")
                              + ", and that product over-reads bright ground",
                              None, 0.55 if not age_d or age_d <= MELT_SNOW_FRESH_D else 0.4)))
    return out


# ====================================================================== assembly
# ====================================================================== runoff and wet ground
# Runoff answers the question the rain layer cannot: of the rain that falls, how much the ground
# will not take in. That is the part which reaches streams, drains and low ground within hours, so
# it is the flash-flood quantity. Soil wetness is the state the ground is already in when the rain
# lands, and it is reported as context on the runoff rather than as an alarm of its own.
#   Balsamo et al. (2009), J. Hydrometeorol. 10, 623 - H-TESSEL runoff generation
#   Brocca et al. (2010), J. Hydrol. 387, 24 - antecedent soil moisture and runoff
#   Bogaard & Greco (2016), WIREs Water 3, 439 - hydrological triggering of landslides
RUNOFF_WATCH_MM = 10.0         # district-average runoff in a day worth saying out loud
RUNOFF_ALERT_MM = 25.0
SOIL_WET = 0.35                # m3/m3 in the top 7 cm: wet enough that the next rain mostly runs off


def _runoff(docs, lead_of, meta):
    """Rain the ground will not absorb -> water arriving in streams and low ground."""
    out = []
    ro, soil = docs.get("ecmwf_runoff"), docs.get("ecmwf_soil_moisture")
    if not ro:
        return out
    wet_by_date = {}
    if soil:
        for fi, f in enumerate(soil["frames"]):
            wet_by_date[f["date"]] = soil["records"][fi].get("mean") or []
    first = {}
    for fi, lead in _lead_days(ro, lead_of):
        try:
            rec = ro["records"][fi]
            date = ro["frames"][fi]["date"]
        except (IndexError, KeyError, TypeError):
            continue
        for i, mm in enumerate(rec.get("mean") or []):
            if mm is None or mm < RUNOFF_WATCH_MM or i in first:
                continue
            wet = (wet_by_date.get(date) or [None] * (i + 1))[i] if wet_by_date else None
            first[i] = (lead, float(mm), wet)
    for i, (lead, mm, wet) in first.items():
        why = ("rain and melt the ground cannot take in, from the forecast model's land-surface "
               "scheme; it is water arriving, not a river-flow forecast")
        if wet is not None:
            why += (f". The top of the soil is already wet ({wet:.2f} m³/m³), so more of the next "
                    f"rain will run off" if wet >= SOIL_WET
                    else f". The top of the soil is dry ({wet:.2f} m³/m³), which will soak up some of it")
        out.append((i, _sig("runoff", 2 if mm >= RUNOFF_ALERT_MM else 1, lead,
                            f"About {mm:.0f} mm of the day's rain will run off rather than soak in - "
                            f"water reaching streams, drains and low ground",
                            [meta[i]["name"]] if i < len(meta) else [], why, None, 0.6)))
    return out


ORDER = ["barrage", "reservoir", "runoff", "snow_road", "avalanche_road", "landslide_road", "water_road",
         "ice_road", "fog_road", "snowmelt", "glofas", "floodhub", "glof_blind"]
KIND_LABEL = {
    "barrage": "River flow at a barrage", "reservoir": "Reservoir storage",
    "snow_road": "Road blocked by snow", "avalanche_road": "Snow slides onto a road",
    "landslide_road": "Landslides onto a road", "water_road": "Water over a road",
    "ice_road": "Ice on a road", "fog_road": "Low visibility on roads",
    "snowmelt": "Snowmelt into the streams",
    "glofas": "GloFAS river outlook", "floodhub": "Google Flood Hub",
    "runoff": "Water running off the ground", "glof_blind": "Glacial-lake sensors",
}


def build(docs, flood, lead_of, meta, name_index, fog_roads=None, fog_gate=None):
    """(per-district {index: [signal]}, national [signal]). Pure composition - no network, no Earth Engine.

    `fog_roads` are the rows board_susceptibility.fog_road_summary() prepares; absent or empty
    simply means no fog road sentences this build, which is what a cold fog cache gives. It is an
    argument rather than something read here because this module composes from documents already
    built and touches no dataset of its own - the one rule it has.
    `fog_gate` is (RH_GATE, FSI_HIGH) from hazard_fog, so the reason sentence quotes the live
    thresholds instead of a second copy of them that could drift."""
    per, national = {}, []

    def add(district_names, sig, direct=None):
        hit = False
        for nm in district_names or []:
            i = name_index.get((nm or "").strip().lower())
            if i is not None:
                per.setdefault(i, []).append(sig)
                hit = True
        if direct is not None:
            per.setdefault(direct, []).append(sig)
            hit = True
        if not hit:
            national.append(sig)

    try:
        for sig in _roads(docs, lead_of):
            add(sig.get("where"), sig)
    except Exception:
        log.warning("situation: road signals failed", exc_info=True)
    try:
        gate = tuple(fog_gate or (None, None))[:2]
        for sig in _fog_roads(fog_roads, *gate):
            add(sig.get("where"), sig)
    except Exception:
        log.warning("situation: fog road signals failed", exc_info=True)
    try:
        for districts, sig in _water(flood):
            add(districts, sig)
    except Exception:
        log.warning("situation: water signals failed", exc_info=True)
    try:
        for idx, sig in _runoff(docs, lead_of, meta):
            add(None, sig, direct=idx)
    except Exception:
        log.warning("situation: runoff signals failed", exc_info=True)
    try:
        for idx, sig in _melt(docs, flood, lead_of, meta):
            # By index only: a melt signal's "where" is the district's own name, so passing both
            # would file the same signal twice under the same district.
            add(None, sig, direct=idx if isinstance(idx, int) else None)
    except Exception:
        log.warning("situation: melt signals failed", exc_info=True)

    rank = {k: n for n, k in enumerate(ORDER)}
    key = lambda s: (-s["lvl"], s["day"] if s["day"] is not None else 99, rank.get(s["k"], 99))
    for i in per:
        per[i] = sorted(per[i], key=key)[:8]
    national.sort(key=key)
    # One national line per kind, worst first, so the summary does not repeat 30 road rows.
    seen, summary = set(), []
    for s in sorted([x for v in per.values() for x in v] + national, key=key):
        if s["k"] in seen:
            continue
        seen.add(s["k"])
        summary.append(s)
    return per, national[:40], summary


# Which of these effects are about a ROAD. Declared rather than inferred from the "_road" suffix:
# the alert sheet's road annex lists exactly these and nothing else, and a barrage reading under
# a heading that says "roads this hazard reaches" would be a plain mistake.
ROAD_KINDS = [k for k in ORDER if k.endswith("_road")]


def labels():
    return {"kinds": KIND_LABEL, "order": ORDER, "road_kinds": ROAD_KINDS}
