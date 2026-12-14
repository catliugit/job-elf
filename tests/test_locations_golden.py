"""Golden location tests: the EXPECTED answers are written by hand from geography, never computed with places.py.

    cd /Users/catliu/code/job-elf && .venv/bin/python -m unittest tests.test_locations_golden -v

Rule (AGENTS.md): never edit a golden row to make code pass. Rows the code gets wrong today are listed in
EXPECTED_FAILURES and get unittest.expectedFailure ("fixed by geo round"); when the geo round lands they flip to
"unexpected success" (a red run), which is the signal to delete that name from EXPECTED_FAILURES.

(a) job-location string -> countries / UK nation / cities, via places.in_country, places.location_nation,
    places.in_city, places.remote_open_to (the stable public surface today).
(b) searches over a SMALL FIXED in-memory job fixture (not the live index), via agent.route_message.
"""
from __future__ import annotations

import re
import time
import unittest
from unittest.mock import patch

import agent
import matcher
import places
import sources

# the countries every row is probed against: code -> name places.in_country understands
PROBE = {"US": "United States", "UK": "United Kingdom", "CA": "Canada", "AU": "Australia", "IE": "Ireland",
         "IN": "India", "DE": "Germany", "FR": "France", "ES": "Spain", "NL": "Netherlands"}

# (location string, countries it is in (codes from PROBE; any other country, or none, = empty set), UK nation or None)
COUNTRY_ROWS = [
    # --- the golden list from the root-cause report
    ("Yakima, WA, United States", {"US"}, None),
    ("Fremantle, WA", {"AU"}, None),
    ("Boston, PE21 7TW, United Kingdom", {"UK"}, "england"),
    ("Perth, Perthshire, United Kingdom", {"UK"}, "scotland"),
    ("Berlin, DE", {"DE"}, None),
    ("Bengaluru", {"IN"}, None),
    ("Washington, D.C.", {"US"}, None),
    ("Seoul (Remote)", set(), None),
    ("Aberystwyth, SY23 1ER", {"UK"}, "wales"),
    ("London; Kyiv; Barcelona", {"UK", "ES"}, None),
    ("SF, NYC, SEA", {"US"}, None),
    ("Hybrid", set(), None),
    ("Remote (Latin America)", set(), None),
    # --- United Kingdom
    ("Manchester, United Kingdom", {"UK"}, "england"),
    ("Glasgow, Scotland", {"UK"}, "scotland"),
    ("Cardiff, Wales", {"UK"}, "wales"),
    ("Belfast, BT1 1AA", {"UK"}, "northern ireland"),
    ("Edinburgh, EH1 1YZ", {"UK"}, "scotland"),
    ("Leeds, West Yorkshire, England", {"UK"}, "england"),
    ("London, EC2A 4NE, United Kingdom", {"UK"}, "england"),
    ("Bristol, BS1 4DJ", {"UK"}, "england"),
    ("Wrexham, LL13 7YP", {"UK"}, "wales"),
    ("Swansea, SA1 1AA", {"UK"}, "wales"),
    ("Aberdeen, AB10 1AA", {"UK"}, "scotland"),
    ("Cambridge, UK", {"UK"}, "england"),
    ("Birmingham, United Kingdom", {"UK"}, "england"),
    ("Portland, DT5 1AA, United Kingdom", {"UK"}, "england"),
    ("Newport, Wales", {"UK"}, "wales"),
    ("Llanelli", {"UK"}, "wales"),
    # --- United States
    ("Austin, TX", {"US"}, None),
    ("Austin, Texas, United States", {"US"}, None),
    ("Portland, OR", {"US"}, None),
    ("Chicago, Illinois", {"US"}, None),
    ("Bellevue, Washington", {"US"}, None),
    ("San Jose, CA", {"US"}, None),
    ("Boston, MA", {"US"}, None),
    ("Cambridge, MA", {"US"}, None),
    ("St. Louis, MO", {"US"}, None),
    ("Paris, TX", {"US"}, None),
    ("Birmingham, AL", {"US"}, None),
    ("Dublin, OH", {"US"}, None),
    ("Seattle, WA", {"US"}, None),
    ("Mexico, NY", {"US"}, None),
    # --- Canada
    ("Toronto, ON, Canada", {"CA"}, None),
    ("Vancouver, BC", {"CA"}, None),
    ("Montreal, QC", {"CA"}, None),
    ("Calgary, Alberta", {"CA"}, None),
    ("London, Ontario", {"CA"}, None),
    # --- Australia
    ("Sydney, NSW", {"AU"}, None),
    ("Melbourne, VIC, Australia", {"AU"}, None),
    ("Perth, WA", {"AU"}, None),
    ("Sydney, New South Wales, Australia", {"AU"}, None),
    ("Brisbane, QLD", {"AU"}, None),
    # --- Ireland
    ("Dublin, Ireland", {"IE"}, None),
    ("Cork, Ireland", {"IE"}, None),
    ("Galway", {"IE"}, None),
    # --- India
    ("Mumbai, Maharashtra, India", {"IN"}, None),
    ("Gurugram", {"IN"}, None),
    ("Hyderabad, Telangana", {"IN"}, None),
    ("Pune, India", {"IN"}, None),
    # --- Europe
    ("München", {"DE"}, None),
    ("Munich, Germany", {"DE"}, None),
    ("Paris, France", {"FR"}, None),
    ("Madrid, Spain", {"ES"}, None),
    ("Amsterdam, NL", {"NL"}, None),
    ("Hamburg, DE", {"DE"}, None),
    ("Barcelona", {"ES"}, None),
    ("Kyiv, Ukraine", set(), None),
    ("Kuala Lumpur, Malaysia", set(), None),
]

# (location string, city, expected in_city)
CITY_ROWS = [
    ("Washington, D.C.", "Washington DC", True),
    ("Washington, DC, United States", "Washington DC", True),
    ("Washington, D.C.", "Seattle", False),
    ("SF, NYC, SEA", "Seattle", True),
    ("SF, NYC, SEA", "San Francisco", True),
    ("SF, NYC, SEA", "New York", True),
    ("SF, NYC, SEA", "Chicago", False),
    ("London; Kyiv; Barcelona", "London", True),
    ("London; Kyiv; Barcelona", "Barcelona", True),
    ("London; Kyiv; Barcelona", "Madrid", False),
    ("Bengaluru", "Bangalore", True),
    ("Bengaluru, Karnataka, India", "Bangalore", True),
    ("München", "Munich", True),
    ("Boston, PE21 7TW, United Kingdom", "Boston", True),
    ("Seattle, WA", "Seattle", True),
    ("Bellevue, Washington", "Seattle", False),
    ("Yakima, WA, United States", "Seattle", False),
    ("Perth, WA", "Perth", True),
    ("Fremantle, WA", "Perth", False),
    ("London, Ontario", "London", True),
    ("Cardiff, Wales", "Cardiff", True),
    ("Cardiff, Wales", "Swansea", False),
    ("Hybrid", "London", False),
    ("Berlin, DE", "Berlin", True),
    ("Dublin, OH", "Dublin", True),
]

# (remote job string, country the user lives in, expected: is the job open to them)
REMOTE_ROWS = [
    ("Remote", "United Kingdom", True),
    ("Remote", "United States", True),
    ("Remote - UK", "United Kingdom", True),
    ("Remote - UK", "United States", False),
    ("Remote (US)", "United States", True),
    ("Remote (US)", "United Kingdom", False),
    ("Seoul (Remote)", "United States", False),
    ("Seoul (Remote)", "United Kingdom", False),
    ("Remote (Latin America)", "United States", False),
    ("Remote (Latin America)", "United Kingdom", False),
    ("Remote, AMER", "United States", True),
    ("Remote, AMER", "Canada", True),
    ("Remote, AMER", "United Kingdom", False),
    ("Remote (EMEA)", "United Kingdom", True),
    ("Remote (EMEA)", "United States", False),
    ("Remote (Germany)", "United States", False),
]


def _name(prefix: str, text: str, extra: str = "") -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", f"{text} {extra}".lower()).strip("_")
    return f"test_{prefix}_{slug}"[:120]


def _mk_country(loc, want):
    def t(self):
        got = {code for code, name in PROBE.items() if places.in_country(loc, name)}
        self.assertEqual(got, set(want), f"{loc!r} should be in {sorted(want)}")
    return t


def _mk_nation(loc, nation):
    def t(self):
        self.assertEqual(places.location_nation(loc), nation, f"{loc!r}")
    return t


def _mk_city(loc, city, want):
    def t(self):
        self.assertEqual(bool(places.in_city(loc, city)), want, f"{loc!r} in {city!r}")
    return t


def _mk_remote(loc, home, want):
    def t(self):
        self.assertEqual(bool(places.remote_open_to(loc, home)), want, f"{loc!r} for a user in {home}")
    return t


class JobLocationCountryTests(unittest.TestCase):
    """job-location string -> the countries it is in."""


class JobLocationNationTests(unittest.TestCase):
    """UK job-location string -> England / Scotland / Wales / Northern Ireland."""


class JobLocationCityTests(unittest.TestCase):
    """job-location string -> is it in this city."""


class RemoteOpenToTests(unittest.TestCase):
    """remote job string -> is it open to a user in this country."""


for _loc, _want, _nation in COUNTRY_ROWS:
    setattr(JobLocationCountryTests, _name("country", _loc), _mk_country(_loc, _want))
    if _nation:
        setattr(JobLocationNationTests, _name("nation", _loc), _mk_nation(_loc, _nation))
for _loc, _city, _want in CITY_ROWS:
    setattr(JobLocationCityTests, _name("city", _loc, _city), _mk_city(_loc, _city, _want))
for _loc, _home, _want in REMOTE_ROWS:
    setattr(RemoteOpenToTests, _name("remote", _loc, _home), _mk_remote(_loc, _home, _want))


# ---------------------------------------------------------------------------------------------------------------
# (b) searches over a small fixed fixture
# ---------------------------------------------------------------------------------------------------------------
def _job(i, title, company, location, days=3):
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    return {"id": f"fx{i}", "title": title, "company": company, "location": location,
            "url": f"https://example.test/{i}", "description": f"{company} is hiring a {title}. Full time.",
            "created": day, "source": "fixture"}


FIXTURE = [
    _job(1, "Registered Nurse", "Lone Star Health", "Austin, TX"),
    _job(2, "Registered Nurse", "Windy Hospital", "Chicago, IL"),
    _job(3, "Registered Nurse", "NHS Trust Co", "London, United Kingdom"),
    _job(4, "Software Engineer", "Rainier Soft", "Seattle, WA"),
    _job(5, "Software Engineer", "Capitol Tech", "Washington, DC"),
    _job(6, "Software Engineer", "Starling Bank", "Cardiff, Wales, United Kingdom"),
    _job(7, "Software Engineer", "Thames Data", "London, United Kingdom"),
    _job(8, "Accountant", "Gateway Books", "St. Louis, MO"),
    _job(9, "Accountant", "Suffolk Audit", "Bury St Edmunds, United Kingdom"),
    _job(10, "Retail Assistant", "Emerald Retail", "Seattle, WA"),
    _job(11, "Retail Assistant", "Lakeside Stores", "Bellevue, WA"),
    _job(12, "Retail Assistant", "Empire Stores", "New York, NY"),
    _job(13, "Retail Assistant", "Brooklyn Goods", "Brooklyn, NY"),
    _job(14, "Retail Assistant", "Prairie Mart", "Chicago, IL"),
    _job(15, "Teacher", "Harbour School", "Sydney, New South Wales, Australia"),
    _job(16, "Teacher", "Bristol Academy", "Bristol, United Kingdom"),
]

_SHOWN = re.compile(r"^\*\*\d+\. (.+?)\*\* · (.+?) · (.+?)\s*$", re.M)


class SearchGoldenBase(unittest.TestCase):
    """Runs agent.route_message over FIXTURE only: no live feeds, no network, state reset per test."""

    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        feeds = {"fixture": {"label": "fixture", "jobs": [dict(j) for j in FIXTURE], "fetched": time.time()}}
        was = sources.enabled()
        sources.set_enabled(True)
        self.addCleanup(sources.set_enabled, was)
        for p in (patch.dict(sources._FEEDS, feeds, clear=True),
                  patch.dict(sources.LIVE_SOURCES, {}, clear=True),
                  patch.object(matcher, "adzuna_search", return_value=[]),
                  patch.object(matcher, "llm_score", side_effect=RuntimeError("offline")),
                  patch.object(agent, "_auto_extras", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, text, sender="golden"):
        reply = agent.route_message(text, sender)
        body = reply.get("text") or ""
        return reply, body, _SHOWN.findall(body)

    @staticmethod
    def top_pick_lines(body):
        return [ln for ln in body.splitlines() if "Top pick" in ln and "=" not in ln]


class SearchGoldenTests(SearchGoldenBase):
    def test_nurse_in_texas_finds_austin(self):
        _, body, shown = self.ask("Registered nurse jobs in Texas")
        self.assertIn("Austin, TX", [loc for _, _, loc in shown], body[:500])

    def test_software_engineer_in_washington_state_finds_seattle(self):
        _, body, shown = self.ask("Software engineer jobs in Washington state")
        self.assertIn("Seattle, WA", [loc for _, _, loc in shown], body[:500])

    def test_software_engineer_in_washington_state_does_not_lead_with_dc(self):
        _, body, shown = self.ask("Software engineer jobs in Washington state")
        self.assertFalse(shown and shown[0][2].startswith("Washington, DC"), body[:500])

    def test_accountant_in_st_louis_shows_no_uk_job(self):
        _, body, shown = self.ask("Accountant jobs in St. Louis")
        self.assertNotIn("Bury St Edmunds", body)

    def test_accountant_in_st_louis_finds_the_st_louis_job(self):
        _, body, shown = self.ask("Accountant jobs in St. Louis")
        self.assertIn("St. Louis, MO", [loc for _, _, loc in shown], body[:500])

    def test_new_south_wales_is_parsed_whole(self):
        import matcher
        loc = (matcher.parse_request("Teacher jobs in New South Wales").get("location") or "").lower()
        self.assertEqual(loc, "new south wales")

    def test_teacher_in_new_south_wales_finds_sydney_not_bristol(self):
        _, body, shown = self.ask("Teacher jobs in New South Wales")
        locs = [loc for _, _, loc in shown]
        self.assertTrue(any("Sydney" in loc for loc in locs), body[:500])
        self.assertFalse(any("Bristol" in loc for loc in locs), body[:500])

    def test_retail_in_seattle_shows_seattle_first(self):
        _, body, shown = self.ask("Retail assistant jobs in Seattle")
        self.assertTrue(shown, body[:500])
        self.assertEqual(shown[0][2], "Seattle, WA", body[:500])

    def test_retail_in_seattle_shows_bellevue_before_new_york(self):
        _, body, shown = self.ask("Retail assistant jobs in Seattle")
        locs = [loc for _, _, loc in shown]
        far = [i for i, loc in enumerate(locs) if "New York" in loc or "Brooklyn" in loc]
        if far:
            self.assertIn("Bellevue, WA", locs, body[:500])
            self.assertLess(locs.index("Bellevue, WA"), min(far))

    def test_far_jobs_are_never_top_pick_for_seattle(self):
        _, body, shown = self.ask("Retail assistant jobs in Seattle")
        for line in self.top_pick_lines(body):
            self.assertFalse(any(f in line for f in ("New York", "Brooklyn", "Chicago")), line)

    def test_software_engineer_in_wales_finds_cardiff(self):
        _, body, shown = self.ask("Software engineer jobs in Wales")
        self.assertTrue(any("Cardiff" in loc for _, _, loc in shown), body[:500])

    def test_software_engineer_in_wales_excludes_london(self):
        _, body, shown = self.ask("Software engineer jobs in Wales")
        self.assertFalse(any(loc.startswith("London") for _, _, loc in shown), body[:500])

    def test_nurse_in_london_never_shows_us_hospitals(self):
        _, body, shown = self.ask("Registered nurse jobs in London")
        self.assertFalse(any(loc.endswith(("TX", "IL")) for _, _, loc in shown), body[:500])


# Tests the code fails today (first run 14 Dec 2026: 31 of 142). All "fixed by geo round" (root causes 5, 6, 7,
# 9, 10, 11, 12, 13, 15, 20, 21, 23, 28 in docs/qa-2026-12-14/location-root-causes.md). Remove a name when it flips.
EXPECTED_FAILURES: set = {
    "JobLocationCityTests.test_city_dublin_oh_dublin",
    "JobLocationCityTests.test_city_london_ontario_london",
    "JobLocationCityTests.test_city_sf_nyc_sea_seattle",
    "JobLocationCityTests.test_city_washington_d_c_washington_dc",
    "JobLocationCityTests.test_city_washington_dc_united_states_washington_dc",
    "JobLocationCountryTests.test_country_aberystwyth_sy23_1er",
    "JobLocationCountryTests.test_country_amsterdam_nl",
    "JobLocationCountryTests.test_country_bellevue_washington",
    "JobLocationCountryTests.test_country_bengaluru",
    "JobLocationCountryTests.test_country_berlin_de",
    "JobLocationCountryTests.test_country_boston_pe21_7tw_united_kingdom",
    "JobLocationCountryTests.test_country_fremantle_wa",
    "JobLocationCountryTests.test_country_gurugram",
    "JobLocationCountryTests.test_country_hamburg_de",
    "JobLocationCountryTests.test_country_llanelli",
    "JobLocationCountryTests.test_country_m_nchen",
    "JobLocationCountryTests.test_country_perth_perthshire_united_kingdom",
    "JobLocationCountryTests.test_country_portland_dt5_1aa_united_kingdom",
    "JobLocationCountryTests.test_country_remote_latin_america",
    "JobLocationCountryTests.test_country_sf_nyc_sea",
    "JobLocationCountryTests.test_country_washington_d_c",
    "JobLocationCountryTests.test_country_wrexham_ll13_7yp",
    "RemoteOpenToTests.test_remote_remote_amer_united_kingdom",
    "RemoteOpenToTests.test_remote_remote_latin_america_united_states",
    "RemoteOpenToTests.test_remote_seoul_remote_united_kingdom",
    "RemoteOpenToTests.test_remote_seoul_remote_united_states",
    "SearchGoldenTests.test_accountant_in_st_louis_shows_no_uk_job",
    "SearchGoldenTests.test_new_south_wales_is_parsed_whole",
    "SearchGoldenTests.test_software_engineer_in_washington_state_does_not_lead_with_dc",
    "SearchGoldenTests.test_software_engineer_in_washington_state_finds_seattle",
    "SearchGoldenTests.test_teacher_in_new_south_wales_finds_sydney_not_bristol",
}


def _apply_expected_failures():
    for cls in (JobLocationCountryTests, JobLocationNationTests, JobLocationCityTests, RemoteOpenToTests,
                SearchGoldenTests):
        for name in list(vars(cls)):
            if name.startswith("test_") and f"{cls.__name__}.{name}" in EXPECTED_FAILURES:
                setattr(cls, name, unittest.expectedFailure(vars(cls)[name]))


_apply_expected_failures()

if __name__ == "__main__":
    unittest.main()
