"""QA sweep 14 Dec 2026, Round A: wrong answers (FIX-PLAN items 1-12 and 37). Offline: a small in-memory job index
replaces the real one, and Adzuna, live sources and the LLM are switched off."""
import datetime
import re
import unittest
from unittest.mock import patch

import agent
import coach
import extras
import matcher
import places
import sources
from jobs import AdzunaConfigError
from tests.test_qa_conversations import Base, tap

TODAY = datetime.date.today().isoformat()


def _job(i, title, location, company="Acme", url=None, source="test"):
    return {"id": f"ra-{i}", "title": title, "company": company, "location": location, "created": TODAY,
            "url": url or f"https://acme.example/careers/{i}", "description": "", "source": source}


class PoolCase(unittest.TestCase):
    """route_message over a tiny job index (the real search, filters and replies; no network)."""
    POOL: list = []

    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        self._feeds = dict(sources._FEEDS)
        sources._FEEDS.clear()
        sources._FEEDS["round-a"] = {"label": "test", "jobs": [dict(j) for j in self.POOL], "fetched": 0}
        patches = [patch.object(sources, "enabled", return_value=True),
                   patch.object(sources, "network_enabled", return_value=False),
                   patch.object(sources, "live_search", return_value=([], [])),
                   patch.object(matcher, "adzuna_search", side_effect=AdzunaConfigError("off")),
                   patch.object(matcher, "resolve_llm_config", return_value={}),
                   patch.object(agent, "_auto_extras", return_value=""),
                   patch.object(agent.memory, "shown_ids", return_value=set())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        sources._FEEDS.clear()
        sources._FEEDS.update(self._feeds)

    def say(self, text, sender="round-a"):
        return agent.route_message(text, sender)

    @staticmethod
    def shown(r):
        return re.findall(r"^\*\*\d+\. (.+?)\*\* · [^·\n]+? · ([^\n]+?)\n", r.get("text") or "", re.M)


# ------------------------------------------------------------------------------------------------ 1. Australia / WA
class WashingtonIsNotAustralia(unittest.TestCase):
    def test_us_wa_is_not_australia(self):
        self.assertFalse(places.in_country("Yakima, WA, United States", "Australia"))
        self.assertFalse(places.in_country("Kent, WA, United States", "Australia"))
        self.assertFalse(places.in_country("Kirkland, WA", "Australia"))  # WA alone is Washington state

    def test_real_western_australia_still_counts(self):
        self.assertTrue(places.in_country("Perth, WA", "Australia"))
        self.assertTrue(places.in_country("Perth, WA, Australia", "Australia"))
        self.assertTrue(places.in_country("Kirkland, WA", "United States"))
        self.assertTrue(places.in_country("Seattle, WA", "United States"))


class AustraliaSearchShowsNoUSJobs(PoolCase):
    POOL = [_job(1, "Licensed Practical Nurse", "Yakima, WA, United States"),
            _job(2, "Public Health Nurse", "Kent, WA, United States"),
            _job(3, "Nurse Practitioner", "Kirkland, WA")]

    def test_nurse_jobs_in_sydney_never_shows_washington(self):
        r = self.say("Nurse jobs in Sydney")
        self.assertNotRegex(r["text"], r", WA\b")
        self.assertEqual(self.shown(r), [])


# ------------------------------------------------------------------------------------------------ 2. regions
class RegionsExpandToCountries(PoolCase):
    POOL = [_job(1, "Software Engineer", "Toronto, Canada", company="A"),
            _job(2, "Software Engineer", "Austin, TX", company="B"),
            _job(3, "Software Engineer", "London, United Kingdom", company="C"),
            _job(4, "Data Analyst", "Singapore", company="D"),
            _job(5, "Data Analyst", "Bangalore, India", company="E"),
            _job(6, "Product Manager", "Berlin, Germany", company="F"),
            _job(7, "Product Manager", "Paris, France", company="G"),
            _job(8, "Product Manager", "New York, NY", company="H")]

    def test_region_places(self):
        self.assertTrue(places.in_place("Berlin, Germany", "Europe"))
        self.assertTrue(places.in_place("Toronto, Canada", "North America"))
        self.assertFalse(places.in_place("London, United Kingdom", "North America"))
        self.assertTrue(places.in_place("Singapore", "Asia"))

    def test_north_america_returns_us_and_canada(self):
        r = self.say("Software engineer jobs in North America")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 2, r["text"])
        self.assertFalse(any("United Kingdom" in loc for loc in locs))

    def test_asia_is_not_a_false_none(self):
        r = self.say("Data analyst jobs in Asia")
        self.assertEqual(len(self.shown(r)), 2, r["text"])

    def test_europe_finds_european_countries(self):
        r = self.say("Product manager jobs in Europe")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 2, r["text"])
        self.assertFalse(any("New York" in loc for loc in locs))


# ------------------------------------------------------------------------------------------------ 3. Scotland / Wales
class NationsStayNations(PoolCase):
    POOL = [_job(1, "Teacher of Drama", "Purfleet, RM19 1QY, United Kingdom", company="A"),
            _job(2, "Teacher of Maths", "Northolt, UB5 6GG, United Kingdom", company="B"),
            _job(3, "Staff Nurse", "Macclesfield, SK10 3BL, United Kingdom", company="C"),
            _job(4, "Staff Nurse", "Cardiff, CF14 4XW, United Kingdom", company="D")]

    def test_nation_place_check(self):
        self.assertFalse(places.in_place("Purfleet, RM19 1QY, United Kingdom", "Scotland"))
        self.assertTrue(places.in_place("Edinburgh, Scotland, United Kingdom", "Scotland"))
        self.assertTrue(places.in_place("Glasgow, G1 2AB, United Kingdom", "Scotland"))
        self.assertTrue(places.in_place("Cardiff, CF14 4XW, United Kingdom", "Wales"))
        self.assertFalse(places.in_place("Macclesfield, SK10 3BL, United Kingdom", "Wales"))
        # border towns: Liverpool is England, Berwick-upon-Tweed (TD15) is England, Wrexham is Wales
        self.assertFalse(places.in_place("Prescot, Liverpool L35 5DR", "Wales"))
        self.assertFalse(places.in_place("Liverpool, L11 4UG, United Kingdom", "Wales"))
        self.assertFalse(places.in_place("Berwick-upon-Tweed, TD15 1SP, United Kingdom", "Scotland"))
        self.assertFalse(places.in_place("Newport, PO30 5TG, United Kingdom", "Wales"))  # Isle of Wight
        self.assertTrue(places.in_place("Newport, NP20 2UB, United Kingdom", "Wales"))
        self.assertEqual(places.uk_nation("Wrexham"), "wales")
        self.assertEqual(places.uk_nation("Liverpool"), "england")

    def test_teacher_jobs_in_scotland_never_shows_england_as_scottish(self):
        r = self.say("Teacher jobs in Scotland")
        self.assertEqual(self.shown(r), [], r["text"])
        self.assertNotIn("in the UK", r["text"].split("\n")[0])

    def test_nurse_jobs_in_wales_only_welsh(self):
        r = self.say("Nurse jobs in Wales")
        locs = [loc for _, loc in self.shown(r)]
        self.assertTrue(locs and all("Cardiff" in loc for loc in locs), r["text"])
        self.assertIn("Wales", r["text"])


# ------------------------------------------------------------------------------------------------ 4. remote
class RemoteNeverAssumesTheUK(Base):
    def test_bare_remote_is_worldwide_remote(self):
        # decision: a bare 'remote' with no country chosen = remote jobs open to anyone (never 'open to the UK')
        self.say("Software engineer remote")
        self.assertEqual(self.requests[-1]["location"], "Remote")

    def test_remote_after_a_uk_search_stays_uk(self):
        self.say("Data analyst jobs in Leeds")
        self.say("remote only")
        self.assertEqual(self.requests[-1]["location"], "Remote UK")

    def test_remote_europe_keeps_europe(self):
        self.assertEqual(matcher.parse_request("Software engineer jobs in Remote Europe")["location"], "Remote Europe")
        self.say("Software engineer jobs in Remote Europe")
        self.assertEqual(self.requests[-1]["location"], "Remote Europe")

    def test_remote_open_to_a_region(self):
        self.assertTrue(places.remote_open_to("Remote (Germany)", "europe"))
        self.assertTrue(places.remote_open_to("REMOTE (Americas & Europe)", "europe"))
        self.assertTrue(places.remote_open_to("Remote", "europe"))
        self.assertFalse(places.remote_open_to("Remote (USA)", "europe"))
        self.assertEqual(places.remote_country("Remote Europe"), "europe")


# ------------------------------------------------------------------------------------------------ 5. place-only / anywhere
class PlaceOnlyAndAnywhere(Base):
    def test_jobs_in_leeds_keeps_leeds_and_asks_the_job(self):
        r = self.say("Jobs in Leeds")
        it = agent._get_state("qa-user").get("intake") or {}
        self.assertEqual(it.get("city"), "Leeds")
        self.assertEqual(self.step(), "role")
        self.assertIn("Leeds", r["text"])

    def test_role_jobs_anywhere_searches_anywhere(self):
        self.say("Marketing jobs anywhere")
        self.assertTrue(self.requests, "no search was run")
        self.assertFalse(self.requests[-1].get("location"))
        self.assertFalse(agent._get_state("qa-user").get("intake"))


# ------------------------------------------------------------------------------------------------ 6. odd place reads
class OddPlaceReads(Base):
    def test_london_ontario_is_canada(self):
        req = matcher.parse_request("Software engineer jobs in London, Ontario")
        self.assertEqual(req["location"], "London, Ontario")
        self.assertNotIn("Ontario", req.get("skills") or [])
        self.assertTrue(places.in_place("London, ON", "London, Ontario"))
        self.assertFalse(places.in_place("London, United Kingdom", "London, Ontario"))
        self.assertFalse(places.in_place("London", "London, Ontario"))  # a bare 'London' is London UK
        self.assertTrue(places.in_place("London", "London"))
        self.assertEqual(places.country_of("London, Ontario"), "canada")

    def test_perth_says_which_perth(self):
        r = self.say("Nurse jobs in Perth")
        self.assertRegex(r["text"], r"Perth, Australia")
        self.assertRegex(r["text"], r"Scotland")


# ------------------------------------------------------------------------------------------------ 7. level
class EntryLevelNeverSeesStaff(unittest.TestCase):
    def test_staff_two_words_before_product(self):
        self.assertFalse(matcher.level_ok("entry", "Staff Forward Deployed Product Manager (Dublin)",
                                          "product manager"))
        self.assertTrue(matcher.level_ok("entry", "Bar & Waiting Staff", "waiter"))
        self.assertTrue(matcher.level_ok("entry", "Staff Nurse", "nurse"))

    def test_entry_level_parsed(self):
        self.assertEqual(matcher.parse_request("Entry-level product manager jobs in Dublin")["level"], "entry")


# ------------------------------------------------------------------------------------------------ 8. more after near-widen
class MoreAfterNearWiden(Base):
    def test_more_never_claims_every_match_in_the_country(self):
        state = {"role": "Data analyst", "location": "United Kingdom", "city": "Manchester",
                 "country": "United Kingdom", "near": 50, "ranked": [{"id": "a", "title": "Data Analyst",
                                                                       "company": "X", "score": 80}],
                 "seen": ["a"], "level": None, "skills": []}
        agent._set_state("qa-user", state)
        r = self.say("more")
        self.assertNotIn("in the UK", r["text"])
        self.assertIn("Manchester", r["text"])


# ------------------------------------------------------------------------------------------------ 9-11. extras
class RecruiterQuestions(Base):
    def test_which_recruiters_hire_chefs_is_a_recruiter_question(self):
        self.assertFalse(agent._recruiter_job_search("Which recruiters hire chefs in Manchester?"))
        self.assertFalse(agent._recruiter_job_search("Which recruiter hire chef in Manchester?"))
        r = self.say("Which recruiters hire chefs in Manchester?")
        self.assertIn("Recruiters who hire for", r["text"])  # the recruiter reply (it may look up chef jobs first)
        self.assertNotRegex(r["text"], r"(?i)which recruiter hire|for hire\b|hire chef")
        self.assertFalse([q for q in self.requests if re.search(r"(?i)hire|which", str(q.get("role")))],
                         self.requests)

    def test_heading_never_says_hire(self):
        role, _ = extras._parse("recruiters who hire nurses in Leeds")
        self.assertNotRegex(role, r"(?i)\bhire")
        role, _ = extras._parse("Which recruiters hire chefs in Manchester?")
        self.assertNotRegex(role, r"(?i)\bhire")


class CareHomesAreNotNHS(unittest.TestCase):
    def test_care_groups_on_nhs_jobs(self):
        for company in ("Aria Care", "Agincare", "Barchester Healthcare", "HC-One", "Care UK"):
            self.assertEqual(extras.employer_kind(company, "NHS Jobs", "Nurse", "https://www.jobs.nhs.uk/x"), "care",
                             company)
        self.assertEqual(extras.employer_kind("Leeds Teaching Hospitals NHS Trust", "NHS Jobs", "Nurse"), "nhs")


class CareersPageNeverAnAggregator(unittest.TestCase):
    def test_arbeitnow_country_hosts(self):
        for url in ("https://www.arbeitnow.co.uk/jobs/companies/anthropic/staff-engineer-1",
                    "https://www.arbeitnow.ch/jobs/companies/swisspeak/remote-tester-2",
                    "https://www.arbeitnow.com/jobs/companies/x/y-3",
                    "https://weworkremotely.com/remote-jobs/pinterest-staff-engineer"):
            link = extras.careers_link({"company": "Acme", "url": url})
            self.assertTrue(link is None or "careers page" not in link["label"], url)


# ------------------------------------------------------------------------------------------------ 12. prep questions
class PrepFitsTheJob(unittest.TestCase):
    def test_data_analyst_prep_is_about_data(self):
        for title in ("Data Analyst - Software Engineering", "Analytics Engineer", "Data Analyst, Developer Tools"):
            p = coach.prep_for({"title": title, "company": "X"}, {"role": "Data analyst", "skills": []})
            joined = " ".join(p["questions"])
            self.assertNotIn("code review", joined, title)
            self.assertNotIn("bug or outage", joined, title)
            self.assertIn("analysis", joined, title)

    def test_engineer_prep_still_engineering(self):
        p = coach.prep_for({"title": "Software Engineer", "company": "X"}, {"role": "Software engineer", "skills": []})
        self.assertIn("bug or outage", " ".join(p["questions"]))


# ------------------------------------------------------------------------------------------------ 37. wrong-type jobs
class WrongTypeJobsFiltered(PoolCase):
    POOL = [_job(1, "Assistant Sales Manager - Next Sourcing - 12 Months Fixed Term Contract",
                 "Leicester, Leicestershire, United Kingdom", company="Next"),
            _job(2, "Sales Assistant - Leicester Highcross", "Leicester, Leicestershire, United Kingdom",
                 company="Boots"),
            _job(3, "Register your interest - New Store Opening Leicester", "Leicester, United Kingdom",
                 company="M&S"),
            _job(4, "Business Development Representative (Audit/Accounting Experience)", "London, England",
                 company="FloQast"),
            _job(5, "FloQast is Where Accountants Work - Submit Your Resume!", "London, England", company="FloQast"),
            _job(6, "Management Accountant", "London, United Kingdom", company="Acme")]

    def test_role_hit(self):
        self.assertLess(matcher._role_hit("retail assistant",
                                          "Assistant Sales Manager - Next Sourcing - 12 Months Fixed Term Contract"),
                        0.99)
        self.assertLess(matcher._role_hit("accountant",
                                          "Business Development Representative (Audit/Accounting Experience)"), 0.5)
        self.assertTrue(matcher.not_a_vacancy("Register your interest - New Store Opening Worcester Blackpole"))
        self.assertTrue(matcher.not_a_vacancy("FloQast is Where Accountants Work - Submit Your Resume!"))
        self.assertFalse(matcher.not_a_vacancy("Management Accountant"))

    def test_retail_assistant_search(self):
        r = self.say("Retail assistant jobs in Leicester")
        titles = [t for t, _ in self.shown(r)]
        self.assertFalse(any("Sales Manager" in t or "Register" in t for t in titles), titles)

    def test_accountant_search(self):
        r = self.say("Accountant jobs in London")
        titles = [t for t, _ in self.shown(r)]
        self.assertEqual(titles, ["Management Accountant"], r["text"])


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------------------------------------------ reviewer fixes
class ReviewPerthScotland(PoolCase):
    POOL = [_job(1, "Staff Nurse", "Perth Royal Infirmary, Perth, PH1 1NX", company="NHS Tayside"),
            _job(2, "Staff Nurse", "Perth, PH2 8DQ", company="Care Co"),
            _job(3, "Registered Nurse", "Perth, WA, Australia", company="WA Health"),
            _job(4, "Staff Nurse", "Perth", company="NHS Tayside B", source="NHS Jobs")]

    def test_scottish_postcode_counts_for_perth_scotland(self):
        self.assertTrue(places.in_place("Perth Royal Infirmary, Perth, PH1 1NX", "Perth, Scotland"))
        self.assertTrue(places.in_place("Perth, PH2 8DQ", "Perth, Scotland"))
        self.assertFalse(places.in_place("Perth, WA, Australia", "Perth, Scotland"))
        self.assertTrue(agent._in_place({"location": "Perth", "source": "NHS Jobs"}, "Perth, Scotland"))
        self.assertFalse(agent._in_place({"location": "Perth", "source": "Greenhouse · X"}, "Perth, Scotland"))

    def test_search(self):
        r = self.say("Nurse jobs in Perth, Scotland")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 3, r["text"])
        self.assertFalse(any("Australia" in loc for loc in locs))


class ReviewRoleHits(unittest.TestCase):
    def test_assistant_to_is_an_assistant(self):
        for t in ("Executive Assistant to the Managing Director", "PA to the Director",
                  "Research Assistant to Principal Investigator"):
            role = "executive assistant" if t.startswith("Exec") else ("pa" if t.startswith("PA") else "research assistant")
            self.assertGreaterEqual(matcher._role_hit(role, t), 0.99, t)

    def test_talent_jobs_are_vacancies(self):
        self.assertFalse(matcher.not_a_vacancy("Talent Community Manager"))
        self.assertFalse(matcher.not_a_vacancy("Senior Recruiter, Talent Community"))
        self.assertFalse(matcher.not_a_vacancy("Talent Network Lead"))
        self.assertTrue(matcher.not_a_vacancy("Join our Product Talent Community!"))
        self.assertTrue(matcher.not_a_vacancy("Healthcare Support Worker - Talent Pool"))

    def test_support_manager_is_not_a_product_manager(self):
        self.assertLess(matcher._role_hit("product manager", "Product Support Manager"), 0.99)
        self.assertLess(matcher._role_hit("product manager", "Product Marketing Manager"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("product manager", "Senior Product Manager, Payments"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("customer success manager", "Customer Success Manager"), 0.99)

    def test_institutional_sales_is_not_retail(self):
        self.assertLess(matcher._role_hit("retail assistant", "Institutional Sales Associate, Crypto Ecosystem"), 0.99)
        self.assertLess(matcher._role_hit("retail assistant", "FX Sales Associate"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("retail assistant", "Sales Associate - V S Oxford Street"), 0.99)


class ReviewWales(unittest.TestCase):
    def test_welsh_towns_and_counties(self):
        for loc in ("Aberystwyth, SY23 1ER, United Kingdom", "Aberystwyth, Dyfed", "Llanelli", "Llandudno",
                    "Llantrisant, Mid Glamorgan", "Llansamlet, Swansea", "Holyhead, Anglesey",
                    "Haverfordwest, Pembrokeshire"):
            self.assertEqual(places.location_nation(loc), "wales", loc)
        self.assertEqual(places.location_nation("Shrewsbury, SY1 3QR, United Kingdom"), "england")


class ReviewCareKinds(unittest.TestCase):
    def test_not_care_homes(self):
        self.assertNotEqual(extras.employer_kind("Bright Horizons Childcare", "Greenhouse", "Nursery nurse"), "care")
        self.assertEqual(extras.employer_kind("Mersey Care", "NHS Jobs", "Nurse"), "nhs")
        self.assertEqual(extras.employer_kind("Mersey Care NHS Foundation Trust", "NHS Jobs", "Nurse"), "nhs")
        self.assertEqual(extras.employer_kind("Primary Care Network", "NHS Jobs", "Nurse"), "nhs")
        self.assertEqual(extras.employer_kind("Sunrise Care Homes", "NHS Jobs", "Nurse"), "care")


class ReviewWesternAustralia(unittest.TestCase):
    def test_wa_with_australian_postcode(self):
        self.assertTrue(places.in_country("Bunbury, WA 6230", "Australia"))
        self.assertFalse(places.in_country("Bunbury, WA 6230", "United States"))
        self.assertTrue(places.in_country("Kirkland, WA 98033", "United States"))
        self.assertFalse(places.in_country("Kirkland, WA 98033", "Australia"))


class ReviewAggregators(unittest.TestCase):
    def test_muse_and_adzuna_are_aggregators(self):
        self.assertTrue(sources.is_aggregator({"source": "Adzuna"}))
        self.assertTrue(sources.is_aggregator({"source": "The Muse"}))
        a = {"id": "1", "title": "Data Analyst", "company": "Monzo", "source": "Adzuna"}
        b = {"id": "gh-1", "title": "Data Analyst", "company": "Monzo", "source": "Greenhouse · Monzo"}
        self.assertEqual([j["source"] for j in sources.merge_jobs([a], [b])], ["Greenhouse · Monzo"])

    def test_remote_top_up_open_to_the_country(self):
        jobs = [{"id": "1", "title": "Teacher", "location": "Remote (North America)"},
                {"id": "2", "title": "Teacher", "location": "Remote (UK)"}]
        got = [j["id"] for j in sources.location_filter(jobs, "Cardiff")]
        self.assertEqual(got, ["2"])


class ReviewRecruiterWords(unittest.TestCase):
    def test_recruiter_jobs_hiring_now_is_a_job_search(self):
        self.assertTrue(agent._recruiter_job_search("recruiter jobs, hiring now"))
        self.assertFalse(agent._recruiter_job_search("Which recruiter hire chef in Manchester?"))

    def test_field_word_kept(self):
        role, _ = extras._parse("recruiters for social work with children in Leeds")
        self.assertIn("social work", role)
        self.assertEqual(extras._NOISE_RE.pattern.count("|that|"), 1)


# ------------------------------------------------------------------------------------------------ Seattle (live report)
class SeattleRetailRecall(unittest.TestCase):
    def test_retail_titles_match(self):
        for t in ("Seasonal Stylist (Retail) (Part-time)", "Retail Sales Floor Support - Downtown Seattle Rack",
                  "Store Associate", "Retail Associate", "Shop Assistant", "Customer Assistant",
                  "Sales Associate"):
            job = {"title": t, "company": "X"}
            self.assertTrue(sources.role_matches("retail assistant", sources.match_title(job)), t)
            self.assertGreaterEqual(matcher.keyword_score({"role": "Retail assistant"}, job)["score"], 70, t)

    def test_office_retail_jobs_do_not(self):
        for t in ("Retail Partnerships Manager", "Retail Selection Intelligence Lead", "Solutions Architect - Retail",
                  "Customer Success Advisor", "Customer Support Advisor", "Account Manager"):
            job = {"title": t, "company": "X"}
            self.assertLess(matcher.keyword_score({"role": "Retail assistant"}, job)["score"], 70, t)


class TemplatePostings(unittest.TestCase):
    def test_placeholders(self):
        for t in ("AMER Template - Sales Associate (Part-Time)", "Sales Associate (Evergreen)",
                  "Evergreen Role - Store Associate", "General Application", "Future Opportunities - Retail",
                  "Talent Pipeline: Store Associate"):
            self.assertTrue(matcher.not_a_vacancy(t), t)
        for t in ("Data Pipeline Engineer", "Evergreen Sales Associate", "Template Designer", "Sales Associate"):
            self.assertFalse(matcher.not_a_vacancy(t), t)


class SeattleLadder(PoolCase):
    POOL = [_job(1, "Sales Associate", "Bellevue, WA", company="A"),
            _job(2, "Sales Associate", "Spokane, WA", company="B"),
            _job(3, "Sales Associate", "Brooklyn, NY, United States", company="C"),
            _job(4, "Sales Associate", "Plaza at Frotenac, St. Louis, MO (10051)", company="D")]

    def test_miles(self):
        self.assertLess(places.miles_between("Bellevue, WA", "Seattle"), 15)
        self.assertGreater(places.miles_between("Brooklyn, NY, United States", "Seattle"), 2000)
        self.assertGreater(places.miles_between("Plaza at Frotenac, St. Louis, MO (10051)", "Seattle"), 1500)
        self.assertGreater(places.miles_between("Alys Beach, Florida, United States", "Seattle"), 2000)
        self.assertTrue(places.in_place("Spokane, WA", "Washington state"))
        self.assertFalse(places.in_place("Washington, DC", "Washington state"))
        self.assertFalse(places.in_place("Brooklyn, NY", "Washington state"))

    def test_nearby_ring_first(self):
        r = self.say("Junior retail assistant jobs in Seattle")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 1, r["text"])
        self.assertIn("Bellevue", locs[0])
        self.assertIn("50 miles", r["text"])

    def test_far_jobs_are_never_top_pick(self):
        r = self.say("Junior retail assistant jobs in Seattle")
        self.say(tap("widen"))
        for job in agent._get_state("round-a").get("ranked") or []:
            if (job.get("miles") or 0) > 60:
                self.assertNotEqual(matcher.fit_tier(job), "🌟 Top pick", job)
                self.assertNotEqual(matcher.fit_tier(job), "✅ Good fit", job)


class SeattleStateRing(PoolCase):
    POOL = [_job(2, "Sales Associate", "Bellingham, WA", company="B"),
            _job(3, "Sales Associate", "Brooklyn, NY, United States", company="C")]

    def test_state_before_country(self):
        r = self.say("Junior retail assistant jobs in Seattle")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 1, r["text"])
        self.assertIn("Bellingham", locs[0])  # ~80 miles: in the state, a move, so never a Top pick
        self.assertIn("Washington state", r["text"])
        self.assertIn("🧳 Relocation", r["text"])
        self.assertNotIn("🌟 Top pick", r["text"])


class UKNationRing(PoolCase):
    POOL = [_job(1, "Staff Nurse", "Aberdeen, AB25 2ZN, United Kingdom", company="A"),
            _job(2, "Staff Nurse", "Newcastle upon Tyne, NE1 4LP, United Kingdom", company="B")]

    def test_city_then_nation_then_uk(self):
        r = self.say("Nurse jobs in Edinburgh")
        locs = [loc for _, loc in self.shown(r)]
        self.assertEqual(len(locs), 1, r["text"])
        self.assertIn("Aberdeen", locs[0])  # ~90 miles, in Scotland; Newcastle is nearer but in England
        self.assertIn("Scotland", r["text"])


class SalaryIsNotYourGap(unittest.TestCase):
    def test_salary_only(self):
        job = {"title": "Sales Associate", "company": "H&M", "location": "Seattle, WA", "created": TODAY,
               "salary": "", "score": 80}
        bd = matcher.fit_breakdown(job, {"role": "Retail assistant", "location": "Seattle"})
        self.assertNotIn("salary", bd["gap"])
        lines = " ".join(matcher.breakdown_lines(bd))
        self.assertNotIn("Biggest gap: the salary", lines)
        self.assertIn("salary range", lines)  # the tip stays


class SeattleFollowUps(unittest.TestCase):
    """Reviewer follow-ups on the Seattle batch."""
    def test_us_town_with_other_state_code(self):
        self.assertGreater(places.miles_between("Kent, OH", "Seattle") or 9999, 1000)
        self.assertFalse(places.in_us_state("Kent, OH", "WA"))
        self.assertGreater(places.miles_between("Bellevue, NE", "Seattle") or 9999, 1000)
        self.assertGreater(places.miles_between("Portland, ME", "Portland, OR") or 9999, 1000)
        self.assertLess(places.miles_between("Kent, WA", "Seattle"), 30)  # the right state still counts
        self.assertTrue(places.in_us_state("Kent, WA", "WA"))
        self.assertLess(places.miles_between("Bellevue, Washington, United States", "Seattle"), 15)

    def test_real_jobs_with_pipeline_or_evergreen(self):
        for t in ("Construction Manager - Pipeline", "Data Engineer (Pipeline)", "Nurse - Evergreen Health",
                  "Caregiver - Evergreen Senior Living", "General Application Developer",
                  "General Application Engineer"):
            self.assertFalse(matcher.not_a_vacancy(t), t)
        for t in ("Sales Associate (Evergreen)", "Evergreen Role - Barista", "Evergreen Requisition: Cashier",
                  "Sales Associate - Evergreen Posting", "Talent Pipeline - Retail", "Candidate Pipeline",
                  "AMER Template - Sales Associate", "General Application", "Retail - General Application"):
            self.assertTrue(matcher.not_a_vacancy(t), t)

    def test_retail_customer_care_assistant(self):
        self.assertGreaterEqual(matcher._role_hit("retail assistant", "Retail Customer Care Assistant"), 0.99)
        self.assertLess(matcher._role_hit("retail assistant", "Customer Care Assistant"), 0.99)

    def test_sales_floor_manager_is_not_an_assistant_job(self):
        self.assertLess(matcher._role_hit("retail assistant", "Sales Floor Manager"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("retail assistant", "Sales Floor Associate"), 0.99)

    def test_welsh_and_scottish_places_are_in_the_uk(self):
        for loc in ("Aberystwyth SY23", "Deeside CH5", "Llandudno"):
            self.assertTrue(places.in_country(loc, "wales"), loc)
        self.assertFalse(places.in_country("Chester CH1", "wales"))
        self.assertFalse(places.in_country("Boston, New England", "england"))
