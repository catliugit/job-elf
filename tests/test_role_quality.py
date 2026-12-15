"""Role-matching quality (QA 'roles' cluster): no substring title fits, no generic broader-role fallback,
70%+ promise kept everywhere, sensible skill gaps and people to contact. Offline."""
import re
import json
import unittest
from unittest.mock import patch

import agent
import extras
import matcher
import places
import sources
from test_qa_conversations import Base, make_jobs, tap

S = "qa-user"


class TitleMatchTests(unittest.TestCase):
    def test_substrings_are_not_title_fits(self):
        for role, title in [("Accountant", "Senior Account Executive - Public Sector"),
                            ("Accountant", "Client Account Manager, Large Customer Sales"),
                            ("teacher", "Associate Team Lead Support"),
                            ("Teacher", "Team Lead, DevOps Engineer"),
                            ("marketing manager", "Senior Manager Business Audit | French Market"),
                            ("marketing manager", "Customer Care Manager - French Market"),
                            ("Software engineer", "(ISTQB) Softwaretester / QA Engineer / Test Engineering Manager"),
                            ("Frontend developer", "Senior Business Development Manager"),
                            ("shop manager", "Senior Client Account Manager (Goods - Shopping)"),
                            ("carer", "Customer Care Specialist")]:
            self.assertFalse(sources.role_matches(role, title), (role, title))
            self.assertLess(matcher._role_hit(role, title), 1.0, (role, title))

    def test_real_variants_still_fit(self):
        for role, title in [("Accountant", "Management Accountant"), ("Accountant", "Accounting Manager"),
                            ("Nurse", "Nursing Associate"), ("Nursing", "Staff Nurse"),
                            ("teacher", "Teaching Fellow, Maths Teacher"), ("graphic designer", "Graphic Design Lead"),
                            ("software engineer", "Software Engineering Manager"),
                            ("admin assistant", "Administrator Assistant"), ("Data analyst", "Senior Data Analysts")]:
            self.assertTrue(sources.role_matches(role, title), (role, title))

    def test_accountant_scores_sales_jobs_below_the_top_list(self):
        prof = {"role": "Accountant", "skills": [], "location": None, "level": None}
        sales = matcher.keyword_score(prof, {"title": "Account Executive, Emerging, UK&I", "description": ""})
        acct = matcher.keyword_score(prof, {"title": "Management Accountant", "description": ""})
        self.assertLess(sales["score"], agent.TOP10_MIN_FIT)
        self.assertGreaterEqual(acct["score"], agent.TOP10_MIN_FIT)


class BroaderRoleTests(unittest.TestCase):
    def test_never_falls_back_to_a_generic_head_noun(self):
        for role, generic in [("Store manager", "manager"), ("Care assistant", "assistant"),
                              ("Financial analyst", "analyst"), ("Frontend developer", "developer"),
                              ("Software engineer", "engineer")]:
            self.assertNotIn(generic, agent._broader_roles(role), role)

    def test_keeps_specific_head_nouns_and_families(self):
        self.assertIn("nurse", agent._broader_roles("Mental health nurse"))
        self.assertIn("software engineer", agent._broader_roles("Frontend developer"))

    def test_localize_says_none_instead_of_generic_jobs(self):
        calls = []

        def si(role, place, near=None):  # near: the nearby-towns ring (US cities have one too)
            calls.append(role)
            return [{"id": "1", "location": place}] if role == "manager" else []
        with patch.object(agent.sources, "search_index", side_effect=si):
            self.assertIsNone(agent._localize("Store manager", "New York", "United States"))
        self.assertNotIn("manager", calls)


class FitPromiseTests(Base):
    def test_every_one_is_true_when_more_is_tapped(self):
        # 4 strong jobs, but two are the same company + title: "every one" must mean "more" has nothing left
        self.ranked[:] = make_jobs(4)
        self.ranked[3]["company"], self.ranked[3]["title"] = "Co0", self.ranked[0]["title"]
        r = self.say("Data analyst jobs in London")
        self.assertNotIn('"action":"more"', r["metadata"]["card_payload"])  # nothing held back: no 'more' button
        more = self.say(tap("more"))
        self.assertIn("every live", more["title"])
        self.assertNotIn("Next", more["text"])

    def test_weak_jobs_never_follow_strong_ones(self):
        self.ranked[:] = make_jobs(3) + [dict(j, id="w" + j["id"], title="Weak " + j["title"]) for j in make_jobs(6, score=63)]
        self.say("Data analyst jobs in London")
        for _ in range(3):
            self.assertNotIn("Weak", self.say(tap("more"))["text"])
        self.assertNotIn("Weak", self.say(tap("top10"))["text"])

    def test_top10_reply_is_not_buried_under_extras(self):
        self.ranked[:] = make_jobs(12)
        self.say("Data analyst jobs in London")
        with patch.object(agent, "_auto_extras", return_value="\n\n👥 **People to contact:** x"):
            r = self.say(tap("top10"))
        self.assertNotIn("People to contact", r["text"])
        self.assertIn("Data Analyst 9", r["text"])


class SkillGapTests(unittest.TestCase):
    def test_everyday_spark_is_not_a_skill_gap(self):
        ad = "From the very beginning, we've set out to add a spark to ordinary experiences. Add a Spark to the Ordinary."
        for role, title in [("Barista", "Barista | Manchester"), ("Product designer", "Product Designer")]:
            s = matcher.keyword_score({"role": role, "skills": [], "location": None, "level": None},
                                      {"title": title, "description": ad + " Bring a spark of creativity."})
            self.assertNotIn("Spark", s["missing_skills"], role)

    def test_dev_stack_is_not_a_gap_for_non_tech_roles(self):
        s = matcher.keyword_score({"role": "Graphic designer", "skills": [], "location": None, "level": None},
                                  {"title": "Graphic Designer", "description": "You will work with SQL dashboards and Figma."})
        self.assertNotIn("SQL", s["missing_skills"])
        self.assertIn("Figma", s["missing_skills"])

    def test_real_spark_still_counts_for_data_roles(self):
        s = matcher.keyword_score({"role": "Data engineer", "skills": [], "location": None, "level": None},
                                  {"title": "Data Engineer", "description": "Pipelines in Spark, Airflow and SQL."})
        self.assertIn("Spark", s["missing_skills"])


class PeopleAndDisplayTests(unittest.TestCase):
    def test_financial_analyst_gets_finance_contacts(self):
        names = [i["name"] for i in extras.recruiters_reply("", ["Frasers Group"], default_role="Financial analyst",
                                                            default_city="Edinburgh")["items"]]
        self.assertTrue(names)
        self.assertTrue(all(re.search(r"Financ|Accountan|Account", n) for n in names), names)  # finance desks only
        self.assertFalse(any("Technology" in n or "Data" in n for n in names), names)

    def test_source_label_not_doubled(self):
        md = matcher.results_markdown({"role": "Nurse", "location": "Leeds", "mode": "quick match", "matches": [
            {"id": "1", "title": "Nurse", "score": 80, "source": "via Remote OK"}]})
        self.assertNotIn("via ", md)  # source names (Remote OK, Ashby...) mean nothing to most users
        self.assertIn("Salary not listed", md)

    def test_birmingham_alabama_is_not_birmingham_uk(self):
        self.assertFalse(places.in_place("Alabama, Birmingham, Montgomery, Dothan, Alabama", "Birmingham", "United Kingdom"))
        self.assertTrue(places.in_place("West Midlands, Birmingham", "Birmingham", "United Kingdom"))
        self.assertTrue(places.in_place("Birmingham, UK", "Birmingham", "United Kingdom"))


if __name__ == "__main__":
    unittest.main()
