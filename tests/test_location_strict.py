"""Location strictness: city then same country, never abroad; aliases; country-aware city match; UK-only sponsor data."""
import json
import unittest
from unittest.mock import patch

import agent
import matcher
import places
import visa

S = "loc-user"


def tap(action, value=None):
    d = {"action": action}
    if value is not None:
        d["value"] = value
    return json.dumps(d)


def job(i, location, company=None, title="Data Analyst", score=85):
    return {"id": f"j{i}", "title": f"{title} {i}", "company": company or f"Co{i}", "location": location,
            "score": score, "fit": score, "url": f"https://x/{i}", "skills": [], "missing": []}


class PlaceMatchTests(unittest.TestCase):
    def test_cambridge_uk_is_not_cambridge_massachusetts(self):
        self.assertFalse(places.in_place("Cambridge, MA", "Cambridge", "United Kingdom"))
        self.assertTrue(places.in_place("Cambridge, UK", "Cambridge", "United Kingdom"))
        self.assertTrue(places.in_place("Cambridge", "Cambridge", "United Kingdom"))
        self.assertFalse(places.in_place("Manchester, NH", "Manchester"))
        self.assertFalse(places.in_place("London, Ontario", "London"))

    def test_new_york_is_not_york(self):
        self.assertFalse(places.in_place("San Francisco, CA | New York City, NY", "York"))
        self.assertFalse(places.in_country("San Francisco, CA | New York City, NY", "United Kingdom"))
        self.assertFalse(places.in_country("Sydney, New South Wales", "United Kingdom"))
        self.assertTrue(places.in_country("London or Remote (US)", "United Kingdom"))

    def test_aliases_and_accents(self):
        self.assertTrue(places.in_place("Bangalore, India", "Bengaluru", "India"))
        self.assertTrue(places.in_place("Bengaluru", "Bangalore"))
        self.assertTrue(places.in_place("New York, NY", "NYC", "USA"))
        self.assertTrue(places.in_place("München, Bavaria, Germany", "Munich"))
        self.assertTrue(places.in_place("Munich, Germany", "München", "Germany"))
        self.assertTrue(places.in_place("Zürich, Switzerland", "Zurich"))
        self.assertTrue(places.in_place("Zurich", "Zürich"))
        self.assertTrue(places.in_place("Paris, France, Berlin, Germany, Milan, Italy", "Berlin", "Germany"))

    def test_country_of_city(self):
        self.assertEqual(places.country_of("Cambridge"), "united kingdom")
        self.assertEqual(places.country_of("Bengaluru"), "india")
        self.assertEqual(places.country_of("São Paulo"), "brazil")
        self.assertEqual(places.canonical_country("the UK"), "united kingdom")


class ParseUnicodeCityTests(unittest.TestCase):
    def test_unicode_and_alias_cities_are_kept(self):
        for text, loc in [("Software engineer jobs in São Paulo", "São Paulo"),
                          ("Software engineer jobs in München", "München"),
                          ("Product manager jobs in NYC", "NYC"),
                          ("product manager jobs in new york", "New York")]:
            r = matcher.parse_request(text)
            self.assertEqual(r["location"], loc, text)
            self.assertEqual(r["role"].lower(), text.split(" jobs")[0].lower(), text)
        self.assertIsNotNone(matcher.parse_request("Software engineer jobs in Zürich")["location"])


class VisaScopeTests(unittest.TestCase):
    def test_us_jobs_are_not_uk(self):
        self.assertFalse(visa.is_uk("Remote-Friendly (Travel-Required) | San Francisco, CA | New York City, NY"))
        self.assertFalse(visa.is_uk("Cambridge, MA"))
        self.assertTrue(visa.is_uk("Cambridge, UK"))

    def test_no_badge_for_non_uk_search(self):
        self.assertFalse(visa.search_is_uk("Berlin"))
        self.assertFalse(visa.search_is_uk("New York"))
        self.assertTrue(visa.search_is_uk("Manchester"))
        self.assertTrue(visa.search_is_uk("Remote UK"))
        self.assertTrue(visa.search_is_uk(None))
        with patch.object(visa, "sponsor_status", return_value="licensed"):
            self.assertIsNone(visa.badge_for({"company": "Revolut", "location": "London"}, "Berlin"))
            self.assertIsNotNone(visa.badge_for({"company": "Revolut", "location": "London"}, "London"))


class Base(unittest.TestCase):
    ranked: list = []
    index: dict = {}

    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        self.requests = []

        def fm(request):
            self.requests.append(request)
            return {"path": "quick", "n_jobs": len(self.ranked), "n_scanned": len(self.ranked),
                    "matches": self.ranked[:3], "ranked": [dict(j) for j in self.ranked],
                    "role": request.get("role"), "location": request.get("location") or "anywhere + remote",
                    "requested_location": request.get("location"), "skills": [], "level": None,
                    "mode": "quick match", "latency_ms": 1, "model": None, "n_sources": 1, "widened": False}

        def si(role, place, near=None):
            return [j for j in self.ranked if places.in_place(j["location"], place)]

        patches = [patch.object(agent, "find_matches", side_effect=fm),
                   patch.object(agent.sources, "search_index", side_effect=si),
                   patch.object(agent.sources, "enabled", return_value=True),
                   patch.object(agent.sources, "index_stats", return_value=(100, 1)),
                   patch.object(agent, "_auto_extras", return_value="")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def say(self, text):
        return agent.route_message(text, S)


class OneLinerStaysLocalTests(Base):
    def test_city_one_liner_shows_only_that_city(self):
        self.ranked = [job(1, "Paris, France, Berlin, Germany (Remote)"), job(2, "Manchester"),
                       job(3, "San Francisco, CA"), job(4, "Manchester, UK"), job(5, "Shirebrook, England")]
        r = self.say("Data analyst jobs in Manchester, SQL")
        self.assertIn("Manchester", r["text"])
        for bad in ("Paris", "San Francisco", "Shirebrook"):
            self.assertNotIn(bad, r["text"])
        self.assertEqual(self.requests[-1]["strict_place"], "Manchester")

    def test_no_city_jobs_falls_back_to_same_country_with_note(self):
        self.ranked = [job(1, "Paris, France"), job(2, "London"), job(3, "Toronto, ON, Canada"),
                       job(5, "Bristol, United Kingdom")]
        r = self.say("Data analyst jobs in Manchester")
        self.assertIn("No live data analyst jobs in Manchester", r["text"])
        self.assertIn("so here's all of the UK. Check each job's location.", r["text"])
        self.assertIn("London", r["text"])
        self.assertIn("Bristol", r["text"])
        self.assertIn("miles away", r["text"])  # each job says how far it is from Manchester
        self.assertEqual(agent._get_state(S)["city"], "Manchester")  # the user's own city is kept

    def test_more_after_a_country_widen_still_names_the_city(self):  # gate ae4454
        self.ranked = [job(i, w) for i, w in enumerate(("London", "Bristol, United Kingdom", "Plymouth", "Cardiff",
                                                         "Glasgow", "Brighton"), 1)]
        self.say("Data analyst jobs in Manchester")
        r = self.say("more")
        self.assertIn("none in Manchester", r["title"])
        self.assertIn("UK", r["title"])

    def test_no_city_jobs_tries_towns_nearby_first(self):
        # design round 4: widen in rings: towns within 50 miles first, then the whole country
        self.ranked = [job(1, "Paris, France"), job(2, "London"), job(4, "Leeds, United Kingdom")]
        r = self.say("Data analyst jobs in Manchester")
        self.assertIn("so here are jobs within 50 miles: Leeds", r["text"])
        self.assertIn("Leeds", r["text"])
        self.assertNotIn("London", r["text"].split("Checked")[0].split("50 miles")[1])  # 160 miles away: not shown
        self.assertNotIn("Paris", r["text"])
        self.assertNotIn("Toronto", r["text"])

    def test_nothing_in_country_says_so_never_abroad(self):
        self.ranked = [job(1, "United States", title="Registered Nurse")]
        r = self.say("Nurse jobs in Manchester")
        self.assertNotIn("United States", r["text"])
        self.assertIn("couldn't find any live", r["text"])
        self.assertIn("the UK", r["text"])

    def test_follow_up_city_stays_in_its_country(self):
        self.ranked = [job(1, "London", title="UX Designer"), job(2, "Toronto", title="UX Designer"),
                       job(3, "Paris, France", title="UX Designer"), job(4, "Lyon, France", title="UX Designer")]
        self.say("UX designer jobs in Amsterdam")
        r = self.say("what about in Lyon?")
        self.assertIn("Lyon", r["text"])
        self.assertNotIn("London", r["text"])
        self.assertNotIn("Toronto", r["text"])

    def test_unicode_city_one_liner_searches_straight_away(self):
        self.ranked = [job(1, "São Paulo, Brazil", title="Software Engineer"), job(2, "Mexico City")]
        r = self.say("Software engineer jobs in São Paulo")
        self.assertIn("São Paulo, Brazil", r["text"])
        self.assertNotIn("Mexico", r["text"])
        self.assertNotIn("intake", agent._get_state(S))


class GuidedCountryAwareTests(Base):
    def test_uk_cambridge_excludes_cambridge_massachusetts(self):
        self.ranked = [job(1, "Cambridge, MA", title="Software Engineer"), job(2, "Cambridge, UK", title="Software Engineer"),
                       job(3, "Cambridge", title="Software Engineer")]
        for v in ("Europe", "United Kingdom", "Cambridge", "Tech & engineering", "Software engineer", "2-4 years"):
            self.say(tap("intake", v))
        r = self.say(tap("intake", "Skip, show my jobs"))
        self.assertNotIn("Cambridge, MA", r["text"])
        self.assertIn("Cambridge, UK", r["text"])

    def test_alias_city_finds_native_spelling(self):
        self.ranked = [job(1, "München, Bavaria, Germany", title="Software Engineer"),
                       job(2, "Gilching, Germany", title="Software Engineer")]
        for v in ("Europe", "Germany", "Munich", "Tech & engineering", "Software engineer", "2-4 years"):
            self.say(tap("intake", v))
        r = self.say(tap("intake", "Skip, show my jobs"))
        self.assertIn("München", r["text"])
        self.assertNotIn("Gilching", r["text"])
        self.assertNotIn("right now, so here", r["text"])


class SponsorScopeTests(Base):
    def test_sponsors_on_us_search_say_uk_only(self):
        self.ranked = [job(1, "Chicago, IL", title="Accountant"), job(2, "Chicago", title="Accountant")]
        self.say("Accountant jobs in Chicago")
        with patch.object(visa, "is_loaded", return_value=True):
            r = self.say(tap("sponsors"))
        self.assertIn("UK only", r["title"])
        self.assertNotIn("Home Office sponsor register (not", r["text"])

    def test_sponsor_list_caps_two_per_company_and_skips_us_jobs(self):
        self.ranked = ([job(i, "London", company="Anthropic") for i in range(4)]
                       + [job(9, "San Francisco, CA | New York City, NY", company="Stripe"),
                          job(10, "London", company="Monzo")])
        self.say("Data analyst jobs in London")
        with patch.object(visa, "is_loaded", return_value=True), \
             patch.object(visa, "sponsor_status", return_value="licensed"):
            self.say(tap("sponsors"))
        kept = agent._get_state(S)["ranked"]
        self.assertEqual([j["company"] for j in kept], ["Anthropic", "Anthropic", "Monzo"])


if __name__ == "__main__":
    unittest.main()
