import json
import unittest

import agent
import cards
import matcher
import visa

ROWS = [
    {"Organisation Name": "Deliveroo Hop Limited", "Route": "Skilled Worker"},
    {"Organisation Name": "Revolut Ltd", "Route": "Global Business Mobility: Senior or Specialist Worker"},
    {"Organisation Name": "Monzo Bank Limited", "Route": "Skilled Worker"},
    {"Organisation Name": "ABC Holdings Ltd t/a Brightside Coffee", "Route": "Skilled Worker"},
    {"Organisation Name": "Seasonal Farms Ltd", "Route": "Seasonal Worker"},
    {"Organisation Name": "Data Insight Partners Ltd", "Route": "Skilled Worker"},
]


def _job(i, company, location="London"):
    return {"id": f"j{i}", "title": f"Analyst {i}", "company": company, "location": location, "score": 80}


class VisaTest(unittest.TestCase):
    def setUp(self):
        self._saved = (visa._index, visa._prefix)
        visa.set_index(*visa.build_index(ROWS))
        agent.reset_history() if hasattr(agent, "reset_history") else None
        agent.forget_sender("visa-test")

    def tearDown(self):
        visa.set_index(*self._saved)
        agent.forget_sender("visa-test")

    def test_normalise(self):
        self.assertEqual(visa.normalise("The Smith & Sons Group Holdings Ltd."), "smith and sons")
        self.assertEqual(visa.normalise("Revolut LTD"), "revolut")
        self.assertEqual(visa.normalise("Acme (UK) PLC"), "acme")

    def test_statuses(self):
        self.assertEqual(visa.sponsor_status("Revolut"), "licensed")
        self.assertEqual(visa.sponsor_status("Monzo"), "possible")
        self.assertIsNone(visa.sponsor_status("Seasonal Farms"))  # non-Skilled-Worker route dropped
        self.assertIsNone(visa.sponsor_status("Data"))  # generic / too short
        self.assertIsNone(visa.sponsor_status("Unknown Startup"))
        self.assertIsNone(visa.sponsor_status(""))

    def test_trading_as(self):
        self.assertEqual(visa.sponsor_status("Brightside Coffee"), "licensed")
        self.assertEqual(visa.sponsor_status("ABC Ltd"), "licensed")

    def test_feature_off_without_index(self):
        visa.set_index({}, {})
        self.assertIsNone(visa.sponsor_status("Revolut"))
        self.assertIsNone(visa.badge_for(_job(1, "Revolut")))
        md = matcher.results_markdown({"role": "Analyst", "location": "London", "mode": "quick", "matches": [_job(1, "Revolut")]})
        self.assertNotIn("🛂", md)

    def test_uk_only_badge(self):
        self.assertEqual(visa.badge_for(_job(1, "Revolut")), "🛂 Sponsors UK visas")
        self.assertEqual(visa.badge_for(_job(1, "Monzo", "Remote UK")), "🛂 Possibly a sponsor: check the ad")
        self.assertIsNone(visa.badge_for(_job(1, "Revolut", "Berlin, Germany")))

    def test_footnote_markdown_and_card(self):
        result = {"role": "Analyst", "location": "London", "mode": "quick", "show_visa": True,
                  "matches": [_job(1, "Revolut"), _job(2, "Nobody Ltd")]}
        md = matcher.results_markdown(result)
        self.assertIn("🛂 Sponsors UK visas", md)
        self.assertIn(visa.FOOTNOTE, md)
        _, meta = cards.results_card(result)
        self.assertIn("🛂 Sponsors UK visas", meta["card_payload"])
        self.assertIn("Check the job ad", meta["card_payload"])
        self.assertIn("£41,700", meta["card_payload"])
        self.assertIn("visa sponsors only", json.loads(meta["card_payload"])["root"]["title"])
        hidden = matcher.results_markdown({**result, "show_visa": False})  # badges only once visas come up
        self.assertNotIn("🛂", hidden)
        plain = matcher.results_markdown({**result, "matches": [_job(2, "Nobody Ltd")]})
        self.assertNotIn(visa.FOOTNOTE, plain)

    def test_filter_command_and_button(self):
        ranked = [_job(1, "Nobody Ltd"), _job(2, "Monzo"), _job(3, "Revolut"), _job(4, "Revolut", "Paris")]
        for msg in ("sponsors only", "visa sponsors", "only visa sponsors", "jobs that sponsor visas",
                    '{"action": "sponsors"}'):
            agent._set_state("visa-test", {"role": "Analyst", "location": "London", "ranked": list(ranked)})
            reply = agent.route_message(msg, "visa-test")
            text = str(reply)
            self.assertIn("visa sponsors", text, msg)
            self.assertIn("Analyst 3", text)
            self.assertIn("Analyst 2", text)
            self.assertNotIn("Analyst 1**", text)
            self.assertNotIn("Analyst 4", text)
            # design round 4: best fit first, confirmed and possible sponsors mixed (Monzo 'possible' ranks above
            # Revolut 'licensed' here because it was higher in the fit order)
            self.assertLess(text.index("Analyst 2"), text.index("Analyst 3"))

    def test_filter_needs_search(self):
        reply = agent.route_message("visa sponsors", "visa-test")  # no search yet: ask, with the filter on
        self.assertIn("sponsor UK visas", str(reply))
        self.assertTrue(agent._get_state("visa-test")["intake"]["sponsors"])

    def test_query_phrase_stripped(self):
        self.assertEqual(visa.SPONSOR_QUERY_RE.sub("", "Software engineer jobs in London that sponsor visas").strip(),
                         "Software engineer jobs in London")
        self.assertEqual(visa.SPONSOR_QUERY_RE.sub("", "Data analyst with visa sponsorship in Leeds").strip(),
                         "Data analyst in Leeds")


if __name__ == "__main__":
    unittest.main()
