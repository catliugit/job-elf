"""Fixes for the regression failures after the index grew (14 Dec): the hit limit hid nearby jobs, a stale ad stopped
the place rings, Ashby place lists read as 'City, Country', and '⬅️ My jobs' dropped the widening note. Also the
regression checker's own rules for 'Staff accountant' and euro pay on a remote job open to a euro-area country."""
import datetime
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "evals", "regression"))
import agent  # noqa: E402
import checks  # noqa: E402
import places  # noqa: E402
import sources  # noqa: E402


def _job(i, title, loc, created):
    return {"id": f"t-{i}", "title": title, "company": f"Co{i}", "location": loc, "created": created,
            "url": f"https://x.test/{i}", "description": ""}


class NearJobsSurviveTheHitLimit(unittest.TestCase):
    def setUp(self):
        self._feeds = dict(sources._FEEDS)
        sources._FEEDS.clear()
        far = [_job(i, "Care Assistant", "Bristol, BS5 8AU, United Kingdom", "2026-12-13T00:00:00Z") for i in range(10)]
        near = _job(99, "Care Assistant - Care Home", "Dunfermline, KY12 0BL, United Kingdom", "2026-12-01T00:00:00Z")
        sources._FEEDS["test"] = {"label": "test", "jobs": far + [near], "fetched": 0}

    def tearDown(self):
        sources._FEEDS.clear()
        sources._FEEDS.update(self._feeds)

    def test_newest_first_without_near(self):
        hits = sources.search_index("care assistant", "United Kingdom", limit=5)
        self.assertNotIn("t-99", [h["id"] for h in hits])

    def test_jobs_near_the_city_come_before_the_limit(self):
        hits = sources.search_index("care assistant", "United Kingdom", limit=5, near="Edinburgh")
        self.assertEqual(hits[0]["id"], "t-99")
        self.assertEqual(len(hits), 5)


class StaleAdNeverStopsTheRings(unittest.TestCase):
    def test_stale_or_closed_ads_are_not_strong_hits(self):
        prof = {"role": "Product manager", "level": "senior", "skills": []}
        old = _job(1, "Senior Product Manager", "Manchester", "2026-06-18T13:48:37Z")
        fresh = dict(old, created=datetime.date.today().isoformat())
        closed = dict(fresh, closes="2020-01-01")
        with mock.patch.object(agent, "keyword_score", return_value={"score": 80}):
            self.assertFalse(agent._strong_hits([old], prof, "Product manager", "Manchester"))
            self.assertFalse(agent._strong_hits([closed], prof, "Product manager", "Manchester"))
            self.assertTrue(agent._strong_hits([fresh], prof, "Product manager", "Manchester"))


class AshbyPlaceLists(unittest.TestCase):
    def test_secondary_locations_are_separate_places(self):
        data = {"jobs": [{"id": "n1", "title": "Applied Data Scientist", "location": "UK - Remote",
                          "secondaryLocations": [{"location": "Dublin"}, {"location": "Spain"}],
                          "jobUrl": "https://jobs.ashbyhq.com/nory/n1", "publishedAt": "2026-12-03"}]}
        loc = sources.parse_ashby(data, "Nory", "nory")[0]["location"]
        self.assertEqual(loc, "UK - Remote; Dublin; Spain")
        self.assertTrue(places.in_city(loc, "Dublin"))

    def test_old_comma_list_still_reads_as_dublin(self):
        self.assertTrue(places.in_city("UK - Remote, Dublin, Spain", "Dublin"))
        self.assertTrue(places.in_city("Ireland, Dublin, Spain", "Dublin"))

    def test_city_state_pairs_unchanged(self):
        for loc, city in [("Dublin, Ohio", "Dublin"), ("United States, Dublin, Ohio", "Dublin"),
                          ("Birmingham, Alabama", "Birmingham"), ("Alabama, Birmingham, Montgomery", "Birmingham"),
                          ("Remote, London, Canada", "London"), ("London, Ontario", "London"), ("Paris, Texas", "Paris")]:
            # in_place, not in_city: a bare city defaults to its usual country (in_city is string-level and, per the
            # golden file, counts any town of that name: 'London, Ontario' is in_city 'London')
            self.assertFalse(places.in_place(loc, city), loc)


class MyJobsKeepsTheWideningNote(unittest.TestCase):
    def test_results_again_repeats_the_note(self):
        job = {"id": "j1", "title": "Technician in Electrical", "company": "Windsor Forest Colleges Group",
               "location": "Slough, SL3 8BY, United Kingdom", "score": 73, "url": "https://x.test/j1", "why": ""}
        note = "No live electrician jobs in London right now, so here are electrical technician jobs within 50 miles: Slough."
        state = {"role": "electrician", "location": "United Kingdom", "city": "London", "ranked": [job],
                 "page": ["j1"], "page_start": 1, "seen": ["j1"], "note": note}
        r = agent._results_again_reply("t-sender", state)
        self.assertIn("within 50 miles: Slough", r["text"])
        self.assertRegex(r["text"], checks.WIDEN_NOTE_RE)

    def test_read_as_line_is_not_repeated(self):
        job = {"id": "j1", "title": "Chef", "company": "Co", "location": "Manchester", "score": 75,
               "url": "https://x.test/j1", "why": ""}
        state = {"role": "chef", "location": "Manchester", "ranked": [job], "page": ["j1"], "page_start": 1,
                 "seen": ["j1"], "note": "I read *chief* as *chef*."}
        r = agent._results_again_reply("t-sender", state)
        self.assertNotIn("I read", r["text"])


class CheckerRules(unittest.TestCase):
    def test_staff_accountant_is_entry_level(self):
        self.assertEqual(checks.level_problem("junior", "Corporate Staff Accountant - Germany, UK, Ireland Remote (IE)",
                                              "Accountant"), "")
        self.assertTrue(checks.oracle_level_ok("junior", "Staff Accountant", "Accountant"))

    def test_other_staff_and_senior_titles_still_flagged(self):
        self.assertTrue(checks.level_problem("junior", "Senior Staff Accountant, Accounts Payable", "Accountant"))
        self.assertTrue(checks.level_problem("junior", "Staff Software Engineer", "Software engineer"))
        self.assertTrue(checks.level_problem("junior", "Staff Accountant Manager", "Accountant"))

    def test_euro_pay_on_a_job_open_to_a_euro_country(self):
        job = {"badges": ["€4k–€8k monthly"], "loc": ""}
        full = {"location": "Remote (United Kingdom, Bulgaria, Hungary, Slovakia)"}
        self.assertEqual(checks.currency_problem(job, full, None), "")

    def test_euro_pay_on_a_uk_only_job_still_flagged(self):
        job = {"badges": ["€4k–€8k monthly"], "loc": ""}
        self.assertTrue(checks.currency_problem(job, {"location": "Remote (United Kingdom)"}, None))
        self.assertTrue(checks.currency_problem(job, {"location": "London, United Kingdom"}, "united kingdom"))


if __name__ == "__main__":
    unittest.main()
