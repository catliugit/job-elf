"""CV handling: a pasted CV keeps the user's answers and only adds skills. Offline: search is mocked."""
import unittest

import agent
from test_qa_conversations import S, Base, tap

DATA_CV = ("Jane Smith - Data Analyst\nLondon, UK\njane.smith@example.com\n\nPROFILE\n"
           + "Data analyst with 3 years of experience turning business data into dashboards for commercial teams. " * 6
           + "\nEXPERIENCE\nData Analyst, Acme Retail, London (2022 - present)\n"
           + "\nSKILLS: SQL, Python, Tableau, Power BI, Looker, dbt, Snowflake, Excel")
ENG_CV = ("Rahul Mehta - Senior Software Engineer\nBangalore, India\nrahul@example.com\n\nSUMMARY\n"
          + "Backend engineer building payment platforms and reliable services for millions of users. " * 4
          + "\nSKILLS: Java, Go, Kubernetes, Docker, AWS, Git, Linux, CI/CD")
NURSE_CV = ("Priya Patel - Registered Nurse\nManchester, United Kingdom\n\nPROFILE\n"
            + "Registered nurse with 6 years in acute NHS wards, calm under pressure and caring. " * 5
            + "\nSKILLS: Patient care, Safeguarding, NMC, Phlebotomy")
INTAKE = ("hi", "Europe", "United Kingdom", "London", "Data & AI", "Data analyst", "2-4 years")


class CvProfileTests(unittest.TestCase):
    def test_role_from_header_not_name(self):
        self.assertEqual(agent._cv_role(DATA_CV), "Data analyst")
        self.assertEqual(agent._cv_role(ENG_CV), "Software engineer")
        self.assertEqual(agent._cv_role("Tom Lee, UX / Product Designer, Berlin\n" + "x " * 200), "Product designer")

    def test_skills_from_whole_cv_and_no_places(self):
        p = agent._cv_profile(ENG_CV)
        self.assertIn("Kubernetes", p["skills"])
        self.assertNotIn("Bangalore", p["skills"])
        self.assertTrue(len(DATA_CV) > agent._CV_MAX_CHARS)
        self.assertIn("Snowflake", agent._cv_profile(DATA_CV)["skills"])  # Skills section after char 600


class CvFlowTests(Base):
    def run_intake(self):
        for a in INTAKE:
            self.say(a)
        self.assertEqual(self.step(), "cv")

    def test_cv_at_cv_step_keeps_answers_and_adds_skills(self):
        self.run_intake()
        self.say(DATA_CV)
        req = self.requests[-1]
        self.assertEqual(req["role"], "Data analyst")
        self.assertEqual(req.get("strict_place"), "London")
        self.assertIn("Snowflake", req["skills"])  # from the end of a CV longer than the stored copy
        st = agent._get_state(S)
        self.assertTrue(st.get("cv"))
        self.assertIn("Snowflake", st.get("cv_skills"))

    def test_cv_first_message_uses_title_not_name_and_skips_cv_step(self):
        r = self.say(ENG_CV)
        self.assertIn("software engineer", r["text"].lower())
        self.assertNotIn("Rahul", r["text"])
        self.assertIn("Yes, Bangalore", self.card(r))  # the CV's city is offered ('Search there?'), not assumed
        self.assertFalse(self.requests)
        self.say(tap("intake", "Bangalore"))  # one tap: level is already known from the CV
        self.assertTrue(self.requests)  # never asks for the CV again
        req = self.requests[-1]
        self.assertEqual(req["role"], "Software engineer")
        self.assertIn("Kubernetes", req["skills"])
        self.assertNotIn("Bangalore", req["skills"])

    def test_saved_cv_then_hi_skips_cv_step_and_uses_skills(self):
        self.say("CV: " + "SQL Python Tableau dashboards and reporting. " * 20)
        self.say("hi")
        for a in INTAKE[1:]:
            self.say(a)
        self.assertTrue(self.requests)
        self.assertIn("Tableau", self.requests[-1]["skills"])

    def test_cv_after_results_keeps_role_and_city(self):
        self.run_intake()
        self.say("Skip, show my jobs")
        self.say(DATA_CV.replace("London, UK", "Manchester, United Kingdom"))
        req = self.requests[-1]
        self.assertEqual(req["role"], "Data analyst")
        self.assertEqual(req.get("strict_place"), "London")
        self.assertIn("SQL", req["skills"])
        self.assertEqual(agent._get_state(S).get("city"), "London")

    def test_cv_for_other_role_after_results_says_so_and_keeps_search(self):
        self.run_intake()
        self.say("Skip, show my jobs")
        r = self.say(NURSE_CV)
        req = self.requests[-1]
        self.assertEqual(req["role"], "Data analyst")
        self.assertEqual(req.get("strict_place"), "London")
        self.assertNotIn("Safeguarding", req["skills"])
        self.assertIn("Registered nurse", r["text"])

    def test_cv_kept_when_place_has_no_jobs(self):
        self.run_intake()
        self.search_index.return_value = []
        r = self.say(DATA_CV)
        st = agent._get_state(S)
        self.assertTrue(st.get("cv"))
        self.assertIn("SQL", st.get("cv_skills"))
        self.assertTrue(r.get("metadata"))  # buttons offered


if __name__ == "__main__":
    unittest.main(verbosity=2)
