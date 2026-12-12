import json
import unittest
from unittest.mock import patch

import agent


class IntakeTests(unittest.TestCase):
    S = "intake-tester"

    def setUp(self):
        agent.reset_history()

    def test_hi_asks_role_with_sector_buttons(self):
        r = agent.route_message("hi", self.S)
        self.assertIn("What kind of role", r["text"])
        self.assertIn("Healthcare", r["metadata"]["card_payload"])
        self.assertIn('"action":"intake"', r["metadata"]["card_payload"])

    def test_full_flow_then_search(self):
        with patch.object(agent, "_search_reply", return_value={"title": "Job Elf · Top", "text": "ok"}) as sr:
            agent.route_message("hi", self.S)
            r = agent.route_message(json.dumps({"action": "intake", "value": "Design & creative"}), self.S)
            self.assertIn("Graphic designer", r["metadata"]["card_payload"])  # sector -> its roles
            self.assertIn("country", agent.route_message("graphic designer", self.S)["text"])
            self.assertIn("city", agent.route_message("United Kingdom", self.S)["text"])
            self.assertIn("experience", agent.route_message(json.dumps({"action": "intake", "value": "London"}), self.S)["text"])
            self.assertIn("CV", agent.route_message("3 years", self.S)["text"])
            agent.route_message("Skip, show my jobs", self.S)
        req = sr.call_args.args[1]
        self.assertEqual(req["location"], "London")
        self.assertEqual(req["level"], "mid")
        self.assertIn("graphic designer", req["role"].lower())
        self.assertNotIn("intake", agent._get_state(self.S))

    def test_role_only_skips_role_question(self):
        r = agent.route_message("graphic design jobs", self.S)
        self.assertIn("country", r["text"])
        self.assertEqual(agent._get_state(self.S)["intake"]["role"].lower(), "graphic design")

    def test_remote_skips_city(self):
        agent.route_message("graphic design jobs", self.S)
        self.assertIn("experience", agent.route_message("Remote / anywhere", self.S)["text"])

    def test_cancel(self):
        agent.route_message("hi", self.S)
        agent.route_message("cancel", self.S)
        self.assertNotIn("intake", agent._get_state(self.S))
