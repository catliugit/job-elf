"""Round P (launch readiness P1-P7): first-message parsing and honest fit. Offline: the tiny in-memory job index from
Round A replaces the real one; Adzuna, live sources and the LLM are off."""
import unittest

import agent
import matcher
from tests.test_round_a import PoolCase, _job


# ---------------------------------------------------------------------------------- P1. visa/student sentences
class VisaSentenceKeepsTheSearch(PoolCase):
    POOL = [_job(1, "Software Engineer", "London, United Kingdom", company="Monzo"),
            _job(2, "Data Analyst", "Manchester, United Kingdom", company="Auto Trader")]

    def test_sentence_search(self):
        b = agent._sentence_search("International student in Manchester needing sponsorship. Data analyst, SQL and Excel")
        q = matcher.parse_request(b)
        self.assertEqual((q["role"].lower(), q["location"]), ("data analyst", "Manchester"))
        self.assertEqual(q["skills"], ["SQL", "Excel"])
        b = agent._sentence_search("MSc student at UCL, need a Skilled Worker visa. Junior data scientist, Python, PyTorch")
        self.assertEqual(matcher.parse_request(b)["level"], "junior")

    def test_first_message_searches(self):
        r = self.say("I'm an international student in London, need visa sponsor. Software engineer, Python")
        st = agent._get_state("round-a")
        self.assertNotEqual(r["title"], "Job Elf · Which job?", r["text"])
        self.assertEqual(str(st.get("role")).lower(), "software engineer")
        self.assertIn("Python", st.get("skills") or [])


# ---------------------------------------------------------------------------------- P2. career change
class CareerChange(PoolCase):
    POOL = [_job(1, "Marketing Executive", "Leeds, United Kingdom")]

    def test_target_role(self):
        for text, role, loc in (("Teacher to data analyst in Manchester", "data analyst", "Manchester"),
                                ("I want to move into UX design in London", "UX designer", "London"),
                                ("Career change to marketing in Leeds", "marketing", "Leeds"),
                                ("From nurse to software engineering, London", "software engineer", "London"),
                                ("chef switching to project management in Leeds", "project manager", "Leeds")):
            q = matcher.parse_request(text)
            self.assertEqual((q["role"], q["location"]), (role, loc), text)

    def test_not_a_career_change(self):
        q = matcher.parse_request("I'm moving to London, data analyst jobs")
        self.assertEqual((q["role"], q["location"]), ("data analyst", "London"))

    def test_career_is_never_carer(self):
        r = self.say("Career change to marketing in Leeds")
        self.assertNotIn("carer", r["text"].lower())
        self.assertEqual(agent._get_state("round-a").get("role"), "marketing")


# ---------------------------------------------------------------------------------- P3. CV on the results screen
class CVOnResults(PoolCase):
    POOL = [_job(1, "Barista", "Leeds, United Kingdom", company="Costa"),
            _job(2, "Barista", "Leeds, United Kingdom", company="Starbucks")]

    def test_short_about_me_adds_to_the_search(self):
        self.say("barista jobs in Leeds")
        r = self.say("Experienced barista, 3 years at Costa. Latte art, cash handling, customer service, food hygiene.")
        st = agent._get_state("round-a")
        self.assertNotIn("Where do you want to work", r["text"])
        self.assertEqual(str(st.get("role")).lower(), "barista")
        self.assertIn("latte art", [s.lower() for s in st.get("cv_skills") or []])

    def test_a_new_search_is_still_a_search(self):
        self.say("barista jobs in Leeds")
        self.assertFalse(agent._cv_on_results("chef jobs in Leeds", agent._get_state("round-a"),
                                              matcher.parse_request("chef jobs in Leeds")))


# ---------------------------------------------------------------------------------- P4. graduate is a level
class GraduateIsALevel(unittest.TestCase):
    def test_level_not_title(self):
        for text, role, loc in (("grad scheme marketing London", "marketing", "London"),
                                ("just graduated, data analyst in Leeds", "data analyst", "Leeds"),
                                ("I just graduated and want marketing jobs in Leeds", "marketing", "Leeds")):
            q = matcher.parse_request(text)
            self.assertEqual((q["role"], q["location"], q["level"]), (role, loc, "entry"), text)

    def test_no_job_yet(self):
        q = matcher.parse_request("I just graduated, need a job in Leeds")
        self.assertEqual((q["role"], q["location"], q["level"]), (None, "Leeds", "entry"))

    def test_graduate_scheme_search(self):
        for text in ("graduate jobs in Manchester", "grad jobs Manchester", "graduate scheme jobs in London"):
            self.assertEqual(matcher.parse_request(text)["role"], "graduate", text)


# ---------------------------------------------------------------------------------- P5. honest fit with no CV
class HonestFitWithoutCV(unittest.TestCase):
    JOB = {"title": "Data Analyst", "company": "Acme", "location": "Leeds", "created": "", "salary": "£30k",
           "score": 76}

    def test_no_cv(self):
        bd = matcher.fit_breakdown(self.JOB, {"role": "Data analyst", "location": "Leeds"})
        lines = " ".join(matcher.breakdown_lines(bd))
        self.assertNotIn("Biggest gap: none", lines)
        self.assertNotIn("ticks your boxes", lines)
        self.assertIn("Title match. Add your CV to see your gaps.", lines)

    def test_with_cv(self):
        bd = matcher.fit_breakdown(self.JOB, {"role": "Data analyst", "location": "Leeds", "has_cv": True})
        self.assertNotIn("Add your CV", " ".join(matcher.breakdown_lines(bd)))

    def test_unknown_level_senior_role_never_top_pick(self):
        job = {"title": "Senior Data Analyst", "location": "Leeds", "created": "", "description": "SQL Python Excel"}
        s = matcher.keyword_score({"role": "Data analyst", "skills": ["SQL", "Python", "Excel"], "location": "Leeds"},
                                  job)
        self.assertLessEqual(s["score"], 79)
        self.assertNotEqual(matcher.fit_tier({**job, "score": s["score"]}), "🌟 Top pick")
        known = matcher.keyword_score({"role": "Data analyst", "skills": ["SQL", "Python", "Excel"],
                                       "location": "Leeds", "level": "senior"}, job)
        self.assertGreaterEqual(known["score"], 80)  # a senior user still gets it as a Top pick


# ---------------------------------------------------------------------------------- P6. small talk
class SmallTalk(PoolCase):
    POOL = [_job(1, "Staff Nurse", "Leeds, United Kingdom")]

    def test_thanks(self):
        self.say("nurse jobs in Leeds")
        self.assertIn("Anytime! Want to look for more?", self.say("thanks")["text"])

    def test_question_mid_questions(self):
        self.say("hi")
        r = self.say("how much do nurses earn?")
        self.assertIn("Let's find out.", r["text"])
        self.assertNotIn("I can only answer that once", r["text"])


# ---------------------------------------------------------------------------------- P7. apply labels
class ApplyLabels(unittest.TestCase):
    def test_whole_company_name(self):
        self.assertEqual(matcher.apply_label({"company": "Leeds Teaching Hospitals NHS Trust"}),
                         "Apply at Leeds Teaching Hospitals NHS Trust")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------------- eval cluster 1: follow-ups
class FollowUpsKeepTheOtherHalf(PoolCase):
    POOL = [_job(1, "Staff Nurse", "Leeds, United Kingdom", company="A"),
            _job(2, "Pharmacist", "Leeds, United Kingdom", company="B"),
            _job(3, "Paralegal", "Leeds, United Kingdom", company="C"),
            _job(4, "Staff Nurse", "Manchester, United Kingdom", company="D")]

    def _state(self):
        return agent._get_state("round-a")

    def test_new_role_keeps_the_city(self):
        for say, role in (("what about pharmacist?", "pharmacist"), ("try paralegal instead", "paralegal"),
                          ("how about nursing", "nursing"), ("paralegal instead", "paralegal"),
                          ("and for teaching?", "teaching"), ("what about personal trainer?", "personal trainer")):
            with self.subTest(say=say):
                agent.reset_history()
                agent._SENDER_STATE.clear()
                self.say("nurse jobs in Leeds")
                r = self.say(say)
                st = self._state()
                self.assertEqual(str(st.get("role")).lower(), role, r["text"][:200])
                self.assertIn("Leeds", str(st.get("location")) + r["title"], r["title"])
                self.assertNotIn("Where do you want to work", r["text"])

    def test_new_city_keeps_the_role(self):
        for say in ("in Manchester instead", "what about Manchester?", "try Manchester"):
            with self.subTest(say=say):
                agent.reset_history()
                agent._SENDER_STATE.clear()
                self.say("nurse jobs in Leeds")
                r = self.say(say)
                st = self._state()
                self.assertEqual(str(st.get("role")).lower(), "nurse", r["text"][:200])
                self.assertIn("Manchester", str(st.get("location")) + r["title"], r["title"])

    def test_not_a_follow_up(self):
        self.say("nurse jobs in Leeds")
        for say in ("what about salary?", "what about remote?", "try junior"):
            self.assertIsNone(agent._follow_up_search(say, self._state()), say)


# ---------------------------------------------------------------------------------- eval cluster 2: button cap
class ButtonCap(unittest.TestCase):
    def test_cap_keeps_back_and_start_over(self):
        import json
        import cards
        btns = [(f"Option {i}", f"o{i}") for i in range(16)] + [("← Back", "back"), ("🔄 Start over", "start")]
        meta = cards.quick_actions_card("Pick", btns)
        cards.cap_buttons(meta)
        labels = [b["label"] for b in _walk_buttons(json.loads(meta["card_payload"]))]
        self.assertLessEqual(len(labels), cards.MAX_CARD_BUTTONS)
        self.assertIn("← Back", labels)
        self.assertIn("🔄 Start over", labels)
        self.assertIn("Option 0", labels)  # the first choices stay, the tail goes

    def test_per_job_buttons_do_not_count(self):
        import json
        import cards
        btns = [("🎤 Prep me", "p"), ("👎 Not for me", "n")] * 5 + [(f"Option {i}", f"o{i}") for i in range(10)]
        meta = cards.quick_actions_card("Pick", btns)
        cards.cap_buttons(meta)
        self.assertEqual(len(_walk_buttons(json.loads(meta["card_payload"]))), 20)


def _walk_buttons(node):
    out = []
    if isinstance(node, dict):
        if node.get("type") == "button":
            out.append(node)
        for v in node.values():
            out += _walk_buttons(v)
    elif isinstance(node, list):
        for v in node:
            out += _walk_buttons(v)
    return out


class FollowUpWordsInTheQuestions(PoolCase):
    POOL = [_job(1, "Staff Nurse", "Leeds, United Kingdom")]

    def test_how_about_a_place(self):
        self.say("hi")
        r = self.say("how about Leeds?")
        self.assertNotIn("only good at jobs", r["text"])
        self.assertIn("Step 2 · Job", r["text"])  # same as answering 'Leeds'
        self.assertEqual((agent._get_state("round-a").get("intake") or {}).get("city"), "Leeds")
