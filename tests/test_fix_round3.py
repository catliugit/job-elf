"""Fix round 3: typed 'not for me' with a job number and a reason, long self-descriptions, networking asks,
pasted ads with a question in front, foreign-language searches, trade titles. Offline (find_matches is mocked)."""
import json
import unittest

import agent
import matcher
import memory
from test_conversation_tools import job
from test_qa_conversations import S, Base, tap


class TypedNotForMeTests(Base):
    def setUp(self):
        super().setUp()
        memory.forget(S)
        self.ranked[:] = [job(i, title="Barista", loc="London") for i in range(8)]
        self.say("Barista jobs in London")

    def ids(self):
        return [j["id"] for j in agent._get_state(S)["ranked"]]

    def reasons(self):
        return [d["reason"] for d in memory.dislikes(S)]

    def test_number_and_reason_in_one_message(self):
        cases = [("not for me 2, the pay is too low", "t1", "Pay too low"),
                 ("not for me 1 - too far", "t0", "Wrong place"),
                 ("hide 3, too far away", "t2", "Wrong place"),
                 ("number 2 isn't for me, wrong field", "t1", "Not my field"),
                 ("job 1 is too senior for me", "t0", "Too senior"),
                 ("number 1 is too senior for me", "t0", "Too senior"),
                 ("I don't want job 3, wrong field", "t2", "Not my field"),
                 ("not for me 1 because it's too senior", "t0", "Too senior"),
                 ("hide 2, already applied", "t1", "Seen it already"),
                 ("not for me 1, the pay is rubbish", "t0", "Pay too low")]
        for text, jid, reason in cases:
            with self.subTest(text=text):
                self.setUp()
                level = agent._get_state(S).get("level")
                r = self.say(text)
                self.assertNotIn(jid, self.ids(), text)
                self.assertEqual(self.reasons()[-1:], [reason], text)
                self.assertIn("Got it", r["narration"], text)
                self.assertEqual(agent._get_state(S).get("level"), level, text)  # never changes the user's level
                self.assertNotIn("nuremberg", json.dumps(r).lower())
                self.assertEqual(agent._get_state(S).get("location"), "London")

    def test_number_without_reason_asks_why(self):
        r = self.say("not for me 2, please")
        self.assertEqual(r["title"], "Job Elf · Not for me")
        self.assertEqual(agent._get_state(S).get("nfm_job"), "t1")

    def test_typed_number_beats_tapped_job(self):
        self.say(tap("notforme", "t0"))
        self.say("not for me 2, the pay is too low")
        self.assertIn("t0", self.ids())
        self.assertNotIn("t1", self.ids())
        self.assertEqual(self.reasons(), ["Pay too low"])

    def test_pay_too_low_is_never_too_junior(self):
        self.assertEqual(agent._nfm_reason_from("the pay is too low"), "Pay too low")

    def test_reason_outside_the_chips_is_kept(self):
        self.say(tap("notforme", "t0"))
        r = self.say("I don't want to work weekends")
        self.assertNotIn("t0", self.ids())
        self.assertEqual(self.reasons(), ["Wrong hours"])
        self.assertNotIn("Step 1", json.dumps(r))
        self.assertEqual(agent._get_state(S).get("role"), "Barista")
        self.say(tap("notforme", "t1"))
        self.say("it's boring")
        self.assertEqual(self.reasons()[-1], "Something else")
        self.assertEqual(agent._get_state(S).get("role"), "Barista")

    def test_numbering_stays_on_the_same_page(self):
        r = self.say("not for me 2, too far")
        st = agent._get_state(S)
        self.assertEqual(st["page_start"], 1)
        self.assertEqual(st["page"][0], "t0")  # job 1 is still job 1
        self.assertNotIn("t1", st["page"])
        self.assertEqual(len(st["page"]), 3)  # topped up with the next match
        self.assertTrue(r["narration"].startswith("Got it"))

    def test_question_is_not_a_dislike(self):
        self.say("is job 2 too far?")
        self.assertEqual(memory.dislikes(S), [])

    def test_no_search_yet(self):
        agent._SENDER_STATE.clear()
        r = self.say("not for me 1, too far", sender="fresh-nfm")
        self.assertNotIn("Nuremberg", json.dumps(r))


class WrongPlaceDistanceTests(Base):
    def setUp(self):
        super().setUp()
        memory.forget(S)

    def test_wrong_place_hides_jobs_as_far_or_further(self):
        # the search's own place in every ad (so the town rule can't explain it): only the distance differs
        self.ranked[:] = [dict(job(i, loc="London"), miles=m) for i, m in enumerate([12, 40, 35, 0, 55, 10])]
        self.say("Data analyst jobs in London")
        self.say(tap("nfm_reason", "Wrong place", job="t2"))
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        for gone in ("t1", "t2", "t4"):
            self.assertNotIn(gone, ids)
        for kept in ("t0", "t3", "t5"):
            self.assertIn(kept, ids)


if __name__ == "__main__":
    unittest.main()


class SelfDescriptionParseTests(unittest.TestCase):
    def test_the_job_wanted_wins(self):
        cases = {
            "I just finished my nursing degree and I'm looking for my first job as a nurse somewhere near Leeds please":
                ("nurse", "Leeds"),
            "I'm a retail worker with 3 years experience at Tesco looking for a supervisor job in Manchester":
                ("retail supervisor", "Manchester"),
            "I am looking for a job as a care assistant in Glasgow": ("care assistant", "Glasgow"),
            "Night shift warehouse picker in Coventry": ("warehouse picker", "Coventry"),
            "KS2 teacher jobs in Leeds": ("primary teacher", "Leeds"),
        }
        for text, (role, place) in cases.items():
            with self.subTest(text=text):
                p = matcher.parse_request(text)
                self.assertEqual(str(p["role"]).lower(), role)
                self.assertEqual(p["location"], place)

    def test_returner_from_a_workplace(self):
        p = matcher.parse_request("Hi, I'm a mum returning to work after 5 years, I used to work in a shop and I'm "
                                  "looking for something part time in Cardiff")
        self.assertEqual(p["role"], "retail assistant")
        self.assertEqual(p["location"], "Cardiff")
        self.assertIsNone(p["years"])  # time away is not experience
        self.assertNotEqual(p["level"], "senior")

    def test_negations_are_never_a_role(self):
        for text in ("I don't want to work weekends", "I don't want job 3, wrong field"):
            self.assertIsNone(matcher.parse_request(text)["role"], text)

    def test_one_liners_unchanged(self):
        p = matcher.parse_request("Data analyst jobs in Manchester, SQL and Python")
        self.assertEqual((p["role"], p["location"], p["skills"]), ("Data analyst", "Manchester", ["SQL", "Python"]))
        self.assertEqual(matcher.parse_request("Part time barista jobs in Leeds")["role"], "barista")


class TradeTitleTests(unittest.TestCase):
    def test_teaching_a_trade_is_not_the_trade(self):
        self.assertLess(matcher._role_hit("plumber", "Programme Tutor in Plumbing"), 0.99)
        self.assertLess(matcher._role_hit("plumber", "Programme Lead – Plumbing & Gas"), 0.99)
        self.assertEqual(matcher._role_hit("plumber", "Lead Plumber"), 1.0)
        self.assertEqual(matcher._role_hit("plumber", "Plumber"), 1.0)

    def test_school_leadership_is_above_a_class_teacher(self):
        self.assertFalse(matcher.level_ok("mid", "Deputy Headteacher", "primary teacher"))
        self.assertLess(matcher.level_fit(None, "Deputy Head Teacher", "teacher")[0], 0)

    def test_nhs_bands_separate_new_and_senior_nurses(self):
        self.assertLess(matcher.level_fit("entry", "Band 6 Staff Nurse", "staff nurse")[0], 0)
        self.assertGreater(matcher.level_fit("entry", "Preceptorship Staff Nurse", "staff nurse")[0], 0)
        self.assertGreater(matcher.level_fit("senior", "Ward Sister", "staff nurse")[0], 0)
        self.assertLess(matcher.level_fit("senior", "Newly Qualified Staff Nurse", "staff nurse")[0], 0)

    def test_nursery_nurse_never_falls_back_to_nurse(self):
        roles = agent._broader_roles("nursery nurse")
        self.assertNotIn("nurse", roles)
        self.assertIn("nursery practitioner", roles)
        self.assertIn("nurse", agent._broader_roles("mental health nurse"))


class NetworkingIntentTests(Base):
    def test_network_verbs_keep_the_search(self):
        self.say("Staff nurse jobs in London")
        for text in ("I want to network", "help me network", "how do I network in this field?", "any career fairs?"):
            with self.subTest(text=text):
                n = len(self.requests)
                r = self.say(text)
                self.assertIn("events", r["title"].lower())
                self.assertEqual(len(self.requests), n)  # no new search
                self.assertEqual(agent._get_state(S).get("location"), "London")
                self.assertNotIn("the US", json.dumps(r))

    def test_find_me_a_recruiter_is_not_a_recruiter_job_search(self):
        self.say("Data analyst jobs in Leeds")
        r = self.say("find me a recruiter")
        self.assertIsNone(agent._get_state(S).get("intake"))
        self.assertNotIn("**recruiter** jobs", r["text"])
        self.assertTrue(agent._recruiter_job_search("recruiter jobs in Leeds"))

    def test_contact_about_job_without_a_search(self):
        agent._SENDER_STATE.clear()
        r = self.say("who should I contact about job 1?", sender="fresh-contact")
        self.assertNotIn("for job jobs", r["title"])
        self.assertNotIn("Recruiter%20job", json.dumps(r))

    def test_named_employer_scopes_contacts(self):
        self.ranked[:] = [job(i, title="Barista", company=c) for i, c in enumerate(["Blank Street", "Pret", "Costa"])]
        self.say("Barista jobs in London")
        jobs = agent._named_employer_jobs(agent._get_state(S), "who at Blank Street should I message?")
        self.assertEqual([j["company"] for j in jobs], ["Blank Street"])

    def test_people_and_events_words(self):
        import extras
        for text in ("who would be hiring for this?", "can you find people working at Ramp"):
            self.assertTrue(extras.wants_recruiters(text), text)
        for text in ("network engineer jobs in London", "Network administrator Leeds"):
            self.assertFalse(extras.wants_events(text), text)

    def test_security_is_not_tech_for_contacts(self):
        import extras
        self.assertEqual(extras.hiring_manager_titles("Security Officer")[0], "Security Manager")
        self.assertEqual(extras.hiring_manager_titles("Retail assistant")[0], "Store Manager")
        self.assertFalse(extras._TECH_RE.search("security officer"))


class JobCheckQuestionTests(Base):
    AD = ("Nursery Nurse, Little Acorns Day Nursery, Bristol. We are looking for a qualified Level 3 nursery nurse "
          "to join our friendly team. You will plan activities, care for children aged 2-4 and keep records. "
          "£12 an hour, 40 hours a week.")

    def test_question_in_front_of_an_ad(self):
        for i, lead in enumerate(("is this a good job for me? ", "what do you think of this job: ", "",
                                  "thoughts on this one? ")):
            with self.subTest(lead=lead):
                r = self.say(lead + self.AD, sender=f"chk-{i}")
                self.assertIn("Job check", r["title"])
                self.assertIn("Nursery Nurse", r["text"])

    def test_prep_without_skills_names_no_fake_gap(self):
        import coach
        prep = coach.prep_for({"title": "Staff Nurse (Band 5), Medical Ward, Birmingham",
                               "description": "patient care and medication rounds. NMC registration."},
                              {"role": None, "skills": []})
        self.assertNotIn("haven't used", " ".join(prep["gap_answer"]))
        self.assertIn("Staff Nurse (Band 5) role", prep["questions"][0])

    def test_prep_families(self):
        import coach
        swe = " ".join(coach.prep_for({"title": "Software Engineer"}, {"skills": []})["questions"])
        self.assertNotIn("analysis that changed", swe)
        chef = " ".join(coach.prep_for({"title": "Chef de Partie"}, {"skills": []})["questions"])
        self.assertIn("kitchen", chef.lower())
        wh = " ".join(coach.prep_for({"title": "Warehouse Operative"}, {"skills": []})["questions"])
        self.assertIn("safe", wh.lower())


class ForeignLanguageTests(Base):
    def test_english_title_inside_is_used(self):
        self.say("Nurse jobs in London")
        self.say("Je cherche un emploi de data analyst à Paris")
        self.assertIn(("data analyst", "Paris"), [(r["role"], r["location"]) for r in self.requests])

    def test_unknown_title_is_asked_never_the_old_role(self):
        for text in ("enfermera en Madrid", "Pflegekraft Berlin", "Ich suche Arbeit als Krankenschwester in Berlin"):
            with self.subTest(text=text):
                self.setUp()
                self.say("Chef jobs in London")
                n = len(self.requests)
                r = self.say(text)
                self.assertEqual(len(self.requests), n, text)  # no chef search abroad
                self.assertIn("English job titles", r["text"])
                self.assertTrue(agent._get_state(S)["intake"].get("city"))

    def test_place_change_still_works(self):
        self.say("Chef jobs in London")
        self.say("what about Leeds")
        self.assertIn(("chef", "Leeds"), [(str(r["role"]).lower(), r["location"]) for r in self.requests])


class NoJobsOnScreenTests(Base):
    def test_job_questions_with_nothing_on_screen(self):
        self.say("Barista jobs in Bristol")
        st = agent._get_state(S)
        st["page"] = []
        agent._set_state(S, st)
        for q in ("is this remote?", "how much does job 2 pay?"):
            r = self.say(q)
            self.assertEqual(r["title"], "Job Elf · No jobs on screen yet", q)

    def test_hello_again(self):
        self.say("Barista jobs in Bristol")
        r = self.say("hello again")
        self.assertEqual(r["title"], "Job Elf · Welcome back")


class PlaceAndCardTests(unittest.TestCase):
    def test_country_part_never_hides_the_town(self):
        s = matcher.short_location("Catcliffe, South Yorkshire; Rotherham, South Yorkshire; United Kingdom",
                                   prefer="United Kingdom")
        self.assertTrue(s.startswith("Catcliffe"), s)

    def test_birmingham_built_up_area(self):
        self.assertTrue(agent._in_place({"location": "Smethwick, B66 2QT, United Kingdom"}, "Birmingham"))
        self.assertFalse(agent._in_place({"location": "Cambridge, MA"}, "Cambridge", "United Kingdom"))

    def test_workable_short_link(self):
        import extras
        link = extras.careers_link({"company": "Pharmacy2U", "url": "https://apply.workable.com/j/ABC123",
                                    "id": "wk-pharmacy2u-ABC123"})["link"]
        self.assertEqual(link, "https://apply.workable.com/pharmacy2u")


class EventFilterTests(unittest.TestCase):
    def _ev(self, title, price=None, online=False):
        import datetime as dt
        start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3)).replace(microsecond=0)
        return {"title": title, "start": start.isoformat(), "date": start.date().isoformat(), "has_time": True,
                "venue": "Online" if online else "Hall", "city": "Online" if online else "London", "online": online,
                "coords": None, "url": "https://example.com/e", "source": "Eventbrite", "text": "", "price": price}

    def test_paid_courses_and_off_field_design(self):
        import datetime as dt
        import events_live as ev
        rows = [self._ev("AI for Excel in a Week", online=True), self._ev("Data networking meetup", price=0),
                self._ev("Data Analytics dinner & panel", price=25), self._ev("2027 - February - Data Analytics on PowerBI"),
                self._ev("Break into Data Analytics")]
        today = dt.date.today()
        got = [e["title"] for e in ev.select_events(rows, "data analyst", "London", today, today + dt.timedelta(30))]
        self.assertEqual(got, ["Data networking meetup"])
        rows = [self._ev("Urban Design Festive Social"), self._ev("Design meetup London")]
        got = [e["title"] for e in ev.select_events(rows, "graphic designer", "London", today, today + dt.timedelta(30))]
        self.assertEqual(got, ["Design meetup London"])

    def test_prices_from_feeds(self):
        import events_live as ev
        self.assertEqual(ev._luma_price({"ticket_info": {"is_free": True}}), 0.0)
        self.assertEqual(ev._luma_price({"ticket_info": {"price": {"cents": 2500}}}), 25.0)
        self.assertEqual(ev._eventbrite_price({"offers": [{"lowPrice": "19.67"}, {"price": 30}]}), 19.67)

    def test_rate_limit_pauses_the_whole_source(self):
        import urllib.error
        import events_live as ev
        ev.clear_cache()
        calls = []

        def boom():
            calls.append(1)
            raise urllib.error.HTTPError("u", 429, "Too Many", {}, None)
        with self.assertRaises(Exception):
            ev._cached(("eventbrite", "url-a"), boom)
        with self.assertRaises(RuntimeError):
            ev._cached(("eventbrite", "url-b"), boom)  # another city: not fetched at all
        self.assertEqual(len(calls), 1)
        ev.clear_cache()


class WhyWantMoreTests(Base):
    def test_why_names_the_preference(self):
        self.ranked[:] = [job(0, salary="£40,000"), job(1, salary="£20,000"), job(2)]
        self.say("Data analyst jobs in London")
        st = agent._get_state(S)
        st["want_more"] = "Higher pay"
        agent._set_state(S, st)
        r = self.say("why 1")
        self.assertIn("You want higher pay", r["text"])


class TooSeniorStaffNurseTests(Base):
    def test_staff_nurse_is_not_a_senior_title(self):
        memory.forget(S)
        self.ranked[:] = [job(0, title="Practice Nurse"), job(1, title="Staff Nurse"), job(2, title="Senior Nurse"),
                          job(3, title="Nurse")]
        self.say("Nurse jobs in London")
        self.say("number 1 is too senior for me")
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertIn("t1", ids)
        self.assertNotIn("t2", ids)
        self.assertNotIn("t0", ids)
