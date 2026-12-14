"""Fix round 4: long self-descriptions, pasted ads with a question in front, typed 'not for me' that would empty the
list, a changed mind after results, advice follow-ups (apply for me, cover note, CV, should I apply, how did you
score, networking), events filters, places and level tie-breaks. Offline (find_matches is mocked)."""
import datetime as dt
import json
import unittest

import agent
import coach
import events_live
import extras
import matcher
import memory
from test_conversation_tools import job
from test_qa_conversations import S, Base, tap

NURSERY_AD = ("Nursery Nurse (Level 3) - Little Acorns Day Nursery, Bristol BS5. £11.90-£12.60 per hour, 40 hours. "
              "Level 3 Early Years qualification required. Plan activities following EYFS, key person for a group of "
              "children, safeguarding, partnership with parents. Enhanced DBS required. 25 days holiday, childcare "
              "discount.")
TA_AD = ("Teaching Assistant (Level 2), Oakwood Primary School, Leeds. We need a caring teaching assistant to support "
         "pupils in Year 3, including small-group reading and phonics, and to help the class teacher with behaviour "
         "and safeguarding. Term time only, 32.5 hours a week. £21,000 pro rata. Experience with children preferred.")
CAFE_AD = ("Barista - Full time\nThe Daily Grind Café, Bristol BS1\n£11.80 per hour plus tips\nMake great coffee, serve "
           "customers, keep the café clean, handle cash and card payments.")
WAREHOUSE_AD = ("Warehouse Operative - Nights. Amazon, Coventry CV6. £13.50/hr, 4 nights a week, 10 hour shifts. "
                "Picking, packing, using handheld scanners, lifting up to 23kg. No experience needed. Overtime available.")


class LongSelfDescriptionTests(unittest.TestCase):
    def test_target_role_is_pulled_out_of_the_story(self):
        cases = [
            ("Hi, I've been working as a waitress for three years and now I'd like to move into a receptionist job "
             "in Bristol, part time if possible", "receptionist", "Bristol"),
            ("I'm a mum going back to work after 5 years at home and I'm looking for part time school office or admin "
             "work near Leeds", "school administrator", "Leeds"),
            ("I've looked after my nan for three years and now I want to get paid doing care work, I live in Glasgow",
             "care assistant", "Glasgow"),
            ("I worked at Primark for two years on the tills and shop floor and I want a retail job in Cardiff",
             "retail assistant", "Cardiff"),
            ("Hi, I qualified as a nurse in September and I'm looking for a band 5 job somewhere in Birmingham",
             "staff nurse", "Birmingham"),
            ("I've worked in a café for a year making coffee and I'm moving to Bristol next month", "barista", "Bristol"),
            ("Hi, I've been a teaching assistant for 3 years in Leicester and I'm looking for something in a primary "
             "school, ideally SEN", "teaching assistant", "Leicester"),
            ("I am a recent graduate with a degree in psychology and some volunteering experience at a charity shop "
             "and I'd like to work in mental health support in Bristol", "mental health support worker", "Bristol"),
        ]
        for text, role, place in cases:
            with self.subTest(text=text[:50]):
                req = matcher.parse_request(text)
                self.assertEqual(req["role"], role)
                self.assertEqual(req["location"], place)

    def test_words_for_years_count_as_experience(self):
        self.assertEqual(matcher.parse_request("I've been a chef for three years, chef jobs in Leeds")["years"], 3)
        # time away is not experience
        self.assertIsNone(matcher.parse_request("I'm going back to work after five years at home, admin jobs in Leeds")
                          ["years"])

    def test_city_or_remote_keeps_the_city(self):
        req = matcher.parse_request("looking for digital marketing jobs in Leeds or remote")
        self.assertEqual(req["location"], "Leeds")
        self.assertEqual(matcher.parse_request("data analyst jobs remote")["location"], "Remote UK")

    def test_a_work_story_with_next_month_is_not_an_events_ask(self):
        self.assertFalse(extras.wants_events("I've worked in a café for a year and I'm moving to Bristol next month"))
        self.assertTrue(extras.wants_events("what's on in Bristol next month"))

    def test_ks2_primary_is_never_doubled(self):
        self.assertEqual(matcher.parse_request("KS2 primary school teacher Leeds")["role"], "primary teacher")

    def test_towns_from_the_coordinates_list(self):
        self.assertEqual(matcher.parse_request("Smethwick nurse jobs")["location"], "Smethwick")
        self.assertEqual(matcher.parse_request("care jobs in walsall")["location"], "Walsall")
        self.assertIsNone(matcher.parse_request("rugby coach jobs")["location"])  # a sport, not the town
        self.assertEqual(agent._place_country("Smethwick"), "united kingdom")  # so the search widens around it


class LongDescriptionRoutingTests(Base):
    def test_international_student_keeps_role_and_city(self):
        r = self.say("I'm an international student finishing my MSc in Marketing at Leeds, I need visa sponsorship, "
                     "looking for digital marketing in Leeds or remote")
        st = agent._get_state(S)
        self.assertIn("marketing", str(st.get("role")).lower())
        self.assertNotIn("Which job", r["title"])
        self.assertTrue(self.requests)
        self.assertTrue(any("Leeds" in str(q.get("location")) for q in self.requests))


class PastedAdTests(Base):
    def test_question_or_command_in_front_of_an_ad_checks_it(self):
        for text in ("is this any good? " + NURSERY_AD, "thoughts? " + NURSERY_AD,
                     "can you check this for me\n" + NURSERY_AD, NURSERY_AD,
                     "can you look at this job for me " + TA_AD, "should I apply? " + WAREHOUSE_AD):
            with self.subTest(text=text[:40]):
                agent._SENDER_STATE.clear()
                r = self.say(text)
                self.assertIn("Job check", r["title"])
                self.assertFalse(self.requests)  # never a search

    def test_short_ad_after_the_command_is_checked(self):
        r = self.say("check this job for me: " + CAFE_AD)
        self.assertIn("Job check", r["title"])
        self.assertIn("Barista", r["narration"])

    def test_work_pattern_after_the_dash_is_never_the_company(self):
        self.assertEqual(coach.parse_text(CAFE_AD)["company"], "The Daily Grind Café")
        self.assertEqual(coach.parse_text(WAREHOUSE_AD)["company"], "Amazon")
        self.assertEqual(coach.parse_text(TA_AD)["title"], "Teaching Assistant (Level 2)")
        self.assertEqual(coach.parse_text(TA_AD)["company"], "Oakwood Primary School")

    def test_a_listed_duties_ad_is_not_vague(self):
        self.assertFalse(any("Vague" in f for f in coach.check_job(coach.parse_text(WAREHOUSE_AD), {})["flags"]))

    def test_prep_banks_for_nursery_and_security(self):
        nursery = " ".join(coach.prep_for({"title": "Nursery Nurse (Level 3)"}, {})["questions"])
        self.assertNotIn("patient", nursery)
        self.assertIn("child", nursery)
        security = " ".join(coach.prep_for({"title": "Security Officer"}, {})["questions"])
        self.assertRegex(security, r"incident|angry|patrol")
        self.assertNotIn("deadlines", security)
        nurse = " ".join(coach.prep_for({"title": "Staff Nurse"}, {})["questions"])
        self.assertIn("patient", nurse)


class NotForMeRound4Tests(Base):
    def setUp(self):
        super().setUp()
        memory.forget(S)

    def test_country_only_location_never_blocks_the_whole_country(self):
        d = {"reason": "Wrong place", "title": "Retail Assistant", "company": "Co1", "location": "United Kingdom",
             "id": "t1", "miles": None, "where": "the UK"}
        rule = agent._dislike_rule(d, "Retail assistant", "the UK")
        self.assertTrue(rule(job(1, title="Retail Assistant", loc="United Kingdom")))  # that job
        self.assertFalse(rule(job(2, title="Retail Assistant", loc="United Kingdom")))  # never every UK job
        self.ranked[:] = [job(i, title="Retail Assistant", loc="United Kingdom") for i in range(5)]
        self.say("Retail assistant jobs in the UK")
        before = [j["id"] for j in agent._get_state(S)["ranked"]]
        r = self.say("not for me 2 because I don't drive and it's too far")
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertEqual(len(ids), len(before) - 1)
        self.assertIn("only gives the country", r["narration"])

    def test_a_reason_that_would_hide_everything_hides_just_that_job(self):
        self.ranked[:] = [job(i, title="Teaching Assistant", salary="£21,000") for i in range(5)]
        self.say("teaching assistant jobs in London")
        r = self.say("not for me 1, the pay is too low")
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertNotIn("t0", ids)
        self.assertEqual(len(ids), 4)
        self.assertIn("kept your other matches", r["narration"])
        hi = self.say("hi")
        self.assertIn("Welcome back", hi["title"])

    def test_bare_not_and_number_first_forms(self):
        self.ranked[:] = [job(i, title="Teaching Assistant", loc="Birmingham") for i in range(5)]
        self.say("Teaching assistant jobs in Birmingham")
        r = self.say("nah not number 1")
        self.assertEqual(r["title"], "Job Elf · Not for me")
        self.assertNotIn("nuremberg", json.dumps(r).lower())
        self.say("Something else")
        r = self.say("2 isn't for me")
        self.assertEqual(r["title"], "Job Elf · Not for me")
        self.assertEqual(agent._get_state(S).get("role"), "Teaching assistant")

    def test_no_jobs_on_screen_never_gets_a_joke(self):
        self.ranked[:] = [job(i, score=60) for i in range(3)]
        self.say("Care assistant jobs in Glasgow")
        for text in ("not for me 1 because it's night shifts", "Not my field", "why 1"):
            with self.subTest(text=text):
                r = self.say(text)
                self.assertNotIn("only good at jobs", r["text"])
                self.assertNotIn("you're looking at", r["text"])

    def test_old_page_is_cleared_when_a_new_search_has_no_strong_match(self):
        self.say("Data analyst jobs in London")
        self.assertTrue(agent._get_state(S).get("page"))
        self.ranked[:] = [job(i, score=60) for i in range(3)]
        self.say("Care assistant jobs in Glasgow")
        st = agent._get_state(S)
        self.assertFalse(st.get("page"))
        self.assertEqual(agent._page_jobs(st), [])


class ChangedMindTests(Base):
    def test_place_with_filler_reruns_the_same_role(self):
        self.say("Nurse jobs in Manchester")
        for text, place in (("no wait, London", "London"), ("actually make it Leeds", "Leeds")):
            with self.subTest(text=text):
                n = len(self.requests)
                r = self.say(text)
                self.assertNotIn("English job titles", r["text"])
                self.assertEqual(agent._get_state(S).get("role"), "Nurse")
                self.assertTrue(any(place in str(q.get("location")) for q in self.requests[n:]))


class AdviceFollowUpTests(Base):
    def setUp(self):
        super().setUp()
        self.say("Data analyst jobs in London")
        self.n = len(self.requests)

    def test_apply_for_me_gives_the_link(self):
        r = self.say("apply to job 1 for me")
        self.assertIn("can't apply for you", r["text"])
        self.assertIn("Apply at Co0", json.dumps(r))
        self.assertEqual(len(self.requests), self.n)
        self.assertEqual(agent._get_state(S).get("role"), "Data analyst")

    def test_cover_note_for_a_job(self):
        r = self.say("write me a cover letter for job 2")
        self.assertEqual(r["title"], "Job Elf · Cover note")
        self.assertIn("Co1", r["text"])
        self.assertEqual(len(self.requests), self.n)

    def test_cv_for_a_job_and_general_cv_tips(self):
        r = self.say("what should I put on my CV for job 1?")
        self.assertEqual(r["title"], "Job Elf · Tailor your CV")
        r = self.say("how do I get my CV noticed?")
        self.assertEqual(r["title"], "Job Elf · CV tips")

    def test_should_i_apply_to_a_job_on_screen(self):
        r = self.say("should I apply to job 1?")
        self.assertIn("Job check", r["title"])

    def test_how_did_you_score(self):
        r = self.say("how did you score job 2?")
        self.assertIn("% fit", r["title"])

    def test_networking_advice(self):
        self.assertIn("mentor", self.say("how do I find a mentor?")["title"].lower())
        self.assertIn("message", self.say("should I message the store manager?")["title"].lower())
        self.assertIn("Who to contact", self.say("who should I contact?")["title"])  # still the contacts card

    def test_remember_with_no_search_is_honest(self):
        agent._SENDER_STATE.clear()
        memory.forget("fresh")
        r = self.say("what do you remember about me?", sender="fresh")
        self.assertIn("don't know anything about you yet", r["text"])

    def test_how_do_i_network_with_no_search(self):
        r = self.say("how do I network?", sender="fresh2")
        self.assertEqual(r["title"], "Job Elf · How to network")


class SponsorsWithNoResultsTests(Base):
    def test_sponsor_choice_is_kept(self):
        self.ranked[:] = [job(i, score=60) for i in range(3)]
        self.say("Data analyst jobs in Manchester")
        self.say(tap("sponsors"))
        self.assertTrue(agent._get_state(S).get("sponsors_only"))


class EventFilterTests(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.timezone.utc)

    def ev(self, title, start="2026-12-20T18:00:00+00:00", online=True):
        return {"title": title, "start": start, "date": start[:10], "has_time": True, "venue": "Online",
                "city": "Online", "online": online, "coords": None, "url": "https://e.com/" + title[:5],
                "source": "Eventbrite", "text": "nursing careers networking"}

    def test_courses_and_americas_only_online_events_are_left_out(self):
        rows = [self.ev("Intro to Adobe Illustrator (Online) Jan 12th - Mar 9th"),
                self.ev("Michigan Virtual Job Fair nursing careers"),
                dict(self.ev("Online Job Fair nursing careers 2026"), url="https://www.eventbrite.ca/e/online-job-fair-1"),
                self.ev("USPS VIRTUAL JOB FAIR nursing careers"),
                self.ev("Nursing careers networking evening", start="2026-12-20T18:00:00-08:00"),
                self.ev("Nursing careers networking evening UK")]
        got = events_live.select_events(rows, "nurse", "Remote UK", self.NOW.date(),
                                        self.NOW.date() + dt.timedelta(days=30), now=self.NOW)
        self.assertEqual([e["title"] for e in got], ["Nursing careers networking evening UK"])


class LevelAndDistanceTests(unittest.TestCase):
    def test_plain_job_before_its_step_up_at_the_same_fit(self):
        jobs = [dict(job(0, title="Higher Level Teaching Assistant"), score=79),
                dict(job(1, title="SEND Teaching Assistant"), score=79),
                dict(job(2, title="Teaching Assistant"), score=76)]
        order = [j["title"] for j in agent._plain_first(jobs, "teaching assistant")]
        self.assertEqual(order, ["SEND Teaching Assistant", "Higher Level Teaching Assistant", "Teaching Assistant"])

    def test_procurement_hiring_managers(self):
        self.assertEqual(extras.hiring_manager_titles("Marketing Category Manager, Indirect Procurement")[0],
                         "Head of Procurement")


if __name__ == "__main__":
    unittest.main()
