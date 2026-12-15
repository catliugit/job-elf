"""Integration round: new UK sources in search, live events + per-job contacts wired in, closing dates, and the
QA fixes (typo latency, page backfill, softer 'missing skill', intl students abroad, follow-up questions...).
Offline: every network call is mocked."""
import datetime
import json
import time
import unittest
from unittest.mock import patch

import agent
import cards
import matcher
import places
import sources
import sources_uk
from test_qa_conversations import S, Base, make_jobs, tap


def _iso(days: int) -> str:
    return (datetime.date.today() + datetime.timedelta(days=days)).isoformat()


def root(r):
    return json.loads(r["metadata"]["card_payload"])["root"]


def labels(r):
    out = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("type") == "button":
                out.append(o.get("label"))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(root(r))
    return out


class NhsLiveIntoIndexTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(sources._FEEDS)
        sources._FEEDS.clear()
        self.addCleanup(lambda: (sources._FEEDS.clear(), sources._FEEDS.update(self.saved)))

    def test_live_results_join_the_index_once_and_closed_ones_drop(self):
        jobs = [{"id": "nhs-1", "title": "Pharmacy Assistant", "company": "NUH", "location": "Nottingham, NG7 2UH, United Kingdom",
                 "created": _iso(-2), "closes": _iso(5), "url": "https://x/1", "description": "", "salary": "", "source": "NHS Jobs"},
                {"id": "nhs-2", "title": "Pharmacy Assistant", "company": "Old", "location": "Nottingham, United Kingdom",
                 "created": _iso(-3), "closes": _iso(-1), "url": "https://x/2", "description": "", "salary": "", "source": "NHS Jobs"}]
        with patch.object(sources_uk, "nhs_live_search", return_value=jobs):
            self.assertEqual(sources_uk.absorb_nhs_live("pharmacy assistant", "Nottingham"), 1)
            self.assertEqual(sources_uk.absorb_nhs_live("pharmacy assistant", "Nottingham"), 0)  # already there
        ids = [j["id"] for j in sources._FEEDS[sources_uk.NHS_LIVE_FEED]["jobs"]]
        self.assertEqual(ids, ["nhs-1"])  # the one past its closing date is never kept

    def test_failure_never_breaks_a_search(self):
        with patch.object(sources_uk, "nhs_live_search", side_effect=TimeoutError):
            self.assertEqual(sources_uk.absorb_nhs_live("nurse", "Exeter"), 0)

    def test_agent_asks_nhs_only_for_health_roles_in_uk_towns_and_only_when_live(self):
        with patch.object(sources_uk, "absorb_nhs_live", return_value=0) as absorb, \
                patch.object(sources, "network_enabled", return_value=True):
            agent._absorb_live_sources("pharmacy assistant", "Nottingham", "United Kingdom")
            agent._absorb_live_sources("data analyst", "Nottingham", "United Kingdom")
            agent._absorb_live_sources("nurse", "Berlin", "Germany")
            agent._absorb_live_sources("nurse", "", "United Kingdom")
        self.assertEqual(absorb.call_count, 1)
        with patch.object(sources_uk, "absorb_nhs_live") as absorb:  # offline (tests, no index): never
            agent._absorb_live_sources("nurse", "Leeds", "United Kingdom")
        absorb.assert_not_called()


class ClosingDateTests(unittest.TestCase):
    def test_texts(self):
        self.assertEqual(matcher.closes_text(_iso(0)), "Closes today")
        self.assertEqual(matcher.closes_text(_iso(1)), "Closes tomorrow")
        self.assertEqual(matcher.closes_text(_iso(5)), "Closes in 5 days")
        self.assertEqual(matcher.closes_text(_iso(-2)), "")
        self.assertEqual(matcher.closes_text(""), "")
        self.assertIn("Closes in 5 days", matcher.dates_text({"created": _iso(-1), "closes": _iso(5)}))

    def test_closed_ads_never_shown_and_card_says_when_it_closes(self):
        jobs = [{"id": "a", "title": "Nurse", "created": _iso(-1), "closes": _iso(-1)},
                {"id": "b", "title": "Nurse", "created": _iso(-1), "closes": _iso(2)}]
        kept, _ = matcher.fresh_first(jobs)
        self.assertEqual([j["id"] for j in kept], ["b"])
        el = cards._job_element({**jobs[1], "company": "NHS", "location": "Leeds", "score": 80, "url": "https://x"})
        badges = [b["label"] for b in el["children"][2]["children"]]
        self.assertIn("⏳ Closes in 2 days", badges)

    def test_breakdown_flags_a_close_deadline(self):
        bd = matcher.fit_breakdown({"title": "Nurse", "score": 80, "created": _iso(-1), "closes": _iso(1)},
                                   {"role": "nurse", "skills": []})
        self.assertTrue(any("Deadline: closes tomorrow" in r[1] for r in bd["rows"]))


class BackfillTests(Base):
    def test_first_page_is_topped_up_when_few_companies(self):
        self.ranked[:] = make_jobs(3, company_fn=lambda i: "Greene King" if i < 2 else "Aramark")
        r = self.say("Data analyst jobs in London")
        self.assertIn("Your top 3", r["title"])
        companies = [j for j in agent._get_state(S)["seen"]]
        self.assertEqual(len(companies), 3)

    def test_one_per_company_first(self):
        ranked = [{"id": "1", "company": "A"}, {"id": "2", "company": "A"}, {"id": "3", "company": "B"}]
        self.assertEqual([j["id"] for j in matcher.next_unseen(ranked, [], 3, backfill=True)], ["1", "3", "2"])
        self.assertEqual([j["id"] for j in matcher.next_unseen(ranked, [], 3)], ["1", "3"])


class TypoTests(Base):
    def test_long_text_is_never_spell_checked(self):
        t = time.perf_counter()
        self.assertEqual(agent._typo_fixed(" ".join(f"wordz{i}xq" for i in range(800)))[1], [])
        self.assertEqual(agent._typo_fixed("lorem ipsum dolor " * 400)[1], [])
        self.assertLess(time.perf_counter() - t, 0.5)

    def test_a_fix_never_changes_the_job(self):
        self.say("underwater basket weaver jobs in London")
        self.assertNotIn("underwriter", str(self.requests[-1].get("role")).lower())

    def test_one_letter_typo_is_fixed_and_said(self):
        r = self.say("nurce jobs in Leeds")
        self.assertEqual(self.requests[-1]["role"].lower(), "nurse")
        self.assertIn("I read *nurce* as *nurse*", r["text"])

    def test_years_at_the_city_step_are_kept_as_experience(self):
        self.say("hi")
        self.say(tap("intake", "United Kingdom", step="country"))
        r = self.say("3 years")
        self.assertIn("Noted: **3 years** of experience", r["text"])
        it = agent._get_state(S)["intake"]
        self.assertEqual(it.get("level"), "mid")
        self.assertEqual(self.step(), "city")

    def test_misspelt_title_at_role_step_is_fixed(self):
        for a in ("hi", tap("intake", "United Kingdom", step="country"), tap("intake", "London", step="city")):
            self.say(a)
        self.say("grafic desiner")
        self.assertEqual(agent._get_state(S)["intake"]["role"].lower(), "graphic designer")


class OneWordRoleTests(Base):
    def test_role_is_acknowledged(self):
        r = self.say("nurse")
        self.assertIn("Got it: **nurse** jobs", r["text"])
        self.assertEqual(self.step(), "country")


class InternationalStudentTests(Base):
    def test_abroad_is_never_turned_into_a_uk_sponsor_search(self):
        r = self.say("I'm an international student in Canada looking for data analyst jobs")
        req = self.requests[-1]
        self.assertEqual(req["role"].lower(), "data analyst")
        self.assertEqual(req["location"], "Canada")
        self.assertIn("visa sponsor list I check is the UK's", r["text"])
        self.assertFalse(agent._get_state(S).get("sponsors_only"))

    def test_uk_student_still_gets_the_sponsor_filter(self):
        self.say("international student, data analyst jobs in London")
        self.assertEqual(self.requests[-1]["location"], "London")


class RemoteAnywhereOneLinerTests(Base):
    def test_anywhere_is_worldwide_and_never_a_skill(self):
        self.say("Software engineer jobs, remote / anywhere")
        req = self.requests[-1]
        self.assertEqual(req["location"], "Remote")
        self.assertNotIn("anywhere", [s.lower() for s in req.get("skills") or []])


class FollowUpQuestionTests(Base):
    def setUp(self):
        super().setUp()
        self.ranked[:] = [{**j, "location": loc, "salary": sal, "created": _iso(-2), "closes": _iso(6),
                           "description": desc}
                          for j, loc, sal, desc in zip(make_jobs(3), ["London", "London (Hybrid)", "London"],
                                                       ["£40K", "", ""], ["", "", "Part-time, 3 days a week"])]
        self.say("Data analyst jobs in London")

    def test_is_it_remote(self):
        r = self.say("are any of these remote?")
        self.assertIn("Hybrid", r["text"])
        self.assertIn("On-site in London", r["text"])
        self.assertEqual(agent._get_state(S)["role"], "Data analyst")  # never a new search
        r = self.say("is job 2 remote?")
        self.assertEqual(r["text"].count("**Data Analyst"), 1)  # only job 2

    def test_pay_dates_and_hours(self):
        self.assertIn("£40K", self.say("how much does it pay?")["text"])
        self.assertIn("Closes in 6 days", self.say("when does it close?")["text"])
        self.assertIn("Part-time", self.say("is it part time?")["text"])


class ExtrasWiringTests(Base):
    def test_results_card_offers_events_and_contacts(self):
        r = self.say("Data analyst jobs in London")
        ls = labels(r)
        self.assertIn("📅 Events near me", ls)
        self.assertIn("👥 Who to contact", ls)

    def test_who_to_contact_uses_the_jobs_on_screen(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("recruiters"))
        self.assertEqual(r["title"], "Job Elf · Who to contact for your top jobs")
        self.assertIn("Co0", r["text"])
        self.assertFalse([l for l in labels(r) if "LinkedIn" in l])  # agencies and employer pages, no searches

    def test_people_question_is_answered_not_searched(self):
        self.say("Data analyst jobs in London")
        n = len(self.requests)
        r = self.say("who should I contact?")
        self.assertEqual(len(self.requests), n)
        self.assertIn("Who to contact", r["title"])

    def test_recruiter_title_never_echoes_the_message(self):
        self.say("Data analyst jobs in London")
        with patch.object(agent, "_page_jobs", return_value=[]):
            agent._get_state(S)["ranked"] = []
            r = self.say("can you suggest recruiters I could message please")
        self.assertNotIn("suggest", r["title"].lower())

    def test_events_card_with_live_events(self):
        self.say("Data analyst jobs in London")
        ev = [{"title": "Data Meetup", "start": "2026-12-20T18:00:00Z", "when": "Sun 20 Dec, 18:00", "venue": "Hub",
               "city": "London", "url": "https://lu.ma/x", "source": "Luma"}]
        with patch.object(agent, "_live_extras", return_value=True), \
                patch("extras._live_events", return_value=(ev, True)):
            r = self.say(tap("events"))
        self.assertIn("Data Meetup", json.dumps(root(r)))
        self.assertIn("Open event ↗", labels(r))
        self.assertIn("1 upcoming", r["narration"])

    def test_events_offline_say_so_and_keep_links(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("events"))
        self.assertIn("Data analyst events in London", r["title"])
        self.assertTrue(any("↗" in l for l in labels(r)))


class SofterMissingSkillTests(unittest.TestCase):
    def test_clipped_ad_never_claims_a_skill_is_missing(self):
        prof = {"role": "Data analyst", "skills": ["SQL", "Python"], "location": "London", "level": None}
        clipped = {"title": "Data Analyst", "description": "x " * 700 + "...", "location": "London"}
        why = matcher.keyword_score(prof, clipped)["why"]
        self.assertNotIn("doesn't list", why)
        self.assertIn("I couldn't see SQL or Python in the part of the ad I have", why)
        full = {"title": "Data Analyst", "description": "Excel daily", "location": "London"}
        self.assertIn("The ad doesn't list SQL or Python", matcher.keyword_score(prof, full)["why"])


class RoleHeadTests(unittest.TestCase):
    def test_a_different_job_with_the_same_stem_is_not_an_exact_match(self):
        self.assertEqual(matcher._role_hit("teacher", "Teaching Assistant"), 0.5)
        self.assertEqual(matcher._role_hit("nurse", "Nursing Administrator"), 0.5)
        self.assertEqual(matcher._role_hit("teacher", "Teacher of Maths"), 1.0)
        self.assertEqual(matcher._role_hit("teaching assistant", "Teaching Assistant"), 1.0)
        self.assertEqual(matcher._role_hit("warehouse operative", "Warehouse Associate"), 1.0)


class PlaceTests(unittest.TestCase):
    def test_postcode_gives_a_distance_for_unknown_towns(self):
        miles = places.miles_between("Sutton in Ashfield, NG17 4JL, United Kingdom", "Nottingham")
        self.assertIsNotNone(miles)
        self.assertLess(miles, 20)
        self.assertIsNone(places.miles_between("Senior M4 engineer", "Manchester"))

    def test_locations_are_never_cut_mid_word(self):
        loc = "Burton-on-Trent, Staffordshire, United Kingdom; Leeds, United Kingdom; Glasgow, Scotland"
        self.assertNotIn("…", matcher.short_location(loc))
        self.assertNotIn("United K", matcher.short_location(loc).replace("United Kingdom", ""))

    def test_nearby_ring_is_never_called_the_uk(self):
        st = {"role": "Pharmacy assistant", "location": "United Kingdom", "city": "Nottingham",
              "country": "United Kingdom", "near": 50, "ranked": make_jobs(3)}
        r = agent._page_reply(st, make_jobs(3), first=True)
        self.assertIn("near Nottingham", r["title"])
        self.assertIn("near Nottingham", root(r)["title"])


class StaleTapAfterCvTests(Base):
    CV = ("Sam Lee - Data Analyst\nManchester, United Kingdom\n\nPROFILE\nData analyst with 3 years of experience.\n"
          "EXPERIENCE\nData Analyst, Acme (Manchester) 2022 to present\n- SQL, Python, Tableau and Excel dashboards.\n"
          "- Built Power BI reports; automated reporting with Python.\nEDUCATION\nBSc Maths, 2021\nSKILLS\nSQL, Python")

    def test_old_region_and_country_taps_keep_the_cv_role(self):
        self.say(self.CV)
        it = agent._get_state(S).get("intake") or {}
        self.assertEqual(self.step(), "city")
        self.assertEqual(it.get("role"), "Data analyst")
        self.say(tap("intake", "Europe"))
        self.say(tap("intake", "United Kingdom"))
        self.assertEqual(self.step(), "city")  # still asking the city, nothing dropped
        self.say(tap("intake", "Manchester"))
        self.assertEqual(self.requests[-1]["role"], "Data analyst")
        self.assertEqual(agent._get_state(S).get("city"), "Manchester")

    def test_a_stale_place_tap_after_results_never_drops_the_role(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("intake", "Leeds"))
        self.assertEqual(r["title"], "Job Elf · Start a new search?")


class AnywhereLockedRemoteTests(Base):
    def test_country_locked_remote_jobs_are_flagged(self):
        self.ranked[:] = [{"id": "v", "title": "Software Engineer", "company": "Vy", "location": "Remote (USA)",
                           "score": 80, "url": "https://x/v"}]
        self.say("hi")
        for a in ("Remote / anywhere", "Software engineer", "2-4 years", "Show my jobs"):
            r = self.say(tap("intake", a))
        self.assertIn("remote for one country or region only", r["text"])


class TextOnlyTests(unittest.TestCase):
    def test_a_suggestion_is_never_said_twice(self):
        out = agent.format_structured_reply(title="T", summary="Nothing.\n\nTry a nearby city.",
                                            actions=["Try a nearby city."])
        self.assertEqual(out.count("Try a nearby city."), 1)


if __name__ == "__main__":
    unittest.main()
