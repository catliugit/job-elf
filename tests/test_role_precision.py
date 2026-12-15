"""Judge role-precision clusters (evals/judge/ANALYSIS.md, R2 and R4-R9): a shared generic word (management,
operations, assistant, architect, research, analyst, cloud) is never enough. The head noun and its modifiers
must agree. Each test names the judged example ids."""
import unittest

import matcher

STRONG = 0.99   # a title match ('Job title matches your search')
WEAK = 0.3      # at most this: off-role, never shown even as a weaker match


class Base(unittest.TestCase):
    def off(self, role, title):
        self.assertLessEqual(matcher._role_hit(role, title), WEAK, f"{role!r} vs {title!r}")

    def on(self, role, title):
        self.assertGreaterEqual(matcher._role_hit(role, title), STRONG, f"{role!r} vs {title!r}")


class R2ManagementTrainee(Base):  # ae3691:0, ae3411:0
    def test_management_alone_is_not_the_job(self):
        self.off("management trainee", "Medicines Management Administrator")
        self.off("management trainee", "Inventory Management System Administrator")

    def test_trainee_titles_still_match(self):
        self.on("management trainee", "Management Trainee")
        self.on("management trainee", "Graduate Management Trainee - Retail")

    def test_one_shared_non_head_word_is_another_job(self):
        self.off("operations manager", "Operations Analyst")
        self.off("cloud engineer", "Cloud Sales Manager")
        # the same field stays a partial ('closest') match: 'Data Engineer' for a data analyst (test_ranking_quality)
        self.assertEqual(matcher._role_hit("data analyst", "Data Engineer"), 0.5)
        self.assertLess(matcher._role_hit("waiter", "Waiting List Co-ordinator"), STRONG)
        self.assertLess(matcher._role_hit("plumber", "Plumbing Inspector"), STRONG)


class R4SenTeacher(Base):  # ae3438:0/1/2, ae0928:2
    def test_other_subject_teachers_are_off(self):
        for t in ("Music Teacher", "Maths Teacher", "History Teacher", "Class Teacher"):
            self.off("SEN teacher", t)

    def test_sen_titles_match(self):
        self.on("SEN teacher", "SEN Teacher")
        self.on("SEN teacher", "SEN Teacher - Primary")


class R5Architect(Base):  # ae1266:1, ae1940:0, ae2548:0, ae2568:0
    def test_building_architect_is_the_default(self):
        for t in ("Staff SoC Architect", "Solutions Architect", "Automotive MCU Chip Architect",
                  "Senior Cloud Architect", "Enterprise Architect", "Salesforce Technical Architect"):
            self.off("architect", t)

    def test_building_architects_still_match(self):
        for t in ("Architect", "Project Architect", "Part 2 Architect", "Senior Architect - Residential"):
            self.on("architect", t)

    def test_tech_words_in_the_role_keep_tech_architects(self):
        self.on("solutions architect", "Solutions Architect")
        self.on("cloud architect", "Senior Cloud Architect")


class R6TeacherNotOnlineTutoring(Base):  # ae0258:0, ae4647:0, ae3459:0
    def test_online_esl_gigs_are_off(self):
        self.off("primary teacher", "Looking For Online ESL Teachers")
        self.off("teacher", "Online English Teacher")
        self.off("teacher", "Remote ESL Teacher")

    def test_school_teachers_still_match(self):
        self.on("teacher", "Maths Teacher")
        self.on("teacher", "English Teacher")
        self.on("esl teacher", "Online ESL Teacher")


class R7CareAssistantNotPhysicianAssistant(Base):  # ae1575:0, ae0778:0, ae3436:4
    def test_physician_assistant_is_off(self):
        self.off("care assistant", "Nurse Practitioner or Physician Assistant")
        self.off("healthcare assistant", "Nurse Practitioner or Physician Assistant")

    def test_care_titles_match(self):
        self.on("healthcare assistant", "Healthcare Assistant")
        self.on("care assistant", "Care Assistant - Nights")


class R8ShopAssistantNotWorkFromHomeSales(Base):  # ae0131:0
    def test_work_from_home_sales_is_off(self):
        self.assertLess(matcher._role_hit("retail assistant", "Entry Level Sales Associate - Work From Home"), STRONG)

    def test_shop_floor_still_matches(self):
        self.on("retail assistant", "Retail Sales Associate")
        self.on("shop assistant", "Sales Assistant")


class R9SharedGenericWord(Base):
    def test_researcher_is_not_a_research_nurse(self):  # ae2031:0, ae3017:1, ae3079:0
        self.assertLess(matcher._role_hit("researcher", "Research Nurse"), STRONG)
        self.on("researcher", "UX Researcher")

    def test_financial_analyst_is_not_financial_crime_data(self):  # ae0003:0, ae2080:0, ae2380:0
        self.assertLess(matcher._role_hit("financial analyst", "Financial Crime Data Analyst"), STRONG)
        self.on("financial analyst", "Financial Analyst")
        self.on("financial analyst", "Senior Financial Analyst - FP&A")

    def test_cloud_engineer_is_not_atlassian_cloud(self):  # ae2668:0, ae0744:0
        self.assertLess(matcher._role_hit("cloud engineer", "Senior Atlassian Cloud Engineer"), STRONG)
        self.on("cloud engineer", "Cloud Engineer")
        self.on("cloud engineer", "AWS Cloud Engineer")

    def test_operations_manager_is_not_people_operations(self):
        self.assertLess(matcher._role_hit("operations manager", "People Operations Manager"), STRONG)
        self.assertLess(matcher._role_hit("operations manager", "Product & Engineering Operations Manager"), STRONG)
        self.on("operations manager", "Operations Manager")
        self.on("operations manager", "Warehouse Operations Manager")

    def test_digital_marketing_executive_is_not_sales(self):
        self.assertLess(matcher._role_hit("digital marketing executive", "Senior Digital Marketing Sales Executive"),
                        STRONG)
        self.on("digital marketing executive", "Digital Marketing Executive")


class GateStrictRoleRules(Base):
    """The rest of the judged shared-word matches (ANALYSIS.md 'smaller ones', gate role failures)."""
    def test_physician_assistant_inside_a_longer_title(self):  # ae0778, ae1575, ae3436
        t = "Primary Care Nurse Practitioner or Physician Assistant - 4 days in clinic, 1 day remote"
        self.off("care assistant", t)
        self.off("healthcare assistant", t)

    def test_developer_is_not_content_or_elearning(self):  # ae1042, ae3480, ae4486
        for t in ("EPR E-Learning Developer", "H&S Technical Content Developer", "Content Engineer, Developer Relations"):
            self.off("junior developer", t)
            self.off("developer", t)
        self.off("junior developer", "VIP Business Developer - UK")  # ae1042, ae1349, ae1450
        self.on("developer", "Business Intelligence Developer")
        self.on("junior developer", "Junior Developer")
        self.on("developer", "Python Developer")

    def test_more_shared_words(self):
        self.off("data engineer", "Data Centre Engineer")  # ae2382
        self.on("data engineer", "Data Platform Engineer")
        self.off("tutor", "Clinical Practice Support Tutor")  # ae3474
        self.on("tutor", "Maths Tutor")
        self.off("teaching assistant", "Senior TA Operations Specialist")  # ae3559
        self.on("teaching assistant", "Teaching Assistant")
        self.off("chef", "Cook Helper")  # ae1648
        self.on("chef", "Sous Chef")
        self.off("product manager", "Product & Engineering Operations Manager")  # ae0518
        self.on("product manager", "Senior Product Manager")
        self.off("operations manager", "Strategy & Operations Manager, People & Talent")  # ae0903
        self.off("operations manager", "Insurance Operations Manager - Expert - AI Trainer")  # ae3764
        self.off("account manager", "Senior Account Based Marketing Manager")  # ae3621
        self.on("account manager", "Key Account Manager")
        self.off("architect", "Services Architect 3 - Paris/London")  # ae2568
        self.off("researcher", "Research Operations Lead")  # ae2910
        self.off("social worker", "Mental Health Coordinator & Social Prescribing Link Worker")  # ae3228
        self.on("social worker", "Children's Social Worker")
        self.off("support worker", "Higher Biomedical Support Worker")  # ae4659
        self.off("support worker", "Germ Cell support Worker")
        self.on("support worker", "Mental Health Support Worker")
        self.off("ui designer", "UX / UI Designer – Practical Tutoring & Private Lessons")  # ae4746
        self.on("ui designer", "UI Designer")
        self.off("graduate analyst", "Laboratory Analyst")  # ae1224
        self.on("graduate analyst", "Graduate Analyst")

    def test_recruiter_listings_never_answer_another_job(self):  # ae1147, ae1476, ae2546, ae4086
        self.off("doctor", "Senior Recruitment Consultant - Doctors Division")
        self.off("nurse", "Experienced Travel Nurse & Allied Health Recruiter - 1099 Contractor")
        self.off("account manager", "Remote Full Cycle Recruiter/ Senior Key Account Manager in Recruitment/ Partner")
        self.on("recruiter", "Recruiter")
        self.on("recruitment consultant", "Senior Recruitment Consultant")

    def test_a_named_subject_is_another_teacher_job(self):  # ae3507, ae1815
        self.off("primary teacher", "Teacher of Music (Nasheed)")
        self.off("primary teacher", "Mathematics Teacher (Secondary)")
        self.on("primary teacher", "Primary Teacher")
        self.on("music teacher", "Teacher of Music")


class OnSiteJobsAreNeverRemote(unittest.TestCase):  # ae0131, ae2461, ae2755, ae2907: onsite_role_shown_remote
    def score(self, role, title, loc):
        return matcher.keyword_score({"role": role, "skills": [], "location": None},
                                     {"title": title, "description": "", "location": loc})["score"]

    def test_remote_sales_associate_is_off_for_a_shop_job(self):
        self.assertLess(self.score("shop assistant", "Sales Associate", "Remote"), 55)
        self.assertLess(self.score("retail assistant", "Outbound Sales Associate", "Remote (US)"), 55)
        self.assertLess(self.score("sales assistant", "Senior Sales Associate", "Anywhere"), 55)

    def test_shop_job_in_a_shop_still_counts(self):
        self.assertGreaterEqual(self.score("shop assistant", "Sales Assistant", "London"), 70)


class DistinctSpecialismsHaveNoParent(unittest.TestCase):  # R4: ae3438, ae0928; ae1423, ae3179
    def test_no_parent_widen(self):
        import agent
        self.assertIsNone(agent._parent_role("SEN teacher", "teacher"))
        self.assertIsNone(agent._parent_role("send teacher", "teacher"))
        self.assertIsNone(agent._parent_role("mental health nurse", "nurse"))
        self.assertEqual(agent._parent_role("physics teacher", "teacher"), "physics")


if __name__ == "__main__":
    unittest.main()
