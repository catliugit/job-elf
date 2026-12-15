import unittest

import agent


class MentionTests(unittest.TestCase):
    def test_strips_agent_address_and_handle(self):
        addr = "@agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a"
        self.assertEqual(agent.strip_mentions(f"{addr} Data analyst jobs in London"), "Data analyst jobs in London")
        self.assertEqual(agent.strip_mentions("@job-elf, nursing jobs"), "nursing jobs")
        self.assertEqual(agent.strip_mentions("Data analyst jobs"), "Data analyst jobs")
        self.assertEqual(agent.strip_mentions("email me at a@b.com"), "email me at a@b.com")
        self.assertEqual(agent.strip_mentions(addr), "")


if __name__ == "__main__":
    unittest.main()


class Top10Tests(unittest.TestCase):
    def test_top10_dedupes_and_caps(self):
        ranked = [{"id": str(i), "title": "Data Analyst", "company": f"Co{i}", "location": "London", "score": 80, "url": "https://x"} for i in range(24)]
        ranked.insert(1, {"id": "dup", "title": "Data Analyst", "company": "Co0 Group", "location": "London", "score": 80, "url": "https://x"})
        out = agent._top10_reply({"ranked": ranked, "role": "Data analyst", "location": "London"})
        text = str(out)
        self.assertIn("20. ", text)  # Top 20 (was Top 10)
        self.assertNotIn("21. ", text)
        self.assertNotIn("Co0 Group", text)

    def test_top10_only_70_plus(self):
        ranked = [{"id": str(i), "title": "Data Analyst", "company": f"Co{i}", "location": "London",
                   "score": 90 - i * 5, "url": "https://x"} for i in range(8)]  # 90,85,...,55
        text = str(agent._top10_reply({"ranked": ranked, "role": "data analyst", "location": "London"}))
        self.assertIn("Co4", text)       # 70% kept
        self.assertNotIn("Co5", text)    # 65% dropped
        self.assertIn("All 5 good matches", text)  # every good match, said once (no 'I don't pad' aside)
        self.assertIn("data analyst jobs in London", text)

    def test_top10_one_per_company(self):
        # design round 4: Top 10 is the same list 'more' pages through (one company per page, max 2 per company
        # overall), so the user never sees a job on 'more' that Top 10 then leaves out
        ranked = [{"id": str(i), "title": f"Analyst {i}", "company": "Wise", "location": "London", "score": 85}
                  for i in range(5)]
        text = str(agent._top10_reply({"ranked": ranked, "role": "analyst", "location": "London"}))
        self.assertIn("1. ", text)
        self.assertIn("2. ", text)
        self.assertNotIn("3. ", text)

    def test_top10_none_above_70(self):
        ranked = [{"id": "1", "title": "Nurse", "company": "NHS", "location": "Leeds", "score": 50}]
        self.assertIn("No close matches", str(agent._top10_reply({"ranked": ranked, "role": "nurse"})))

    def test_top10_prefix_regex(self):
        self.assertTrue(agent._TOP10_PREFIX_RE.match("top 10 data analyst jobs in London"))
        self.assertTrue(agent._TOP10_PREFIX_RE.match("Show me the top ten nurse jobs"))
        self.assertFalse(agent._TOP10_PREFIX_RE.match("data analyst top 10"))

    def test_top10_without_search(self):
        self.assertIn("last search", str(agent._top10_reply({})))
