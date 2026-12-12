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
        ranked = [{"id": str(i), "title": "Data Analyst", "company": f"Co{i}", "location": "London", "score": 80, "url": "https://x"} for i in range(14)]
        ranked.insert(1, {"id": "dup", "title": "Data Analyst", "company": "Co0 Group", "location": "London", "score": 80, "url": "https://x"})
        out = agent._top10_reply({"ranked": ranked, "role": "Data analyst", "location": "London"})
        text = str(out)
        self.assertIn("10. ", text)
        self.assertNotIn("11. ", text)
        self.assertNotIn("Co0 Group", text)

    def test_top10_without_search(self):
        self.assertIn("Search first", str(agent._top10_reply({})))
