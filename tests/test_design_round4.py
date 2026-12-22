"""Design round 4: honest empty pages, FAQ after results, level words at the job question, remote/anywhere
ranking, the visa sponsors view, fit badge colours, seniority, widening in rings, retry suggestions that lead
somewhere, country-aware board links, the step label, typos during the questions, and Top 10 = 'more'.
Offline: find_matches is mocked (Base) and the sponsor register is a small fixture."""
import json
import unittest
from unittest.mock import patch

import agent
import cards
import matcher
import visa
from test_qa_conversations import S, Base, make_jobs, tap

ROWS = [
    {"Organisation Name": "Revolut Ltd", "Route": "Skilled Worker"},
    {"Organisation Name": "Monzo Bank Limited", "Route": "Skilled Worker"},
    {"Organisation Name": "Acmeworks Ltd", "Route": "Skilled Worker"},
    {"Organisation Name": "Betamax Analytics Ltd", "Route": "Skilled Worker"},
    {"Organisation Name": "Gammaray Systems Ltd", "Route": "Skilled Worker"},
]


def card_root(r):
    return json.loads((r.get("metadata") or {}).get("card_payload") or "{}").get("root") or {}


def labels(r):
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "button":
                out.append(e["label"])
            for k in e.get("children") or []:
                walk(k)
    walk(card_root(r))
    return out


def badges(r):
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "badge":
                out.append(e)
            for k in e.get("children") or []:
                walk(k)
    walk(card_root(r))
    return out


class EmptyPageTests(Base):
    def test_empty_first_batch_is_no_close_matches_not_best_match(self):
        r = agent._page_reply({"role": "Marine biologist", "location": "the UK"}, [], first=True)
        self.assertEqual(r["title"], "Job Elf · No close matches yet")
        self.assertNotIn("best match", r["title"].lower())
        self.assertNotIn("Tap **Apply**", r["narration"])

    def test_head_noun_parent_is_shown_labelled_and_never_a_top_pick(self):
        # 'Marine biologist' -> 'biologist': the same profession (same head noun), so shown unasked, but each title
        # without 'marine' says so and is capped at 79% (never a Top pick)
        note = "No live marine biologist jobs in London right now, so these are the closest match: biologist jobs in London."
        with patch.object(agent, "_localize", return_value=("biologist", "London", note)):
            r = self.say("Marine biologist jobs in London")
        self.assertEqual(self.requests[-1]["role"], "biologist")
        fits = [b for b in badges(r) if "% fit" in b["label"]]
        self.assertTrue(fits)
        self.assertTrue(all(b["label"].endswith("Biologist · marine not in title") for b in fits), fits)
        self.assertTrue(all(int(b["label"].split("%")[0]) <= 79 for b in fits))
        self.assertNotIn("Top pick", json.dumps(card_root(r)).split("Top pick = ")[0])

    def test_more_count_and_more_pages_only_count_good_matches(self):
        self.ranked[:] = make_jobs(3) + make_jobs(6, score=60)[3:]
        r = self.say("Data analyst jobs in London")
        self.assertFalse(any(l.startswith("See ") for l in labels(r)))
        m = self.say(tap("more"))
        self.assertIn("every live match", m["title"])
        self.assertIn("Show weaker matches (under 70%)", labels(m))


class FaqAfterResultsTests(Base):
    def test_trust_and_save_questions_keep_the_results(self):
        self.say("Data analyst jobs in London")
        n = len(self.requests)
        for q, want in (("are these real jobs?", agent.FAQ_REAL), ("save this job", agent.FAQ_SAVE),
                        ("is this a scam?", agent.FAQ_REAL), ("can I bookmark these?", agent.FAQ_SAVE)):
            r = self.say(q)
            self.assertIn(want, r["text"], q)
            self.assertNotIn("Hi, I'm", r["text"], q)
            st = agent._get_state(S)
            self.assertIsNone(st.get("intake"), q)
            self.assertTrue(st.get("ranked"), q)
            self.assertEqual(st["role"], "Data analyst", q)
        self.assertEqual(len(self.requests), n)  # no new search

    def test_other_questions_say_the_search_is_still_here(self):
        self.say("Data analyst jobs in London")
        r = self.say("how do I apply?")
        self.assertIn("Your **data analyst** search is still here.", r["text"])
        self.assertTrue(any(l.startswith("See ") for l in labels(r)))  # the results buttons come back

    def test_a_question_is_never_saved_as_a_role_or_place(self):
        self.say("hi")
        r = self.say("save this job")
        self.assertNotIn("as a place", r["text"])
        self.assertEqual(self.step(), "country")
        r = self.say("are these real jobs?")
        it = agent._get_state(S)["intake"]
        self.assertNotIn("role", it)
        self.assertIsNone(agent._role_from("are these real jobs?"))
        self.assertIsNone(agent._role_from("save this job"))

    def test_a_search_phrased_as_a_question_is_still_a_search(self):
        self.say("Data analyst jobs in London")
        n = len(self.requests)
        self.say("can you find barista jobs in Leeds?")
        self.assertGreater(len(self.requests), n)


class LevelWordAtJobQuestionTests(Base):
    def test_international_student_graduate_flow(self):
        r = self.say("I'm an international student, I need a job that sponsors my visa")
        self.say("marketing")
        self.say("London")
        self.assertEqual(self.step(), "role")
        r = self.say("graduate")
        it = agent._get_state(S)["intake"]
        self.assertEqual(it.get("level"), "junior")
        self.assertNotIn("role", it)
        self.assertIn("Noted: **graduate** level.", r["text"])
        self.assertIn("Which **Marketing & sales** job?", r["text"])
        self.say("skip")
        r = self.say(tap("intake", "Show my jobs"))
        st = agent._get_state(S)
        self.assertNotEqual(str((st.get("intake") or {}).get("role") or st.get("role") or "").lower(), "graduate")
        self.assertEqual(self.step(), "role")  # still asking for the job, never searching for 'graduate'
        self.say(tap("intake", "Marketing manager", step="role"))
        self.assertEqual(self.step(), "cv")  # experience already answered: the level step is skipped
        self.say(tap("intake", "Show my jobs", step="cv"))
        self.assertEqual(self.requests[-1]["role"], "Marketing manager")
        self.assertEqual(self.requests[-1]["level"], "junior")

    def test_level_words_are_never_a_role(self):
        for w in ("graduate", "junior", "entry level", "intern", "student", "school leaver", "I'm a graduate"):
            agent._SENDER_STATE.clear()
            for a in ("hi", "United Kingdom", "London"):
                self.say(a)
            self.say(w)
            it = agent._get_state(S)["intake"]
            self.assertNotIn("role", it, w)
            self.assertEqual(it.get("level"), "junior", w)


class RemoteAnywhereTests(Base):
    def _anywhere(self, jobs):
        self.ranked[:] = jobs
        self.say("hi")
        for a in ("Remote / anywhere", "Software engineer", "2-4 years", "Show my jobs"):
            r = self.say(tap("intake", a))
        return r

    def test_sorted_by_fit_and_no_remote_or_sponsor_buttons(self):
        jobs = [{"id": f"r{i}", "title": "Software Engineer", "company": f"Co{i}", "location": loc, "score": s,
                 "url": f"https://x/{i}"} for i, (loc, s) in enumerate([("Remote", 73), ("Remote (Europe)", 78),
                                                                         ("Remote", 75)])]
        r = self._anywhere(jobs)
        fits = [int(b["label"].split("%")[0]) for b in badges(r) if b["label"].endswith("% fit")]
        self.assertEqual(fits, sorted(fits, reverse=True))
        self.assertNotIn("🛂 Visa sponsors only", labels(r))
        self.assertNotIn("🏠 Remote only", labels(r))

    def test_forum_posts_go_below_company_jobs_and_say_read_post(self):
        jobs = [{"id": "hn", "title": "Software Engineer", "company": "Startup", "location": "Remote", "score": 80,
                 "url": "https://news.ycombinator.com/item?id=1", "source": "Hacker News"},
                {"id": "co", "title": "Software Engineer", "company": "Acme", "location": "Remote", "score": 74,
                 "url": "https://acme.example/jobs/1"}]
        r = self._anywhere(jobs)
        ls = labels(r)
        self.assertLess(ls.index("Apply at Acme"), ls.index("Read post (Hacker News)"))

    def test_restricted_remote_badge_and_apply_label(self):
        badge = cards._location_badge({"location": "Remote (India)"})
        self.assertEqual(badge["label"], "🏠 Remote · Only for: India")
        self.assertEqual(matcher.apply_label({"company": "", "title": "Senior Backend Engineer, Payments"}),
                         "Apply: Senior Backend Engineer")

    def test_sponsors_none_copy_and_try_london_only_in_the_uk(self):
        saved = (visa._index, visa._prefix)
        visa.set_index(*visa.build_index(ROWS))
        self.addCleanup(lambda: visa.set_index(*saved))
        agent._set_state(S, {"role": "UX designer", "location": "Remote", "country": "",
                             "ranked": [{"id": "1", "title": "UX Designer", "company": "Nobody", "location": "Remote",
                                         "score": 80}]})
        r = self.say(tap("sponsors"))
        self.assertIn("Your 1 UX designer match isn't at a UK visa sponsor.", r["text"])
        self.assertNotIn("Try London", labels(r))
        agent._set_state(S, {"role": "UX designer", "location": "Leeds", "ranked": [
            {"id": str(i), "title": "UX Designer", "company": f"Nobody{i}", "location": "Leeds", "score": 80}
            for i in range(3)]})
        r = self.say(tap("sponsors"))
        self.assertIn("None of your 3 UX designer matches are at a UK visa sponsor.", r["text"])
        self.assertIn("Try London", labels(r))


class SponsorViewTests(unittest.TestCase):
    def setUp(self):
        self._saved = (visa._index, visa._prefix)
        visa.set_index(*visa.build_index(ROWS))
        agent.forget_sender("v4")

    def tearDown(self):
        visa.set_index(*self._saved)
        agent.forget_sender("v4")

    def _ranked(self, companies, scores):
        return [{"id": str(i), "title": f"Data Analyst {i}", "company": c, "location": "London", "score": s,
                 "url": f"https://x/{i}"} for i, (c, s) in enumerate(zip(companies, scores))]

    def test_heading_counts_only_confirmed_sponsors_and_is_said_once(self):
        ranked = self._ranked(["Revolut", "Monzo", "Revolut", "Monzo", "Nobody"], [88, 85, 80, 76, 75])
        agent._set_state("v4", {"role": "data analyst", "location": "London", "ranked": ranked})
        r = agent.route_message(tap("sponsors"), "v4")
        # one per company first, then a company's next job tops the page up to 3 (QA: never a short 'top 2')
        head = "Your top 3 of 4 data analyst jobs: 2 at UK visa sponsors, 2 possibly"
        self.assertEqual(r["title"], "Job Elf · " + head)
        self.assertEqual(card_root(r)["title"], head)
        self.assertTrue(r["narration"].startswith(head))

    def test_possible_only_and_fit_order_and_numbering(self):
        ranked = self._ranked(["Monzo"] * 2, [80, 76])
        agent._set_state("v4", {"role": "data analyst", "location": "London", "ranked": ranked})
        r = agent.route_message(tap("sponsors"), "v4")
        self.assertIn("possibly at visa sponsors", r["title"])
        self.assertNotIn("at UK visa sponsors", r["title"])
        b = [x for x in badges(r) if x["label"].startswith("🛂")]
        self.assertEqual(b[0]["label"], "🛂 Possibly a sponsor: check the ad")
        self.assertEqual(b[0]["variant"], "warning")
        # best fit first (a 'possible' 88% job is never shown after a 'licensed' 73% one); more pages count on
        ranked = self._ranked(["Monzo", "Revolut", "Acmeworks", "Betamax Analytics", "Gammaray Systems"],
                              [88, 86, 80, 78, 73])
        agent._set_state("v4", {"role": "data analyst", "location": "London", "ranked": ranked})
        r = agent.route_message(tap("sponsors"), "v4")
        self.assertLess(r["text"].index("Data Analyst 0"), r["text"].index("Data Analyst 1"))
        m = agent.route_message(tap("more"), "v4")
        self.assertIn("**4. ", m["text"])
        self.assertNotIn("**1. ", m["text"])

    def test_filter_kept_when_the_city_changes(self):
        agent._set_state("v4", {"role": "data analyst", "location": "London", "city": "London", "country": "the UK",
                                "sponsors_only": True, "ranked": self._ranked(["Revolut"], [85])})
        with patch.object(agent, "find_matches", side_effect=lambda req: {
                "path": "quick", "n_jobs": 1, "n_scanned": 1, "role": req["role"], "location": req["location"],
                "requested_location": req["location"], "skills": [], "level": None, "mode": "quick match",
                "latency_ms": 1, "model": None, "n_sources": 1,
                "ranked": [{"id": "m1", "title": "Data Analyst", "company": "Revolut", "location": "Manchester",
                            "score": 85, "url": "https://x/m1"}],
                "matches": []}), \
                patch.object(agent.sources, "search_index", return_value=[{"id": "x"}]), \
                patch.object(agent.sources, "enabled", return_value=True), \
                patch.object(agent, "_auto_extras", return_value=""):
            r = agent.route_message("in Manchester", "v4")
        self.assertTrue(agent._get_state("v4").get("sponsors_only"))
        self.assertIn("🛂 Sponsors UK visas", json.dumps([b["label"] for b in badges(r)], ensure_ascii=False))


class FitAndSeniorityTests(unittest.TestCase):
    def test_badge_colours_match_the_explainer(self):
        self.assertEqual(cards.fit_variant({"score": 84}), "success")
        self.assertEqual(cards.fit_variant({"score": 79}), "info")
        self.assertEqual(cards.fit_variant({"score": 69}), "warning")
        self.assertIn("Top pick = 80%+ fit · ✅ Good fit = 70-79% · 🎯 Long shot = under 70%", matcher.FIT_EXPLAINER)

    def test_skill_copy(self):
        prof = {"role": "Data analyst", "skills": ["SQL", "Python"], "location": "London", "level": None}
        hit = matcher.keyword_score(prof, {"title": "Data Analyst", "description": "SQL daily", "location": "London"})
        self.assertIn("Ad asks for SQL (you have it)", hit["why"])
        self.assertIn("The ad doesn't list Python", hit["why"])
        self.assertNotIn("✗", hit["why"])
        none = matcher.keyword_score(prof, {"title": "Data Analyst", "description": "Teamwork", "location": "London"})
        self.assertLessEqual(none["score"], 74)
        self.assertIn("Title match only: check the skills in the ad", none["why"])

    def test_senior_titles_drop_below_70_for_junior_and_mid(self):
        for level in ("junior", "mid"):
            prof = {"role": "data scientist", "skills": ["Python"], "location": "India", "level": level}
            for title in ("Senior Data Scientist", "Lead Data Scientist", "Staff Data Scientist",
                          "Principal Data Scientist"):
                s = matcher.keyword_score(prof, {"title": title, "description": "Python", "location": "India"})
                self.assertLess(s["score"], 70, (level, title))
        prof = {"role": "customer service", "skills": [], "location": "Birmingham", "level": "entry"}
        officer = matcher.keyword_score(prof, {"title": "Training Officer - Customer Services", "location": "Birmingham"})
        plain = matcher.keyword_score(prof, {"title": "Customer Service Assistant", "location": "Birmingham"})
        self.assertLess(officer["score"], plain["score"])
        self.assertLess(officer["score"], 70)

    def test_senior_tip_counts_right(self):
        one = [{"id": "1", "title": "Senior Graphic Designer", "company": "F", "location": "London", "score": 76}]
        r = agent._page_reply({"role": "graphic designer", "location": "London"}, one, first=True)
        self.assertIn("This is a senior role.", r["narration"])
        self.assertNotIn("Most of these", r["narration"])


class RingsAndSummaryTests(Base):
    def test_change_search_keeps_the_users_city(self):
        agent._set_state(S, {"role": "Marine biologist", "location": "the UK", "city": "Inverness",
                             "country": "the UK", "no_strong": True})
        r = self.say(tap("refine"))
        self.assertIn("Now: **Marine biologist · Inverness (showing all UK) · any level**", r["text"])

    def test_nearby_ring_offers_the_whole_country(self):
        self.ranked[:] = [{"id": "l", "title": "Data Analyst", "company": "A", "location": "Leeds, UK", "score": 85,
                           "url": "https://x/l"},
                          {"id": "b", "title": "Data Analyst", "company": "B", "location": "Bristol, UK", "score": 85,
                           "url": "https://x/b"}]
        r = self.say("Data analyst jobs in Manchester")
        self.assertIn("within 50 miles", r["text"])
        self.assertIn("🔭 All of the UK", labels(r))
        w = self.say(tap("widen"))
        self.assertIn("Bristol", w["text"])
        self.assertEqual(agent._get_state(S)["city"], "Manchester")


class RetryAndBoardTests(Base):
    def test_try_button_only_when_the_related_role_has_good_jobs(self):
        self.ranked[:] = []
        agent._RELATED_CACHE.clear()
        with patch.object(agent.sources, "search_index", return_value=[]):
            r = self.say("Nurse jobs in Leeds")
        self.assertFalse(any(l.startswith("🔁 Try:") for l in labels(r)), labels(r))
        self.assertIn("📍 Change place", labels(r))
        self.assertTrue(any(l.startswith("Search NHS Jobs") for l in labels(r)))

    def test_examples_lead_to_live_searches(self):
        self.assertNotIn("Nurse jobs in Leeds", agent.HELP_TEXT)
        self.assertIn("Data analyst jobs in London", agent.HELP_TEXT)
        self.assertIn("Barista jobs in Leeds", agent.HELP_TEXT)

    def test_board_words_and_links_follow_the_country(self):
        self.assertIn("HSE, school and care jobs", agent._honest_extra("pharmacist", "Dublin"))
        self.assertIn("ie.indeed.com", agent._honest_extra("pharmacist", "Dublin"))
        self.assertNotIn("NHS", agent._honest_extra("pharmacist", "Dublin"))
        self.assertIn("health, school and care jobs", agent._honest_extra("nurse", "Berlin"))
        self.assertIn("de.indeed.com", agent._honest_extra("nurse", "Berlin"))
        self.assertIn("NHS, school and care jobs", agent._honest_extra("nurse", "Leeds"))

    def test_dropped_seniority_is_said(self):
        r = agent._no_live_reply({"role": "pharmacist", "location": "Dublin", "level": "senior"})
        self.assertIn("I searched all pharmacist levels.", r["text"])


class StepAndTypoTests(Base):
    def test_step_label_has_a_topic_and_no_shrinking_total(self):
        r = self.say("nurse")
        self.assertEqual(card_root(r)["title"], "Step 1 · Place")
        r = self.say("Leeds")
        self.assertEqual(card_root(r)["title"], "Step 2 · Experience")
        self.assertNotIn(" of ", card_root(r)["title"])

    def test_cv_city_card_has_no_step_label(self):
        it = {"cv": "x"}
        r = agent._cv_city_question(it, "Thanks. ", "London")
        self.assertEqual(card_root(r)["title"], "Search in London?")

    def test_typo_one_liner_mid_questions_runs_the_search(self):
        self.say("jobs")
        r = self.say("desiner jobs londn")
        self.assertIsNone(agent._get_state(S).get("intake"))
        self.assertIn("I read *desiner* as *designer*", r["text"])
        self.assertEqual(self.requests[-1]["role"].lower(), "designer")

    def test_typo_at_the_job_question_is_fixed_and_said(self):
        for a in ("hi", "United Kingdom", "London"):
            self.say(a)
        r = self.say("desiner")
        self.assertIn("Noted: **designer** (from desiner).", r["text"])
        self.assertIn("Graphic designer", self.card(r))  # a wide word: the closest jobs are offered first
        self.say(tap("intake", "designer", step="role"))  # 'Any designer job'
        self.assertEqual(agent._get_state(S)["intake"]["role"], "designer")


class Top10MatchesMoreTests(Base):
    def test_top10_is_what_more_pages_through(self):
        self.ranked[:] = make_jobs(3, company_fn=lambda i: "Lovable" if i else "Blank Street")
        first = self.say("Data analyst jobs in London")
        more = self.say(tap("more"))
        top = self.say(tap("top10"))
        self.assertIn("All 3 good matches", top["title"])
        self.assertNotIn("pad", top["text"])
        # only 2 companies: the first page is topped up with Lovable's 2nd job (never a short 'top 2'), so 'more'
        # has nothing left, and Top 10 shows the same 3
        self.assertIn("Data Analyst 2", first["text"])
        self.assertIn("every good match", more["text"])
        self.assertIn("Data Analyst 2", top["text"])


class ShortLocationTests(unittest.TestCase):
    def test_keeps_the_part_that_matches_the_search(self):
        loc = "Austin, TX; Boston, MA; Chicago, IL; Denver, CO; New York City, NY; Seattle, WA"
        self.assertIn("New York", matcher.short_location(loc, prefer="New York"))
        remote = "Toronto; San Francisco; Canada; United States; Remote"
        self.assertIn("Remote", matcher.short_location(remote, prefer="Remote US"))
        uk = "Burton-on-Trent, Staffordshire, United Kingdom; Leeds, United Kingdom; Glasgow, Scotland"
        self.assertIn("United Kingdom", matcher.short_location(uk, prefer="the UK"))
        self.assertEqual(matcher.short_location("Zilch UK, Zilch UK"), "Zilch UK")


if __name__ == "__main__":
    unittest.main()
