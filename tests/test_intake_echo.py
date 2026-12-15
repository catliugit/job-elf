"""Intake place_echo asks (geo-gate-2): a role-only message after a search keeps the saved place; a role and a bare
place in one line (even with a typo, no 'in') searches at once; a first message with only a place echoes it back
and asks the job; a role hidden in front of 'in <place>' is read as the role."""
import unittest

import agent
from test_qa_conversations import S, Base


class RoleOnlyAfterASearchKeepsThePlace(Base):
    def test_new_role_reuses_the_saved_city(self):
        self.say("Nurse jobs in Leeds")
        r = self.say("compliance officer jobs")
        self.assertNotIn("Where do you want to work", r["title"] + r["text"])
        self.assertEqual(self.requests[-1]["role"].lower(), "compliance officer")
        self.assertIn("Leeds", str(self.requests[-1].get("location")) + str(self.requests[-1].get("home_city")))

    def test_a_question_after_a_search_is_not_a_new_search(self):
        self.say("Nurse jobs in Leeds")
        n = len(self.requests)
        self.say("are these real jobs?")
        self.assertEqual(len(self.requests), n)


class RoleAndBarePlaceInOneLine(Base):
    def test_typo_role_and_bare_city_search_at_once(self):
        for text, place in (("acccount manager jobs Columbus", "Columbus"),
                            ("Veterinary nurse Lancashire", "Lancashire"),
                            ("compliance officer - Cumbria", "Cumbria")):
            agent._SENDER_STATE.clear()
            self.requests.clear()
            r = self.say(text)
            self.assertNotIn("Where do you want to work", r["title"], text)
            self.assertTrue(self.requests, text)
            req = self.requests[-1]
            self.assertIn(place, " ".join(str(req.get(k) or "") for k in ("location", "home_city", "strict_place")),
                          text)
            self.assertNotIn(place, req.get("skills") or [], text)

    def test_a_real_skill_is_never_taken_as_a_place(self):
        r = self.say("data analyst, SQL and Python")
        self.assertIn("where", (r["title"] + r["text"]).lower())  # no place given: asks where
        self.assertEqual(self.requests, [])

    def test_role_in_front_of_in_place_is_read(self):
        self.say("support worker in Essex")
        self.assertTrue(self.requests)
        self.assertEqual(self.requests[-1]["role"].lower(), "support worker")


class BarePlaceFirstMessageEchoes(Base):
    def test_bare_city_is_echoed_and_the_job_asked(self):
        for text in ("Leeds", "jobs Leeds", "Chicago"):
            agent._SENDER_STATE.clear()
            r = self.say(text)
            city = text.split()[-1]
            self.assertIn(f"Got it: {city}", r["text"], text)
            self.assertEqual(self.step(), "role", text)
            self.assertEqual(agent._get_state(S)["intake"].get("city"), city, text)


class RequestsAreNotRoleSearches(Base):
    def test_a_request_after_a_search_is_not_rerun_in_the_saved_place(self):
        self.say("Nurse jobs in Leeds")
        n = len(self.requests)
        self.say("can you suggest recruiters I could message please")
        self.assertEqual(len(self.requests), n)


class NationEcho(Base):
    def test_a_nation_is_echoed_as_typed(self):
        r = self.say("I want to work in Wales")
        self.assertIn("Got it: Wales", r["text"])


if __name__ == "__main__":
    unittest.main()
