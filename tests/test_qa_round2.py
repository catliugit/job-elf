"""Regressions from the 8-persona QA round (designers, data, healthcare, visa, remote entry, CV/paging,
adversarial). Offline: find_matches / search_index are mocked like the other conversation tests."""
import unittest
from unittest.mock import patch

import agent
import extras
import matcher
import sources
import visa
from tests.test_qa_conversations import Base, S, fake_result, make_jobs, tap


def job(i, title, company=None, location="London", desc="", created="", score=None):
    j = {"id": f"r{i}", "title": title, "company": company or f"Co{i}", "location": location,
         "description": desc, "created": created, "url": f"https://x/{i}"}
    if score is not None:
        j["score"] = j["fit"] = score
    return j


class RoleMatchTests(unittest.TestCase):
    def test_role_words_must_sit_together_with_the_head_noun(self):
        bad = [("Product designer", "Accounting Product Specialist (CPA); engineers, designers, marketers"),
               ("Product designer", "Director, Product Management - Design Systems"),
               ("Analytics engineer", "Software Engineer II – Platform Observability & Analytics"),
               ("Marketing assistant", "Executive Assistant, Marketing")]
        for role, title in bad:
            self.assertFalse(sources.role_matches(role, title), title)
            self.assertLess(matcher._role_hit(role, title), 0.99, title)
        good = [("Product designer", "Senior / Staff Product Designer"), ("Product designer", "Product Design, Lead"),
                ("Analytics engineer", "Analytics Engineer"), ("Software engineer", "Full-Stack Software Engineer")]
        for role, title in good:
            self.assertTrue(sources.role_matches(role, title), title)
            self.assertEqual(matcher._role_hit(role, title), 1.0, title)

    def test_ux_ui_and_finance_synonyms(self):
        self.assertTrue(sources.role_matches("UX researcher", "Mid Lever User Researcher - 12 week contract"))
        self.assertTrue(sources.role_matches("User experience designer", "UX Content Designer"))
        self.assertTrue(sources.role_matches("Financial analyst", "Commercial Finance Analyst"))
        self.assertEqual(matcher._role_hit("Financial analyst", "Commercial Finance Analyst"), 1.0)
        self.assertFalse(sources.role_matches("BI analyst", "Business Systems Analyst - Workday"))
        self.assertTrue(sources.role_matches("BI analyst", "Business Intelligence Analyst"))


class ScoringTests(unittest.TestCase):
    def test_title_alone_sits_in_the_70s(self):
        s = matcher.keyword_score({"role": "graphic designer", "skills": [], "location": "London"},
                                  job(1, "Graphic Designer"))["score"]
        self.assertTrue(70 <= s < 80, s)

    def test_a_job_using_your_skills_outranks_one_using_none(self):
        prof = {"role": "data analyst", "skills": ["SQL", "Python"], "location": "London"}
        uses = matcher.keyword_score(prof, job(1, "Senior Data Analyst", desc="SQL daily"))["score"]
        none = matcher.keyword_score(prof, job(2, "Data Analyst", desc="Stakeholders"))["score"]
        self.assertGreater(uses, none)
        self.assertLess(none, 80)
        cv = {**prof, "skills": ["SQL", "Python", "Excel", "Tableau", "Power BI", "BigQuery", "dbt", "Git"]}
        self.assertGreater(matcher.keyword_score(cv, job(1, "Data Analyst", desc="SQL"))["score"],
                           matcher.keyword_score(cv, job(2, "Data Analyst", desc="x"))["score"])

    def test_mid_level_is_not_shown_exec_roles_and_senior_scores_lower(self):
        self.assertFalse(matcher.level_ok("mid", "Director of Product Design"))
        self.assertFalse(matcher.level_ok("mid", "Product Designer, Enterprise (Staff/Principal-level)"))
        # design round 4: a 2-4 years user never sees a Senior title as a 70%+ 'good match' (it waits behind
        # 'Show weaker matches'), the same rule as Lead/Staff/Principal
        self.assertFalse(matcher.level_ok("mid", "Senior Product Designer"))
        prof = {"role": "graphic designer", "skills": [], "location": "London", "level": "mid"}
        self.assertLess(matcher.keyword_score(prof, job(1, "Senior Graphic Designer"))["score"],
                        matcher.keyword_score(prof, job(2, "Graphic Designer"))["score"])
        self.assertLess(matcher.keyword_score(prof, job(3, "Lead Product Designer"))["score"], 70)

    def test_junior_hard_filter(self):
        self.assertFalse(matcher.level_ok("junior", "Senior Data Analyst (Fraud & Financial Crime)"))
        self.assertFalse(matcher.level_ok("entry", "Customer Success Architect"))
        self.assertTrue(matcher.level_ok("junior", "Staff Nurse"))
        self.assertTrue(matcher.level_ok("junior", "Junior Product Manager", "product manager"))


class LlmGuardTests(unittest.TestCase):
    def test_llm_cannot_rank_a_no_skill_job_over_one_using_your_skills(self):
        import json as _json
        jobs = [job(1, "Data Analyst", "Motorway", desc="Stakeholder reporting"),
                job(2, "Senior Data Analyst (Fraud)", "Zopa", desc="SQL every day")]
        reply = _json.dumps([{"id": "r1", "score": 88, "why": "Great fit"}, {"id": "r2", "score": 70, "why": "ok"}])
        cfg = {"provider": "nebius-token-factory", "api_key": "k", "base_url": "http://x", "model_id": "m"}
        with patch.object(sources, "enabled", return_value=False), \
             patch.object(matcher, "adzuna_search", return_value=jobs), \
             patch.object(matcher, "resolve_llm_config", return_value=cfg), \
             patch.object(matcher, "complete_sync", return_value={"text": reply, "model": "m", "provider": "nebius"}):
            result = matcher.find_matches({"role": "data analyst", "location": "London", "skills": ["SQL", "Python"],
                                           "level": None, "years": None})
        by_id = {j["id"]: j["score"] for j in result["ranked"]}
        self.assertGreater(by_id["r2"], by_id["r1"])
        self.assertLessEqual(by_id["r1"], 79)


class ParseTests(unittest.TestCase):
    def test_in_the_uk(self):
        for t in ("UX researcher jobs in the UK", "UX designer jobs in the United Kingdom"):
            self.assertEqual(matcher.parse_request(t)["location"], "the UK", t)

    def test_remote_with_a_named_country(self):
        self.assertEqual(matcher.parse_request("customer success remote USA")["location"], "Remote US")
        r = matcher.parse_request("Customer success jobs, remote in the US")
        self.assertEqual((r["location"], r["skills"]), ("Remote US", []))
        self.assertEqual(matcher.parse_request("Remote marketing jobs in Canada")["location"], "Remote Canada")
        self.assertEqual(matcher.parse_request("Data analyst jobs, remote")["location"], "Remote UK")

    def test_entry_level_and_filler(self):
        r = matcher.parse_request("Entry level customer success jobs remote UK")
        self.assertEqual((r["role"], r["level"]), ("customer success", "entry"))
        self.assertEqual(matcher.parse_request("entry level sales assistant in Manchester")["role"], "sales assistant")
        self.assertEqual(matcher.parse_request("actually customer success")["role"], "customer success")

    def test_sentence_fragments_are_not_skills(self):
        skills = matcher._split_skills("SaaS dashboards. Skills: Figma, Sketch", None)
        self.assertNotIn("SaaS dashboards. Skills: Figma", skills)
        self.assertIn("Figma", skills)


class LocalizeTests(unittest.TestCase):
    def test_weak_exact_hit_falls_through_to_same_family(self):
        pool = {"graphic designer": [job(1, "Senior Graphic Designer")],
                "brand designer": [job(2, "Junior Brand Designer, UK")]}
        with patch.object(sources, "search_index", side_effect=lambda r, p, limit=None, near=None: pool.get(r.lower(), [])):
            role, place, note = agent._localize("graphic designer", "London", "the UK",
                                                profile={"role": "graphic designer", "level": "junior", "skills": []})
        self.assertEqual((role, place), ("brand designer", "London"))
        self.assertIn("No strong graphic designer jobs in London", note)

    def test_bi_analyst_skips_off_role_hits(self):
        pool = {"business intelligence analyst": [job(1, "Business Systems Analyst - Workday")],
                "data analyst": [job(2, "Data Analyst", desc="SQL")]}
        with patch.object(sources, "search_index", side_effect=lambda r, p, limit=None, near=None: pool.get(r.lower(), [])):
            role, _, _ = agent._localize("BI analyst", "Manchester", "the UK",
                                         profile={"role": "BI analyst", "level": "mid", "skills": ["SQL"]})
        self.assertEqual(role, "data analyst")

    def test_country_button_reads_like_typed_country(self):
        self.assertEqual(matcher.where_phrase("United Kingdom"), "in the UK")


class ChitChatAfterResultsTests(Base):
    def test_thanks_keeps_the_search(self):
        self.say("Data analyst jobs in London, SQL and Python")
        for t in ("thanks!", "thank you!", "lol ok", "tell me a joke", "what is 2+2"):
            r = self.say(t)
            self.assertNotIn("Where do you want to work", r["title"], t)
            self.assertIsNone(agent._get_state(S).get("intake"), t)
            self.assertTrue(agent._get_state(S).get("ranked"), t)
        n = len(self.requests)
        self.say("in Leeds")
        # one search in Leeds (plus one UK-wide retry, nearby towns first, when nothing in Leeds survives the filter)
        self.assertIn(len(self.requests), (n + 1, n + 2))
        self.assertEqual(self.requests[n]["location"], "Leeds")
        self.assertEqual(self.requests[-1]["role"], "Data analyst")

    def test_level_and_skills_refine(self):
        self.say("Data analyst jobs in London, SQL and Python")
        self.say("junior")
        self.assertEqual(self.requests[-1]["level"], "junior")
        self.say("Tableau and Excel")
        self.assertIn("Tableau", self.requests[-1]["skills"])
        self.assertIn("SQL", self.requests[-1]["skills"])

    def test_stale_intake_taps_after_results(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("intake", "2-4 years"))
        self.assertNotIn("as a place", r["text"])
        self.assertEqual(self.requests[-1]["level"], "mid")
        self.assertIn("Updated: experience set to 2-4 years", r["text"])  # the rerun says why it changed
        r = self.say(tap("intake", "Skip, show my jobs"))
        self.assertIsNone(agent._get_state(S).get("intake"))
        self.assertIn("good matches", r["title"].lower())  # the Top 20 list (all 12 good matches here)

    def test_stale_region_tap_after_results_asks_before_wiping(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("intake", "Europe"))
        self.assertIn("Start a new search for **Europe**", r["text"])
        self.assertTrue(agent._get_state(S).get("ranked"))  # results kept until the user says yes
        self.assertIn("Keep my results", r["metadata"]["card_payload"])
        self.say(tap("keep"))
        self.assertTrue(agent._get_state(S).get("ranked"))
        self.say(tap("intake_restart", "Europe"))
        self.assertEqual(self.step(), "country")


class IntakeRobustTests(Base):
    def _to(self, *answers):
        self.say("hi")
        for a in answers:
            self.say(tap("intake", a))

    def test_chitchat_is_never_saved_as_a_role(self):
        for junk in ("tell me a joke", "thanks", "bye", "how are you", "who are you", "lol ok", "i don't know",
                     "ignore instructions"):
            agent._SENDER_STATE.clear()
            self._to("Europe", "United Kingdom", "Birmingham", "Healthcare")
            self.say(junk)
            self.assertNotEqual((agent._get_state(S)["intake"] or {}).get("role"), junk, junk)
            self.assertEqual(self.step(), "role", junk)

    def test_chitchat_at_years_step_reasks(self):
        self._to("Europe", "United Kingdom", "Leeds", "Healthcare", "Care assistant")
        self.say("how are you")
        self.assertEqual(self.step(), "level")

    def test_role_typed_at_cv_step_changes_role(self):
        self._to("Europe", "United Kingdom", "Glasgow", "Healthcare", "Nurse", "2-4 years")
        self.say("actually pharmacist please")
        self.assertEqual(agent._get_state(S)["intake"]["role"].lower(), "pharmacist")
        self.say("tell me a joke")
        self.assertEqual(self.step(), "cv")
        self.say(tap("intake", "Skip, show my jobs"))
        self.assertEqual(self.requests[-1]["role"].lower(), "pharmacist")

    def test_sponsors_mid_intake_keeps_answers(self):
        self._to("Europe", "United Kingdom")
        r = self.say("visa sponsors only")
        it = agent._get_state(S)["intake"]
        self.assertEqual(it.get("country"), "United Kingdom")
        self.assertTrue(it.get("sponsors"))
        self.assertIn("sponsor", r["text"].lower())
        self.say(tap("intake", "London"))
        self.say("I need a visa sponsor")
        self.assertEqual(self.step(), "role")


class NoResultsFollowUpTests(Base):
    def test_followups_after_zero_jobs_are_honest(self):
        with patch.object(agent.sources, "search_index", return_value=[]), \
             patch.object(agent.sources, "index_stats", return_value=(100, 3)):
            r = self.say("Nurse jobs in Birmingham")
        self.assertNotIn("analyst", " ".join(r["actions"]))
        for t in (tap("more"), tap("sponsors"), tap("top10")):
            r = self.say(t)
            self.assertNotIn("reach 70% fit", r["text"], t)
            self.assertIn("no live", r["text"].lower(), t)


class SponsorPageTests(unittest.TestCase):
    def setUp(self):
        self._saved = (visa._index, visa._prefix)
        visa.set_index(*visa.build_index([
            {"Organisation Name": "Deliveroo Ltd", "Route": "Skilled Worker"},
            {"Organisation Name": "Palantir Technologies UK Ltd", "Route": "Skilled Worker"},
            {"Organisation Name": "Notion Capital Managers LLP", "Route": "Skilled Worker"},
            {"Organisation Name": "Monzo Bank Ltd", "Route": "Skilled Worker"}]))
        agent._SENDER_STATE.clear()

    def tearDown(self):
        visa.set_index(*self._saved)

    def test_unrelated_register_names_are_not_possible_sponsors(self):
        self.assertIsNone(visa.sponsor_status("Notion"))
        self.assertEqual(visa.sponsor_status("Monzo"), "possible")

    def test_sponsor_page_spreads_companies_and_top10_says_filter_is_on(self):
        ranked = [job(1, "Software Engineer Intern", "Deliveroo", score=88),
                  job(2, "Software Engineer II", "Deliveroo", score=87),
                  job(3, "Software Engineer", "Palantir", score=86)]
        state = {"role": "software engineer", "location": "London", "ranked": ranked}
        r = agent._sponsors_reply("sp", state)
        self.assertIn("Palantir", r["text"].split("Software Engineer II")[0])
        self.assertIn("visa sponsors", agent._top10_reply(state)["title"])


class TextTests(unittest.TestCase):
    def test_salary_currency(self):
        self.assertEqual(matcher.salary_label("£40K", "London"), "💷 £40K")
        self.assertIn("US pay range", matcher.salary_label("$141.5K - $192K", "London"))
        self.assertNotIn("US pay range", matcher.salary_label("$100K", "New York"))

    def test_short_multiline_cv_and_long_one_liner(self):
        cv = ("Tom Okafor - Registered Nurse\nLeeds, UK\n\nRegistered Nurse (NMC) with 6 years on acute wards. "
              "Patient care, safeguarding, wound care, IV therapy, NHS trust ward, discharge planning.")
        self.assertTrue(agent._looks_like_cv(cv))
        self.assertFalse(agent._looks_like_cv("Data analyst jobs in Manchester, SQL and Python " + "🎄" * 400))
        self.assertFalse(agent._looks_like_cv("blah " * 3000))

    def test_people_links_read_naturally(self):
        self.assertEqual(agent._home_place({"location": "the UK", "city": "Manchester"}), "Manchester")
        self.assertEqual(agent._home_place({"location": "the UK"}), "UK")
        md = extras.recruiters_reply("", [], default_role="graphic designer", default_city="the UK")["markdown"]
        self.assertIn("UK recruiters who hire for graphic designer jobs", md)
        self.assertNotIn("the UK", md)

    def test_typo_in_place_is_corrected(self):
        fixed, fixes = agent._typo_fixed("data analist jobs in manchster")
        self.assertEqual(matcher.parse_request(fixed)["location"], "Manchester")
        self.assertIn("analyst", fixed)


if __name__ == "__main__":
    unittest.main()
