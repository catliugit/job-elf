import json
import unittest
from unittest.mock import patch

import agent


class IntakeTests(unittest.TestCase):
    S = "intake-tester"

    def setUp(self):
        agent.reset_history()

    def test_hi_asks_region_with_buttons(self):
        r = agent.route_message("hi", self.S)
        self.assertIn("where", r["text"])
        self.assertIn("Other country", r["metadata"]["card_payload"])
        self.assertIn('"action":"intake"', r["metadata"]["card_payload"])

    def test_full_flow_then_search(self):
        with patch.object(agent, "_search_reply", return_value={"title": "Job Elf · Top", "text": "ok"}) as sr:
            agent.route_message("hi", self.S)
            r = agent.route_message(json.dumps({"action": "intake", "value": "Europe"}), self.S)
            self.assertIn("United Kingdom", r["metadata"]["card_payload"])
            self.assertIn("city", agent.route_message("United Kingdom", self.S)["text"])
            self.assertIn("job", agent.route_message("London", self.S)["text"])
            r = agent.route_message("Design & creative", self.S)
            self.assertIn("Graphic designer", r["metadata"]["card_payload"])
            self.assertIn("experience", agent.route_message("graphic designer", self.S)["text"])
            self.assertIn("CV", agent.route_message("3 years", self.S)["text"])
            agent.route_message("Skip, show my jobs", self.S)
        req = sr.call_args.args[1]
        self.assertEqual(req["location"], "London")
        self.assertEqual(req["level"], "mid")
        self.assertIn("graphic designer", req["role"].lower())
        self.assertNotIn("intake", agent._get_state(self.S))

    def test_typed_city_and_title_skip_steps(self):
        with patch.object(agent, "_search_reply", return_value={"title": "Job Elf · Top", "text": "ok"}) as sr:
            agent.route_message("hi", self.S)
            self.assertIn("job", agent.route_message("Toronto", self.S)["text"])
            self.assertIn("experience", agent.route_message("UX designer", self.S)["text"])
            agent.route_message("5+ years", self.S)
            agent.route_message("skip", self.S)
        self.assertEqual(sr.call_args.args[1]["location"], "Toronto")

    def test_role_only_skips_role_question(self):
        r = agent.route_message("graphic designer jobs", self.S)
        self.assertIn("where", r["text"])
        self.assertEqual(agent._get_state(self.S)["intake"]["role"].lower(), "graphic designer")

    def test_a_field_shows_its_jobs_first_then_the_place(self):
        r = agent.route_message("graphic design jobs", self.S)  # a field, no single job: buttons first (22 Dec 2026)
        self.assertIn("Graphic designer", r["metadata"]["card_payload"])
        self.assertIn("where", agent.route_message("Graphic designer", self.S)["text"])

    def test_remote_skips_city(self):
        agent.route_message("graphic designer jobs", self.S)
        self.assertIn("experience", agent.route_message("Remote / anywhere", self.S)["text"])  # skips city + industry

    def test_cancel(self):
        agent.route_message("hi", self.S)
        agent.route_message("cancel", self.S)
        self.assertNotIn("intake", agent._get_state(self.S))
