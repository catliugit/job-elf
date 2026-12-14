"""Fix round 2 (Jack & Jill parity testers): offline checks for each behaviour change."""
import datetime
import json
import time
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


S = "fix-round2"

SHORT_AD = ("Senior Data Analyst - Acme Ltd, London. Acme is a growing fintech. You will build dashboards and reports "
            "for the risk team and work with engineers. We need SQL, Python and Tableau. 3+ years experience. "
            "£45,000 - £55,000. Hybrid, 2 days in the office. Apply by 31 January.")


class PastedAdTests(unittest.TestCase):
    def test_short_ad_without_stock_phrases_is_an_ad(self):
        self.assertTrue(coach.looks_like_job_ad(SHORT_AD))
        job = coach.parse_text(SHORT_AD)
        self.assertEqual(job["title"], "Senior Data Analyst")
        self.assertEqual(job["company"], "Acme Ltd")

    def test_a_cv_with_years_and_hours_is_not_an_ad(self):
        cv = ("Jane Smith - Data Analyst, London. I have 3 years experience in SQL and Python building dashboards at "
              "Acme. My skills: Tableau, Excel. I am looking for a full-time role. Previously at Beta Ltd 2019-2022 "
              "as a junior analyst, where I built reports for the finance team.")
        self.assertFalse(coach.looks_like_job_ad(cv))

    def test_title_from_join_as_a_clause(self):
        ad = ("We are looking for an NMC registered nurse to join our ward as a Staff Nurse (Band 5). You will deliver "
              "patient care, administer medication and work with the multidisciplinary team.")
        self.assertEqual(coach.parse_text(ad)["title"], "Staff Nurse (Band 5)")

    def test_pasted_ad_after_results_is_checked_not_searched(self):
        agent.forget_sender(S)
        jobs = [{"id": "j1", "title": "Data Analyst", "company": "Co", "location": "Manchester", "score": 80,
                 "url": "https://x/1", "created": days_ago(2)}]
        agent._set_state(S, {"role": "Data analyst", "skills": ["SQL", "Python"], "location": "Manchester",
                             "city": "Manchester", "country": "United Kingdom", "ranked": jobs, "seen": ["j1"],
                             "page": ["j1"], "page_start": 1})
        with patch.object(agent, "_place_search", side_effect=AssertionError("searched")):
            r = agent.route_message(SHORT_AD, S)
        self.assertIn("Job check", r["title"])
        self.assertIn("Senior Data Analyst", r["text"])
        self.assertNotIn("Skip", r["title"])


class TeachingPayTests(unittest.TestCase):
    def test_actual_pay_wins_over_fte_and_never_mixes(self):
        self.assertEqual(sources_uk.tv_pay_label("£25,219.00 Annually (FTE)\n\rActual salary is £5,862 per annum."),
                         "£6k a year (part-time pay)")
        self.assertEqual(sources_uk.tv_pay_label("FTE: £29,583 - £31,491; Actual: £24,628.23 - £26,216.66"),
                         "£25k–£26k a year (part-time pay)")
        self.assertEqual(sources_uk.tv_pay_label("£25,614.00 Annually (FTE)\n\r£13.28 per hour plus holiday pay."),
                         "£13.28 an hour")
        self.assertEqual(sources_uk.tv_pay_label("£25,614.00 - £28,153.00 Annually (FTE)"), "£26k–£28k (full-time rate)")
        self.assertEqual(sources_uk.tv_pay_label("ECT / MPS / UPS - Between £34,068 and £52,834."), "£34k–£53k")
        self.assertEqual(sources_uk.tv_pay_label("MPS/UPS"), "MPS/UPS")

    def test_part_time_pay_is_not_typical_pay(self):
        jobs = [{"salary": "£6k a year (part-time pay)"}, {"salary": "£24k"}, {"salary": "£26k"}]
        self.assertEqual(matcher.typical_pay(jobs), ("£24K-£26K a year", 2))


class WidePlaceTests(unittest.TestCase):
    def test_unknown_distance_earns_no_place_points(self):
        prof = {"role": "Retail assistant", "skills": [], "location": "United Kingdom", "level": None}
        job = {"title": "Customer Assistant", "location": "Gloucestershire, United Kingdom", "created": days_ago(1)}
        job.update(matcher.keyword_score(prof, job))
        before = job["score"]
        self.assertGreater(job["fit_parts"]["place"], 0)
        matcher.apply_wide_place(job, "Cardiff")
        self.assertEqual(job["fit_parts"]["place"], 0)
        self.assertLess(job["score"], before)
        matcher.apply_wide_place(job, "Cardiff")  # only once
        self.assertEqual(job["fit_parts"]["place"], 0)

    def test_known_distance_is_left_to_apply_distance(self):
        job = {"title": "Customer Assistant", "location": "Bristol", "miles": 40, "score": 80,
               "fit_parts": {"place": 6, "raw": 80}}
        matcher.apply_wide_place(job, "Cardiff")
        self.assertEqual(job["score"], 80)


class SummaryFeedTests(unittest.TestCase):
    def test_retailer_summary_is_a_partial_ad(self):
        job = {"title": "Metadata & Data Quality Analyst", "source": "Sainsbury's / Argos careers",
               "description": "x " * 172}
        self.assertFalse(matcher.desc_complete(job))
        job = {"title": "Data Analyst", "source": "Greenhouse · Acme", "description": "x " * 172}
        self.assertTrue(matcher.desc_complete(job))


class BoardLinkTests(unittest.TestCase):
    def test_uk_nation(self):
        self.assertEqual(places.uk_nation("Glasgow"), "scotland")
        self.assertEqual(places.uk_nation("Edinburgh"), "scotland")
        self.assertEqual(places.uk_nation("Cardiff"), "wales")
        self.assertEqual(places.uk_nation("Belfast"), "northern ireland")
        for town in ("Bristol", "Hereford", "Chester", "Newcastle", "Carlisle", "London"):
            self.assertEqual(places.uk_nation(town), "england", town)

    def test_boards_match_the_nation(self):
        self.assertIn("Indeed", agent._honest_extra("nurse", "Glasgow"))
        self.assertNotIn("NHS Jobs", agent._honest_extra("nurse", "Glasgow"))
        self.assertIn("NHS Jobs", agent._honest_extra("nurse", "Cardiff"))
        self.assertNotIn("Teaching Vacancies", agent._honest_extra("lecturer", "Edinburgh"))
        self.assertIn("Teaching Vacancies", agent._honest_extra("teacher", "Leeds"))

    def test_trades_and_security_get_an_honest_link(self):
        for role in ("SIA door supervisor", "plumber", "electrician", "picker packer", "cleaner"):
            extra = agent._honest_extra(role, "London")
            self.assertIn("uk.indeed.com", extra, role)
        for role in ("security engineer", "delivery manager", "data analyst"):
            self.assertEqual(agent._honest_extra(role, "London"), "", role)


class OutreachNoteTests(unittest.TestCase):
    def test_no_experience_claim_for_a_different_job(self):
        m = extras.outreach_message("Teacher of Music (Nasheed)", "Eden Boys", None, "primary teacher", "school")
        self.assertNotIn("experience as", m)
        self.assertIn("primary teacher", m)

    def test_level_word_does_not_block_a_matching_title(self):
        m = extras.outreach_message("Graphic Designer", "Acme", None, "junior graphic designer", "general")
        self.assertIn("experience as a junior graphic designer", m)

    def test_own_skill_used_for_office_jobs(self):
        c = extras.contacts_for_jobs([{"title": "Marketing Manager", "company": "Acme", "url": "https://acme.com/j/1",
                                       "source": "Greenhouse · Acme"}], role="marketing manager", skills=["SEO"])
        self.assertIn("SEO", c[0]["message"])


class EventFilterTests(unittest.TestCase):
    def test_courses_and_sales_webinars_are_not_networking(self):
        for t in ("SQL Power Skills: Master Queries, Joins & Aggregations",
                  "Retail Analytics using Python - Workshop",
                  "EXPLORE A CAREER IN AI POWERED DATA ANALYTICS | Free Career Growth Webinar",
                  "2nd Global Summit on International Business, Trade & Marketing 2027",
                  "Data Analytics - Real Estate Financial Modelling - Hong Kong"):
            self.assertTrue(events_live._NOT_NETWORKING_RE.search(t), t)
        for t in ("London Data Meetup", "Tech Networking Night", "Women in Data: online meetup"):
            self.assertFalse(events_live._NOT_NETWORKING_RE.search(t), t)

    def test_get_into_teaching_only_for_people_new_to_teaching(self):
        now = datetime.datetime(2026, 12, 14, 9, 0)
        start, end = datetime.date(2026, 12, 14), datetime.date(2027, 1, 13)
        ev = {"title": "West Midlands ITE Event - Get Into Teaching", "start": "2026-12-20T18:00:00", "online": True,
              "url": "https://example.org/e"}
        qualified = events_live.select_events([ev], "primary teacher", None, start, end, now=now)
        self.assertEqual(qualified, [])

    def test_remote_user_gets_online_conferences_only(self):
        rows = [{"name": "SciPy India", "startDate": "2026-12-20", "city": "Chennai", "country": "India",
                 "url": "https://a"},
                {"name": "AI for Developers", "startDate": "2026-12-21", "online": True, "url": "https://b"}]
        with patch.object(extras, "_fetch_json", return_value=rows):
            got, scope = extras.find_conferences("data analyst", None, datetime.date(2026, 12, 14),
                                                 datetime.date(2027, 1, 13), online_only=True)
        self.assertEqual([g["name"] for g in got], ["AI for Developers"])
        self.assertEqual(scope, "online")

    def test_empty_event_page_is_not_kept_for_hours(self):
        events_live.clear_cache()
        calls = []

        def fetch():
            calls.append(1)
            return []
        events_live._cached(("test-empty",), fetch)
        with events_live._LOCK:
            t, rows = events_live._CACHE[("test-empty",)]
            events_live._CACHE[("test-empty",)] = (t - events_live.EMPTY_TTL_SECONDS - 1, rows)
        events_live._cached(("test-empty",), fetch)
        self.assertEqual(len(calls), 2)
        events_live.clear_cache()


class LiveSourcePauseTests(unittest.TestCase):
    def test_a_slow_live_source_is_paused(self):
        def slow(role, location, timeout):
            time.sleep(0.6)
            return []
        with patch.dict(sources.LIVE_SOURCES, {"Slowpoke": slow}, clear=True), \
                patch.dict(sources._LIVE_PAUSED, {}, clear=True):
            sources.live_search("nurse", "Leeds", timeout=0.05)
            self.assertGreater(sources._LIVE_PAUSED.get("Slowpoke", 0), time.time())


class ConversationTests(unittest.TestCase):
    def setUp(self):
        agent.forget_sender(S)

    def test_one_liner_with_skills_during_intake_searches(self):
        agent.route_message("New search", S)
        with patch.object(agent, "_place_search", return_value={"title": "Job Elf · Top", "text": "ok"}) as ps:
            agent.route_message("Junior graphic designer jobs in London, Figma and Adobe Illustrator", S)
        req = ps.call_args.args[1]
        self.assertEqual(req["location"], "London")
        self.assertEqual(req["role"].lower(), "graphic designer")

    def test_a_long_sentence_mid_intake_stays_an_answer(self):
        agent.route_message("New search", S)
        with patch.object(agent, "_place_search", side_effect=AssertionError("searched")):
            agent.route_message("I am a nurse and I have worked in many places including the ward in leeds", S)

    def test_remote_wish_is_remembered_when_remote_finds_nothing(self):
        jobs = [{"id": "j1", "title": "Data Analyst", "company": "Co", "location": "London", "score": 80,
                 "url": "https://x/1", "created": days_ago(2)}]
        agent._set_state(S, {"role": "Data analyst", "location": "London", "city": "London",
                             "country": "United Kingdom", "ranked": jobs, "seen": ["j1"], "page": ["j1"],
                             "page_start": 1})
        empty = {"role": "Data analyst", "ranked": [], "matches": [], "error": "no_results", "path": "quick",
                 "n_jobs": 0, "latency_ms": 1, "requested_location": "Remote (UK)", "location": "Remote (UK)",
                 "skills": [], "level": None, "mode": "quick"}
        with patch.object(agent, "find_matches", return_value=empty):
            agent.route_message("remote only", S)
        r = agent.route_message("my preferences", S)
        self.assertIn("Remote only:** yes", r["text"])
        self.assertTrue(agent._get_state(S).get("ranked"))  # the London results stay

    def test_country_fallback_with_a_local_job_says_so(self):
        job = {"id": "g1", "title": "Specialty Doctor", "company": "Priory", "location": "Glasgow, G41 3DW, United Kingdom",
               "score": 79, "url": "https://x/g1", "created": days_ago(3)}
        found = {"role": "doctor", "ranked": [job], "matches": [job], "error": None, "path": "quick", "n_jobs": 1,
                 "latency_ms": 1, "requested_location": "United Kingdom", "location": "United Kingdom",
                 "skills": [], "level": None, "mode": "quick"}
        req = {"role": "doctor", "user_role": "doctor", "location": "United Kingdom", "strict_place": "United Kingdom",
               "strict_country": "United Kingdom", "home_city": "Glasgow", "home_country": "United Kingdom",
               "skills": [], "level": None}
        with patch.object(agent, "find_matches", return_value=found):
            r = agent._search_reply(S, req, {}, note="No live doctor jobs in Glasgow right now, so here's all of "
                                                     "the UK. Check each job's location.")
        self.assertNotIn("No live doctor jobs in Glasgow", r["text"])
        self.assertIn("in Glasgow", r["title"])

    def test_related_role_stays_at_the_same_level(self):
        with patch.object(agent, "_index_hits", return_value=[{"title": "x"}]):
            agent._RELATED_CACHE.clear()
            rel = agent._related_role("barista", "Bristol", "entry")
        self.assertNotRegex(str(rel), r"manager")
        agent._RELATED_CACHE.clear()

    def test_intake_role_buttons_cover_everyday_jobs(self):
        r = agent._intake_question("role", {})
        payload = r["metadata"]["card_payload"]
        for role in ("Nurse", "Care assistant", "Retail assistant", "Chef"):
            self.assertIn(role, payload)

    def test_malformed_tap_keeps_the_widening_note(self):
        jobs = [{"id": "j1", "title": "Store Manager", "company": "Co", "location": "Nuneaton", "score": 76,
                 "url": "https://x/1", "created": days_ago(2)}]
        agent._set_state(S, {"role": "store manager", "location": "United Kingdom", "ranked": jobs, "seen": ["j1"],
                             "page": ["j1"], "page_start": 1, "note": "No live store manager jobs in Birmingham.",
                             "last_card": {"title": "Job Elf · Top", "metadata": {"x": 1}}})
        r = agent.route_message(json.dumps({"action": 5}), S)
        self.assertIn("No live store manager jobs in Birmingham", r["text"])


if __name__ == "__main__":
    unittest.main()
