"""Unit tests for the agent eval's scenario generator and check functions (no product code, no network)."""
import datetime as dt
import json
import os
import random
import sys
import unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals"))

import agent_eval as AE  # noqa: E402
import agent_eval_checks as C  # noqa: E402
import agent_eval_data as D  # noqa: E402
import agent_eval_scenarios as S  # noqa: E402

PLACES = {p["say"]: p for p in D.PLACES}


def job(title="Nurse", loc="Leeds, United Kingdom", why="", badges=("80% fit",)):
    return {"title": title, "company": "Acme", "loc": loc, "badges": list(badges), "why": why, "url": "https://x"}


def card(children):
    return {"metadata": {"card_payload": json.dumps({"root": {"type": "section", "title": "t", "children": children}})}}


def btn(label, redirect=None):
    return {"type": "button", "label": label, "action": {"redirect": redirect} if redirect else {"selection": {"a": "b"}}}


class ScenarioGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = S.build()

    def test_builds_exactly_5000_scenarios(self):
        self.assertEqual(len(self.a), 5000)

    def test_same_seed_gives_same_scenarios(self):
        self.assertEqual(json.dumps(self.a, sort_keys=True), json.dumps(S.build(), sort_keys=True))

    def test_ids_are_unique(self):
        self.assertEqual(len({s["id"] for s in self.a}), 5000)

    def test_every_style_quota_is_met(self):
        got = Counter(s["style"] for s in self.a)
        self.assertEqual(dict(got), S.STYLE_QUOTA)

    def test_every_place_category_appears(self):
        self.assertEqual({s["place_cat"] for s in self.a}, set(D.CAT_MIX) | {"uk_country", "ca_city"})

    def test_roles_cover_over_100_and_each_scenario_names_a_known_role(self):
        self.assertGreaterEqual(len(D.ROLES), 100)
        self.assertTrue(all(s["role"] in D.ROLES for s in self.a))

    def test_every_turn_has_say_and_kind(self):
        for s in self.a:
            for t in s["turns"]:
                self.assertTrue(t["say"] and t["kind"])

    def test_followup_scenarios_include_every_followup_kind(self):
        kinds = {t["kind"] for s in self.a if s["style"] == "followup" for t in s["turns"]}
        self.assertTrue({"more", "change_role", "change_city", "events", "recruiters", "back", "start_over"} <= kinds)

    def test_typo_scenarios_do_not_say_the_role_verbatim(self):
        typos = [s for s in self.a if s["style"] == "typo"]
        same = [s for s in typos if s["role"].lower() in s["turns"][0]["say"].lower() and s["place"] and
                next(p for p in D.PLACES if p["key"] == s["place"])["say"] in s["turns"][0]["say"]]
        self.assertLess(len(same), len(typos) * 0.2)

    def test_typo_changes_a_long_word_and_leaves_short_words(self):
        self.assertNotEqual(S.typo("manager", random.Random(1)), "manager")
        self.assertEqual(S.typo("chef", random.Random(1)), "chef")

    def test_entry_scenarios_exist_with_entry_level_intent(self):
        self.assertTrue(any(s["level"] == "entry" for s in self.a))

    def test_cv_scenarios_carry_a_synthetic_cv_turn(self):
        cv = [s for s in self.a if s["style"] == "cv"]
        self.assertEqual(len(cv), 300)
        self.assertTrue(all(any(t["kind"] == "cv" and "synthetic" in t["say"] for t in s["turns"]) for s in cv))


class GateSubset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all = S.build()
        cls.gate = AE.gate_subset(cls.all)

    def test_gate_has_exactly_1000_scenarios(self):
        self.assertEqual(len(self.gate), 1000)

    def test_gate_is_identical_on_every_call(self):
        self.assertEqual([s["id"] for s in self.gate], [s["id"] for s in AE.gate_subset(S.build())])

    def test_gate_has_no_duplicates(self):
        self.assertEqual(len({s["id"] for s in self.gate}), 1000)

    def test_gate_keeps_each_style_proportion_within_one(self):
        total = Counter(s["style"] for s in self.all)
        got = Counter(s["style"] for s in self.gate)
        for style, n in total.items():
            self.assertLessEqual(abs(got[style] - n / 5), 1.0, style)

    def test_gate_covers_every_place_category(self):
        self.assertEqual({s["place_cat"] for s in self.gate}, {s["place_cat"] for s in self.all})


class Geography(unittest.TestCase):
    def test_haversine_leeds_to_manchester_is_about_36_miles(self):
        self.assertAlmostEqual(C.haversine_mi((53.796, -1.548), (53.481, -2.238)), 38, delta=4)

    def test_fold_removes_accents(self):
        self.assertEqual(C.fold("Zürich "), "zurich")

    def test_gazetteer_resolves_newcastle_hyphenated(self):
        self.assertIsNotNone(C.geo().city("Newcastle-upon-Tyne", "GB"))

    def test_gazetteer_picks_us_admin1_for_austin(self):
        self.assertEqual(C.geo().city("Austin", "US", "TX")[1], "TX")


def verdict(place, label, shown=None, text=""):
    return C.location_verdict(PLACES[place], label, shown or job(), C.widened_scope(text))[0]


class LocationVerdict(unittest.TestCase):
    def test_job_in_the_asked_city_is_ok(self):
        lab = {"locs": [{"city": "Leeds", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab), "ok")

    def test_job_in_suburb_within_radius_is_ok(self):
        lab = {"locs": [{"city": "Bradford", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab), "ok")

    def test_job_in_another_country_is_out(self):
        lab = {"locs": [{"city": "Sydney", "admin1": "NSW", "country": "AU"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab), "out")

    def test_far_job_in_same_country_is_out_without_a_widening_note(self):
        lab = {"locs": [{"city": "London", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab), "out")

    def test_far_job_is_ok_when_the_reply_widened_to_the_country(self):
        lab = {"locs": [{"city": "London", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab, text="No live jobs in Leeds right now, so here's all of the UK."), "widened_ok")

    def test_job_inside_the_stated_radius_is_accepted_after_widening(self):
        lab = {"locs": [{"city": "Sheffield", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertIn(verdict("Leeds", lab, text="No jobs in Leeds right now, so here are jobs within 50 miles"), ("ok", "widened_ok"))

    def test_job_beyond_the_stated_radius_is_out_even_after_widening(self):
        lab = {"locs": [{"city": "Nottingham", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab, text="No jobs in Leeds right now, so here are jobs within 50 miles"), "out")

    def test_relocation_label_makes_a_far_job_honest(self):
        lab = {"locs": [{"city": "London", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Leeds", lab, job(why="Relocation offered")), "widened_ok")

    def test_remote_job_labelled_remote_is_ok_for_a_remote_search(self):
        lab = {"locs": [], "remote": True, "remote_scope": "worldwide"}
        self.assertEqual(verdict("remote", lab, job(loc="Remote")), "remote_ok")

    def test_onsite_job_in_a_remote_search_is_out(self):
        lab = {"locs": [{"city": "London", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("remote", lab, job(loc="London")), "out")

    def test_remote_us_only_job_is_wrong_for_remote_uk(self):
        lab = {"locs": [], "remote": True, "remote_scope": ["US"]}
        self.assertEqual(verdict("remote UK", lab, job(loc="Remote (USA)")), "out")

    def test_us_state_search_rejects_job_in_another_state(self):
        lab = {"locs": [{"city": "New York", "admin1": "NY", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Texas", lab), "out")

    def test_us_state_search_accepts_job_in_that_state(self):
        lab = {"locs": [{"city": "Austin", "admin1": "TX", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Texas", lab), "ok")

    def test_uk_county_search_accepts_a_kent_town(self):
        lab = {"locs": [{"city": "Maidstone", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Kent", lab), "ok")

    def test_country_search_rejects_other_country(self):
        lab = {"locs": [{"city": "Paris", "admin1": None, "country": "FR"}], "remote": False}
        self.assertEqual(verdict("Germany", lab), "out")

    def test_continent_search_accepts_a_city_on_that_continent(self):
        lab = {"locs": [{"city": "Berlin", "admin1": None, "country": "DE"}], "remote": False}
        self.assertEqual(verdict("Europe", lab), "ok")

    def test_ambiguous_place_accepts_any_reading(self):
        lab = {"locs": [{"city": "Portland", "admin1": "OR", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Portland", lab), "ok")

    def test_birmingham_alabama_rejects_birmingham_uk(self):
        lab = {"locs": [{"city": "Birmingham", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Birmingham, AL", lab), "out")

    def test_postcode_search_accepts_a_job_nearby(self):
        lab = {"locs": [{"city": "Manchester", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("M1 1AE", lab), "ok")

    def test_unknown_location_is_unverifiable_not_a_failure(self):
        self.assertEqual(verdict("Leeds", {"locs": [], "remote": False, "unknown": True}), "unverifiable")


class ReplyChecks(unittest.TestCase):
    def test_role_check_passes_when_all_titles_match_the_family(self):
        self.assertTrue(C.check_role(D.ROLES["Nurse"], [job("Staff Nurse"), job("Ward Sister")])[0])

    def test_role_check_fails_and_names_the_wrong_title(self):
        ok, sig, det = C.check_role(D.ROLES["Nurse"], [job("Warehouse Operative")])
        self.assertFalse(ok)
        self.assertIn("nhs/Nurse", sig)
        self.assertIn("Warehouse", det)

    def test_mechanical_engineer_is_not_a_software_engineer(self):
        self.assertFalse(C.check_role(D.ROLES["Software engineer"], [job("Mechanical Engineer")])[0])

    def test_entry_level_rejects_senior_and_head_roles(self):
        self.assertFalse(C.check_level("entry", [job("Senior Nurse")])[0])
        self.assertFalse(C.check_level("entry", [job("Head of Marketing")])[0])

    def test_entry_level_allows_bank_staff_nurse(self):
        self.assertTrue(C.check_level("entry", [job("Bank Staff Nurse")])[0])

    def test_entry_level_rejects_staff_software_engineer(self):
        self.assertFalse(C.check_level("entry", [job("Staff Software Engineer")])[0])

    def test_senior_search_rejects_intern_titles(self):
        self.assertFalse(C.check_level("senior", [job("Marketing Intern")])[0])

    def test_gap_none_without_cv_fails(self):
        self.assertFalse(C.check_gap("Biggest gap: none I can see", has_cv=False)[0])

    def test_gap_none_with_cv_is_allowed(self):
        self.assertTrue(C.check_gap("Biggest gap: none I can see", has_cv=True)[0])

    def test_button_count_over_twelve_fails(self):
        r = card([btn(f"Option {i}") for i in range(13)])
        self.assertFalse(C.check_buttons(r)[0])

    def test_per_job_buttons_are_not_counted(self):
        r = card([btn("Prep me")] * 10 + [btn("Not for me")] * 10 + [btn("Change search")])
        self.assertTrue(C.check_buttons(r)[0])

    def test_generic_assistant_text_is_a_fallthrough(self):
        self.assertFalse(C.check_no_fallthrough({"title": "Job Elf · hi", "text": "As an AI language model I can help"})[0])

    def test_non_job_elf_title_is_a_fallthrough(self):
        self.assertFalse(C.check_no_fallthrough({"title": "Assistant", "text": "hello"})[0])

    def test_job_elf_reply_is_not_a_fallthrough(self):
        self.assertTrue(C.check_no_fallthrough({"title": "Job Elf · Which job?", "text": "What job?"})[0])

    def test_place_echo_finds_the_city_in_the_reply(self):
        ok = C.place_echo(PLACES["Leeds"], "nurse in Leeds", {"title": "Job Elf · Nurse jobs in Leeds", "text": ""})[0]
        self.assertTrue(ok)

    def test_place_echo_fails_when_the_city_is_missing(self):
        ok = C.place_echo(PLACES["Leeds"], "nurse in Leeds", {"title": "Job Elf · Which job?", "text": "pick one"})[0]
        self.assertFalse(ok)

    def test_search_page_link_pattern_catches_linkedin_google_and_indeed(self):
        for u in ["https://www.linkedin.com/search/results/people/?keywords=x", "https://www.google.com/search?q=x",
                  "https://uk.indeed.com/jobs?q=nurse"]:
            self.assertTrue(C.SEARCH_URL_RE.search(u), u)

    def test_company_page_link_is_not_a_search_page(self):
        self.assertFalse(C.SEARCH_URL_RE.search("https://www.hays.co.uk/"))

    def test_recruiter_links_check_fails_on_search_page(self):
        r = card([btn("Hays", "https://www.google.com/search?q=hays")])
        self.assertFalse(C.check_recruiter_links(r)[0])

    def test_recruiter_match_requires_city_and_role_in_each_link(self):
        grp = {"type": "group", "children": [{"type": "heading", "value": "Recruiters who hire for nurse jobs in Leeds"},
                                             btn("Nurse recruiters Leeds", "https://x.com/nurse-recruiters-leeds"),
                                             btn("Hays", "https://hays.co.uk/")]}
        ok, sig, _ = C.check_recruiter_match(card([grp]), PLACES["Leeds"], D.ROLES["Nurse"])
        self.assertFalse(ok)
        self.assertEqual(sig, "recruiter_link_wrong_city")


class RecruiterDeskLinks(unittest.TestCase):
    def setUp(self):
        C.recruiter_desk_urls.cache_clear()
        self._file = C.RECRUITERS_FILE

    def tearDown(self):
        C.RECRUITERS_FILE = self._file
        C.recruiter_desk_urls.cache_clear()

    def _data(self, payload):
        import tempfile
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(payload, f)
        f.close()
        C.RECRUITERS_FILE = f.name
        C.recruiter_desk_urls.cache_clear()

    def test_desk_link_from_recruiters_json_is_not_a_failure_even_with_a_query(self):
        self._data({"agencies": [{"name": "Hays", "desk": "https://www.hays.co.uk/jobs/nursing"}]})
        r = card([btn("Hays nursing", "https://hays.co.uk/jobs/nursing?q=leeds")])
        self.assertTrue(C.check_recruiter_links(r)[0])

    def test_link_not_in_recruiters_json_still_fails_when_it_is_a_search_page(self):
        self._data({"agencies": [{"desk": "https://www.hays.co.uk/jobs/nursing"}]})
        r = card([btn("x", "https://www.google.com/search?q=hays")])
        self.assertFalse(C.check_recruiter_links(r)[0])

    def test_missing_recruiters_json_means_no_desk_links(self):
        C.RECRUITERS_FILE = "/nonexistent/recruiters.json"
        C.recruiter_desk_urls.cache_clear()
        self.assertFalse(C.is_desk_link("https://www.hays.co.uk/"))


class CheckerBugFixes(unittest.TestCase):
    """Four checker bugs found by geo-builder: each test pins one."""

    GEORGIA = "No live paralegal jobs in Georgia, USA right now, so here's all of the US. Check each job's location."

    def test_georgia_usa_is_the_us_state_not_the_country_georgia(self):
        self.assertEqual(C.widened_scope(self.GEORGIA).get("isos"), {"US"})

    def test_all_of_the_us_is_read_as_the_united_states(self):
        self.assertEqual(C.widened_scope("No jobs in Leeds, so here's all of the US.").get("isos"), {"US"})

    def test_a_us_wide_job_is_accepted_when_the_reply_widened_a_georgia_usa_search(self):
        lab = {"locs": [{"city": "Seattle", "admin1": "WA", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Georgia", lab, text=self.GEORGIA), "widened_ok")

    def test_georgia_usa_widening_still_rejects_a_uk_job(self):
        lab = {"locs": [{"city": "Leeds", "admin1": "England", "country": "GB"}], "remote": False}
        self.assertEqual(verdict("Georgia", lab, text=self.GEORGIA), "out")

    ELSEWHERE = "Your barista jobs in Cambridge, MA come first; the rest are elsewhere in the US, so check each job's location."

    def test_elsewhere_in_the_us_counts_as_a_widening_note(self):
        sc = C.widened_scope(self.ELSEWHERE)
        self.assertTrue(sc.get("noted"))
        self.assertEqual(sc.get("isos"), {"US"})

    def test_far_us_job_is_accepted_after_an_elsewhere_in_the_us_note(self):
        lab = {"locs": [{"city": "Torrance", "admin1": "CA", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Cambridge, MA", lab, text=self.ELSEWHERE), "widened_ok")

    def test_far_us_job_is_still_out_without_any_widening_note(self):
        lab = {"locs": [{"city": "Torrance", "admin1": "CA", "country": "US"}], "remote": False}
        self.assertEqual(verdict("Cambridge, MA", lab), "out")

    def test_uk_county_in_the_raw_string_picks_hadleigh_suffolk_not_essex(self):
        lat, lon = C._loc_coords({"city": "Hadleigh", "admin1": "England", "country": "GB",
                                  "_raw": "Hadleigh, Suffolk, United Kingdom"})
        self.assertAlmostEqual(lat, 52.045, delta=0.05)

    def test_without_a_county_the_key_admin1_still_resolves_hadleigh(self):
        self.assertIsNotNone(C._loc_coords({"city": "Hadleigh", "admin1": "England", "country": "GB"}))

    def test_hadleigh_suffolk_is_within_50_miles_of_norwich(self):
        lab = {"locs": [{"city": "Hadleigh", "admin1": "England", "country": "GB", "_raw": "Hadleigh, Suffolk, United Kingdom"}],
               "remote": False}
        self.assertIn(verdict("Norwich", lab, text="No live jobs in Norwich right now, so here are jobs within 50 miles: Hadleigh."),
                      ("ok", "widened_ok"))

    def test_a_job_really_far_from_norwich_is_still_out_after_the_50_mile_note(self):
        lab = {"locs": [{"city": "Hadleigh", "admin1": "England", "country": "GB", "_raw": "Hadleigh, Essex, United Kingdom"}],
               "remote": False}
        self.assertEqual(verdict("Norwich", lab, text="No live jobs in Norwich right now, so here are jobs within 50 miles: Hadleigh."), "out")

    def test_uk_postcode_places_southend_in_essex_not_kintyre(self):
        lat, lon = C._loc_coords({"city": "Southend", "admin1": None, "country": "GB", "_raw": "Southend, SS0 0RY, United Kingdom"})
        self.assertAlmostEqual(lat, 51.54, delta=0.1)
        self.assertAlmostEqual(lon, 0.70, delta=0.1)

    def test_two_different_postcodes_in_one_string_do_not_force_a_place(self):
        lat, _ = C._loc_coords({"city": "Southend", "admin1": None, "country": "GB", "_raw": "Southend, SS0 0RY; Leeds, LS1 4AP"})
        self.assertIsNotNone(lat)


class FallthroughProse(unittest.TestCase):
    JOB = "**1. Software Engineer, API SDK** · OpenAI · San Francisco\n🌟 Top pick · **80% fit** · [Apply at OpenAI ↗](https://jobs.example/openai/1)"

    def test_openai_as_employer_in_a_job_line_is_not_a_fallthrough(self):
        r = {"title": "Job Elf · Your top 3 jobs", "text": "🎯 **Your top 3 jobs**\n\n" + self.JOB}
        self.assertTrue(C.check_no_fallthrough(r)[0])

    def test_openai_in_a_recruiter_or_event_list_line_is_not_a_fallthrough(self):
        r = {"title": "Job Elf · Events", "text": "Events this week\n- [OpenAI meetup](https://x.example/e)\n1. OpenAI hiring night"}
        self.assertTrue(C.check_no_fallthrough(r)[0])

    def test_chatbot_phrase_in_the_agents_own_prose_is_still_caught(self):
        r = {"title": "Job Elf · Hi", "text": "As an AI language model, I can chat about anything.\n\n" + self.JOB}
        self.assertFalse(C.check_no_fallthrough(r)[0])

    def test_im_chatgpt_in_prose_is_still_caught(self):
        r = {"title": "Job Elf · Hi", "text": "I'm ChatGPT, how can I help you today?"}
        self.assertFalse(C.check_no_fallthrough(r)[0])


class StrictRoleRules(unittest.TestCase):
    """Shared generic words are not enough: head-noun and deny rules sit on top of the family regex."""

    def ok(self, role, title, loc="Leeds", company="X"):
        return C.check_role(D.ROLES[role], [{"title": title, "company": company, "loc": loc}])[0]

    def test_management_accountant_is_not_a_management_trainee(self):
        self.assertFalse(self.ok("Management trainee", "Management Accountant"))

    def test_graduate_management_scheme_is_a_management_trainee(self):
        self.assertTrue(self.ok("Management trainee", "Graduate Management Scheme"))

    def test_assistant_manager_is_a_management_trainee_neighbour(self):
        self.assertTrue(self.ok("Management trainee", "Assistant Manager"))

    def test_solutions_architect_is_not_a_building_architect(self):
        self.assertFalse(self.ok("Architect", "Senior Solutions Architect"))

    def test_chip_architect_is_not_a_building_architect(self):
        self.assertFalse(self.ok("Architect", "Staff SoC Architect"))

    def test_architectural_technologist_is_a_building_architect_neighbour(self):
        self.assertTrue(self.ok("Architect", "Architectural Technologist"))

    def test_mainstream_music_teacher_is_not_an_sen_teacher(self):
        self.assertFalse(self.ok("SEN teacher", "Teacher of Music"))

    def test_sen_class_teacher_is_an_sen_teacher(self):
        self.assertTrue(self.ok("SEN teacher", "SEN Teacher - Autism Resource Base"))

    def test_online_esl_gig_is_not_a_science_teacher(self):
        self.assertFalse(self.ok("Science teacher", "Online ESL Teacher"))

    def test_recruiter_listing_never_answers_a_non_recruiter_ask(self):
        self.assertFalse(self.ok("Plumber", "Technical Recruiter (12 month FTC)"))

    def test_recruitment_consultant_ask_accepts_a_recruiter_listing(self):
        self.assertTrue(self.ok("Recruitment consultant", "Senior Recruitment Consultant"))

    def test_nurse_practitioner_is_not_a_healthcare_assistant(self):
        self.assertFalse(self.ok("Healthcare assistant", "Primary Care Nurse Practitioner or Physician Assistant"))

    def test_research_nurse_is_not_a_researcher(self):
        self.assertFalse(self.ok("Researcher", "Research Nurse"))

    def test_people_operations_manager_is_not_an_operations_manager(self):
        self.assertFalse(self.ok("Operations manager", "People Operations Manager"))

    def test_plain_operations_manager_is_an_operations_manager(self):
        self.assertTrue(self.ok("Operations manager", "Operations Manager"))

    def test_sales_associate_shown_remote_is_not_a_shop_assistant(self):
        self.assertFalse(self.ok("Shop assistant", "Sales Associate - New York", loc="Remote (Worldwide)"))

    def test_on_site_sales_associate_is_a_shop_assistant(self):
        self.assertTrue(self.ok("Shop assistant", "Sales Associate", loc="Leeds, UK"))

    def test_financial_crime_analyst_is_not_a_financial_analyst(self):
        self.assertFalse(self.ok("Financial analyst", "Financial Crime Data Analyst"))

    def test_nursing_desk_does_not_serve_a_doctor_ask(self):
        reply = {"title": "Job Elf", "text": "", "metadata": {"card_payload": json.dumps({"root": {"type": "section", "children": [
            {"type": "group", "children": [{"type": "heading", "value": "Recruiters who hire for doctor jobs in Leeds"},
                                           {"type": "button", "label": "Pulse leeds · Nursing desk, Leeds office",
                                            "action": {"redirect": "https://pulse.example/leeds"}}]}]}})}}
        place = next(p for p in D.PLACES if p["name"] == "Leeds")
        ok, sig, _ = C.check_recruiter_match(reply, place, D.ROLES["Doctor"])
        self.assertEqual((ok, sig), (False, "recruiter_desk_wrong_field"))


class ParentRoleLabel(unittest.TestCase):
    """'Teacher · maths not in title' is an approved honest widen; a sibling specialism still fails."""

    def job(self, title, qual="maths"):
        return {"title": title, "company": "X", "loc": "Leeds", "badges": [f"76% fit · Teacher · {qual} not in title"], "why": ""}

    def test_parent_role_with_label_is_accepted_for_maths_teacher(self):
        self.assertTrue(C.check_role(D.ROLES["Maths teacher"], [self.job("Teacher (Primer Leader) | Texas")])[0])

    def test_same_title_without_label_still_fails_for_maths_teacher(self):
        j = {"title": "Teacher (Primer Leader) | Texas", "company": "X", "loc": "Leeds", "badges": [], "why": ""}
        self.assertFalse(C.check_role(D.ROLES["Maths teacher"], [j])[0])

    def test_sibling_science_specialism_fails_even_with_label(self):
        self.assertFalse(C.check_role(D.ROLES["Maths teacher"], [self.job("Teacher of Science")])[0])

    def test_label_about_science_is_accepted_for_science_teacher(self):
        self.assertTrue(C.check_role(D.ROLES["Science teacher"], [self.job("Reading Intervention Teacher", "science")])[0])

    def test_label_about_another_specialism_does_not_rescue_the_job(self):
        self.assertFalse(C.check_role(D.ROLES["Maths teacher"], [self.job("Teacher", "science")])[0])

    def test_labelled_online_esl_gig_is_still_denied(self):
        self.assertFalse(C.check_role(D.ROLES["Science teacher"], [self.job("Online ESL Teacher", "science")])[0])

    def test_label_needs_the_parent_word_in_the_title(self):
        self.assertFalse(C.check_role(D.ROLES["Maths teacher"], [self.job("Warehouse Operative")])[0])


class RegressionOracleRecruiters(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rr", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                                        "evals", "regression", "run_regression.py"))
        self.rr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.rr)

        class Ck:
            REMOTE_RE = __import__("re").compile("remote")
            fresh_enough = staticmethod(lambda c: True)
            oracle_level_ok = staticmethod(lambda lvl, t, r: True)
            countries_in = staticmethod(lambda s: [])
            city_in = staticmethod(lambda loc, city: True)
            location_verdict = staticmethod(lambda loc, place, flag: ("ok", ""))
        self.rr._W.update(checks=Ck, pool=[])

    def oracle(self, role, titles):
        self.rr._W["pool"] = [(t, "Leeds", "2026-12-10") for t in titles]
        return self.rr._oracle(role, {"kind": "city", "city": "Leeds"}, None)

    def test_recruitment_consultant_doctors_division_is_not_a_doctor_job(self):
        self.assertEqual(self.oracle("Doctor", ["Senior Recruitment Consultant - Doctors Division"]), [])

    def test_real_doctor_listing_still_counts(self):
        self.assertEqual(len(self.oracle("Doctor", ["Locum Doctor - A&E", "Senior Recruitment Consultant - Doctors Division"])), 1)

    def test_recruiter_ask_still_counts_recruiter_listings(self):
        self.assertEqual(len(self.oracle("Recruitment consultant", ["Senior Recruitment Consultant"])), 1)


class LowConfidenceKey(unittest.TestCase):
    def test_low_confidence_label_is_not_scored(self):
        lab = {"locs": [{"city": "Sydney", "admin1": "NSW", "country": "AU"}], "remote": False, "confidence": "low"}
        self.assertEqual(verdict("Leeds", lab), "unverifiable")

    def test_unknown_label_is_not_scored(self):
        self.assertEqual(verdict("Leeds", {"locs": [], "remote": False, "unknown": True, "confidence": "high"}), "unverifiable")


class Events(unittest.TestCase):
    today = dt.date(2026, 12, 14)

    def ev(self, title, when, where="Leeds · Meetup"):
        return {"type": "group", "children": [{"type": "heading", "value": title, "level": 3},
                                             {"type": "text", "value": f"{when} · {where}", "style": "muted"},
                                             btn("Open event ↗", "https://e.com/" + title.replace(" ", ""))]}

    def run_checks(self, *events, role="Nurse", place="Leeds"):
        out = C.check_events(card(list(events)), D.ROLES[role], PLACES[place], self.today)
        return {c: (ok, sig) for c, ok, sig, _ in out}

    def test_no_events_means_no_event_checks(self):
        self.assertEqual(C.check_events(card([]), D.ROLES["Nurse"], PLACES["Leeds"], self.today), [])

    def test_event_in_three_days_with_time_passes_everything(self):
        r = self.run_checks(self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30"))
        self.assertTrue(all(ok for ok, _ in r.values()), r)

    def test_event_in_twenty_days_fails_date_check(self):
        self.assertFalse(self.run_checks(self.ev("Nurse careers meetup", "Sun 3 Jan, 18:30"))["events_date"][0])

    def test_event_without_link_fails_link_check(self):
        e = self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30")
        e["children"] = [k for k in e["children"] if k.get("type") != "button"] + [btn("Open event ↗")]
        self.assertFalse(self.run_checks(e)["events_link"][0])

    def test_event_with_link_passes_link_check(self):
        self.assertTrue(self.run_checks(self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30"))["events_link"][0])

    def test_event_without_time_fails_time_check(self):
        self.assertFalse(self.run_checks(self.ev("Nurse careers meetup", "Thu 17 Dec"))["events_time"][0])

    def test_event_without_venue_fails_where_check(self):
        self.assertFalse(self.run_checks(self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30", "See listing"))["events_where"][0])

    def test_online_event_passes_where_check(self):
        self.assertTrue(self.run_checks(self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30", "Online"))["events_where"][0])

    def test_duplicate_events_are_flagged(self):
        e = self.ev("Nurse careers meetup", "Thu 17 Dec, 18:30")
        self.assertFalse(self.run_checks(e, e)["events_dupes"][0])

    def test_unrelated_event_fails_relevance(self):
        self.assertFalse(self.run_checks(self.ev("Dog yoga evening", "Thu 17 Dec, 18:30", "Park"))["events_relevance"][0])

    def test_event_date_parses_year_rollover(self):
        self.assertEqual(C.event_date("Sat 2 Jan, 10:00", dt.date(2026, 12, 30)), dt.date(2027, 1, 2))


if __name__ == "__main__":
    unittest.main()
