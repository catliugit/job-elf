"""Editing a preference never traps the user or loses the old answer; '5+ years' is never a skill."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402
import matcher  # noqa: E402
from test_qa_conversations import S, Base, tap  # noqa: E402


class YearsNotSkill(unittest.TestCase):
    def test_plus_years_is_not_a_skill(self):
        r = agent.parse_request("Senior data analyst jobs in London, SQL and Python, 5+ years")
        self.assertEqual(r.get("skills"), ["SQL", "Python"])

    def test_bare_number_dropped(self):
        self.assertNotIn("3", matcher._split_skills("Figma, 3, Sketch", None))


class PrefEdit(Base):
    def _search(self):
        self.say("Senior data analyst jobs in London, SQL and Python, 5+ years")
        self.assertEqual(agent._get_state(S).get("level"), "senior")

    def test_my_preferences_mid_edit_shows_card_and_keeps_level(self):
        self._search()
        self.say(tap("edit", "level"))
        self.assertEqual(self.step(), "level")
        r = self.say("my preferences")
        self.assertIn("kept your last search", r["text"])
        self.assertIn("5+ years", r["text"])
        st = agent._get_state(S)
        self.assertFalse(st.get("intake"))
        self.assertEqual(st.get("level"), "senior")

    def test_skipping_the_edited_level_keeps_the_old_one(self):
        self._search()
        self.say(tap("edit", "level"))
        self.say("skip")
        self.assertEqual(agent._get_state(S).get("level"), "senior")

    def test_new_level_is_used(self):
        self._search()
        self.say(tap("edit", "level"))
        self.say(tap("intake", "0-1 years"))
        self.assertNotEqual(agent._get_state(S).get("level"), "senior")

    def test_old_edit_never_leaks_into_a_new_search(self):
        self._search()
        self.say(tap("edit", "level"))
        self.say("start over")
        self.assertNotIn("edit_from", agent._get_state(S))


if __name__ == "__main__":
    unittest.main()
