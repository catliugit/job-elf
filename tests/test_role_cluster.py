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
