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
        self.assertIn("Top 10", r["metadata"]["card_payload"])  # quick-action button present

    def test_single_match_grammar(self):
        md = matcher.results_markdown({"role": "Nurse", "location": "Leeds", "mode": "quick match",
                                       "matches": [{"id": "1", "title": "Nurse", "score": 70}]})
        self.assertIn("Your best **Nurse** match", md)
        self.assertNotIn("top 1", md)

    def test_off_topic_starts_guided_questions(self):
        r = agent.route_message("tell me a joke", "sweep-junk")
        self.assertIn("where", r["text"])
        self.assertIn("Europe", r["metadata"]["card_payload"])


class StayLocalTests(unittest.TestCase):
    def test_city_then_country_then_broader_never_abroad(self):
        from unittest.mock import patch
        live = {("BI analyst", "London"): [], ("BI analyst", "United Kingdom"): [],
                ("analyst", "London"): [{"id": "1"}]}
        with patch.object(agent.sources, "search_index", side_effect=lambda r, p: live.get((r, p), [])):
            role, place, note = agent._localize("BI analyst", "London", "United Kingdom")
        self.assertEqual((role, place), ("analyst", "London"))
        self.assertIn("No live BI analyst jobs in London", note)

    def test_nothing_local_returns_none(self):
        from unittest.mock import patch
        with patch.object(agent.sources, "search_index", return_value=[]):
            self.assertIsNone(agent._localize("Nurse", "", "United Kingdom"))
