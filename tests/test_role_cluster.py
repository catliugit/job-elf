"""Role-check cluster from the 5,000-scenario eval baseline: titles shown for a role they don't match."""
import unittest

import matcher


class FalsePositiveTitles(unittest.TestCase):
    def test_shop_roles_are_not_office_customer_service(self):
        for role in ("sales assistant", "retail assistant"):
            for title in ("Customer Success Advisor", "Customer Service Advisor - Nights", "Customer Service Advisor"):
                self.assertLess(matcher._role_hit(role, title), 0.99, (role, title))
        self.assertGreaterEqual(matcher._role_hit("sales assistant", "Sales Assistant"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("retail assistant", "Customer Assistant"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("retail assistant", "Retail Customer Service Advisor"), 0.99)

    def test_joiner_is_not_join(self):
        for title in ("Freelance Product and Brand Designers – Join Our Network",
                      "Looking For Online ESL Teachers - Remote- Joining Rewards of up to USD $100",
                      "Join AECOM's expanding AECOM Site Survey and Investigation Specialist Team (ASSIST)"):
            self.assertEqual(matcher._role_hit("joiner", title), 0.0, title)
            self.assertLess(matcher._role_hit("site joiner", title), 0.99, title)
        self.assertGreaterEqual(matcher._role_hit("joiner", "Site Joiner"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("joiner", "Joiners needed"), 0.99)

    def test_personal_assistant_is_not_personal_care(self):
        self.assertLess(matcher._role_hit("personal assistant", "Personal Care Assistant"), 0.99)
        self.assertGreaterEqual(matcher._role_hit("personal assistant", "Personal Assistant to the CEO"), 0.99)


class ParseTheRole(unittest.TestCase):
    def test_bracket_kind(self):
        self.assertEqual(matcher.parse_request("receptionist (dental) jobs in Leeds")["role"].lower(),
                         "dental receptionist")

    def test_retrain_as(self):
        q = matcher.parse_request("I'm a warehouse operative but want to retrain as a it support in Leeds")
        self.assertEqual((q["role"].lower(), q["location"]), ("it support", "Leeds"))


class FirstJobIsALevel(unittest.TestCase):
    def test_first_job_prefix(self):
        for text, role in (("first job: accountant in Newcastle", "accountant"),
                           ("first job: junior developer in Reading", "developer"),
                           ("first job: apprentice in United Kingdom", "apprentice"),
                           ("my first job, marketing executive in London", "marketing executive")):
            q = matcher.parse_request(text)
            self.assertEqual(str(q["role"]).lower(), role, text)
            self.assertIn(q["level"], ("entry", "junior"), text)


if __name__ == "__main__":
    unittest.main()


class StaffIsALevelOnlyForTechRoles(unittest.TestCase):
    """'Staff Engineer' is senior; 'Staff Accountant', 'Staff Nurse', 'Staff Pharmacist', 'Staff Writer' are regular
    (often entry-level) jobs that a graduate should see."""
    PLAIN = ("Staff Accountant", "Staff Nurse", "Staff Pharmacist", "Staff Writer", "Staff Auditor",
             "Staff Accountant - Technical Accounting", "Staff Accountant Data Analytics", "Staff Attorney")
    SENIOR = ("Staff Engineer", "Staff Software Engineer", "Staff Product Manager", "Staff Designer",
              "Staff Data Scientist", "Staff Brand Designer")

    def test_plain_staff_jobs_are_ok_for_a_graduate(self):
        for t in self.PLAIN:
            self.assertTrue(matcher.level_ok("entry", t, "accountant"), t)
            self.assertNotRegex(matcher._level_title(t).lower(), r"\bstaff\b", t)

    def test_tech_staff_jobs_stay_senior(self):
        for t in self.SENIOR:
            self.assertFalse(matcher.level_ok("entry", t, "engineer"), t)

    def test_eval_senior_check_agrees(self):
        import os
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals"))
        import agent_eval_checks as chk
        for t in ("Staff Accountant", "Staff Nurse", "Staff Pharmacist", "Staff Writer", "Staff Analyst"):
            self.assertIsNone(chk.SENIOR_RE.search(t), t)
        for t in self.SENIOR:
            self.assertIsNotNone(chk.SENIOR_RE.search(t), t)


class MultiWordSkillsStayWhole(unittest.TestCase):
    """typo-024: 'City & Guilds' is one qualification, never the skills 'City' and 'Guilds'."""
    def test_city_and_guilds_kept_whole(self):
        skills = matcher.parse_request("Graduate plumber jobs in London. I know City & Guilds and Gas Safe")["skills"]
        self.assertIn("City & Guilds", skills)
        self.assertNotIn("City", skills)
        self.assertIn("Gas Safe", skills)

    def test_real_skill_pairs_still_split(self):
        skills = matcher.parse_request("Data analyst jobs in London, SQL & Python")["skills"]
        self.assertIn("SQL", skills)
        self.assertIn("Python", skills)


class EverydayTitlesParse(unittest.TestCase):
    """Gate 'understood' misses: titles the parser didn't know became no role at all."""
    def test_titles_parse(self):
        for text, role in (("support worker in Essex", "support worker"), ("support worker", "support worker"),
                           ("care worker jobs in Leeds", "care worker"),
                           ("senior legal secretary in Dublin", "legal secretary"),
                           ("it support in England", "it support"), ("IT support jobs", "it support"),
                           ("management trainee - Kent", "management trainee"),
                           ("graduate trainee jobs in Leeds", "graduate")):
            got = matcher.parse_request(text).get("role")
            self.assertEqual((got or "").lower() or None, role, text)

    def test_level_still_read(self):
        self.assertEqual(matcher.parse_request("senior legal secretary in Dublin")["level"], "senior")
        self.assertEqual(matcher.parse_request("management trainee - Kent")["level"], "entry")

    def test_not_a_role(self):
        for text in ("I need visa support", "support", "worker"):
            self.assertIsNone(matcher.parse_request(text).get("role"), text)
