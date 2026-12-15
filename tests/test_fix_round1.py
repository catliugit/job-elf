"""Fix round 1 (Jack & Jill parity testers): offline checks for each behaviour change."""
import datetime
import json
import unittest
from unittest.mock import patch

import agent
import coach
import events_live
import extras
import matcher
import places
import sources
import sources_uk


def days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


S = "fix-round1"


class StubDescriptionTests(unittest.TestCase):
    prof = {"role": "Data analyst", "skills": ["SQL", "Python"], "location": "London", "level": None}

    def test_feed_stub_is_never_the_whole_ad(self):
        for desc, src in (("Full-time · Analyst", "SmartRecruiters · Wise"),
                          ("Part-time · Hospitality", "SmartRecruiters · Greene King"),
                          ("On-site", "M&S careers"),
                          ("Full-time · Financial Services", "")):
            job = {"title": "Senior Data Analyst - CRM Analytics", "description": desc, "source": src,
                   "location": "London"}
            self.assertFalse(matcher.desc_complete(job), desc)
            why = matcher.keyword_score(self.prof, job)["why"]
            self.assertNotIn("doesn't list", why)
            self.assertIn("I couldn't see SQL or Python in the part of the ad I have", why)

    def test_short_summary_from_a_summary_feed_is_partial(self):
        job = {"title": "Staff Nurse", "description": "Permanent · We are looking for a nurse to join us.",
               "source": "NHS Jobs"}
        self.assertFalse(matcher.desc_complete(job))

    def test_cap_reason_is_soft_for_a_partial_ad(self):
        job = {"title": "Data Analyst", "description": "Full-time · Analyst", "source": "SmartRecruiters · Wise",
               "location": "London", "created": days_ago(2)}
        scored = {**job, **matcher.keyword_score(self.prof, job)}
        how = matcher.fit_breakdown(scored, self.prof)["how"]
        self.assertNotIn("the ad lists none of your skills", how)
        self.assertIn("couldn't confirm your skills", how)


class StaffIsCrewTests(unittest.TestCase):
    def test_hospitality_staff_is_not_a_level(self):
        for t in ("Bar & Waiting Staff", "Kitchen Staff", "Retail Staff - Part time", "Staff Nurse"):
            self.assertTrue(matcher.level_ok("junior", t, "waiter"), t)
            self.assertNotIn("Senior role", matcher.keyword_score({"role": "waiter", "skills": []},
                                                                 {"title": t})["why"])

    def test_staff_engineer_is_still_a_level(self):
        for t in ("Staff Engineer", "Staff Data Scientist", "Staff+ Software Engineer, Multi-Agent Systems",
                  "Member of Technical Staff (Software Engineer, API Platform)"):
            self.assertFalse(matcher.level_ok("junior", t, "software engineer"), t)


class SchoolPhaseTests(unittest.TestCase):
    def test_primary_class_teacher_matches_primary_teacher(self):
        job = {"title": "Class Teacher", "company": "Blenheim Primary School", "source": "Teaching Vacancies",
               "location": "Leeds, LS2 9EX", "description": "teacher · full time"}
        self.assertEqual(sources.school_phase(job), "primary")
        self.assertTrue(sources.role_matches("primary teacher", sources.match_title(job)))
        self.assertGreaterEqual(matcher.keyword_score({"role": "Primary teacher", "skills": []}, job)["score"], 70)

    def test_non_school_job_has_no_phase(self):
        self.assertEqual(sources.school_phase({"title": "Data Analyst", "company": "Primary Bid",
                                               "source": "Greenhouse"}), "")


class DistanceTests(unittest.TestCase):
    def test_distance_penalty_grows_with_miles(self):
        self.assertEqual(matcher.distance_adj(5), 0)
        self.assertGreater(matcher.distance_adj(20), matcher.distance_adj(45))
        self.assertGreater(matcher.distance_adj(45), matcher.distance_adj(170))

    def test_far_job_is_not_a_strong_fit(self):
        job = {"title": "Carer", "score": 79, "miles": 171,
               "fit_parts": {"base": 20, "role": 50, "skills": 0, "place": 6, "raw": 79}}
        matcher.apply_distance(job)
        self.assertLess(job["score"], 70)
        self.assertEqual(job["fit_parts"]["place"], 6 + matcher.distance_adj(171))
        before = job["score"]
        matcher.apply_distance(job)  # never twice
        self.assertEqual(job["score"], before)

    def test_onsite_commute_tip_is_not_about_hybrid(self):
        job = {"title": "Care Assistant", "score": 70, "miles": 30, "location": "Bradford"}
        bd = matcher.fit_breakdown(job, {"role": "Care assistant", "skills": []})
        self.assertNotIn("hybrid", " ".join(matcher.breakdown_lines(bd)))
        far = matcher.fit_breakdown({**job, "miles": 171}, {"role": "Care assistant", "skills": []})
        self.assertIn("move", far["gap"])


class NotSkillsTests(unittest.TestCase):
    def test_hours_and_title_words_are_not_skills(self):
        self.assertEqual(matcher.parse_request("shop assistant cardiff part time")["skills"], [])
        self.assertEqual(matcher.parse_request("warehouse operative jobs near Coventry, night shifts")["skills"], [])
        p = matcher.parse_request("chef de partie manchester")
        self.assertEqual((p["role"], p["skills"]), ("chef de partie", []))

    def test_no_experience_is_a_level_not_a_title(self):
        p = matcher.parse_request("No experience nurse jobs in Leeds")
        self.assertEqual((p["role"], p["level"]), ("nurse", "entry"))

    def test_graduate_jobs_search(self):
        p = matcher.parse_request("Graduate jobs in Edinburgh")
        self.assertEqual((p["role"], p["location"]), ("graduate", "Edinburgh"))

    def test_change_of_mind_prefix(self):
        self.assertEqual(matcher.parse_request("I meant teacher")["role"], "teacher")
        self.assertEqual(matcher.parse_request("wait, barista")["role"], "barista")
        self.assertEqual(matcher.parse_request("no, london")["location"], "London")


class FreshnessTests(unittest.TestCase):
    def test_very_old_ads_never_reach_the_top_list(self):
        jobs = [{"id": "a", "created": days_ago(500)}, {"id": "b", "created": days_ago(900)},
                {"id": "c", "created": days_ago(3)}]
        kept, _ = matcher.fresh_first(jobs)
        self.assertEqual([j["id"] for j in kept], ["c"])

    def test_months_old_ad_loses_more_than_a_weeks_old_one(self):
        self.assertLess(matcher._recency_adj(days_ago(100)), matcher._recency_adj(days_ago(40)))


class TypoTests(unittest.TestCase):
    def test_real_job_is_never_swapped(self):
        self.assertEqual(agent._typo_fixed("zookeeper jobs in Reykjavik")[1], [])

    def test_short_and_phonetic_typos(self):
        self.assertEqual(agent._typo_fixed("dta analist londn")[0], "data analyst London")
        self.assertEqual(agent._typo_fixed("grafic desiner remote")[0], "graphic designer remote")


class ExtrasWordsTests(unittest.TestCase):
    def test_pointing_words_are_not_a_role(self):
        for t in ("who should I contact about these jobs?", "who should I message at these companies?",
                  "who should I contact about the top 3 jobs"):
            self.assertEqual(agent._strip_extras_words(t), "", t)
        self.assertEqual(agent._strip_extras_words("can you suggest who I should message about data analyst jobs "
                                                   "in London"), "data analyst jobs in London")

    def test_luma_links_only_for_known_city_calendars(self):
        start = datetime.date.today()
        link = lambda c: extras.search_links("nurse", c, start, start)[0]["link"]  # noqa: E731
        self.assertEqual(link("London"), "https://luma.com/london")
        self.assertEqual(link("New York"), "https://luma.com/nyc")
        for city in ("Bristol", "Manchester", "Leeds", "Birmingham"):
            self.assertEqual(link(city), "https://luma.com/discover", city)

    def test_courses_and_open_days_are_not_networking(self):
        start = datetime.date.today()
        when = (datetime.datetime.now() + datetime.timedelta(days=3)).replace(microsecond=0).isoformat()
        rows = [{"title": t, "start": when, "online": True, "url": "https://x"} for t in (
            "Power BI Data Analytics Training (5-Day Intensive Program)",
            "Data Science with Python Programming & SQL Course @ Edinburgh",
            "15th Global Conference on International Business and Marketing",
            "King's Cross campus - open day",
            "Data Analytics Networking Meetup")]
        picked = [e["title"] for e in events_live.select_events(rows, "data analyst", None, start,
                                                                start + datetime.timedelta(days=30))]
        self.assertEqual(picked, ["Data Analytics Networking Meetup"])


class PeopleTests(unittest.TestCase):
    def test_hiring_manager_uses_the_core_title(self):
        self.assertEqual(extras.hiring_manager_titles(
            "Software Engineer II - Full-Stack (User Data & Service team)")[0], "Engineering Manager")
        self.assertEqual(extras.hiring_manager_titles(
            "Senior Software Engineer I - Finance Data Assurance")[0], "Engineering Manager")
        self.assertEqual(extras.hiring_manager_titles("Financial analyst")[0], "Head of Finance")

    def test_office_job_at_a_retailer_is_not_a_store_job(self):
        self.assertNotEqual(extras.employer_kind("Sainsbury's", "", "Metadata & Data Quality Analyst"), "retail")
        self.assertEqual(extras.employer_kind("Sainsbury's", "", "Customer Assistant"), "retail")

    def test_multi_tenant_careers_host_keeps_the_employer_path(self):
        link = extras.careers_link({"company": "Lyft", "url": "https://app.careerpuck.com/job-board/lyft/job/1"})
        self.assertEqual(link["link"], "https://app.careerpuck.com/job-board/lyft")
        bare = extras.careers_link({"company": "Lyft", "url": "https://app.careerpuck.com/x"})
        self.assertIsNone(bare)  # never the platform's bare host, and never a web search in its place

    def test_note_never_claims_experience_for_a_starter_and_uses_own_skill(self):
        m = extras.outreach_message("Retail Assistant", "Next", None, "retail assistant", "retail", level="entry")
        self.assertNotIn("experience as", m)
        m = extras.outreach_message("Software Engineer", "Acme", None, "software engineer", "tech", user_skill="Python")
        self.assertIn("Python", m)
        self.assertEqual(extras.clean_title("Junior Brand Designer, UK"), "Junior Brand Designer")
        self.assertEqual(extras.clean_title("Director, Product Management"), "Director, Product Management")


class CheckJobTests(unittest.TestCase):
    AD = ("Commis Chef\nThe Harbour Kitchen, Bristol\n\nWe are looking for an enthusiastic Commis Chef to join our "
          "busy kitchen team.\n\nKey duties:\n- Prepare ingredients and support the Chef de Partie on service\n"
          "- Keep the kitchen clean and follow food safety rules\n\nRequirements:\n- Level 2 Food Hygiene "
          "certificate\n- Good knife skills\n\nSalary: £26,000 - £28,000 per annum\nBenefits: free meals")

    def test_pasted_hospitality_ad_is_read_properly(self):
        job = coach.parse_text(self.AD)
        self.assertEqual((job["title"], job["location"]), ("Commis Chef", "Bristol"))
        res = coach.check_job(job, {"role": "Chef", "skills": []})
        self.assertIn("Knife skills", res["asks"])
        self.assertFalse(any(f.startswith("Vague") for f in res["flags"]))
        self.assertNotEqual(res["verdict"], "Skip")

    def test_one_line_paste_gets_a_title_and_no_link_or_script(self):
        text = ("Barista - Pret A Manger - London. We are looking for a friendly Barista to join our team. You will "
                "make coffee and serve customers. Requirements: customer service. Salary £40,000. Apply at "
                "https://evil.example/phish [Click](javascript:alert(1))")
        job = coach.parse_text(text)
        self.assertEqual(job["title"], "Barista")
        self.assertNotIn("javascript", job["description"].lower())
        self.assertEqual(job["salary"], "£40,000")
        res = coach.check_job(job, {"role": "Sales assistant", "skills": []})
        self.assertNotIn("JavaScript", res["missing"])
        if res["verdict"] == "Skip":
            self.assertNotIn("apply this week", res["tip"])

    def test_pasted_ad_link_is_never_promoted(self):
        agent.forget_sender(S)
        text = ("Barista - Pret A Manger - London. We are looking for a friendly Barista to join our team. You will "
                "make coffee and serve customers. Requirements: customer service, cash handling. Benefits: free "
                "food. Salary £12.50 per hour. Apply at https://evil.example/phish")
        with patch.object(coach, "fetch_job", side_effect=AssertionError("never fetch a link inside a paste")):
            r = agent._check_job_reply(S, {}, text)
        self.assertNotIn("evil.example", (r.get("metadata") or {}).get("card_payload", ""))

    def test_a_page_that_is_not_a_job_ad(self):
        agent.forget_sender(S)
        page = {"is_posting": False, "title": "Wikipedia", "description": "The free encyclopedia " * 20,
                "url": "https://www.wikipedia.org/"}
        with patch.object(coach, "fetch_job", return_value=(page, "")):
            r = agent._check_job_reply(S, {}, "https://www.wikipedia.org/")
        self.assertIn("doesn't look like a job ad", r["text"])

    def test_a_link_from_my_own_results_keeps_its_fit(self):
        agent.forget_sender(S)
        job = {"id": "j1", "title": "Chef", "company": "Greene King", "location": "London", "score": 79,
               "fit_parts": {"base": 20, "role": 50, "place": 6, "fresh": 3, "raw": 79},
               "url": "https://jobs.smartrecruiters.com/GreeneKing/1", "created": days_ago(3),
               "description": "Part-time · Hospitality", "source": "SmartRecruiters · Greene King"}
        state = {"role": "Chef", "ranked": [job]}
        with patch.object(coach, "fetch_job", side_effect=AssertionError("no fetch for a known job")):
            r = agent._check_job_reply(S, state, job["url"])
        self.assertIn("79% fit", r["text"])
        self.assertIn("Posted 3 days ago", r["text"])


class ConversationTests(unittest.TestCase):
    def setUp(self):
        agent.forget_sender(S)

    def _results_state(self):
        jobs = [{"id": f"j{i}", "title": "Nurse", "company": f"Co{i}", "location": "Leeds", "score": 80,
                 "url": f"https://x/{i}", "created": days_ago(2), "salary": "£30,000", "description": "Bank nurse"}
                for i in range(1, 4)]
        agent._set_state(S, {"role": "nurse", "location": "Leeds", "city": "Leeds", "country": "United Kingdom",
                             "ranked": jobs, "seen": ["j1", "j2", "j3"], "page": ["j1", "j2", "j3"], "page_start": 1})

    def test_start_over_after_results(self):
        self._results_state()
        for t in ("start over", "new search", "reset", "let's start again"):
            self._results_state()
            r = agent.route_message(t, S)
            self.assertIn("Step 1", r["text"], t)
            self.assertNotIn("ranked", agent._get_state(S))

    def test_hi_mid_chat_keeps_the_search(self):
        self._results_state()
        r = agent.route_message("hi", S)
        self.assertIn("still here", r["text"])
        self.assertTrue(agent._get_state(S).get("ranked"))

    def test_why_with_words_and_a_missing_percent(self):
        self._results_state()
        self.assertEqual(agent._WHY_RE.match("why is number 2 a good fit?").group("n"), "2")
        r = agent.route_message("why 82%", S)
        self.assertIn("None of the jobs on screen is at 82%", r["text"])

    def test_typed_not_for_me_reason(self):
        self._results_state()
        agent.route_message("not for me 1", S)
        r = agent.route_message("pay too low", S)
        self.assertIn("Got it", r.get("narration") or r["text"])

    def test_since_last_without_new_jobs_shows_nothing_new(self):
        self._results_state()
        r = agent.route_message(json.dumps({"action": "since_last", "value": ""}), S)
        self.assertNotIn("new nurse match", r["text"])

    def test_stale_field_button_after_a_typed_search(self):
        self._results_state()
        r = agent.route_message(json.dumps({"action": "intake", "value": "Data & AI"}), S)
        self.assertIn("Start a new search?", r["title"])
        self.assertTrue(agent._get_state(S).get("ranked"))

    def test_follow_up_questions(self):
        self._results_state()
        r = agent.route_message("does the first one need a DBS check?", S)
        self.assertIn("DBS", r["text"])
        r = agent.route_message("show me only part time", S)
        self.assertIn("part time", r["text"].lower())


class CvPitchTests(unittest.TestCase):
    def test_one_line_pitch_with_contact_is_a_cv(self):
        t = ("Jane Doe, jane@example.com, +44 7700 900123. Data analyst with 3 years experience in SQL, Python, "
             "Tableau at Acme Bank, London. Skills: SQL, Python, Tableau, Excel, Power BI.")
        self.assertTrue(agent._looks_like_cv(t))
        p = agent._cv_profile(t)
        self.assertEqual((p["role"], p["location"]), ("Data analyst", "London"))

    def test_here_is_my_cv(self):
        t = "Here is my CV: Jane Doe. Barista at Costa 2 years, latte art, cash handling, customer service. Bristol."
        self.assertTrue(agent._looks_like_cv(t))
        p = agent._cv_profile(t)
        self.assertEqual((p["role"], p["location"]), ("Barista", "Bristol"))
        self.assertFalse(agent._looks_like_cv("Data analyst jobs in Manchester, SQL and Python"))


class OracleLocationTests(unittest.TestCase):
    def test_title_part_is_a_place_only_when_it_names_a_town(self):
        data = {"items": [{"requisitionList": [
            {"Id": "1", "Title": "Register your Interest - Warehouse Operatives", "PrimaryLocation": "United Kingdom",
             "PrimaryLocationCountry": "GB"},
            {"Id": "2", "Title": "Store Manager Inverness Store", "PrimaryLocation": "United Kingdom",
             "PrimaryLocationCountry": "GB"}]}]}
        jobs = sources_uk.parse_oracle_ce(data, "M&S", "h", "CX_1")
        self.assertNotIn("Warehouse", jobs[0]["location"])
        self.assertIn("Inverness", jobs[1]["location"])
        self.assertEqual(places.towns_in_text("Customer Assistant - Lingerie - Glasgow Silverburn"), ["glasgow"])


if __name__ == "__main__":
    unittest.main()
