"""Regressions found by the full conversation sweep (12 Dec)."""
import unittest

import agent
import matcher


class SweepRegressionTests(unittest.TestCase):
    def setUp(self):
        agent.reset_history()

    def test_skill_after_in_is_not_a_location(self):
        p = matcher.parse_request("I am a data analyst with 3 years experience in SQL, Python and Tableau")
        self.assertNotEqual(p["location"], "SQL")

    def test_real_city_after_in_still_works(self):
        self.assertEqual(matcher.parse_request("Barista jobs in Porto")["location"], "Porto")

    def test_short_about_me_counts_as_cv(self):
        text = ("I am a data analyst with 3 years experience in SQL, Python, Tableau, Excel and dashboarding "
                "at a retail company, building KPI reports.")
        self.assertTrue(agent._looks_like_cv(text))
        self.assertFalse(agent._looks_like_cv("Data analyst jobs in London, SQL and Python"))

    def test_top10_reply_has_buttons_card(self):
        ranked = [{"id": str(i), "title": "Data Analyst", "company": f"Co{i}", "location": "London", "score": 85,
                   "url": "https://x"} for i in range(4)]
        r = agent._top10_reply({"ranked": ranked, "role": "data analyst", "location": "London"})
        self.assertIsNotNone(r["metadata"])
        self.assertIn("Change search", r["metadata"]["card_payload"])  # action buttons present

    def test_single_match_grammar(self):
        md = matcher.results_markdown({"role": "Nurse", "location": "Leeds", "mode": "quick match",
                                       "matches": [{"id": "1", "title": "Nurse", "score": 70}]})
        self.assertIn("Your best **Nurse** match", md)
        self.assertNotIn("top 1", md)

    def test_off_topic_starts_guided_questions(self):
        r = agent.route_message("tell me a joke", "sweep-junk")
        self.assertIn("where", r["text"])
        self.assertIn("Other country", r["metadata"]["card_payload"])


class StayLocalTests(unittest.TestCase):
    def test_city_then_country_then_broader_never_abroad(self):
        from unittest.mock import patch
        live = {("BI analyst", "London"): [], ("BI analyst", "United Kingdom"): [],
                ("data analyst", "London"): [{"id": "1"}], ("analyst", "London"): [{"id": "2"}]}
        with patch.object(agent.sources, "search_index", side_effect=lambda r, p, near=None: live.get((r, p), [])):
            role, place, note = agent._localize("BI analyst", "London", "United Kingdom")
        # same job family, never the generic head noun "analyst" (QA: it pulled in unrelated jobs)
        self.assertEqual((role, place), ("data analyst", "London"))
        self.assertIn("No live BI analyst jobs in London", note)

    def test_nothing_local_returns_none(self):
        from unittest.mock import patch
        with patch.object(agent.sources, "search_index", return_value=[]):
            self.assertIsNone(agent._localize("Nurse", "", "United Kingdom"))


class GapTests(unittest.TestCase):
    def test_role_word_is_never_the_gap(self):
        s = matcher.keyword_score({"role": "UX designer", "skills": [], "location": None, "level": None},
                                  {"title": "UX Designer", "description": "UX research and Figma prototypes", "location": "Toronto"})
        self.assertNotIn("UX", s["missing_skills"])

    def test_cv_skills_never_lower_the_score(self):
        # a job that asks for any of your CV skills is never scored lower for adding the CV
        job = {"title": "Data Analyst", "description": "Join our team in London. SQL a plus.", "location": "London"}
        base = matcher.keyword_score({"role": "Data analyst", "skills": [], "location": "London", "level": None}, job)
        cv = matcher.keyword_score({"role": "Data analyst", "skills": ["SQL", "Python", "Tableau", "dbt"],
                                    "location": "London", "level": None}, job)
        self.assertGreaterEqual(cv["score"], base["score"])

    def test_title_only_match_is_capped_once_skills_are_known(self):
        # design round 4: you gave skills and the ad lists none of them -> 'worth a look' at most (74%), said plainly
        job = {"title": "Data Analyst", "description": "Join our team in London.", "location": "London"}
        cv = matcher.keyword_score({"role": "Data analyst", "skills": ["SQL", "Python", "Tableau", "dbt"],
                                    "location": "London", "level": None}, job)
        self.assertLessEqual(cv["score"], matcher.TITLE_ONLY_MAX)
        self.assertIn("Title match only: check the skills in the ad", cv["why"])
