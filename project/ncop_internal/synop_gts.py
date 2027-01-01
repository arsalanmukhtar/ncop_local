# project/ncop_internal/synop_gts.py
# ---------------------------------------------------------------------------
# PMD's SYNOP station reports from the weather services that republish them, so
# that NCOP does not depend on one volunteer-run site (Ogimet) for its stations.
#
# PMD sends every report to the WMO's Global Telecommunication System, as
# bulletins headed S?PK?? OPKC. National centres make that traffic public:
#
#   DWD   opendata.dwd.de - all GTS SYNOP as raw text, one file every 6 minutes,
#         kept for a day. Has the HISTORY the 24 h rain, maximum and minimum need.
#   NOAA  tgftp.nws.noaa.gov - the newest copy of each bulletin only. Current
#         conditions, little history. The last resort.
#
# Both are FM-12 text, which pmd_live.decode_synop already reads (WMO-No. 306, Manual
# on Codes, Volume I.1, FM 12 SYNOP; bulletin headings: WMO-No. 386, Manual on the GTS).
#
# WHY DWD IS READ FIRST AND OGIMET SECOND - MEASURED 1 Jan 2027, 24 HOURS
#   DWD had 45 Pakistani stations, all reporting within 3 hours; Ogimet had the same
#   45. Of 315 reports in both, 74 differed, and DWD's was the original each time:
#   Ogimet rebuilds some reports from their binary form and drops calm wind and the
#   6-hour rain in doing so. Everything else, 24 h rain included, was identical.
#   Ogimet did list 15 more stations, so it still fills in what DWD lacks.
#
# WHAT WOULD GO WRONG WITHOUT CARE
#   * A bulletin is stamped with the day of the month and the hour, never the month
#     or year. NOAA leaves dead bulletins online for years - one Pakistani file
#     dates from November 2016 - so each is dated against its file's own timestamp
#     and dropped if it does not fit.
#   * Ship reports contain position groups such as 41598, identical to Jhelum's
#     station number. Only land bulletins (AAXX) under a Pakistani heading are read.
#   * Numbers 43533 and 43563 are Garhi Dopatta and Kotli in PMD Monitor's list, but on
#     the GTS 43533 is an airport in the MALDIVES (bulletin VRMM). NCOP showed its 31 degC
#     as Azad Kashmir's in January. Pakistan's own block on the GTS is 41500-41799.
#   * A report can arrive twice, late (RRA) or corrected (CCA). The correction wins.
#
# WIS2, the WMO's replacement for the GTS, carries PMD's SYNOP too, but by MQTT
# subscription: a process that must stay connected. Worth doing when the GTS
# copies are retired, not before.
# ---------------------------------------------------------------------------
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

log = logging.getLogger(__name__)

UA = {"User-Agent": "NCOP-weather-client/1.0"}
TIMEOUT = (10, 30)
WORKERS = 4
OGIMET_EVERY_S = 3600 - 60                         # a minute short, so an hourly reader is not put off twice
DWD = "https://opendata.dwd.de/weather/weather_reports/synoptic/international/"
NOAA = "https://tgftp.nws.noaa.gov/data/raw/"
# Every Pakistani bulletin seen in a day of GTS traffic: SM main, SI intermediate, SN other hours.
NOAA_FILES = ("sm/smpk01.opkc..txt", "sm/smpk20.opkc..txt", "sm/smpk21.opkc..txt", "sm/smpk40.opkc..txt",
              "sm/smpk59.opkc..txt", "si/sipk01.opkc..txt", "si/sipk20.opkc..txt", "si/sipk21.opkc..txt",
              "si/sipk40.opkc..txt")
LABEL = {"ogimet": "PMD SYNOP via WMO GTS (Ogimet)", "dwd": "PMD SYNOP via WMO GTS (DWD open data)",
         "noaa": "PMD SYNOP via WMO GTS (NOAA gateway)"}
LATE = timedelta(hours=30)                         # how long after its hour a report may still be filed

PAKISTAN = re.compile(r"41[567]\d\d")               # the WMO numbers that are really Pakistan's
_FILE = re.compile(r'href="(gda01-synop-(\d{12})\.txt)"')
_HEAD = re.compile(r"\b(S[MIN]PK\d\d) ([A-Z]{4}) (\d{6})(?: ([A-Z]{3}))?\s")
_ANY_HEAD = re.compile(r"[\x01\x03]|\b[A-Z]{4}\d\d [A-Z]{4} \d{6}\b")
_BLOCK = re.compile(r"AAXX\s+(\d\d)(\d\d)([\d/])\s(.*?)(?=AAXX|\Z)", re.S)


def _when(day, hour, ref):
    """The UTC hour a 'YYGG' group means, given when the file carrying it was written; else None."""
    for back in range(3):
        d = ref - timedelta(days=back)
        if d.day == day and hour < 24:
            t = datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)
            if timedelta(hours=-1) <= ref - t <= LATE:
                return t
    return None


def parse_bulletins(text, ref):
    """Raw GTS text -> [(station, UTC time, correction rank, 'AAXX ...' report)] for Pakistan's stations."""
    out = []
    for h in _HEAD.finditer(text):
        nxt = _ANY_HEAD.search(text, h.end())
        body = text[h.end():nxt.start() if nxt else len(text)]
        bbb = h.group(4) or ""
        rank = 1 + ord(bbb[2]) - ord("A") if bbb.startswith("CC") else 0
        for b in _BLOCK.finditer(body):
            when = _when(int(b.group(1)), int(b.group(2)), ref)
            if when is None:
                continue
            for rep in b.group(4).split("="):
                g = rep.split()
                if len(g) > 2 and PAKISTAN.fullmatch(g[0]):   # two groups is "41640 NIL": no report, never a correction
                    out.append((g[0], when, rank, f"AAXX {b.group(1)}{b.group(2)}{b.group(3)} " + " ".join(g)))
    return out


def collect(parts):
    """{station: [decoded, newest first]}: one report per station and hour, the latest correction."""
    from .pmd_live import decode_synop
    best = {}
    for sid, when, rank, text in parts:            # in the order filed, so a later copy replaces an equal one
        if rank >= best.get((sid, when), (-1,))[0]:
            best[(sid, when)] = (rank, text)
    by = {}
    for (sid, when), (_, text) in best.items():
        d = decode_synop(text, when)
        if d:
            by.setdefault(sid, []).append(d)
    for v in by.values():
        v.sort(key=lambda d: d["time"], reverse=True)
    return by


# ------------------------------------------------------------------ DWD
_files = {}                                        # file name -> its Pakistani reports (almost always none)
_files_lock = threading.Lock()


def _dwd_file(http, name, ref):
    r = http.get(DWD + name, headers=UA, timeout=TIMEOUT)
    if r.status_code == 404:                       # aged out between the listing and now
        return name, []
    r.raise_for_status()
    return name, parse_bulletins(r.content.decode("latin-1"), ref)


def dwd(now, hours=26):
    """A day of reports. The first call reads about 250 small files (5.5 MB, ~10 s); each file is
    remembered, so an hour later only the ten new ones are fetched."""
    http = requests.Session()                      # one connection per worker: 250 files in ~10 s, not 60
    r = http.get(DWD, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    jobs = []
    for name, stamp in sorted(set(_FILE.findall(r.text))):
        ref = datetime.strptime(stamp, "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        if now - ref <= timedelta(hours=hours):
            jobs.append((name, ref))
    if not jobs:
        raise ValueError("DWD lists no recent SYNOP files")
    with _files_lock:
        with ThreadPoolExecutor(WORKERS) as ex:
            _files.update(ex.map(lambda j: _dwd_file(http, *j), [j for j in jobs if j[0] not in _files]))
        keep = {n for n, _ in jobs}
        for n in [n for n in _files if n not in keep]:
            del _files[n]
        http.close()
        return collect([p for n, _ in jobs for p in _files[n]])


# ------------------------------------------------------------------ together
_ogi = {"at": 0.0, "by": None}


def _ogimet():
    """Ogimet, never more than once an hour however often the others are read: it is a volunteer's
    server, and its help page allows scripts on the condition that they do not abuse it. A failure
    waits out the hour too, on the last good copy; the reader drops reports as they age past 26 h."""
    from .pmd_live import _fetch_ogimet
    if time.time() - _ogi["at"] >= OGIMET_EVERY_S:
        _ogi["at"] = time.time()
        try:
            _ogi["by"] = _fetch_ogimet()
        except Exception as e:                     # noqa: BLE001
            log.warning("Ogimet failed; not asked again for an hour: %s", e)
    if _ogi["by"] is None:
        raise RuntimeError("no answer in the last hour")
    return _ogi["by"]


def merge(feeds):
    """{station: [reports, newest first]} from [(name, feed)], best feed first. Report by report: for
    one station and hour the first feed's text is used whole, so values are never mixed."""
    best = {}
    for name, by in feeds:
        for sid, reps in by.items():
            if PAKISTAN.fullmatch(sid):
                for d in reps:
                    best.setdefault((sid, d["time"]), {**d, "via": name})
    out = {}
    for (sid, _), d in best.items():
        out.setdefault(sid, []).append(d)
    for v in out.values():
        v.sort(key=lambda d: d["time"], reverse=True)
    return out


def reports():
    """Every Pakistani SYNOP of the last 26 hours. Raises only when no route at all answers."""
    now = datetime.now(timezone.utc)
    feeds, failed = [], []

    def take(name, fn):
        try:
            by = fn()
            if by:
                feeds.append((name, by))
                return
            failed.append(f"{name}: no Pakistani reports")
        except Exception as e:                     # noqa: BLE001 - the next route is the remedy
            failed.append(f"{name}: {type(e).__name__}: {str(e)[:80]}")
            log.warning("SYNOP route %s failed: %s", name, e)

    take("dwd", lambda: dwd(now))
    take("ogimet", _ogimet)
    if not feeds:
        take("noaa", lambda: noaa(now))
    if not feeds:
        raise RuntimeError("; ".join(failed))
    return merge(feeds)


# ------------------------------------------------------------------ NOAA
def _noaa_file(name):
    r = requests.get(NOAA + name, headers=UA, timeout=TIMEOUT)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    ref = parsedate_to_datetime(r.headers["Last-Modified"])
    return parse_bulletins(r.content.decode("latin-1"), ref)


def noaa(now, hours=26):
    with ThreadPoolExecutor(WORKERS) as ex:
        parts = [p for ps in ex.map(_noaa_file, NOAA_FILES) for p in ps]
    return collect([p for p in parts if now - p[1] <= timedelta(hours=hours)])
