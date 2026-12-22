"""cv_reader: which job, town and level a pasted CV says, and None (so the agent asks) when it doesn't."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import cv_reader as c  # noqa: E402

TODAY = dt.date(2026, 12, 22)


def read(text):
    return c.read(text, lambda s: agent._resolve_place(s), TODAY)


class RoleTest(unittest.TestCase):
    def role(self, text):
        return str(read(text)["role"]).lower()

    def test_stated_target_beats_the_current_job(self):
        r = read("Hannah Osei\nCoventry | hannah@example.com\nCAREER CHANGE: seeking a Junior UX Designer role\n"
                 "After 8 years teaching geography I'm retraining.\nPREVIOUS CAREER\nTeacher of Geography\nStoke Heath Academy, 2018 - 2026")
        self.assertEqual(r["role"].lower(), "ux designer")
        self.assertEqual(r["level"], "junior")  # 8 years of teaching is no UX experience

    def test_field_named_as_a_move(self):
        self.assertEqual(self.role("Grace Kim\nVancouver, BC\ngrace@example.com\nElementary teacher looking for a move into instructional design.\n"
                                   "Employment\nGrade 4 Teacher, public schools, September 2018 - present"), "instructional designer")

    def test_a_surname_is_never_the_job(self):
        for name, job in (("Taylor Cook", "Data analyst"), ("Mason Baker", "Electrician"), ("Stuart Mason", "Plumber")):
            self.assertEqual(self.role(f"{name}\nLeeds\nx@example.com\n\nExperience\n{job}, Northway Group, 2021 - present"), job.lower())

    def test_an_employer_is_never_the_job(self):
        self.assertIn("electrician", self.role("Stuart Mason\nstu@example.com\nExperience\n"
                                               "Bakers & Cooks Ltd - Maintenance Electrician - 2019 on\nJ. Butcher & Sons - Electrician - 2011 to 2019"))

    def test_references_line_is_not_a_title(self):
        self.assertEqual(self.role("Gary Pettifer\n12 years in Kettering - references from two head teachers\ng@example.com\nWORK\n"
                                   "2019 to date. Site Manager at Ashgrove Primary Academy."), "site manager")

    def test_years_as_a_job_in_the_summary(self):
        self.assertEqual(self.role("Liam Foster\nPlymouth 07700 900238 liam@example.com\n"
                                   "Leaving the Royal Navy after 7 years as a Marine Engineering Technician. Looking for work in Plymouth.\n"
                                   "Before joining: kitchen porter, 2018."), "marine engineering technician")


class LevelTest(unittest.TestCase):
    CV = "Sam Reed\nLeeds\nsam@example.com\n\nExperience\n{}\n\nSkills\nteamwork"

    def level(self, jobs):
        r = read(self.CV.format(jobs))
        return r["level"], r["years"]

    def test_dates_give_the_level(self):
        self.assertEqual(self.level("Accountant, Orchid Ltd, March 2025 - present")[0], "junior")
        self.assertEqual(self.level("Accountant, Orchid Ltd, March 2023 - present")[0], "mid")
        self.assertEqual(self.level("Accountant, Orchid Ltd, March 2018 - present")[0], "senior")

    def test_short_number_dates(self):
        self.assertEqual(self.level("11/23 – date    Tram Driver, city light rail")[0], "mid")

    def test_internship_is_not_counted(self):
        lv, yrs = self.level("Pharmacist, Wattle Street\nAug 2025 – current\nIntern Pharmacist, Wattle Street\nJul 2023 – Jul 2025")
        self.assertEqual(lv, "junior")
        self.assertLess(yrs, 2)

    def test_primary_school_is_not_march(self):
        self.assertAlmostEqual(self.level("Teaching Assistant, Oakridge Primary — Sept 2024 - now")[1], 2.3, delta=0.1)

    def test_last_two_years_is_not_the_total(self):
        self.assertEqual(self.level("Van Driver, Fenland\n03/2018 - present\n- no accidents in the last 2 years")[0], "senior")

    def test_years_in_another_job_do_not_count(self):
        self.assertNotEqual(self.level("Web developer, freelance, Jul 2026 - now\nBefore that I worked in a phone shop for three years.")[0], "mid")

    def test_receptionist_years_do_not_make_a_payroll_expert(self):
        self.assertEqual(self.level("Payroll Administrator\nWestlea (January 2024 to present)\nReceptionist\nDental practice (2017 - 2023)")[0], "mid")


class PlaceTest(unittest.TestCase):
    def city(self, top):
        p = read(f"Sam Reed\n{top}\nsam@example.com\n\nExperience\nAccountant, Orchid Ltd, March 2023 - present")["place"] or {}
        return p.get("city"), p.get("country")

    def test_towns(self):
        for top, want in (("Perth WA", ("Perth", "Australia")), ("Perth, Scotland", ("Perth", "United Kingdom")),
                          ("Berlin-Neukölln", ("Berlin", "Germany")), ("Singapore", ("Singapore", "Singapore")),
                          ("14 Heol Isaf, Wrexham LL13", ("Wrexham", "United Kingdom")), ("Halifax, Nova Scotia", ("Halifax", "Canada")),
                          ("Halifax, West Yorkshire", ("Halifax", "United Kingdom"))):
            got = self.city(top)
            self.assertEqual((str(got[0]).split(",")[0], got[1]), want, top)

    def test_pronouns_are_not_a_place(self):
        self.assertEqual(self.city("She/Her · 2nd\nToronto, Ontario, Canada · Contact info")[0].split(",")[0], "Toronto")

    def test_no_place_is_none(self):
        self.assertEqual(self.city("07700 900111"), (None, None))


class IsCvTest(unittest.TestCase):
    def test_cvs(self):
        self.assertTrue(c.is_cv("Jayden Holt\nSunderland\n07700 900719\njayden@example.com\n\nI left school this summer (GCSEs: English 4). "
                                "I want any job in a shop.\n\nHobbies: football, gaming"))
        self.assertTrue(c.is_cv("Noor. 19.\nlooking for barista job, no paid experience yet. helped on a charity coffee stall all summer.\n"
                                "noor@example.com\nfinished college June: A levels in art + psychology\nfree any day"))

    def test_not_cvs(self):
        for t in ("looking for a marketing job in Leeds", "hi", "I want a job in London, I have 5 years experience in retail and I like people",
                  "We are looking for a Chef to join our team in Leeds.\nExperience\nYou will cook.\nQualifications\nNVQ 2\n2024 - 2026 contract\n"
                  "How to apply\nEmail jobs@example.com", "marketing or design\nin London\nor maybe Leeds"):
            self.assertFalse(c.is_cv(t), t[:50])

    def test_a_cv_that_says_so_is_never_taken_for_an_advert(self):
        cv = ("Curriculum vitae\n\nName: Hamish Drummond\nAddress: Perth, Western Australia\nEmail: hamish@example.com\n\n"
              "Position sought: Senior Geotechnical Engineer\n\nQualifications\nMSc Soil Mechanics (2014)\n\nEmployment record\n"
              "Geotechnical Engineer, Northway, 2019 - present\nResponsibilities: site work. Requirements: travel. Benefits of the role: variety.\n" * 1)
        self.assertTrue(c.says_cv(cv))
        self.assertTrue(agent._is_cv_paste(cv))
        self.assertFalse(c.says_cv("Chef wanted\nWe are looking for a chef to join our team\njobs@example.com"))

    def test_a_signed_message_is_not_a_cv_and_the_name_is_not_a_town(self):
        for t, town in (("Hi there,\nI'm looking for work in Leeds as a barista please, part time, call me on 07700 900123.\nI left school in 2024.\nThanks\nSam", "Leeds"),
                        ("Hello,\nI am looking for warehouse work in Bradford.\nI have done my GCSEs.\nPhone 07700 900123\nThank you\nAli", "Bradford")):
            self.assertFalse(agent._is_cv_paste(t))
            self.assertEqual(read(t)["place"]["city"], town)

    def test_an_advert_laid_out_like_a_cv(self):
        self.assertFalse(agent._is_cv_paste(
            "Senior Chef de Partie\nThe Ivy, Leeds\n\nExperience:\nAt least 2 years in a busy kitchen\nBenefits:\nMeals on duty\nTraining:\n"
            "Full training given\nEmail your CV to chef@ivy.example\nClosing date 5 January 2027\nInterviews 2026 - 2027 season"))

    def test_never_slow_or_crashing_on_odd_text(self):
        import time
        for t in ("a" * 30000, "2019 - " * 4000, "\n" * 20000, "•·|" * 5000, "Chef " * 5000, "and/or/" * 3000, "01/20 - " * 3000, "A B " * 5000,
                  "a" + " " * 19000 + "b\nc", "(" * 19000 + "\nx"):
            t0 = time.perf_counter()
            c.is_cv(t), read(t)
            self.assertLess(time.perf_counter() - t0, 2, t[:10])


class SecondReviewTests(unittest.TestCase):
    def test_i_live_in_beats_the_name_at_the_end(self):
        for t in ("Hello,\nI want a job as a barista.\nI live in Leeds and left school in 2024.\nsam@example.com\nSam",
                  "Hello,\nI want a job as a barista, I'm based in Leeds.\nI left school in 2024.\nsam@example.com\nSam"):
            self.assertEqual(read(t)["place"]["city"], "Leeds")
        self.assertIsNone(read("Hello,\nI want a job as a barista.\nI left school in 2024.\nsam@example.com\nSam")["place"])

    def test_i_live_in_stops_at_the_end_of_the_line(self):
        t = "Sam Lee\nBarista\nsam@example.com\nCosta, York 2019 - present\nI live in Hull\nSkills\nCoffee"
        self.assertEqual(read(t)["place"]["city"], "Hull")

    def test_a_cv_about_training_or_interviews_is_not_an_advert(self):
        top = "Dana Cole\ndana@example.com | 07700 900123 | Leeds\n\nExperience\nChef, Ivy, 2019 - Present\n"
        for lines in ("- Kept at least 2 years of food safety records\n- Full training given to new starters\n",
                      "- Training provided to 40 staff\n- Held interviews on Fridays\n"):
            cv = top + lines + "\nEducation\nBA Business 2018\n\nSkills\nExcel"
            self.assertFalse(c.is_advert(cv))
            self.assertTrue(agent._is_cv_paste(cv))


if __name__ == "__main__":
    unittest.main()
