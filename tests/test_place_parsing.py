"""Place parsing in what users type (geo.parse_place + matcher._find_location + agent._pick_city).

(a) misspelt places fuzzy-match the gazetteer (population-weighted, only when one place clearly wins)
(b) US ZIP codes and UK postcodes after 'jobs in ...'
(c) 'jobs <state>' / '<role> <state>' with no 'in'
(d) a town name several places share: the likeliest is searched and shown, with how to ask for the other
plus: one scan of the index per role per message (sources.role_scan_cache)."""
from __future__ import annotations

import time
import unittest
from unittest.mock import patch

import agent
import geo
import matcher
import sources


def loc(text: str):
    return matcher.parse_request(text).get("location")


class TypoPlaces(unittest.TestCase):
    def test_misspelt_big_places_are_fixed(self):
        self.assertEqual(loc("barista jobs in Las Veegas"), "Las Vegas")
        self.assertEqual(loc("nurse jobs in Manchster"), "Manchester")
        self.assertEqual(loc("teacher Edinbrugh"), "Edinburgh")
        self.assertEqual(geo.parse_place("Califrnia")["kind"], "admin1")
        self.assertEqual(geo.parse_place("Germnay")["country"], "DE")

    def test_job_words_are_never_turned_into_places(self):
        for word in ("Teacher", "Nursing", "Barista", "Retail", "Plumber"):
            self.assertIsNone(geo.parse_place(word).get("corrected"), word)
        self.assertIsNone(loc("marketing manager"))
        self.assertIsNone(loc("python developer"))
        self.assertIsNone(loc("kitchen porter"))  # never 'Portel' (a Brazilian town one letter away)
        self.assertIsNone(geo.parse_place("Porter").get("corrected"))

    def test_one_swapped_letter_in_a_county(self):
        self.assertEqual(loc("kicthen porter in Surery"), "Surrey")
        self.assertEqual(loc("payroll admnistrator jobs in Coclhester"), "Colchester")

    def test_a_close_call_between_two_places_is_not_guessed(self):
        self.assertIsNone(geo._fuzzy(geo._db(), "zzzzzz"))
        self.assertIsNone(geo._fuzzy(geo._db(), "lond"))  # too short to correct safely


class Postcodes(unittest.TestCase):
    def test_us_zip_codes(self):
        self.assertEqual(loc("jobs in 10001"), "New York")
        self.assertEqual(loc("barista 94105"), "San Francisco")
        p = geo.parse_place("60601")
        self.assertEqual((p["kind"], p["country"], p["admin1"], p["postcode"]), ("city", "US", "IL", "60601"))

    def test_uk_postcodes_name_their_town(self):
        self.assertEqual(loc("retail jobs in SW1A 1AA"), "London")
        self.assertEqual(loc("nurse jobs near M1 1AE"), "Manchester")
        self.assertEqual(loc("jobs in EH1 1YZ"), "Edinburgh")
        self.assertEqual(loc("barista jobs in CF10 1AA"), "Cardiff")

    def test_a_full_postcode_needs_no_in(self):
        self.assertEqual(loc("ux designer L1 8JQ"), "Liverpool")
        self.assertEqual(loc("systems administrator - L1 8JQ"), "Liverpool")


class StateWithoutIn(unittest.TestCase):
    def test_role_then_state(self):
        self.assertEqual(loc("jobs texas"), "Texas")
        self.assertEqual(loc("nurse California"), "California")
        self.assertEqual(loc("software engineer Ohio"), "Ohio")
        self.assertEqual(loc("plumber Ontario"), "Ontario")
        self.assertEqual(loc("civil engineer jobs West Yorkshire"), "West Yorkshire")
        self.assertEqual(matcher.parse_request("nurse California").get("role"), "nurse")

    def test_country_and_name_words(self):
        self.assertEqual(loc("retail assistant Germany"), "Germany")
        self.assertIsNone(loc("sales Jordan"))  # a name far more often than the country


class AmbiguousTowns(unittest.TestCase):
    def pick(self, text):
        return agent._pick_city(matcher.parse_request(text))

    def test_portland_is_pinned_to_oregon_and_says_so(self):
        req, note = self.pick("data analyst jobs in Portland")
        self.assertEqual(req["location"], "Portland, Oregon")
        self.assertIn("Portland, Oregon", note)
        self.assertIn("jobs in Portland, Maine", note)

    def test_other_country_towns_are_named_with_how_to_switch(self):
        req, note = self.pick("nurse jobs in Birmingham")
        self.assertEqual(req["location"], "Birmingham")  # the UK search stands; the note says which
        self.assertIn("Birmingham, England", note)
        self.assertIn("Birmingham, Alabama", note)
        _, note = self.pick("barista jobs in Cambridge")
        self.assertIn("Cambridge, England", note)

    def test_the_correction_is_understood(self):
        self.assertEqual(loc("data analyst jobs in Portland, Maine"), "Portland, Maine")
        req, note = self.pick("data analyst jobs in Portland, Maine")
        self.assertEqual((req["location"], note), ("Portland, Maine", ""))

    def test_region_after_the_town_without_a_comma(self):
        self.assertEqual(loc("junior developer jobs in London Ontario"), "London, Ontario")
        self.assertEqual(loc("security guard jobs in Cambridge MA?"), "Cambridge, MA")

    def test_a_uk_nation_after_the_town_is_kept_and_obeyed(self):
        import places

        self.assertEqual(loc("receptionist job near Newport, Wales"), "Newport, Wales")
        self.assertTrue(places.in_place("Newport, NP20 1AA", "Newport, Wales"))
        self.assertFalse(places.in_place("Newport, PO30 5QT, United Kingdom", "Newport, Wales"))  # Isle of Wight

    def test_no_note_when_one_place_dwarfs_the_rest(self):
        self.assertEqual(self.pick("nurse jobs in London")[1], "")
        self.assertEqual(self.pick("nurse jobs in Paris")[1], "")

    def test_newcastle_is_newcastle_upon_tyne_in_the_uk(self):
        self.assertEqual(geo.parse_place("Newcastle", "GB")["name"], "Newcastle upon Tyne")


class OneScanPerRole(unittest.TestCase):
    def test_the_index_is_scanned_once_per_role_per_message(self):
        jobs = [{"id": f"j{i}", "title": "Accountant", "company": f"C{i}", "location": loc_,
                 "url": f"https://x/{i}", "created": "2026-12-10"}
                for i, loc_ in enumerate(["Glasgow, United Kingdom", "Leeds, United Kingdom", "Austin, TX"])]
        feeds = {"f": {"label": "f", "jobs": jobs, "fetched": time.time()}}
        calls = []
        real = sources.match_title

        def counted(j):
            calls.append(j["id"])
            return real(j)

        with patch.dict(sources._FEEDS, feeds, clear=True), patch.object(sources, "match_title", counted):
            with sources.role_scan_cache():
                a = sources.search_index("accountant", "Glasgow")
                b = sources.search_index("accountant", "United Kingdom", near="Glasgow")
                c = sources.search_index("accountant", "United Kingdom")
            self.assertEqual(len(calls), len(jobs))  # one pass, three searches
            self.assertEqual(a[0]["location"], "Glasgow, United Kingdom")  # the city first (then the UK top-up)
            self.assertNotIn("Austin, TX", [j["location"] for j in a])
            self.assertEqual(len(b), 2)
            self.assertEqual(len(c), 2)
            calls.clear()
            sources.search_index("accountant", "Glasgow")  # outside a message: no cache, a fresh scan
            self.assertEqual(len(calls), len(jobs))

    def test_one_apply_link_in_two_feeds_is_one_job(self):
        same = {"title": "Lecturer", "company": "Uni", "location": "Preston, United Kingdom", "url": "https://u/1",
                "created": "2026-12-10"}
        feeds = {"a": {"label": "a", "jobs": [{**same, "id": "a1"}], "fetched": time.time()},
                 "b": {"label": "b", "jobs": [{**same, "id": "b1"}], "fetched": time.time()}}
        with patch.dict(sources._FEEDS, feeds, clear=True):
            self.assertEqual(len(sources.search_index("lecturer", "Preston")), 1)


if __name__ == "__main__":
    unittest.main()
