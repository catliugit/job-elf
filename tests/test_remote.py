"""Remote handling: remote jobs open to the user's chosen country, chosen place kept in state, honest wording."""
import json
import unittest
from unittest.mock import patch

import agent
import places
import visa

S = "remote-user"


def tap(action, value=None):
    d = {"action": action}
    if value is not None:
        d["value"] = value
    return json.dumps(d)


def job(i, location, score=85):
    return {"id": f"r{i}", "title": f"Software Engineer {i}", "company": f"Co{i}", "location": location,
            "score": score, "fit": score, "url": f"https://x/{i}", "skills": [], "missing": []}


MIXED = [job(1, "Remote - Mexico"), job(2, "Remote (India)"), job(3, "Bangalore, India"), job(4, "Remote"),
         job(5, "Berlin, Germany · HYBRID or REMOTE (Europe)"), job(6, "Kraken · Poland, Brazil, Peru, Sweden (Remote)"),
         job(7, "Remote (Worldwide)"), job(8, "Remote - Germany"), job(9, "Mumbai, India"), job(10, "REMOTE (US)"),
         job(11, "Remote - Luxembourg"), job(12, "Remote, APAC"), job(13, "London")]


class RemoteOpenToTests(unittest.TestCase):
    def test_country_restricted_remote_jobs(self):
        self.assertFalse(places.remote_open_to("Remote - Mexico", "India"))
        self.assertFalse(places.remote_open_to("Remote (Poland)", "United Kingdom"))
        self.assertFalse(places.remote_open_to("Remote - Luxembourg", "Germany"))
        self.assertFalse(places.remote_open_to("Ontario - Remote", "United States"))
        self.assertTrue(places.remote_open_to("REMOTE (US)", "United States"))
        self.assertTrue(places.remote_open_to("Remote - California", "united states"))

    def test_regions_and_worldwide(self):
        self.assertTrue(places.remote_open_to("Remote (Europe)", "Germany"))
        self.assertFalse(places.remote_open_to("Berlin, Germany · HYBRID or REMOTE (Europe)", "India"))
        self.assertTrue(places.remote_open_to("Remote, APAC", "Australia"))
        self.assertTrue(places.remote_open_to("Remote (Worldwide)", "India"))
        self.assertTrue(places.remote_open_to("Remote", None))
        self.assertFalse(places.remote_open_to("Remote (Europe)", None))  # worldwide search: unrestricted only

    def test_on_site_is_never_remote(self):
        self.assertFalse(places.remote_open_to("Berlin, Germany", "Germany"))
        self.assertFalse(places.remote_open_to("", None))

    def test_seattle_wa_is_not_australia(self):
        loc = "Remote-Friendly (Travel-Required) | San Francisco, CA | Seattle, WA"
        self.assertFalse(places.in_country(loc, "Australia"))
        self.assertTrue(places.in_country("Perth, WA", "Australia"))
        self.assertFalse(places.remote_open_to(loc, "Australia"))

    def test_remote_country_parsing(self):
        self.assertEqual(places.remote_country("Remote UK"), "united kingdom")
        self.assertEqual(places.remote_country("Remote India"), "india")
        self.assertIsNone(places.remote_country("Remote"))

    def test_sponsor_register_only_for_uk_remote(self):
        self.assertTrue(visa.search_is_uk("Remote UK"))
        self.assertFalse(visa.search_is_uk("Remote India"))
        self.assertFalse(visa.search_is_uk("Remote Australia"))


class RemoteFlowTests(unittest.TestCase):
    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        self.requests = []
        self.ranked = list(MIXED)

        def fm(request):
            self.requests.append(dict(request))
            return {"path": "quick", "n_jobs": len(self.ranked), "n_scanned": len(self.ranked),
                    "matches": self.ranked[:3], "ranked": [dict(j) for j in self.ranked],
                    "role": request.get("role"), "location": request.get("location") or "anywhere + remote",
                    "requested_location": request.get("location"), "skills": [], "level": None,
                    "mode": "quick match", "latency_ms": 1, "model": None, "n_sources": 1, "widened": False}

        patches = [patch.object(agent, "find_matches", side_effect=fm),
                   patch.object(agent.sources, "search_index", side_effect=lambda r, p, near=None: [
                       j for j in MIXED if not p or places.in_place(j["location"], p)]),
                   patch.object(agent.sources, "enabled", return_value=True),
                   patch.object(agent, "_auto_extras", return_value="")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def say(self, text):
        return agent.route_message(text, S)

    def guided(self, *answers):
        r = self.say("hi")
        for a in answers:
            r = self.say(tap("intake", a))
        return r

    def test_remote_button_for_india_user_stays_in_india(self):
        self.guided("Asia", "India", "Bangalore", "Tech & engineering", "Software engineer", "2-4 years",
                    "Skip, show my jobs")
        r = self.say(tap("remote"))
        self.assertEqual(self.requests[-1]["location"], "Remote India")
        self.assertNotIn("UK", r["title"] + r["text"])
        self.assertIn("open to India", r["title"])
        for bad in ("Mexico", "Poland", "Luxembourg", "HYBRID", "Mumbai", "REMOTE (US)", "London"):
            self.assertNotIn(bad, r["text"], bad)
        top = self.say("top 10")["text"]  # the first page is 3; the full list has every remote role open to India
        for good in ("Remote (India)", "Remote (Worldwide)", "Remote, APAC"):
            self.assertIn(good, top, good)
        state = agent._get_state(S)
        self.assertEqual((state["city"], state["country"]), ("Bangalore", "India"))
        # top10 / more keep the same label
        self.assertIn("remote software engineer jobs open to India", self.say(tap("top10"))["text"])

    def test_remote_button_then_sponsors_for_australia_is_not_uk(self):
        self.ranked = [job(1, "Remote, APAC"), job(2, "Remote (Australia)"), job(3, "Sydney, Australia")]
        self.guided("Oceania", "Australia", "Any city", "Tech & engineering", "Software engineer", "2-4 years",
                    "Skip, show my jobs")
        r = self.say(tap("remote"))
        self.assertIn("open to Australia", r["title"])
        with patch.object(agent.visa, "is_loaded", return_value=True):
            self.assertIn("UK only", self.say(tap("sponsors"))["title"])

    def test_typed_remote_at_city_step_keeps_country(self):
        self.ranked = [job(1, "Remote - Germany"), job(2, "Munich, Germany"), job(3, "Remote - Mexico")]
        r = self.guided("Europe", "Germany", "remote", "Data & AI", "Data analyst", "2-4 years", "skip")
        self.assertEqual(self.requests[-1]["location"], "Remote Germany")
        self.assertIn("Remote - Germany", r["text"])
        self.assertNotIn("Munich", r["text"])
        self.assertNotIn("Mexico", r["text"])
        self.assertNotIn("Top 1 ", r["title"])  # one result reads as 'Top match', not 'Top 1 ... jobs'
        self.assertEqual(agent._get_state(S)["country"], "Germany")

    def test_remote_never_shows_on_site_or_weak_jobs(self):
        self.ranked = [job(1, "Melun, France", 50), job(2, "Oxford", 45), job(3, "Aberdeen", 40)]
        self.guided("Europe", "Germany", "Berlin", "Tech & engineering", "Software engineer", "3", "skip")
        r = self.say(tap("remote"))
        self.assertIn("No live matches", r["title"])
        for bad in ("Melun", "Oxford", "Aberdeen", "UK"):
            self.assertNotIn(bad, r["text"])
        self.assertEqual(agent._get_state(S)["location"], "Berlin")  # the chosen city isn't lost

    def test_remote_only_typed_uses_chosen_country(self):
        self.ranked = [job(1, "REMOTE (US)"), job(2, "Remote - Singapore"), job(3, "Remote - Ireland")]
        self.guided("North America", "United States", "New York", "Data & AI", "Data analyst", "0-1 years", "skip")
        r = self.say("remote only")
        self.assertEqual(self.requests[-1]["location"], "Remote US")
        self.assertIn("REMOTE (US)", r["text"])
        self.assertNotIn("Singapore", r["text"])

    def test_anywhere_heading_is_readable_and_remote_first(self):
        self.ranked = [job(1, "London"), job(2, "Chicago"), job(3, "Remote"), job(4, "Singapore")]
        r = self.guided("Remote / anywhere", "Tech & engineering", "Software engineer", "2-4 years",
                        "Skip, show my jobs")
        self.assertNotIn("anywhere + remote", r["text"])
        self.assertIn("anywhere (incl. remote)", r["text"])
        self.assertIn("Remote", r["text"])
        self.assertNotIn("London", r["text"])  # a good remote job exists, so on-site jobs abroad don't pad the list


if __name__ == "__main__":
    unittest.main()
