"""Typing instead of tapping: 'idk', two jobs at once, a field or an interest shows the closest job buttons, then the
other questions follow. Offline: find_matches is mocked (Base)."""
import json
import unittest

import agent
import cv_reader  # noqa: F401  (imported by the agent; a missing file must fail here)
import role_ideas
from test_qa_conversations import S, Base, tap


def buttons(r):
    out = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "button":
                out.append(x["label"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(json.loads((r.get("metadata") or {}).get("card_payload") or "{}"))
    return out


class TypedJobTests(Base):
    def at_job_question(self):
        self.say("hi")
        self.say("London")
        self.assertEqual(self.step(), "role")

    def has(self, r, *words):
        b = " | ".join(buttons(r)).lower()
        for w in words:
            self.assertIn(w.lower(), b)

    def test_two_jobs_show_buttons_for_both_even_with_a_typo(self):
        for t in ("im looking for scientist or graphic design roles", "im looking for scientist or graphic deisgn roles"):
            agent._SENDER_STATE.clear()
            self.at_job_question()
            self.has(self.say(t), "scientist", "graphic designer")
            self.assertEqual(self.step(), "role")

    def test_two_jobs_as_the_very_first_message(self):
        r = self.say("im looking for scientist or graphic design roles")
        self.has(r, "scientist", "graphic designer")
        self.assertEqual(self.requests, [])  # nothing searched before the person has picked

    def test_after_the_pick_the_other_questions_follow(self):
        self.say("im looking for scientist or graphic design roles")
        self.say("Graphic designer")
        self.assertIn(self.step(), ("country", "city"))
        self.say("London")
        self.assertEqual(self.step(), "level")
        self.say("2-4 years")
        self.assertEqual(self.step(), "cv")
        self.say("Show my jobs")
        self.assertEqual(self.requests[-1]["role"].lower(), "graphic designer")

    def test_idk_asks_what_they_enjoy_then_shows_jobs(self):
        for t in ("idk", "i dont know", "not sure", "no idea"):
            agent._SENDER_STATE.clear()
            self.at_job_question()
            r = self.say(t)
            self.assertIn("enjoy", (r["text"] + self.card(r)).lower(), t)
            self.assertEqual(self.step(), "role", t)
        r = self.say("Being creative")
        self.has(r, "design")

    def test_idk_twice_still_moves_on(self):
        self.at_job_question()
        self.say("idk")
        self.assertGreaterEqual(len(buttons(self.say("idk"))), 5)

    def test_idk_at_the_other_questions(self):
        self.at_job_question()
        self.say("Nurse")
        self.assertEqual(self.step(), "level")
        self.say("idk")
        self.assertEqual(self.step(), "cv")
        self.say("idk")
        self.assertEqual(len(self.requests), 1)

    def test_place_in_the_sentence_is_kept(self):
        self.say("scientist or graphic designer in London")
        self.say("Graphic designer")
        self.assertEqual(self.step(), "level")
        self.assertIn("London", json.dumps(agent._get_state(S)["intake"]))

    def test_a_clear_job_and_place_still_searches_directly(self):
        self.say("marketing jobs in London")
        self.assertEqual(len(self.requests), 1)

    def test_one_trade_with_and_in_it_is_one_job(self):
        for t in ("painter and decorator in Derby", "any painter and decorator jobs in Lagos?", "illustrator jobs in London"):
            agent._SENDER_STATE.clear()
            self.requests.clear()
            self.say(t)
            self.assertTrue(self.requests, t)

    def test_a_job_then_skills_still_searches_directly(self):
        self.say("hi! Mid-level store manager Munich, Customer service, Leadership and Retail")
        self.assertTrue(self.requests)  # searched, no question first
        self.assertIn("store manager", self.requests[0]["role"].lower())
        for t in ("chef, baker or barista", "nurse, teacher or carer"):  # a list of jobs is still a choice
            agent._SENDER_STATE.clear()
            self.say(t)
            self.assertEqual(self.step(), "role", t)

    def test_remote_typed_at_the_job_question_is_the_place(self):
        self.say("im looking for scientist or graphic design roles")
        self.say("Graphic designer")
        self.say("remote")
        self.assertEqual(self.step(), "level")

    def test_jokes_and_events_are_not_job_ideas(self):
        self.at_job_question()
        self.assertNotIn("closest", self.say("tell me a joke")["text"].lower())
        self.assertIsNone(role_ideas.ideas("tell me a joke", lambda x: False))


class ReviewTests(Base):
    """Faults a separate reviewer found before the release of 22 Dec 2026."""

    def test_a_place_with_no_in_is_kept(self):
        for t, town in (("chef or baker Leeds", "Leeds"), ("nurse or carer Leeds", "Leeds"), ("barista, waiter London", "London"),
                        ("hr or admin manchester", "Manchester")):
            agent._SENDER_STATE.clear()
            b = " | ".join(buttons(self.say(t))).lower()
            self.assertNotIn(town.lower(), b, t)
            self.assertIn(town, json.dumps(agent._get_state(S)["intake"]), t)

    def test_visa_words_are_not_part_of_the_job(self):
        r = self.say("visa sponsor data analyst or engineer jobs")
        self.assertNotIn("visa", " | ".join(buttons(r)).lower())
        self.assertTrue(agent._get_state(S)["intake"].get("sponsors"))

    def test_dislikes_are_never_offered(self):
        for t in ("dont want to work with kids", "i hate working with animals", "I can't work with children"):
            self.assertEqual(role_ideas.ideas(t, agent._looks_like_role), {"kind": "unsure"}, t)
        self.assertEqual(role_ideas.ideas("i cant work with children but like computers", agent._looks_like_role)["said"], "computers")
        self.assertEqual(role_ideas.ideas("i dont mind working with kids", agent._looks_like_role)["said"], "kids")

    def test_an_interest_with_a_place_keeps_both(self):
        r = self.say("I want to work with animals in Leeds")
        self.assertIn("animal", " | ".join(buttons(r)).lower())
        self.assertIn("Leeds", json.dumps(agent._get_state(S)["intake"]))

    def test_not_sure_with_a_place_keeps_the_place(self):
        self.say("not sure, London")
        self.assertIn("London", json.dumps(agent._get_state(S)["intake"]))
        self.assertEqual(self.step(), "role")

    def test_the_any_button_typed_out_moves_on(self):
        for t in ("hi", "London", "scientist", "Any scientist job"):
            self.say(t)
        self.assertNotEqual(self.step(), "role")

    def test_a_sentence_about_people_is_not_two_job_titles(self):
        self.assertIsNone(role_ideas.ideas("I am a chef and my wife is a nurse", agent._looks_like_role))

    def test_undo_never_grows_without_end(self):
        self.say("hi")
        self.say("London")
        for _ in range(30):
            for t in ("i like animals", "idk", "something creative"):
                self.say(t)
        self.assertLessEqual(len(agent._get_state(S)["intake"].get("_undo") or []), 40)


class RealWordsTests(Base):
    """Real words are never 'spell-fixed' into another word, and an exact job title moves straight on (22 Dec 2026)."""

    def test_real_words_are_left_alone(self):
        for t in ("law", "tax advisor", "freelance designer", "Deputy Ward Sister", "Tailor", "Marine Engineering Technician",
                  "trading assistant", "branding manager", "water engineer", "chief of staff", "chief executive"):
            self.assertEqual(agent._typo_fixed(t)[1], [], t)
            self.assertEqual(agent._role_words_fixed(t)[1], [], t)

    def test_real_typos_are_still_fixed(self):
        for t, want in (("nurce", "nurse"), ("desinger", "designer"), ("sous chief", "sous chef"), ("jobs in leads", "jobs in Leeds"),
                        ("data analist", "data analyst")):
            self.assertEqual(agent._typo_fixed(t)[0].lower(), want.lower(), t)

    def test_exact_titles_never_get_stuck_at_the_job_question(self):
        for t in ("Senior Research Scientist", "Research scientist", "Head of Copy", "Tailor", "Deputy Ward Sister", "Marine Engineering Technician"):
            agent._SENDER_STATE.clear()
            self.say("hi")
            self.say("London")
            r = self.say(t)
            self.assertNotEqual(self.step(), "role", t)
            self.assertNotIn("Noted:", r["text"], t)


CV = ("Priya Nair\nLeeds LS6\npriya@example.com\n07700 900123\n\nProfile\nEvents officer who also helped with recruitment and visa paperwork.\n\n"
      "Experience\nEvents Officer, Northway Charity\nJune 2022 - present\n- ran 40 events\n\nEducation\nBA History, 2021\n\nSkills\nbudgeting, Canva")


class PastedCvTests(Base):
    def test_cv_with_events_and_recruitment_in_it_is_read_as_a_cv(self):
        r = self.say(CV)
        it = agent._get_state(S)["intake"]
        self.assertTrue(it.get("cv"))
        self.assertIn("CV", r["text"])
        self.assertIn("events officer", json.dumps(it).lower())
        self.assertIn("Leeds", json.dumps(it))

    def test_cv_at_the_job_question_offers_jobs_from_it(self):
        self.say("hi")
        self.say("London")
        self.assertIn("events officer", " | ".join(buttons(self.say(CV))).lower())

    def test_different_job_button(self):
        r = self.say(CV)
        self.assertIn(agent.DIFFERENT_JOB, " | ".join(buttons(r)))
        self.say(agent.DIFFERENT_JOB)
        self.assertEqual(self.step(), "role")

    def test_cv_at_the_last_step_keeps_the_job_they_chose(self):
        for t in ("hi", "London", "Nurse", "2-4 years"):
            self.say(t)
        self.say(CV)
        self.assertEqual(self.requests[-1]["role"].lower(), "nurse")


class SamePlaceNameTests(unittest.TestCase):
    def test_namesakes_abroad_stay_abroad(self):
        for t, country in (("Halifax, Nova Scotia", "Canada"), ("Hamilton, Ontario", "Canada"), ("Newcastle, NSW", "Australia"),
                           ("Richmond, Virginia", "United States"), ("Halifax", "United Kingdom"), ("Newcastle", "United Kingdom")):
            self.assertEqual((agent._resolve_place(t) or {}).get("country"), country, t)


class SecondReviewTests(unittest.TestCase):
    def test_a_place_at_the_end_with_no_in(self):
        for t, what, city in (("chef or baker Reading", "chef or baker", "Reading"), ("chef or baker London UK", "chef or baker", "London"),
                              ("chef or baker, Leeds, UK", "chef or baker", "Leeds"), ("chef or baker leeds or york", "chef or baker", "Leeds"),
                              ("chef or baker full time Leeds", "chef or baker", "Leeds")):
            got, where = agent._split_place(t)
            self.assertEqual((agent._resolve_place(where) or {}).get("city"), city, t)
            self.assertEqual(got, what, t)

    def test_a_town_and_its_state_stay_together(self):
        for t, city, country in (("nurse or carer London Ontario", "London", "Canada"), ("nurse or carer in London Ontario", "London", "Canada"),
                                 ("nurse or teacher Birmingham Alabama", "Birmingham", "United States"),
                                 ("chef or waiter Cambridge Massachusetts", "Cambridge", "United States"),
                                 ("chef or waiter Paris Texas", "Paris", "United States"), ("chef or waiter Halifax Nova Scotia", "Halifax", "Canada"),
                                 ("chef or waiter Portland Maine", "Portland", "United States"), ("nurse or carer London, Ontario", "London", "Canada"),
                                 ("nurse or carer leeds and york", "Leeds", "United Kingdom")):
            what, where = agent._split_place(t)
            got = agent._resolve_place(where) or {}
            self.assertEqual((got.get("city", "").split(",")[0], got.get("country")), (city, country), t)
            self.assertNotIn(city.lower(), what.lower(), t)

    def test_working_hours_and_near_me_are_never_part_of_a_job(self):
        for t in ("chef or baker full time", "chef or baker part-time", "chef or baker near me", "chef or baker abroad"):
            self.assertEqual(agent._split_place(t), ("chef or baker", ""), t)
        self.assertEqual(agent._split_place("i like writing and reading")[1], "")

    def test_cant_decide(self):
        for t in ("i cant decide between marketing and sales", "I can't choose between nurse or teacher"):
            idea = agent._ideas_from(t)
            self.assertEqual(idea["kind"], "pick", t)
            self.assertEqual(idea["n"], 2, t)
            self.assertNotIn("decide", json.dumps(idea))
        for t in ("i cant decide", "i hate sales"):
            self.assertEqual(agent._ideas_from(t), {"kind": "unsure"}, t)
        self.assertNotIn("mind", json.dumps(agent._ideas_from("i dont mind cleaning or kitchen work")))
        self.assertIsNone(agent._ideas_from("nurse"))

    def test_a_like_after_a_dislike(self):
        idea = agent._ideas_from("i hate my job and want to work with animals")
        self.assertEqual(idea["kind"], "pick")
        self.assertIn("vet", json.dumps(idea).lower())


if __name__ == "__main__":
    unittest.main()
