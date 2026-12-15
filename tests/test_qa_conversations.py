"""QA conversation-path tests for Job Elf. Offline: network is mocked."""
import json
import unittest
from unittest.mock import patch

import agent

S = "qa-user"


def tap(action, value=None, **extra):
    d = {"action": action}
    if value is not None:
        d["value"] = value
    d.update(extra)
    return json.dumps(d, separators=(",", ":"))


def make_jobs(n, company_fn=None, score=85):
    return [{"id": f"j{i}", "title": f"Data Analyst {i}", "company": (company_fn(i) if company_fn else f"Co{i}"),
             "location": "London", "score": score, "fit": score, "url": f"https://x/{i}", "skills": ["SQL"],
             "missing": []} for i in range(n)]


def fake_result(ranked, request=None):
    request = request or {}
    return {"path": "quick", "n_jobs": len(ranked), "n_scanned": len(ranked), "matches": ranked[:3],
            "ranked": ranked, "role": request.get("role") or "data analyst",
            "location": request.get("location") or "London",
            "requested_location": request.get("location"), "skills": request.get("skills") or [],
            "level": request.get("level"), "mode": "quick match", "latency_ms": 1, "model": None,
            "n_sources": 1}


class Base(unittest.TestCase):
    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        self.ranked = make_jobs(12)
        self.requests = []

        def fm(request):
            self.requests.append(request)
            return fake_result(self.ranked, request)

        patches = [patch.object(agent, "find_matches", side_effect=fm),
                   patch.object(agent.sources, "search_index", return_value=[{"id": "x"}]),
                   patch.object(agent.sources, "enabled", return_value=True),
                   patch.object(agent, "_auto_extras", return_value="")]
        self.mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.search_index = self.mocks[1]

    def say(self, text, sender=S):
        return agent.route_message(text, sender)

    def step(self, sender=S):
        return agent._intake_next(agent._get_state(sender).get("intake") or {})

    def card(self, r):
        return (r.get("metadata") or {}).get("card_payload", "")


class GuidedOrderTests(Base):
    def test_greetings_start_with_region(self):
        for g in ("hi", "Hello!", "hey", "good morning", "start"):
            agent._SENDER_STATE.clear()
            r = self.say(g)
            self.assertIn("Other country", self.card(r), g)
            self.assertEqual(self.step(), "country", g)

    def test_off_topic_starts_with_region(self):
        for t in ("tell me a joke", "what's the weather", "asdfgh"):
            agent._SENDER_STATE.clear()
            self.say(t)
            self.assertEqual(self.step(), "country", t)

    def test_steps_asked_in_order(self):
        seen = [self.step() if self.say("hi") else None]
        for ans, expect in [(tap("intake", "Europe"), "country"), (tap("intake", "United Kingdom"), "city"),
                            (tap("intake", "London"), "role"), (tap("intake", "Data & AI"), "role"),
                            (tap("intake", "Data analyst"), "level"), (tap("intake", "2-4 years"), "cv")]:
            self.say(ans)
            seen.append(self.step())
            self.assertEqual(seen[-1], expect)

    def test_sector_buttons_show_sector_roles(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "London", "Data & AI"):
            r = self.say(tap("intake", a))
        self.assertIn("Data scientist", self.card(r))

    def test_cv_step_offers_skip_button(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "London", "Data & AI", "Data analyst", "5+ years"):
            r = self.say(tap("intake", a))
        self.assertIn("Show my jobs", self.card(r))
        self.assertIn("Last step (optional)", self.card(r))

    def test_full_button_flow_runs_search_in_chosen_city(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "London", "Data & AI", "Data analyst", "2-4 years"):
            self.say(tap("intake", a))
        r = self.say(tap("intake", "Skip, show my jobs"))
        self.assertEqual(self.requests[-1]["location"], "London")
        self.assertIn("Data Analyst", r["text"])
        self.assertNotIn("intake", agent._get_state(S))

    def test_any_city_falls_back_to_country(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "Any city", "Data & AI", "Data analyst", "0-1 years", "skip"):
            self.say(tap("intake", a))
        self.assertEqual(self.requests[-1]["location"], "United Kingdom")


class TypedAnswerTests(Base):
    def test_typed_city_at_region_step_skips_to_industry_or_country(self):
        self.say("hi")
        self.say("Toronto")
        self.assertEqual(self.step(), "role")  # region + country answered, city known

    def test_typed_country_at_region_step_asks_city(self):
        self.say("hi")
        self.say("Germany")
        self.assertEqual(self.step(), "city")

    def test_typed_title_at_industry_step_skips_role(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "London"):
            self.say(a)
        self.say("UX designer")
        self.assertEqual(self.step(), "level")

    def test_typed_city_at_country_step(self):
        self.say("hi")
        self.say("Europe")
        self.say("Paris")  # a city typed at the country step fills city + country and skips the city question
        self.assertEqual(self.step(), "role")
        it = agent._get_state(S)["intake"]
        self.assertEqual((it["city"], it["country"]), ("Paris", "France"))

    def test_typed_years_number_maps_level(self):
        self.say("hi")
        for a in ("Europe", "UK", "London", "Data & AI", "Data analyst"):
            self.say(a)
        self.say("7 years")
        self.assertEqual(agent._get_state(S)["intake"]["level"], "senior")

    def test_remote_anywhere_button_skips_city(self):
        self.say("hi")
        self.say(tap("intake", "Remote / anywhere"))
        self.assertEqual(self.step(), "role")

    def test_emoji_prefixed_country_value(self):
        self.say("hi")
        self.say(tap("intake", "Europe"))
        self.say(tap("intake", "🇬🇧 United Kingdom"))
        it = agent._get_state(S)["intake"]
        self.assertEqual(it["country"], "United Kingdom")
        self.assertEqual(self.step(), "city")

    def test_emoji_prefixed_region_value(self):
        self.say("hi")
        self.say(tap("intake", "🌍 Europe"))
        self.assertEqual(agent._get_state(S)["intake"]["continent"].lower(), "europe")
        self.assertEqual(self.step(), "country")

    def test_emoji_prefixed_sector_value(self):
        self.say("hi")
        for a in ("Europe", "United Kingdom", "London"):
            self.say(a)
        self.say(tap("intake", "📊 Data & AI"))
        self.assertEqual(agent._get_state(S)["intake"]["sector"], "Data & AI")

    def test_emoji_prefixed_level_value(self):
        self.say("hi")
        for a in ("Europe", "UK", "London", "Data & AI", "Data analyst"):
            self.say(a)
        self.say(tap("intake", "🌳 5+ years"))
        self.assertEqual(self.step(), "cv")

    def test_emoji_prefixed_skip_button(self):
        self.say("hi")
        for a in ("Europe", "UK", "London", "Data & AI", "Data analyst", "5+ years"):
            self.say(a)
        self.say(tap("intake", "🚀 Skip, show my jobs"))
        self.assertTrue(self.requests)

    def test_emoji_prefixed_any_city(self):
        self.say("hi")
        for a in ("Europe", "UK"):
            self.say(a)
        self.say(tap("intake", "📍 Any city"))
        self.assertEqual(agent._get_state(S)["intake"]["city"], "")

    def test_unknown_country_narnia_does_not_crash_and_continues(self):
        self.say("hi")
        self.say("Europe")
        r = self.say("Narnia")  # unknown place: re-ask instead of searching "Narnia" (the "Hey" bug)
        self.assertIn("don't know **Narnia** as a place", r["text"])
        self.assertNotIn("country", agent._get_state(S)["intake"])

    def test_narnia_with_no_live_jobs_says_so_and_never_jumps_abroad(self):
        self.search_index.return_value = []
        self.say("hi")
        r = self.say("Narnia")
        self.assertIn("Narnia", r["text"])
        self.assertIn("don't know", r["text"])
        self.assertFalse(self.requests)

    def test_empty_string_input_does_not_crash(self):
        r = self.say("")
        self.assertIn("title", r)

    def test_empty_string_mid_intake_reasks_not_crash(self):
        self.say("hi")
        r = self.say("")
        self.assertIn("title", r)

    def test_whitespace_only_input(self):
        self.assertIn("title", self.say("   \n "))

    def test_empty_intake_value_button(self):
        self.say("hi")
        r = self.say(tap("intake", ""))
        self.assertIn("title", r)

    def test_none_input(self):
        self.assertIn("title", agent.route_message(None, S))


class EdgeBugProbeTests(Base):
    def _to_level(self):
        self.say("hi")
        for a in ("Europe", "UK", "London", "Data & AI", "Data analyst"):
            self.say(a)

    def test_empty_button_value_at_region_step_reasks_region(self):
        self.say("hi")
        self.say(tap("intake", ""))
        self.assertEqual(self.step(), "country")

    def test_emoji_prefixed_operations_and_hr_sector(self):
        self.say("hi")
        for a in ("Europe", "UK", "London"):
            self.say(a)
        self.say(tap("intake", "\U0001F5C2\ufe0f Operations & HR"))
        self.assertEqual(agent._get_state(S)["intake"]["sector"], "Operations & HR")

    def test_spelled_out_years_set_a_level(self):
        self._to_level()
        self.say("two years")
        self.assertEqual(agent._get_state(S)["intake"]["level"], "mid")

    def test_unparseable_years_do_not_reask_forever(self):
        self._to_level()
        self.say("lots")
        self.assertEqual(self.step(), "cv")

    def test_location_phrase_at_sector_step_is_not_stored_as_role(self):
        self.say("hi")
        for a in ("Europe", "UK", "London"):
            self.say(a)
        self.say("jobs in Paris")
        self.assertNotEqual(agent._get_state(S)["intake"].get("role"), "jobs in Paris")

    def test_skip_at_role_step_does_not_search_without_role(self):
        self.say("hi")
        for a in ("skip", "skip", "skip"):
            self.say(a)
        self.assertFalse(self.requests)

    def test_remote_choice_searches_without_a_location_not_a_city(self):
        self.say("hi")
        for a in ("Remote / anywhere", "Data & AI", "Data analyst", "5+ years", "skip"):
            self.say(a)
        self.assertIsNone(self.requests[-1]["location"])

    def test_typed_unlisted_city_at_region_step_is_not_treated_as_country_then_city_question(self):
        self.say("hi")
        self.say("Leeds")
        self.assertEqual(self.step(), "role")

    def test_typed_country_with_known_cities_at_region_step_asks_city(self):
        self.say("hi")
        self.say("United Kingdom")
        self.assertEqual(self.step(), "city")


class CancelAndInterruptTests(Base):
    def test_cancel_exits_intake(self):
        self.say("hi")
        r = self.say("cancel")
        self.assertNotIn("intake", agent._get_state(S))
        self.assertIn("cancel", r["text"].lower())

    def test_cancel_variants(self):
        for c in ("Cancel", "stop", "start over", "reset", "cancel!"):
            self.say("hi")
            self.say(c)
            self.assertNotIn("intake", agent._get_state(S), c)

    def test_cancel_without_intake_does_not_crash(self):
        self.assertIn("title", self.say("cancel"))

    def test_top10_mid_intake_without_search_asks_for_search(self):
        self.say("hi")
        r = self.say("top 10")
        self.assertIn("last search", r["text"])
        self.assertNotIn("HELP", r["text"])

    def test_top10_mid_intake_with_prior_search_lists_jobs(self):
        self.say("Data analyst jobs in London, SQL")
        self.say("hi")
        r = self.say("top 10")
        self.assertIn("Data Analyst 0", r["text"])

    def test_top10_button_mid_intake_then_new_answer_restarts_cleanly(self):
        self.say("hi")
        self.say(tap("top10"))
        self.say("Europe")
        self.assertEqual(self.step(), "country")

    def test_more_mid_intake_exits_intake(self):
        self.say("hi")
        self.say("United Kingdom")
        r = self.say("more")
        self.assertIn("last search", r["text"])  # nothing to show more of: a fresh first question, no help wall
        self.assertFalse(agent._get_state(S)["intake"].get("country"))

    def test_events_mid_intake_asks_for_the_job_first(self):
        self.say("hi")
        r = self.say("events")
        self.assertIn("Tell me the job first", r["text"])
        self.assertNotIn("tech", r["title"].lower())  # never assumes the user works in tech

    def test_oneliner_mid_intake_searches(self):
        self.say("hi")
        self.say("Data analyst jobs in London, SQL")
        self.assertTrue(self.requests)
        self.assertNotIn("intake", agent._get_state(S))

    def test_delete_mid_intake_asks_confirmation(self):
        self.say("hi")
        r = self.say("delete my data")
        self.assertIn("yes", r["text"].lower())


class OneLinerTests(Base):
    def test_role_and_city_skips_all_questions(self):
        r = self.say("Data analyst jobs in London, SQL")
        self.assertEqual(self.requests[-1]["location"], "London")
        self.assertNotIn("intake", agent._get_state(S))
        self.assertIn("Data Analyst", r["text"])

    def test_role_only_asks_where_not_role(self):
        self.say("data analyst jobs")
        self.assertEqual(self.step(), "country")
        self.assertEqual(agent._get_state(S)["intake"]["role"].lower(), "data analyst")

    def test_role_only_flow_never_asks_role_or_sector(self):
        self.say("data analyst jobs")
        asked = []
        for a in ("Europe", "United Kingdom", "London"):
            self.say(a)
            asked.append(self.step())
        self.assertNotIn("role", asked)
        self.assertNotIn("sector", asked)

    def test_role_only_flow_completes(self):
        self.say("data analyst jobs")
        for a in ("Europe", "United Kingdom", "London", "2-4 years", "skip"):
            self.say(a)
        self.assertEqual(self.requests[-1]["location"], "London")


class ResultsTests(Base):
    def setUp(self):
        super().setUp()
        self.ranked = make_jobs(12)

    def test_first_reply_is_top_3_and_button_counts_the_rest(self):
        # the product promise: your top 3 first; the rest is one tap away with a live count
        r = self.say("Data analyst jobs in London")
        self.assertIn("top 3", r["text"])
        self.assertIn("Data Analyst 2", r["text"])
        self.assertNotIn("Data Analyst 3", r["text"])
        self.assertIn("See 3 more good matches", r["metadata"]["card_payload"])
        import json as _json
        root = _json.loads(r["metadata"]["card_payload"])["root"]
        self.assertNotIn("70%+", root["title"])  # never in titles; only the Top 20 button names the cut-off
        self.assertEqual(r["metadata"]["card_payload"].count("70%+"), 1)
        self.assertIn("All 12 good matches", self.say("top 10")["text"])  # typed 'top 10' still works (Top 20 list)

    def test_below_70_excluded_when_enough_good(self):
        self.ranked[:] = make_jobs(5) + make_jobs(5, score=40)
        for j in self.ranked[5:]:
            j["id"] = "low" + j["id"]
            j["title"] = "Weak " + j["title"]
        r = self.say("Data analyst jobs in London")
        self.assertNotIn("Weak", r["text"])

    def test_fewer_than_three_good_shows_only_the_good_ones(self):
        # QA: the top list is 70%+ fit; 1-2 strong matches are shown alone, never padded with 40% jobs
        self.ranked[:] = make_jobs(2) + make_jobs(5, score=40)
        for j in self.ranked[2:]:
            j["id"] = "low" + j["id"]
            j["title"] = "Weak " + j["title"]
        r = self.say("Data analyst jobs in London")
        self.assertEqual(len(agent._get_state(S)["seen"]), 2)
        self.assertNotIn("Weak", r["text"])
        self.assertIn("top 2", r["text"])
        self.assertNotIn("See ", r["metadata"]["card_payload"].split("Apply at")[-1].split("Change search")[0]
                         if False else "")  # no 'more' button when nothing else is good
        self.assertNotIn('"action":"more"', r["metadata"]["card_payload"])

    def test_none_good_says_so_and_shows_no_weak_jobs(self):
        # QA: results promise 70%+ fit, so sub-70% jobs are never listed; say so honestly instead
        self.ranked[:] = make_jobs(5, score=40)
        r = self.say("Data analyst jobs in London")
        st = agent._get_state(S)
        self.assertFalse(st.get("ranked"))
        self.assertEqual(st["role"], "Data analyst")
        self.assertIn("reach 70% fit", r["text"])
        self.assertNotIn("40% fit", r["text"])
        self.assertIn("Remote only", r["metadata"]["card_payload"])  # buttons still under the reply
        for tap in ("more", "top10", "sponsors"):  # every button agrees: nothing at 70%+, no "seen all 1"
            t = self.say(json.dumps({"action": tap}))
            self.assertIn("reach 70% fit", t["text"], tap)
            self.assertNotIn("seen all", t["text"])

    def test_one_per_company_per_page_max_two_overall(self):
        # QA round 3: one job per company on a page; a company's 2nd job waits for 'more', a 3rd never shows.
        # Design round 4: Top 10 is that same page order, so it holds the 2nd Acme job too (never a 3rd).
        self.ranked[:] = make_jobs(10, company_fn=lambda i: "Acme" if i < 6 else f"Co{i}")
        order = agent._paged_order(self.ranked)
        first_page = order[:agent.FIRST_PAGE]
        self.assertEqual(sum(1 for j in first_page if j["company"] == "Acme"), 1)
        self.assertEqual(sum(1 for j in order if j["company"] == "Acme"), 2)
        self.assertEqual(agent._pick_top10(self.ranked), order[:20])
        later = agent._second_roles(self.ranked, first_page)
        self.assertEqual(sum(1 for j in later if j["company"] == "Acme"), 1)

    def test_pick_top10_caps_at_twenty(self):  # Top 20 (was Top 10)
        self.assertEqual(len(agent._pick_top10(make_jobs(30))), 20)

    def test_results_are_not_buried_under_extras(self):
        # people and events links are no longer appended under every result (buttons and typed words cover them)
        with patch.object(agent, "_auto_extras", return_value="\n\n### 👥 10 people to contact\nx"):
            r = self.say("Data analyst jobs in London")
        self.assertNotIn("people to contact", r["text"])

    def test_auto_extras_survive_extras_failure(self):
        with patch("extras.recruiters_reply", side_effect=RuntimeError("boom")), \
             patch("extras.events_reply", side_effect=RuntimeError("boom")):
            self.assertEqual(agent._auto_extras({"role": "x", "location": "London", "ranked": []}), "")

    def test_localize_city_then_country(self):
        self.search_index.side_effect = lambda role, place, near=None: [] if place == "Leeds" else [1]
        role, loc, note = agent._localize("data analyst", "Leeds", "United Kingdom")
        self.assertEqual(loc, "United Kingdom")
        self.assertIn("Leeds", note)

    def test_localize_broadens_role_within_city_only(self):
        calls = []

        def si(role, place, near=None):
            calls.append((role, place))
            return [1] if role in ("data analyst", "analyst") else []
        self.search_index.side_effect = si
        role, loc, _ = agent._localize("junior data analyst", "London", "United Kingdom")
        # drops the qualifier, never the bare generic head noun "analyst" (QA: finance -> Data Analyst jobs)
        self.assertEqual((role, loc), ("data analyst", "London"))
        self.assertNotIn(("analyst", "London"), calls)
        self.assertTrue(all(p in ("London", "United Kingdom") for _, p in calls))

    def test_localize_returns_none_when_nothing_local(self):
        self.search_index.return_value = []
        self.assertIsNone(agent._localize("nurse", "Leeds", "United Kingdom"))

    def test_no_live_results_reply_is_graceful(self):
        with patch.object(agent, "find_matches", return_value={**fake_result([]), "error": "no_results", "matches": []}):
            r = self.say("Data analyst jobs in London")
        self.assertIn("No live matches", r["title"])


class CommandTests(Base):
    def setUp(self):
        super().setUp()
        self.say("Data analyst jobs in London, SQL")

    def test_top10_command(self):  # Top 20 now: 12 good matches, so all 12, said plainly
        self.assertIn("All 12 good matches", self.say("top 10")["title"])
        self.assertIn("All 12 good matches", self.say("top 20")["title"])

    def test_top10_button(self):
        self.assertIn("All 12 good matches", self.say(tap("top10"))["title"])

    def test_more_returns_next_batch(self):
        r = self.say("more")
        self.assertIn("More", r["title"])

    def test_more_button(self):
        self.assertIn("More", self.say(tap("more"))["title"])

    def test_more_exhausts_gracefully(self):
        for _ in range(10):
            r = self.say("more")
        self.assertIn("every live match", r["title"])

    def test_remote_only_keeps_role(self):
        self.say("remote only")
        self.assertEqual(self.requests[-1]["location"], "Remote UK")

    def test_remote_button(self):
        self.say(tap("remote"))
        self.assertEqual(self.requests[-1]["location"], "Remote UK")

    def test_visa_sponsors_command_without_register_is_graceful(self):
        with patch.object(agent.visa, "is_loaded", return_value=False):
            self.assertIn("Sponsor register", self.say("visa sponsors")["title"])

    def test_visa_sponsors_button(self):
        with patch.object(agent.visa, "is_loaded", return_value=False):
            self.assertIn("Sponsor register", self.say(tap("sponsors"))["title"])

    def test_events_command(self):
        self.assertIn("title", self.say("events"))

    def test_recruiters_command(self):
        self.assertIn("title", self.say("recruiters"))

    def test_events_button(self):
        self.assertIn("title", self.say(tap("events")))

    def test_recruiters_button(self):
        self.assertIn("title", self.say(tap("recruiters")))

    def test_delete_requires_confirmation_then_wipes(self):
        r = self.say("delete my data")
        self.assertIn("yes", r["text"].lower())
        self.assertTrue(agent._get_state(S))
        self.say("yes")
        self.assertEqual(agent._get_state(S), {})

    def test_delete_anything_else_cancels(self):
        self.say("delete my data")
        self.say("no")
        self.assertTrue(agent._get_state(S).get("ranked"))
        self.assertFalse(agent._get_state(S).get("pending_delete"))

    def test_yes_without_pending_delete_does_not_wipe(self):
        self.say("yes")
        self.assertTrue(agent._get_state(S).get("ranked"))

    def test_after_delete_more_asks_for_new_search(self):
        self.say("delete my data")
        self.say("yes")
        self.assertIn("last search", self.say("more")["text"])

    def test_pasted_cv_after_search_reranks(self):
        n = len(self.requests)
        cv = ("I'm a data analyst with 3 years in SQL, Python, Tableau, Excel and dashboarding "
              "at a retail firm, building KPI reports for stakeholders.")
        self.say(cv)
        self.assertEqual(len(self.requests), n + 1)
        self.assertIn("sql", [s.lower() for s in self.requests[-1]["skills"]])

    def test_cv_label_prefix_is_cv(self):
        n = len(self.requests)
        self.say("CV: " + "Python SQL analyst. " * 5)
        self.assertEqual(len(self.requests), n + 1)

    def test_very_long_cv_does_not_crash_and_is_truncated(self):
        cv = "CV: " + ("Data analyst with SQL, Python and Tableau experience. " * 2000)
        self.say(cv)
        self.assertLessEqual(len(agent._get_state(S).get("cv", "")), agent._CV_MAX_CHARS)

    def test_very_long_cv_in_intake_cv_step(self):
        self.say("hi")
        for a in ("Europe", "UK", "London", "Data & AI", "Data analyst", "2-4 years"):
            self.say(a)
        self.say("Experienced analyst. SQL Python Tableau. " * 3000)
        self.assertLessEqual(len(agent._get_state(S).get("cv", "")), agent._CV_MAX_CHARS)
        self.assertTrue(self.requests)

    def test_long_cv_with_no_prior_search_asks_role_and_city(self):
        # CV first: it is saved and the guided questions start (where -> ... -> role), never asking for the CV again
        agent._SENDER_STATE.clear()
        r = self.say("CV: " + "SQL Python Tableau analyst. " * 100)
        self.assertIn("saved your CV", r["text"])
        self.assertEqual(self.step(), "country")
        self.assertTrue(agent._get_state(S).get("cv"))

    def test_cv_with_no_search_then_hi_keeps_working(self):
        agent._SENDER_STATE.clear()
        self.say("CV: " + "SQL Python Tableau analyst. " * 30)
        self.say("hi")
        self.assertEqual(self.step(), "country")

    def test_linkedin_link_only(self):
        r = self.say("https://www.linkedin.com/in/someone")
        self.assertIn("LinkedIn", r["title"])


class NoStateTests(Base):
    def test_more_without_state(self):
        self.assertIn("last search", self.say("more")["text"])

    def test_top10_without_state(self):
        self.assertIn("last search", self.say("top 10")["text"])

    def test_top10_button_without_state(self):
        self.assertIn("last search", self.say(tap("top10"))["text"])

    def test_more_button_without_state(self):
        self.assertIn("last search", self.say(tap("more"))["text"])

    def test_sponsors_without_state(self):
        r = self.say("visa sponsors")  # no search yet: start the questions with the sponsor filter on
        self.assertIn("sponsor UK visas", r["text"])
        self.assertTrue(agent._get_state(S)["intake"].get("sponsors"))

    def test_remote_without_state_asks_role(self):
        r = self.say("remote only")
        self.assertIn("title", r)
        self.assertFalse(self.requests)

    def test_remote_button_without_state(self):
        self.say(tap("remote"))
        self.assertFalse(self.requests)

    def test_events_without_state(self):
        self.assertIn("title", self.say("events"))

    def test_recruiters_without_state(self):
        self.assertIn("title", self.say("recruiters"))

    def test_intake_button_without_prior_state_starts_gracefully(self):
        r = self.say(tap("intake", "Europe"))
        self.assertIn("title", r)
        self.assertEqual(self.step(), "country")

    def test_intake_city_button_without_prior_state_does_not_search_garbage(self):
        self.say(tap("intake", "London"))
        self.assertFalse(self.requests)

    def test_intake_skip_button_without_state_does_not_search(self):
        self.say(tap("intake", "Skip, show my jobs"))
        self.assertFalse(self.requests)

    def test_unknown_action_returns_help(self):
        self.assertIn("title", self.say(tap("bogus")))

    def test_malformed_json_text(self):
        self.assertIn("title", self.say('{"action":'))

    def test_json_non_dict(self):
        self.assertIn("title", self.say("[1,2,3]"))

    def test_action_with_non_string_value(self):
        self.assertIn("title", self.say('{"action":"intake","value":123}'))

    def test_action_null(self):
        self.assertIn("title", self.say('{"action":null}'))

    def test_cancel_button_style_payload(self):
        self.say("hi")
        self.say(tap("start"))
        self.assertIn("title", self.say(tap("refine")))


class IsolationTests(Base):
    def test_two_senders_have_independent_intake(self):
        self.say("hi", "a")
        self.say("hi", "b")
        self.say("Europe", "a")
        self.assertEqual(self.step("a"), "country")
        self.assertEqual(self.step("b"), "country")

    def test_empty_sender_does_not_crash(self):
        self.assertIn("title", agent.route_message("hi", ""))

    def test_hi_twice_restarts_or_continues_without_crash(self):
        self.say("hi")
        self.say("Europe")
        r = self.say("hi")
        self.assertIn("title", r)

    def test_restart_after_completed_search(self):
        self.say("Data analyst jobs in London")
        self.say("hi")
        self.assertEqual(self.step(), "country")

    def test_state_expires_after_ttl(self):
        self.say("Data analyst jobs in London")
        with patch.object(agent.time, "monotonic", return_value=agent.time.monotonic() + 99999):
            self.assertIn("last search", self.say("more")["text"])

    def test_intake_state_machine_never_loops_forever(self):
        self.say("hi")
        for _ in range(12):
            self.say("skip")
        self.assertTrue(self.requests or self.step() is not None)


if __name__ == "__main__":
    unittest.main()



class HeyBugTests(Base):
    def test_greeting_mid_flow_restarts_instead_of_becoming_a_place(self):
        self.say("hi")
        r = self.say("Hey")
        self.assertIn("where", r["text"])
        self.assertNotIn("country", agent._get_state(S)["intake"])
