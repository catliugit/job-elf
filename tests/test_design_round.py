"""Design-review round: short narration above cards, no telemetry in chat, state-built buttons, honest 'none'
replies with a useful exit, Change search / Start over / Add CV flows, visa intent, fit % trust, and the parse
fixes from the regression suite. Offline: search is mocked (Base) or pure functions are called."""
import asyncio
import json
import unittest

import agent
import matcher
import places
from test_qa_conversations import S, Base, make_jobs, tap


def buttons(r):
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "button":
                out.append(e)
            for k in e.get("children") or []:
                walk(k)
    walk(json.loads((r.get("metadata") or {}).get("card_payload") or "{}").get("root") or {})
    return out


def labels(r):
    return [b["label"] for b in buttons(r)]


class NarrationTests(Base):
    def test_card_reply_has_one_line_narration_and_no_telemetry(self):
        text, meta = asyncio.run(agent.handle_user_query_with_card("Data analyst jobs in London", sender=S,
                                                                   track_usage=False))
        self.assertTrue(meta)
        self.assertNotIn("status:", text)
        self.assertNotIn("Want more?", text)
        self.assertNotIn("https://x/0", text)  # jobs live on the card, not twice
        self.assertIn("Tap **Apply**", text)

    def test_text_only_path_keeps_full_reply_and_one_next_line(self):
        text = asyncio.run(agent.handle_user_query("Data analyst jobs in London", sender=S, track_usage=False))
        self.assertIn("https://x/0", text)
        self.assertNotIn("status:", text)
        self.assertEqual(text.count("👉"), 1)

    def test_question_narration_is_the_question_only(self):
        r = self.say("hi")
        self.assertNotIn("Options:", r["narration"])
        self.assertIn("Where", r["narration"])


class ButtonStateTests(Base):
    def test_results_buttons_at_most_five_and_more_has_live_count(self):
        r = self.say("Data analyst jobs in London")
        sel = [b for b in buttons(r) if "selection" in b["action"]]
        self.assertIn("See 3 more good matches", labels(r))  # 12 jobs, one per company, 3 shown: 3 on the next page
        self.assertIn("Change search", labels(r))
        # Cat's call (14 Dec): keep a visible top list (now Top 20); events and contacts always visible too.
        # 12 good matches here, so the button says so plainly
        self.assertIn("🏆 All 12 good matches (70%+)", labels(r))
        self.assertIn("📅 Events near me", labels(r))
        self.assertIn("👥 Who to contact", labels(r))
        main = [l for l in labels(r) if not l.startswith(("Apply", "🎤", "👎", "📅", "👥", "⚙️", "🔍"))]
        self.assertLessEqual(len(main), 6, main)

    def test_no_results_buttons_lead_somewhere(self):
        self.ranked[:] = []
        r = self.say("Nurse jobs in Leeds")
        ls = labels(r)
        self.assertTrue(any(l.startswith("Search NHS Jobs") for l in ls), ls)
        self.assertTrue(any(l.startswith("🔁 Try:") for l in ls), ls)
        self.assertNotIn("🏠 Remote only", ls)  # a ward nurse can't work remotely
        self.assertFalse(any(l.startswith("See ") for l in ls))
        self.assertIn("To be honest", r["text"])
        self.assertIn("jobs.nhs.uk", r["text"])

    def test_exhausted_has_no_more_button(self):
        self.ranked[:] = make_jobs(3)
        self.say("Data analyst jobs in London")
        r = self.say("more")
        self.assertIn("every live", r["title"])
        self.assertFalse(any(l.startswith("See ") for l in labels(r)))

    def test_delete_prompt_has_yes_and_keep(self):
        self.say("Data analyst jobs in London")
        r = self.say("delete my data")
        self.assertEqual(labels(r), ["🗑️ Yes, delete my data", "Keep my data"])
        self.say(tap("delete_no"))
        self.assertTrue(agent._get_state(S).get("ranked"))
        self.say("delete my data")
        self.say(tap("delete_yes"))
        self.assertFalse(agent._get_state(S))

    def test_visa_button_only_for_uk(self):
        for j in self.ranked:
            j["location"] = "Berlin, Germany"
        r = self.say("Data analyst jobs in Berlin")
        self.assertTrue(agent._get_state(S).get("ranked"))
        self.assertNotIn("🛂 Visa sponsors only", labels(r))
        self.assertIn("🛂 Visa sponsors only", labels(self._uk_results()))

    def _uk_results(self):
        for j in self.ranked:
            j["location"] = "London"
        return self.say("Data analyst jobs in London")


class ChangeSearchTests(Base):
    def test_change_search_shows_current_search_and_edits_one_thing(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("refine"))
        self.assertIn("Now: **Data analyst · London · any level**", r["text"])
        self.assertNotIn("Step 1", r["text"])
        r = self.say(tap("edit", "level"))
        self.assertEqual(self.step(), "level")
        self.say(tap("intake", "2-4 years", step="level"))
        self.assertEqual(self.requests[-1]["level"], "mid")
        self.assertEqual(self.requests[-1]["role"], "Data analyst")
        self.assertIn("London", str(self.requests[-1]["location"]))

    def test_start_over_is_fresh_without_help_wall(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("start"))
        self.assertIn("starting fresh", r["text"])
        self.assertNotIn("Try one of these", r["text"])
        self.assertFalse(agent._get_state(S).get("role"))

    def test_add_cv_keeps_search_and_next_message_is_the_cv(self):
        self.say("Barista jobs in Leeds")
        r = self.say(tap("cv"))
        self.assertNotIn("Step 1", r["text"])
        self.assertIn("I'll keep your", r["text"])
        self.assertIn("Cancel", labels(r))
        n = len(self.requests)
        self.say("Jane Smith - Data Analyst, London. 2 years SQL, Python, Tableau")
        self.assertGreater(len(self.requests), n)
        self.assertEqual(self.requests[-1]["role"], "Barista")  # the search is re-scored, never 'Jane Smith' jobs

    def test_unknown_tap_reshows_last_card(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("no_such_action"))
        self.assertIn("didn't catch that tap", r["text"])
        self.assertIn("Change search", labels(r))


class TrustTests(Base):
    def test_fit_question_is_answered_not_refused(self):
        self.say("Data analyst jobs in London")
        r = self.say("what does 70% fit mean?")
        self.assertIn("Fit % =", r["text"])
        self.assertNotIn("only good at jobs", r["text"])

    def test_international_student_starts_sponsor_intake(self):
        r = self.say("I'm an international student, I need a job that sponsors my visa")
        self.assertIn("sponsor UK visas", r["text"])
        it = agent._get_state(S)["intake"]
        self.assertTrue(it["sponsors"])
        self.assertEqual(it["country"], "United Kingdom")
        self.assertEqual(self.step(), "city")
        self.assertFalse(self.requests)  # never searched for 'international student' jobs

    def test_graduate_at_level_step_is_entry(self):
        for a in ("hi", "United Kingdom", "London", "Data analyst"):
            self.say(a)
        self.say("I'm a graduate student")
        self.assertEqual(agent._get_state(S)["intake"]["level"], "entry")

    def test_thanks_is_never_a_search_in_munich(self):
        self.say("any entry level ux designer openings in london?")
        n = len(self.requests)
        r = self.say("thank you so much")
        self.assertEqual(len(self.requests), n)
        self.assertIn("Anytime! Want to look for more?", r["text"])  # launch readiness P6 wording

    def test_recruiter_role_is_a_job_search(self):
        r = self.say("Mid level recruiter Paris")
        self.assertTrue(self.requests)
        self.assertNotIn("LinkedIn searches", r["title"])

    def test_off_topic_prefix_is_warm_and_single_intro(self):
        r = self.say("tell me a joke")
        self.assertIn("only good at jobs", r["text"])
        self.assertEqual(r["text"].count("Job Elf"), 0)

    def test_idk_after_linkedin_ok_is_friendly(self):
        self.say("https://www.linkedin.com/in/someone")
        r = self.say("ok thanks")
        self.assertIn("paste the text whenever you're ready", r["text"])


class ParseFixTests(unittest.TestCase):
    def test_one_liners_without_in(self):
        cases = {
            "Graduate carpenter London": ("carpenter", "London"),
            "Senior plumber New York. I know Gas Safe and City & Guilds": ("plumber", "New York"),
            "Junior frontend developer UK, React, HTML and JavaScript": ("frontend developer", "the UK"),
            "Mid-level graphic designer United Kingdom asap": ("graphic designer", "the UK"),
        }
        for text, (role, loc) in cases.items():
            p = matcher.parse_request(text)
            self.assertEqual((str(p["role"]).lower(), p["location"]), (role, loc), text)

    def test_greeting_and_bot_name_are_not_the_role(self):
        p = matcher.parse_request("hey Job Elf, Mid level data engineer jobs in Edinburgh - skills: SQL and Python")
        self.assertEqual((p["role"], p["location"]), ("data engineer", "Edinburgh"))

    def test_leftovers_are_not_skills(self):
        self.assertEqual(matcher.parse_request("graduate software engineer London, need visa sponsorship")["skills"], [])
        self.assertEqual(matcher.parse_request("hello, Entry level bi analyst jobs, remote in the US 🙏")["skills"], [])
        self.assertEqual(matcher.parse_request("Mid-level graphic designer United Kingdom asap")["skills"], [])

    def test_multi_word_skill_needs_its_words_close_together(self):
        far = "Our users love us. " + "x " * 80 + "We do research."
        self.assertFalse(matcher.text_has_skill(far, "User research"))
        self.assertTrue(matcher.text_has_skill("strong user-led research skills", "User research"))

    def test_manager_role_is_not_penalised_for_its_own_word(self):
        adj, _ = matcher.level_fit("junior", "Marketing Manager", "marketing manager")
        self.assertGreaterEqual(adj, 0)
        adj, _ = matcher.level_fit("junior", "Marketing Manager", "data analyst")
        self.assertLess(adj, 0)

    def test_senior_user_never_sees_internships(self):
        self.assertFalse(matcher.level_ok("senior", "Internship - Search Machine Learning Engineer",
                                          "machine learning engineer"))
        self.assertFalse(matcher.level_ok("junior", "Midweight Brand Designer", "graphic designer"))

    def test_anywhere_in_a_country_is_not_worldwide(self):
        self.assertFalse(places.remote_open_to("Anywhere in France (Remote)", "united states"))
        self.assertTrue(places.remote_open_to("Remote (anywhere)", "united states"))

    def test_gap_needs_two_jobs_and_the_right_family(self):
        self.assertIsNone(matcher._biggest_gap([{"missing_skills": ["Tableau"]}, {"missing_skills": []}]))
        self.assertEqual(matcher._biggest_gap([{"missing_skills": ["Tableau"]}, {"missing_skills": ["Tableau"]}]), "Tableau")
        gaps = matcher._gap_skills(["software engineer"], "NHS trust role using Python and Figma", "software engineer")
        self.assertNotIn("NHS", gaps)
        self.assertNotIn("Figma", gaps)
        self.assertNotIn("UI", matcher._gap_skills(["UX designer"], "UI and UX design in Figma", "UX designer"))

    def test_typo_swaps_and_short_words(self):
        fixed, fixes = agent._typo_fixed("Mid level ttuor Paris")
        self.assertIn("tutor", fixed)
        self.assertEqual(agent._typo_fixed("thank you so much")[1], [])

    def test_apply_labels_and_salary_line(self):
        self.assertEqual(matcher.apply_label({"company": "Motorway"}), "Apply at Motorway")
        # P7 (launch readiness): the whole company name, never cut ('Apply at A very long company name Ltd')
        self.assertEqual(matcher.apply_label({"company": "A very long company name Ltd"}),
                         "Apply at A very long company name Ltd")
        self.assertEqual(matcher.apply_label({"company": "", "title": "Senior Data Analyst, CRM"}),
                         "Apply: Senior Data Analyst")  # no company: screen readers still hear different buttons
        self.assertEqual(matcher.apply_label({"company": ""}), "Apply for this job")
        self.assertEqual(matcher.apply_label({"company": "X", "source": "Hacker News"}), "Read post (Hacker News)")
        self.assertEqual(matcher.salary_text({}), "Salary not listed")
        self.assertEqual(matcher.salary_text({"salary": "$76k-98k / $22-27/h"}, "New York"), "💵 $76k-98k")

    def test_head_noun_swap_is_marked_related(self):
        self.assertTrue(agent._is_head_noun_swap("Marine biologist", "biologist"))
        self.assertFalse(agent._is_head_noun_swap("Graphic designer", "brand designer"))


if __name__ == "__main__":
    unittest.main()
