"""'Admin assistant in New York' with none exact: similar jobs in New York before the whole US; quick links open pages."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402
from test_qa_conversations import Base  # noqa: E402


class RelatedTitles(unittest.TestCase):
    def test_admin_family(self):
        rel = agent._broader_roles("admin assistant")
        for t in ("executive assistant", "office manager", "receptionist", "administrative assistant"):
            self.assertIn(t, rel)
        self.assertNotIn("assistant", rel)  # never a bare generic word


class QuickLinks(Base):
    def test_quick_links_are_redirects(self):
        r = self.say("Data analyst jobs in London")
        payload = r["metadata"]["card_payload"]
        root = json.loads(payload)["root"]

        def walk(n, out):
            if isinstance(n, dict):
                if n.get("type") == "button":
                    out.append(n)
                for v in n.values():
                    walk(v, out)
            elif isinstance(n, list):
                for v in n:
                    walk(v, out)
            return out
        links = [b for b in walk(root, []) if b["label"].startswith(("👥 ", "📅 ")) and "redirect" in str(b["action"])]
        self.assertTrue(links)
        for b in links:
            self.assertIn("redirect", b["action"])  # opens the page, never sent back as a chat selection
            self.assertTrue(b["action"]["redirect"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()


class SearchedCityFirst(unittest.TestCase):
    def test_searched_city_first(self):
        import matcher
        self.assertEqual(matcher.short_location("San Francisco, California, New York", prefer="New York"),
                         "New York +2 more")
        self.assertEqual(matcher.short_location("Austin, TX; New York, NY", prefer="New York"), "New York, NY +1 more")
        self.assertEqual(matcher.short_location("London", prefer="London"), "London")
