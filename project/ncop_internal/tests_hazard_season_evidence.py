# project/ncop_internal/tests_hazard_season_evidence.py
# ---------------------------------------------------------------------------
# The hazard seasons must stay backed by evidence that says what it is cited
# for. These tests exist because an audit on 8 Dec 2026 found several that did
# not: a Nepal rainfall-threshold study standing in for Pakistan's landslide
# season, European avalanche tables for the Karakoram, a global sea-surface
# temperature threshold for Arabian Sea cyclone seasonality, the US EPA's AQI
# reporting document for Pakistan's smog season, and three "citations" that
# named no document anyone could check.
#
# The rule enforced here is not "every window must be peer-reviewed" - for
# several hazards no Pakistan seasonality study exists, and pretending
# otherwise would be worse. The rule is that every window must declare what
# its evidence IS, and any window resting on practice rather than published
# work must say so in `gap`.
import re

from django.test import SimpleTestCase

from . import hazard_season as hs

VALID_BASIS = {"peer-reviewed", "official", "both"}

# Phrases that mark a citation nobody can check. Each of these was really in
# the table before the audit.
VAGUE = (
    r"\bacademic inputs\b",
    r"\bassessments following\b",
    r"\bclosure records\b",
    r"\bdepartment (fire )?reports\b",
    r"\bvarious\b",
    r"\bpersonal communication\b",
    r"\binternal\b",
    r"\bTBD\b",
    r"\bsee above\b",
)

# Non-Pakistan work may be cited only where the citation itself says what it is
# for (a definition, a method). These authors were previously cited AS Pakistan
# seasonality evidence and must not return in that role.
BANNED = ("Dahal & Hasegawa", "European Avalanche Warning Services",
          "Dare & McBride", "US EPA", "ICIMOD (2011)")


class EveryHazardDeclaresItsEvidence(SimpleTestCase):
    def test_every_hazard_has_at_least_one_citation(self):
        for h, w in hs.SEASONS.items():
            self.assertTrue(w.get("cites"), f"{h} has no citation")
            for c in w["cites"]:
                self.assertGreater(len(c), 30, f"{h}: citation too short to identify: {c!r}")

    def test_every_hazard_declares_a_basis(self):
        for h, w in hs.SEASONS.items():
            self.assertIn(w.get("basis"), VALID_BASIS, f"{h} has basis {w.get('basis')!r}")

    def test_no_vague_citations(self):
        for h, w in hs.SEASONS.items():
            for c in w["cites"]:
                for pat in VAGUE:
                    self.assertIsNone(re.search(pat, c, re.I),
                                      f"{h}: citation matches /{pat}/ and cannot be checked: {c!r}")

    def test_the_audited_misattributions_do_not_return(self):
        for h, w in hs.SEASONS.items():
            for c in w["cites"]:
                for bad in BANNED:
                    self.assertNotIn(bad, c,
                                     f"{h}: {bad} was removed on 8 Dec 2026 because it does not "
                                     f"support a Pakistan season; see hazard_season.py's note")

    def test_a_window_without_published_evidence_admits_it(self):
        # basis "official" means no Pakistan seasonality study backs the months.
        # That is allowed - but it must be stated, not left for a reader to
        # discover.
        for h, w in hs.SEASONS.items():
            if w.get("basis") == "official" and not hs.year_round(h):
                self.assertTrue(w.get("gap"), f"{h} rests on practice but declares no gap")

    def test_peer_reviewed_citations_carry_a_locator(self):
        # A journal name with a DOI, volume or year - something a reader can
        # follow. Institutional sources are exempt: they are named documents.
        for h, w in hs.SEASONS.items():
            if w.get("basis") not in ("peer-reviewed", "both"):
                continue
            located = [c for c in w["cites"]
                       if re.search(r"doi:|\(\d{4}\)|\b\d{4}\)", c)]
            self.assertTrue(located, f"{h}: no citation carries a DOI or year")


class WindowsMatchTheirCitedEvidence(SimpleTestCase):
    """Spot checks tying specific months to what the cited work actually says."""

    def test_flood_season_is_the_federal_flood_commissions(self):
        # FFC: 1 July - 30 September, readiness from 15 June. June is included
        # for readiness and because 2022 began in mid-June.
        self.assertEqual(hs.SEASONS["flood"]["months"], (6, 7, 8, 9))
        self.assertTrue(any("Federal Flood Commission" in c
                            for c in hs.SEASONS["flood"]["cites"]))

    def test_cyclone_months_exclude_february_and_april(self):
        # The Oceans 1982-2021 study found no Arabian Sea cyclone activity in
        # February or April; the window must not claim them.
        for m in (2, 4):
            self.assertNotIn(m, hs.SEASONS["cyclone"]["months"])
        self.assertEqual(set(hs.SEASONS["cyclone"]["months"]), {5, 6, 10, 11})

    def test_avalanche_peak_follows_ndma_february_to_april(self):
        self.assertEqual(hs.SEASONS["avalanche"]["peak"], (2, 3, 4))

    def test_fire_season_matches_ndmas_april_to_june(self):
        self.assertEqual(hs.SEASONS["fire"]["months"], (4, 5, 6))

    def test_winter_hazards_cite_the_western_disturbance_review(self):
        # Snow, cold and the landslide winter limb all rest on the same
        # mechanism, so they must rest on the same evidence.
        for h in ("snow", "cold", "landslide"):
            self.assertTrue(any("Western disturbances" in c for c in hs.SEASONS[h]["cites"]),
                            f"{h} does not cite the western-disturbance review")

    def test_fog_window_matches_the_indo_gangetic_climatology(self):
        # Urban Climate (2023): fog runs November to February.
        self.assertEqual(set(hs.SEASONS["fog"]["months"]), {11, 12, 1, 2})

    def test_slow_hazards_are_year_round_and_have_no_peak(self):
        for h in ("drought", "food"):
            self.assertTrue(hs.year_round(h))
            self.assertEqual(hs.SEASONS[h]["peak"], ())


class StatusCarriesTheEvidence(SimpleTestCase):
    def test_status_exposes_basis_and_gap(self):
        for h in hs.SEASONS:
            st = hs.status(h)
            self.assertIn(st["basis"], VALID_BASIS, h)
            self.assertIn("gap", st, h)
            self.assertEqual(st["cites"], list(hs.SEASONS[h]["cites"]), h)

    def test_an_unknown_hazard_is_not_claimed_to_be_in_season_with_evidence(self):
        st = hs.status("not-a-hazard")
        self.assertFalse(st["known"])

    def test_peak_months_are_inside_the_season(self):
        for h, w in hs.SEASONS.items():
            for m in w["peak"]:
                self.assertIn(m, w["months"], f"{h}: peak month {m} is outside the season")

    def test_months_are_real_months(self):
        for h, w in hs.SEASONS.items():
            self.assertTrue(w["months"], h)
            for m in w["months"]:
                self.assertIn(m, range(1, 13), f"{h}: month {m}")
            self.assertEqual(len(set(w["months"])), len(w["months"]), f"{h}: duplicate month")
