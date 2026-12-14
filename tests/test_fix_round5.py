"""Fix round 5: school subjects never 'spell-corrected', pasted ads with a request in front (no '?' or ':') or with
no lead-in at all, career-change self-descriptions, hiding the last job keeps the search, short replies and
commands, privacy, advice follow-ups, events copy and links, dead job links. Offline (find_matches is mocked)."""
import datetime as dt
import unittest
import urllib.error
from unittest.mock import patch

import agent
import coach
import events_live
import extras
import matcher
from test_qa_conversations import S, Base, tap

NURSERY_AD = ("can you check this for me Nursery Nurse, Little Acorns Day Nursery, Sheffield. Full time, Monday to "
              "Friday. Level 3 qualified nursery practitioner needed to join our friendly team. £12.20 per hour.")
SHORT_AD = "Data Analyst\nAcme Ltd, Manchester M1\n£32,000\nWe need SQL, Excel and Tableau. Python a plus. 2 days in office."


class SubjectWordsTests(unittest.TestCase):
    def test_school_subjects_are_not_typos(self):
        for text in ("physics teacher jobs in Bristol", "A level physics teacher jobs in Exeter",
                     "chemistry teacher jobs in London", "biology tutor jobs in Leeds", "geography teacher jobs"):
            with self.subTest(text=text):
                self.assertEqual(agent._typo_fixed(text), (text, []))

    def test_real_words_are_not_typos(self):
        self.assertEqual(agent._typo_fixed("underwater welder jobs in Leeds")[1], [])
        self.assertEqual(agent._typo_fixed("I worked in retail for 5 years")[1], [])

    def test_swapped_common_word_is_fixed_quietly(self):
        fixed, fixes = agent._typo_fixed("dta anlyst jbos in manchestr")
        self.assertIn("jobs", fixed)
        self.assertNotIn("jbos", [a for a, _ in fixes])


class SubjectTeacherTests(unittest.TestCase):
    def test_a_level_is_not_part_of_the_title(self):
        self.assertEqual(matcher.parse_request("A level physics teacher jobs in Exeter")["role"], "physics teacher")

    def test_subject_teachers_fall_back_to_their_department_then_teacher(self):
        roles = agent._broader_roles("physics teacher")
        self.assertEqual(roles[0], "teacher of science")
        self.assertEqual(roles[-1], "teacher")
        self.assertFalse(agent._is_head_noun_swap("physics teacher", "teacher"))
        self.assertIn("maths teacher", agent._broader_roles("secondary maths teacher"))


class CareerChangeTests(unittest.TestCase):
    def test_the_wanted_job_wins_over_the_past_one(self):
        cases = [
            ("So I finished my degree in English last summer and I've been working in a bar but I really want to get "
             "into marketing in Manchester", "marketing", "Manchester"),
            ("I have worked in retail for 10 years as a supervisor and I want something in an office now, ideally in "
             "Birmingham", "administrator", "Birmingham"),
            ("I worked in retail for 5 years at Tesco and want to get into admin or office work in Sheffield",
             "administrator", "Sheffield"),
            ("I used to be a chef but I hurt my back so I'm looking for something less physical maybe in an office like "
             "admin or receptionist in Liverpool", "administrator", "Liverpool"),
            ("back to data analyst in Manchester, junior", "data analyst", "Manchester"),
        ]
        for text, role, place in cases:
            with self.subTest(text=text[:50]):
                req = matcher.parse_request(text)
                self.assertEqual(req["role"], role)
                self.assertEqual(req["location"], place)

    def test_years_in_the_old_job_do_not_make_the_new_one_senior(self):
        req = matcher.parse_request("I worked in retail for 5 years at Tesco and want to get into admin or office work "
                                    "in Sheffield")
        self.assertIsNone(req["level"])

    def test_a_life_story_is_never_a_job_title(self):
        req = matcher.parse_request("hello i am from nigeria studying msc in uk and need part time job in coventry for "
                                    "weekends")
        self.assertIsNone(req["role"])
        self.assertEqual(req["location"], "Coventry")

    def test_unknown_titles_still_search(self):
        req = matcher.parse_request("Zanzibarian quantum herpetologist jobs in Leeds, SQL")
        self.assertTrue(req["role"])


class PastedAdTests(Base):
    def test_request_lead_without_punctuation_is_a_job_check(self):
        self.assertTrue(coach.looks_like_job_ad(NURSERY_AD) or agent._wants_job_check(NURSERY_AD))
        r = self.say(NURSERY_AD)
        self.assertIn("Verdict", r["text"])
        self.assertIn("Nursery Nurse", r["text"])
        self.assertNotIn("can you check", r["text"].split("\n")[0].lower())
        self.assertEqual(self.requests, [])  # never a search
        r = self.say("prep me")
        self.assertIn("Interview prep", r["text"])

    def test_bare_short_ad_is_a_job_check(self):
        self.assertTrue(coach.looks_like_job_ad(SHORT_AD))
        r = self.say(SHORT_AD)
        self.assertIn("Verdict", r["text"])
        self.assertEqual(self.requests, [])

    def test_short_ad_after_tapping_check(self):
        self.say("Data analyst jobs in London, SQL and Python")
        n = len(self.requests)
        self.say(tap("check_job"))
        r = self.say(SHORT_AD)
        self.assertIn("Verdict", r["text"])
        self.assertEqual(len(self.requests), n)  # the London search is kept
        self.assertEqual(agent._get_state(S).get("location"), "London")

    def test_short_ad_after_a_check_command(self):
        r = self.say("check this job for me:\nBarista\nFull time\nCosta, Leeds\n£11.50/hr")
        self.assertIn("Verdict", r["text"])

    def test_a_short_cv_like_note_is_not_an_ad(self):
        self.assertFalse(coach.looks_like_job_ad("I'm a barista\nLeeds\n£11.50/hr wanted\nI need full time work"))


class HideLastJobTests(Base):
    def test_hiding_the_only_job_keeps_the_search(self):
        self.ranked = self.ranked[:1]
        sender = "r5-hide-last"
        self.say("Security officer jobs in London", sender)
        r = self.say("not for me 1, the pay is too low", sender)
        self.assertIn("still saved", r["text"])
        st = agent._get_state(sender)
        self.assertEqual(st.get("role"), "Security officer")
        r = self.say("hi", sender)
        self.assertIn("still here", r["text"])
        self.assertIsNone(agent._get_state(sender).get("intake"))
        r = self.say("show my jobs", sender)
        self.assertNotIn("Step", r["text"])
        self.assertIsNone(agent._get_state(sender).get("intake"))

    def test_too_far_never_blocks_the_search_city(self):
        self.ranked = [dict(j, location="London") for j in self.ranked[:1]]
        sender = "r5-too-far"
        self.say("Security officer jobs in London", sender)
        r = self.say("not for me 1 because it's too far", sender)
        self.assertNotIn("no more jobs in that place", r["text"])
        self.assertIn("where you searched", r["text"])


class ShortRepliesTests(Base):
    def test_no_after_delete_prompt_keeps_everything(self):
        self.say("chef jobs in London")
        r = self.say("please erase everything you know about me")
        self.assertIn("Reply **yes**", r["text"])
        r = self.say("no")
        self.assertIn("kept everything", r["text"])
        self.assertEqual(str(agent._get_state(S).get("role")).lower(), "chef")

    def test_other_ways_to_say_forget_me(self):
        for t in ("delete everything", "erase my data", "forget everything about me", "delete all my info"):
            with self.subTest(t=t):
                self.assertTrue(agent._DELETE_RE.search(t))
        self.assertFalse(agent._DELETE_RE.search("delete the second job"))

    def test_commands_and_acks(self):
        self.say("chef jobs in London")
        self.assertIn("Stopped", self.say("cancel")["text"])
        for t in ("moar", "nxt", "more more more", "next page"):
            with self.subTest(t=t):
                self.assertTrue(agent._MORE_RE.match(t))
        self.assertTrue(agent._is_thanks("👍"))
        self.assertTrue(agent._is_thanks("❤️"))
        self.assertNotIn("only good at jobs", self.say("👍")["text"])

    def test_any_new_ones(self):
        for t in ("any new ones?", "anything new?", "any new jobs today?", "what's new?"):
            with self.subTest(t=t):
                self.assertTrue(agent._NEW_RE.match(t))

    def test_other_users_are_private(self):
        r = self.say("what did the other user search for?")
        self.assertIn("can't see anyone else's", r["text"])


class AdviceTests(Base):
    def test_opinion_on_a_job_on_screen(self):
        self.say("Data analyst jobs in London")
        for t in ("is job 1 any good?", "what do you think?"):
            with self.subTest(t=t):
                self.assertIn("Verdict", self.say(t)["text"])

    def test_faq_answers(self):
        self.say("Data analyst jobs in London")
        self.assertIn("estimated", self.say("what does 'est.' mean?")["text"])
        self.assertIn("smart", self.say("what should I wear to an interview?")["text"])
        self.assertIn("range", self.say("what salary should I ask for?")["text"])

    def test_networking_tips_with_a_search(self):
        self.say("Data analyst jobs in London")
        with patch.object(agent, "_live_extras", return_value=False):
            r = self.say("networking tips")
        self.assertIn("How to network", r["text"])
        self.assertIn("events", r["title"].lower())

    def test_retail_outreach_note_is_grammatical(self):
        m = extras.outreach_message("Retail Team Member", "Next", None, "retail", "retail")
        self.assertNotIn("experience as a retail", m)
        self.assertIn("interested in retail work", m)


class EventsCopyTests(unittest.TestCase):
    def test_meetup_link_is_scoped_abroad_and_online(self):
        s, e = dt.date(2026, 12, 14), dt.date(2027, 1, 13)
        berlin = extras.search_links("UX design", "Berlin", s, e)[1]["link"]
        self.assertIn("location=de--Berlin", berlin)
        ny = extras.search_links("Software engineer", "New York", s, e)[1]["link"]
        self.assertIn("location=us--ny--New+York", ny)
        online = extras.search_links("data analyst", None, s, e)[1]["link"]
        self.assertIn("eventType=online", online)

    def test_labels_have_no_iso_dates(self):
        s, e = dt.date(2026, 12, 14), dt.date(2027, 1, 13)
        names = " ".join(x["name"] for x in extras.search_links("Sales assistant", "Manchester", s, e))
        self.assertNotIn("2026-", names)

    def test_us_online_fairs_are_far_for_uk_users(self):
        ev = {"title": "Transamerica Winter Career Fair", "venue": "Online", "online": True,
              "url": "https://www.eventbrite.com/e/transamerica-winter-career-fair-tickets-1",
              "start": "2027-01-06T12:00:00"}
        self.assertTrue(events_live._far_online(ev, "Remote UK"))
        uk = dict(ev, url="https://www.eventbrite.co.uk/e/careers-fair-tickets-2", title="Leeds Careers Fair")
        self.assertFalse(events_live._far_online(uk, "Remote UK"))

    def test_event_topic_drops_question_words(self):
        self.assertEqual(extras._NOISE_RE.sub(" ", "tips as teacher").split(), ["teacher"])
        self.assertEqual(extras._NOISE_RE.sub(" ", "fairs coming up").split(), [])


class WeakerOrderTests(unittest.TestCase):
    def test_nearest_first_then_best_fit(self):
        jobs = [{"id": "a", "fit": 66, "miles": 234}, {"id": "b", "fit": 65, "miles": 8},
                {"id": "c", "fit": 68, "miles": 107}, {"id": "d", "fit": 69, "miles": 12}]
        self.assertEqual([j["id"] for j in agent._weak_order(jobs)], ["d", "b", "c", "a"])


class DeadLinkTests(unittest.TestCase):
    def test_404_is_a_dead_link(self):
        err = urllib.error.HTTPError("https://example.org/jobs/1", 404, "Not Found", {}, None)
        with patch.object(coach, "_public_host", return_value=True), \
                patch("urllib.request.OpenerDirector.open", side_effect=err):
            job, why = coach.fetch_job("https://example.org/jobs/404-test")
        self.assertIsNone(job)
        self.assertEqual(why, "dead_link")

    def test_redirect_to_board_home_is_dead(self):
        self.assertTrue(coach._sent_to_board_home("https://job-boards.greenhouse.io/acme/jobs/1",
                                                  "https://job-boards.greenhouse.io/acme"))
        self.assertFalse(coach._sent_to_board_home("https://job-boards.greenhouse.io/acme/jobs/1",
                                                   "https://job-boards.greenhouse.io/acme/jobs/1"))


if __name__ == "__main__":
    unittest.main()
