"""People to contact for each top job (extras.contacts_for_jobs / people_reply / recruiters_reply(jobs=...)).
Offline: pure functions on fixture jobs. Links only, nothing is fetched."""
import unittest
import urllib.parse
from unittest import mock

import extras

NHS = {"title": "Staff Nurse - Oncology", "company": "The Christie NHS Foundation Trust",
       "url": "https://beta.jobs.nhs.uk/candidate/jobadvert/C9123-26-0001", "source": "NHS Jobs",
       "description": "For informal enquiries contact Jane Example, Ward Manager, jane.example@nhs.net",
       "matched_skills": ["patient care"]}
GP = {"title": "Practice Nurse", "company": "New Islington Medical Practice",
      "url": "https://beta.jobs.nhs.uk/candidate/jobadvert/A1", "source": "NHS Jobs"}
SCHOOL = {"title": "Teacher of Maths", "company": "Holte School",
          "url": "https://teaching-vacancies.service.gov.uk/jobs/teacher-of-maths-holte", "source": "Teaching Vacancies",
          "employer_url": "https://www.holte.example.sch.uk"}
SCHOOL_NO_SITE = {"title": "Teaching Assistant", "company": "Oakfield Primary Academy",
                  "url": "https://teaching-vacancies.service.gov.uk/jobs/ta-oakfield", "source": "Teaching Vacancies"}
RETAIL = {"title": "Customer Assistant - Scanning, Leeds", "company": "Morrisons",
          "url": "https://eicg.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/MorrisonsJobs/job/12345",
          "source": "Morrisons"}
HOSP = {"title": "Chef de Partie", "company": "Greene King", "url": "https://jobs.smartrecruiters.com/GreeneKing/744",
        "source": "smartrecruiters"}
TECH = {"title": "Senior Product Designer", "company": "Monzo", "url": "https://boards.greenhouse.io/monzo/jobs/123",
        "source": "greenhouse", "matched_skills": ["Figma", "user research"]}
WORKDAY = {"title": "Service Colleague", "company": "Asda",
           "url": "https://asda.wd103.myworkdayjobs.com/en-GB/AsdaJobs/job/Crewe/Service-Colleague_R1", "source": "asda"}
AGG = {"title": "Data Analyst", "company": "Acme Widgets Ltd", "url": "https://remotive.com/remote-jobs/data/1",
       "source": "remotive", "description": "We use SQL and Tableau daily."}


def _kw(link):
    return urllib.parse.parse_qs(urllib.parse.urlparse(link).query)["keywords"][0]


class KindTests(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(extras.employer_kind(NHS["company"], NHS["source"], "nurse", NHS["url"]), "nhs")
        self.assertEqual(extras.employer_kind("Leeds Teaching Hospitals NHS Trust"), "nhs")
        self.assertEqual(extras.employer_kind(SCHOOL["company"], SCHOOL["source"]), "school")
        self.assertEqual(extras.employer_kind("Oasis Academy Leeds"), "school")
        self.assertEqual(extras.employer_kind("Sunrise Care Homes Ltd", "", "care assistant"), "care")
        self.assertEqual(extras.employer_kind("Morrisons"), "retail")
        self.assertEqual(extras.employer_kind("Small Shop Ltd", "", "sales assistant"), "retail")
        self.assertEqual(extras.employer_kind("Greene King"), "hospitality")
        self.assertEqual(extras.employer_kind("Monzo", "", "product designer"), "tech")
        self.assertEqual(extras.employer_kind("Law Firm LLP", "", "paralegal"), "general")


class CareersLinkTests(unittest.TestCase):
    def test_from_ats_urls(self):
        self.assertEqual(extras.careers_link(TECH)["link"], "https://boards.greenhouse.io/monzo")
        self.assertEqual(extras.careers_link(HOSP)["link"], "https://jobs.smartrecruiters.com/GreeneKing")
        self.assertEqual(extras.careers_link(RETAIL)["link"],
                         "https://eicg.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/MorrisonsJobs")
        self.assertEqual(extras.careers_link(WORKDAY)["link"], "https://asda.wd103.myworkdayjobs.com/AsdaJobs")
        self.assertEqual(extras.careers_link({"company": "X", "url": "https://jobs.lever.co/acme/abc"})["link"],
                         "https://jobs.lever.co/acme")
        self.assertEqual(extras.careers_link({"company": "X", "url": "https://careers.acme.com/job/9"})["link"],
                         "https://careers.acme.com")
        self.assertEqual(extras.careers_link({"company": "Brex", "url": "https://www.brex.com/careers/898?gh_jid=1"})
                         ["link"], "https://www.brex.com/careers")

    def test_employer_site_wins(self):
        self.assertEqual(extras.careers_link(SCHOOL)["link"], "https://www.holte.example.sch.uk")

    def test_search_fallback_for_aggregators_and_nhs(self):
        for job in (AGG, NHS, SCHOOL_NO_SITE):
            link = extras.careers_link(job)
            self.assertTrue(link["link"].startswith("https://www.google.com/search?q="), job)
            self.assertIn(urllib.parse.quote(f'"{job["company"]}"'), link["link"])
            self.assertNotIn(" ", link["link"])
        self.assertIn("recruitment%20team", extras.careers_link(NHS)["link"])


class MessageTests(unittest.TestCase):
    def test_length_and_content(self):
        m = extras.outreach_message("Staff Nurse", "The Christie NHS Foundation Trust", "patient care", "nurse", "nhs")
        self.assertLessEqual(len(m), 300)
        self.assertIn("Staff Nurse", m)
        self.assertIn("The Christie NHS Foundation Trust", m)
        self.assertIn("patient care", m)
        self.assertIn("[Your name]", m)
        for flattery in ("amazing", "incredible", "huge fan", "dream company", "passionate about your"):
            self.assertNotIn(flattery, m.lower())

    def test_very_long_inputs_still_fit(self):
        m = extras.outreach_message("Band 6 Senior Staff Nurse " * 8, "University Hospitals of Somewhere " * 6,
                                    "intravenous therapy and complex wound care management " * 3, "nurse", "nhs")
        self.assertLessEqual(len(m), 300)
        self.assertTrue(m.startswith("Hi, I'm applying for the "))

    def test_no_skill_uses_role(self):
        m = extras.outreach_message("Retail Assistant", "Next", None, "retail assistant", "retail")
        self.assertIn("experience as a retail assistant", m)
        self.assertIn("follow up on my application", m)

    def test_job_title_noise_is_cleaned(self):
        self.assertEqual(extras.clean_title("Online Irish Language teacher-ID:1078504"), "Online Irish Language teacher")
        self.assertEqual(extras.clean_title("Lehrer (all genders)"), "Lehrer")
        self.assertEqual(extras.clean_title("Data Analyst [Remote]"), "Data Analyst")
        m = extras.outreach_message("UX/UI Designer (m/w/d)", "Sectionheroes", None, "UX designer", "tech")
        self.assertIn("UX/UI Designer role", m)
        self.assertIn("as a UX designer", m)  # acronyms keep their case
        self.assertIn("as an engineer", extras.outreach_message("Engineer", "X", None, "Engineer", "tech"))

    def test_plural_labels(self):
        self.assertEqual(extras._plural("Head of Design"), "Heads of Design")
        self.assertEqual(extras._plural("Engineering Manager"), "Engineering Managers")

    def test_top_skill_only_from_the_job(self):
        self.assertEqual(extras.top_skill(TECH, ["SQL"]), "Figma")
        self.assertEqual(extras.top_skill(AGG, ["Python", "SQL"]), "SQL")  # in the advert text
        self.assertIsNone(extras.top_skill(SCHOOL, ["SQL"]))  # never a skill the job doesn't mention
        self.assertIsNone(extras.top_skill(AGG, ["C"]))  # 'C' must be a whole word


class ContactsTests(unittest.TestCase):
    def test_per_job_contacts(self):
        got = extras.contacts_for_jobs([NHS, SCHOOL, RETAIL, HOSP, TECH], role=None, skills=["SQL"], limit=5)
        self.assertEqual([c["kind"] for c in got], ["nhs", "school", "retail", "hospitality", "tech"])
        by = {c["kind"]: c for c in got}
        # NHS: link to the advert (never extract the named person), recruitment + ward manager searches
        self.assertEqual(by["nhs"]["advert_contact"]["link"], NHS["url"])
        self.assertEqual([_kw(l["link"]) for l in by["nhs"]["linkedin"]],
                         ['"The Christie NHS Foundation Trust" recruitment',
                          '"The Christie NHS Foundation Trust" ward manager'])
        self.assertEqual([_kw(l["link"]) for l in by["school"]["linkedin"]],
                         ['"Holte School" headteacher', '"Holte School" school business manager'])
        self.assertEqual(_kw(by["retail"]["linkedin"][1]["link"]), '"Morrisons" store manager')
        self.assertEqual(_kw(by["hospitality"]["linkedin"][1]["link"]), '"Greene King" head chef')
        self.assertEqual(_kw(by["tech"]["linkedin"][0]["link"]), '"Monzo" recruiter')
        self.assertEqual(_kw(by["tech"]["linkedin"][1]["link"]), '"Monzo" Head of Design')
        self.assertIsNone(by["retail"]["advert_contact"])
        for c in got:
            self.assertLessEqual(len(c["message"]), 300)
            self.assertIn(c["company"], c["message"])
            for l in c["linkedin"]:
                self.assertTrue(l["link"].startswith("https://www.linkedin.com/search/results/people/?keywords="))
        self.assertIn("Figma", by["tech"]["message"])
        self.assertNotIn("SQL", by["school"]["message"])

    def test_no_personal_data_leaks(self):
        got = extras.contacts_for_jobs([NHS])
        blob = repr(got)
        self.assertNotIn("Jane", blob)
        self.assertNotIn("@nhs.net", blob)

    def test_gp_practice_gets_practice_manager(self):
        c = extras.contacts_for_jobs([GP], role="practice nurse")[0]
        self.assertEqual(_kw(c["linkedin"][1]["link"]), '"New Islington Medical Practice" practice manager')

    def test_one_entry_per_company_and_limit(self):
        jobs = [TECH, dict(TECH, title="Product Designer"), RETAIL, HOSP, NHS]
        got = extras.contacts_for_jobs(jobs)
        self.assertEqual([c["company"] for c in got], ["Monzo", "Morrisons", "Greene King"])
        self.assertEqual(extras.contacts_for_jobs([]), [])
        self.assertEqual(extras.contacts_for_jobs(None), [])
        self.assertEqual(extras.contacts_for_jobs([{"title": "x"}, "junk"]), [])

    def test_never_fetches(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            extras.people_reply([NHS, TECH, AGG], role="nurse")


class ReplyTests(unittest.TestCase):
    def test_people_reply(self):
        r = extras.people_reply([NHS, SCHOOL, TECH], role="", skills=["Figma"])
        md = r["markdown"]
        self.assertEqual(r["title"], "Job Elf · Who to contact for your top jobs")
        self.assertIn("**1. Staff Nurse - Oncology · The Christie NHS Foundation Trust**", md)
        self.assertIn("Contact named in the advert", md)
        self.assertIn("Message to copy:", md)
        self.assertIn("never scrapes LinkedIn", md)
        self.assertEqual(len(r["contacts"]), 3)

    def test_people_reply_without_jobs_falls_back(self):
        r = extras.people_reply([], role="data analyst", city="London")
        self.assertTrue(r["title"].startswith("Job Elf · LinkedIn searches"))
        self.assertEqual(r["contacts"], [])

    def test_recruiters_reply_with_jobs(self):
        r = extras.recruiters_reply("who should I contact?", ["Monzo"], default_role="product designer",
                                    default_city="London", jobs=[TECH, RETAIL], skills=["Figma"])
        md = r["markdown"]
        self.assertIn("### Who to contact for your top jobs", md)
        self.assertLess(md.index("Who to contact"), md.index("More LinkedIn searches"))
        self.assertEqual(len(r["contacts"]), 2)
        self.assertEqual(len(r["items"]), 5)  # the role-level searches are unchanged
        self.assertTrue(all(i["kind"] == "linkedin_search" for i in r["items"]))

    def test_recruiters_reply_without_jobs_unchanged(self):
        r = extras.recruiters_reply("recruiters for marketing in Leeds")
        self.assertEqual(r["contacts"], [])
        self.assertNotIn("Who to contact", r["markdown"])


if __name__ == "__main__":
    unittest.main()
