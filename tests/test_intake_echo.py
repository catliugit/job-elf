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


class GenericPhrasesAfterASearch(Base):
    """Reviewer #5: 'other jobs', 'similar jobs', 'agency work' after a search never run a junk search or replace
    the saved job."""
    def test_generic_phrases_keep_the_search(self):
        for text in ("other jobs", "similar jobs", "better jobs", "local jobs", "agency work", "more jobs",
                     "any jobs", "different jobs", "new jobs"):
            agent._SENDER_STATE.clear()
            self.requests.clear()
            self.say("Nurse jobs in Leeds")
            n = len(self.requests)
            r = self.say(text)
            if text != "new jobs":  # 'new jobs' is the existing 'what's new' refresh of the user's own search
                self.assertEqual(len(self.requests), n, text)
            self.assertTrue(all(q["role"].lower() == "nurse" for q in self.requests[n:]), text)
            self.assertEqual(agent._get_state(S)["role"].lower(), "nurse", text)
            self.assertNotIn(f"No live {text}", r["text"], text)


class RelatedTapIsSafe(Base):
    """Reviewer #6: a related tap that finds nothing keeps the user's own job, and only the offered value is
    accepted."""
    def offer(self):
        from unittest.mock import patch
        note = "No live nurse jobs in Leeds right now, so these are the closest match: midwife jobs in Leeds."
        with patch.object(agent, "_localize", return_value=("midwife", "Leeds", note)), \
                patch.object(agent, "_localize_ring", return_value=None):
            self.say("Nurse jobs in Leeds")
        self.assertEqual(agent._get_state(S).get("related_offer"), "midwife")

    def test_tap_with_no_hits_keeps_the_users_role(self):
        from unittest.mock import patch
        from test_qa_conversations import tap
        self.offer()
        with patch.object(agent, "_localize", return_value=None):
            self.say(tap("related", "midwife"))
        self.assertEqual(agent._get_state(S)["role"].lower(), "nurse")

    def test_forged_value_is_rejected(self):
        from test_qa_conversations import tap
        self.offer()
        n = len(self.requests)
        self.say(tap("related", "x" * 500))
        self.say(tap("related", "brain surgeon"))
        self.assertEqual(len(self.requests), n)
        self.assertEqual(agent._get_state(S)["role"].lower(), "nurse")


class EveryBarePlaceIsAnswered(Base):
    """Gate 'understood' misses: a first message with only a state, county, continent, nation, country or 'remote'
    answers the place question; it is echoed, and a whole country or nation is searched country-wide (the job is
    asked next, never the city)."""
    def check(self, text, echo, step, city=None):
        agent._SENDER_STATE.clear()
        r = self.say(text)
        self.assertIn(f"Got it: {echo}", r["text"], text)
        self.assertEqual(self.step(), step, text)
        if city is not None:
            self.assertEqual(agent._get_state(S)["intake"].get("city"), city, text)

    def test_states_counties_towns(self):
        self.check("jobs California", "California", "role")
        self.check("Pennsylvania", "Pennsylvania", "role")
        self.check("jobs in Yorkshire", "Yorkshire", "role")
        self.check("I want to work in Cumbria", "Cumbria", "role")

    def test_country_and_nation_are_searched_whole(self):
        self.check("jobs in Wales", "Wales", "role", city="Wales")
        self.check("looking for work in Northern Ireland", "Northern Ireland", "role", city="Northern Ireland")
        self.check("jobs France", "France", "role", city="")
        self.check("I want to work in United Kingdom", "the UK", "role", city="")

    def test_continent_is_searched_whole(self):  # agreed with geo-builder's test_place_parsing GatePlaceClusters
        self.check("Europe", "Europe", "role", city="Europe")

    def test_remote(self):
        agent._SENDER_STATE.clear()
        self.say("remote")
        self.assertEqual(self.step(), "role")


class ShowMeRolesAfterASearch(Base):
    def test_show_me_x_roles_reuses_the_place(self):
        self.say("Nurse jobs in Leeds")
        self.say("show me bookkeeper roles")
        self.assertEqual(self.requests[-1]["role"].lower(), "bookkeeper")


class FullSearchDuringTheQuestions(Base):
    """ae3385/ae4387/ae2692: a whole one-line search typed at the place question (after 'start over' or a CV)
    searches at once, never 'Noted: X. Where do you want to work?'."""
    def test_one_liner_at_the_place_question_searches(self):
        self.say("start over")
        r = self.say("I'm looking for digital marketing executive work in Bristol")
        self.assertNotIn("Where do you want to work", r["title"])
        self.assertTrue(self.requests)
        self.assertEqual(self.requests[-1]["role"].lower(), "digital marketing executive")
        self.assertIsNone(agent._get_state(S).get("intake"))

    def test_a_place_alone_still_answers_the_question(self):
        self.say("start over")
        self.say("Bristol")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.step(), "role")


class MoreRoleParses(unittest.TestCase):
    def test_parses(self):
        import matcher
        p = matcher.parse_request
        self.assertEqual(p("I'm a senior visual merchandiser looking in Scotland").get("role", "").lower(),
                         "visual merchandiser")
        self.assertEqual((p("intern in United Kingdom").get("role") or "").lower(), "intern")
        self.assertIsNone(p("jobs in work from home").get("role"))
        self.assertEqual(p("try visual merchandiser instead").get("role", "").lower(), "visual merchandiser")


class FollowUpAfterAnAnywhereSearch(Base):
    def test_what_about_x_keeps_anywhere(self):
        self.say("retail assistant jobs anywhere")
        r = self.say("what about pharmacist?")
        self.assertNotIn("Where do you want to work", r["title"])
        self.assertEqual(self.requests[-1]["role"].lower(), "pharmacist")


class MorePageSaysWhere(Base):
    def test_more_title_has_the_place(self):
        self.say("Data analyst jobs in London")
        r = self.say("more")
        self.assertIn("London", r["title"])


class SearchWithACountryPlaceAtThePlaceQuestion(Base):
    """ae2692: 'X work in Perth, Scotland' at the place question searches (the sentence names the UK too)."""
    def test_town_comma_nation(self):
        self.say("start over")
        r = self.say("I'm looking for seo specialist work in Perth, Scotland")
        self.assertNotIn("Which job", r["title"])
        self.assertEqual(self.requests[-1]["role"].lower(), "seo specialist")
        self.assertTrue(any("Perth" in str(q.get("location")) for q in self.requests), self.requests)


class NoSponsorsReplyNamesThePlace(unittest.TestCase):
    """ae4024/ae4595: 'No visa sponsors in your chef results' says where, and reads as a none-reply."""
    def test_place_in_the_no_sponsor_reply(self):
        from unittest.mock import patch
        ranked = [{"id": f"c{i}", "title": "Chef", "company": f"Tiny Cafe {i}", "location": "Carlisle",
                   "score": 80, "url": f"https://x/{i}"} for i in range(2)]
        agent._set_state("vz", {"role": "chef", "location": "Cumbria", "city": "Cumbria",
                                "country": "United Kingdom", "ranked": ranked})
        with patch.object(agent.visa, "is_loaded", return_value=True), \
                patch.object(agent.visa, "search_is_uk", return_value=True), \
                patch.object(agent.visa, "filter_sponsors", return_value=[]):
            r = agent._sponsors_reply("vz", agent._get_state("vz"), first_search=True)
        self.assertIn("Cumbria", r["title"] + r["text"])
        self.assertRegex(r["text"], r"\bno \w+ jobs?\b")


class RecruitersAfterASearch(Base):
    """Judge bug (ae2214/ae2608/ae4068): 'any recruiters?' after a search opens the recruiters card for the saved
    search; only a clear ask ('recruiter jobs', 'I want to work as a recruiter') searches recruiter jobs."""
    def setUp(self):
        super().setUp()
        self.say("Carpenter jobs in Munich")
        self.n = len(self.requests)

    def test_recruiter_asks_open_the_card(self):
        from unittest.mock import patch
        for text in ("any recruiters?", "any recruiters", "recruiters?", "who's hiring", "agencies?",
                     "any agencies?"):
            with patch.object(agent, "_extras_reply", return_value={"title": "REC", "text": ""}) as ex:
                r = self.say(text)
            self.assertEqual(r["title"], "REC", text)
            self.assertEqual(ex.call_args[0][0], "recruiters", text)
            self.assertEqual(len(self.requests), self.n, text)

    def test_clear_job_asks_still_search(self):
        for text in ("recruiter jobs", "I want to work as a recruiter"):
            self.say(text)
            self.assertIn("recruiter", self.requests[-1]["role"].lower(), text)


if __name__ == "__main__":
    unittest.main()
