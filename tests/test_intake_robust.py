"""Guided intake robustness: typed places, industries, greetings, help, free text and the step counter."""
import re
import unittest
from unittest.mock import patch

import agent
from test_qa_conversations import Base, S, tap


def counter(r):
    m = re.search(r"Step (\d+) of (\d+)", r["text"])
    return (int(m.group(1)), int(m.group(2))) if m else None


class PlaceTests(Base):
    def it(self):
        return agent._get_state(S)["intake"]

    def test_city_at_country_step_fills_city_and_country(self):
        for a in ("hi", "Europe", "berlin"):
            self.say(a)
        self.assertEqual((self.it()["city"], self.it()["country"]), ("Berlin", "Germany"))
        self.assertEqual(self.step(), "sector")

    def test_city_comma_country_and_alias_at_region_step(self):
        for text, city, country in (("Munich, Germany", "Munich", "Germany"), ("NYC", "New York", "United States"),
                                    ("Zürich", "Zurich", "Switzerland"), ("München", "Munich", "Germany"),
                                    ("Sao Paulo", "São Paulo", "Brazil")):
            agent._SENDER_STATE.clear()
            self.say("hi")
            self.say(text)
            self.assertEqual((self.it()["city"], self.it()["country"]), (city, country), text)
            self.assertEqual(self.step(), "sector", text)

    def test_short_country_names_are_normalised(self):
        for a in ("hi", "europe"):
            self.say(a)
        r = self.say("uk")
        self.assertIn("city** in United Kingdom", r["text"])

    def test_job_words_and_numbers_are_not_places(self):
        for word in ("manager", "engineer", "hybrid", "10", "remote", "Tech"):
            self.assertFalse(agent._place_known(word), word)

    def test_job_title_at_region_step_is_noted_not_a_place(self):
        self.say("hi")
        r = self.say("product manager")
        self.assertNotIn("city** in", r["text"])
        self.assertEqual(self.step(), "continent")
        self.assertEqual(self.it()["role"].lower(), "product manager")
        self.say("10")
        self.assertEqual(self.step(), "continent")

    def test_typo_offers_closest_place(self):
        for a in ("hi", "Europe"):
            self.say(a)
        r = self.say("germny")
        self.assertIn("Did you mean **Germany**", r["text"])
        self.assertIn("Germany", self.card(r))
        self.say(tap("intake", "Germany"))
        self.assertEqual(self.step(), "city")
        r = self.say("berln")
        self.assertIn("Did you mean **Berlin**", r["text"])

    def test_long_unknown_text_is_not_echoed_in_full(self):
        self.say("hi")
        r = self.say("I am looking for a job " * 200)
        self.assertIn("don't know", r["text"])
        self.assertLess(len(r["text"]), 800)

    def test_cv_at_city_step_is_saved_not_echoed(self):
        cv = ("Tom Lee, UX / Product Designer, Berlin\nI design web and mobile products end to end. 5 years experience.\n"
              "Experience: Senior Product Designer at Zalando, Figma, user research, prototyping, HTML, CSS.\n"
              "Education: BA Design. " + "Worked on design systems and accessibility. " * 6)
        for a in ("hi", "Europe", "United Kingdom"):
            self.say(a)
        r = self.say(cv)
        self.assertNotIn("Zalando", r["text"])
        self.assertIn("CV", r["text"])
        self.assertEqual(self.step(), "city")
        for a in ("London", "Design & creative", "UX designer", "5+ years"):
            self.say(a)
        self.assertTrue(self.requests)  # saved CV fills the optional CV step


class IndustryAndRoleTests(Base):
    def to_sector(self):
        for a in ("hi", "Europe", "United Kingdom", "London"):
            self.say(a)

    def test_sector_words_map_to_industry_then_ask_role(self):
        for word, label in (("Tech", "Tech & engineering"), ("marketing", "Marketing & sales"),
                            ("retail", "Retail & hospitality"), ("hospitality", "Retail & hospitality"),
                            ("data", "Data & AI"), ("design", "Design & creative"), ("healthcare", "Healthcare")):
            agent._SENDER_STATE.clear()
            self.to_sector()
            r = self.say(word)
            self.assertEqual(agent._get_state(S)["intake"]["sector"], label, word)
            self.assertEqual(self.step(), "role", word)
            self.assertIn("role", r["text"])

    def test_full_typed_flow_lands_on_the_right_steps(self):
        self.to_sector()
        for a, expect in (("Tech", "role"), ("Software engineer", "level"), ("2-4 years", "cv")):
            self.say(a)
            self.assertEqual(self.step(), expect, a)
        self.say("Skip, show my jobs")
        self.assertEqual(self.requests[-1]["role"].lower(), "software engineer")
        self.assertEqual(self.requests[-1]["level"], "mid")

    def test_role_typed_at_years_step_updates_role(self):
        self.to_sector()
        self.say("Tech")
        self.say("Software engineer")
        r = self.say("Data analyst")
        self.assertEqual(self.step(), "level")
        self.assertEqual(agent._get_state(S)["intake"]["role"], "Data analyst")
        self.assertIn("experience", r["text"])

    def test_long_sentence_is_not_a_role(self):
        self.to_sector()
        long = ("I have been working for many years in a lot of different places and honestly I would love "
                "something where I can grow and learn every day with good people")
        r = self.say(long)
        self.assertEqual(self.step(), "sector")
        self.assertNotIn(long, r["text"])
        self.assertNotIn("role", agent._get_state(S)["intake"])

    def test_work_from_home_sentence_stays_in_flow(self):
        self.to_sector()
        self.say("Tech & engineering")
        self.say("something creative with computers that pays well and lets me work from home sometimes please")
        self.assertFalse(self.requests)
        self.assertEqual(self.step(), "role")
        self.assertEqual(agent._get_state(S)["intake"]["city"], "London")


class InterruptTests(Base):
    def test_hello_mid_flow_keeps_answers(self):
        for a in ("hi", "Europe", "United Kingdom", "London"):
            self.say(a)
        r = self.say("hello")
        self.assertEqual(self.step(), "sector")
        self.assertEqual(agent._get_state(S)["intake"]["city"], "London")
        self.assertIn("industry", r["text"])
        self.say("Tech")
        self.assertEqual(self.step(), "role")

    def test_help_mid_flow_shows_help_and_reasks(self):
        for a in ("hi", "Europe", "Germany", "Berlin", "Tech & engineering", "Software engineer"):
            self.say(a)
        r = self.say("help")
        self.assertEqual(self.step(), "level")
        self.assertIn("cancel", r["text"])
        self.assertIn("experience", r["text"])
        self.say("2-4 years")
        r = self.say("help")
        self.assertEqual(self.step(), "cv")
        self.assertFalse(self.requests)


class LateSkipTests(Base):
    def test_skip_after_results_shows_jobs_not_a_search_for_skip(self):
        self.say("Data analyst jobs in London")
        n = len(self.requests)
        r = self.say("Skip, show my jobs")
        self.assertEqual(len(self.requests), n)
        self.assertIn("Data Analyst", r["text"])
        self.assertNotIn("intake", agent._get_state(S))


class StepCounterTests(Base):
    def test_total_never_changes(self):
        for path in (["hi", "skip"], ["hi", "remote"], ["hi", "london", "Tech"], ["hi", "Zurich"],
                     ["hi", "Europe", "uk", "London", "Tech", "Software engineer"]):
            agent._SENDER_STATE.clear()
            totals, nums = set(), []
            for a in path:
                c = counter(self.say(a))
                totals.add(c[1])
                nums.append(c[0])
            self.assertEqual(totals, {7}, path)
            self.assertEqual(nums, sorted(nums), path)

    def test_one_liner_total_stays_constant(self):
        with patch.object(agent, "_search_reply", return_value={"title": "t", "text": "ok"}):
            totals = {counter(self.say("data analyst jobs"))[1]}
            for a in ("Europe", "United Kingdom", "London"):
                totals.add(counter(self.say(a))[1])
        self.assertEqual(len(totals), 1)


if __name__ == "__main__":
    unittest.main()
