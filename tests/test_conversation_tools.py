"""Conversation tools: freshness, 'Why this %', 'Not for me', 'What I'm using', 'new since your last visit', the
reflective intake question, 'Check a job', 'Prep me', typical pay, and the first-time greeting.
Offline: find_matches is mocked (Base) and no network is used (fetching is only tried on non-public addresses)."""
import datetime
import json
import os
import sys
import unittest
from unittest.mock import patch

import agent
import cards
import coach
import matcher
import memory
from test_qa_conversations import S, Base, tap

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals", "regression"))
import checks  # noqa: E402  (the regression suite's own card parser)


def days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat() + "T09:00:00Z"


def job(i, title="Data Analyst", company=None, age=2, salary="", desc="SQL and Excel reporting for the team",
        loc="London", score=85):
    return {"id": f"t{i}", "title": title, "company": company or f"Co{i}", "location": loc, "score": score,
            "fit": score, "url": f"https://example.com/{i}", "salary": salary, "description": desc,
            "created": days_ago(age) if age is not None else "", "why": "Job title matches your search",
            "missing_skills": [], "matched_skills": ["SQL"]}


def root(r):
    return json.loads((r.get("metadata") or {}).get("card_payload") or "{}").get("root") or {}


def all_labels(e, out=None):
    out = [] if out is None else out
    if isinstance(e, dict):
        if e.get("type") == "button":
            out.append(e["label"])
        for k in e.get("children") or []:
            all_labels(k, out)
        for it in e.get("items") or []:
            all_labels(it, out)
    return out


def all_text(e, out=None):
    out = [] if out is None else out
    if isinstance(e, dict):
        for key in ("value", "label", "title"):
            if isinstance(e.get(key), str):
                out.append(e[key])
        for k in e.get("children") or []:
            all_text(k, out)
        for it in e.get("items") or []:
            all_text(it, out)
    return "\n".join(out)


class FreshnessTests(unittest.TestCase):
    def test_posted_text(self):
        self.assertEqual(matcher.posted_text(days_ago(0)), "Posted today")
        self.assertEqual(matcher.posted_text(days_ago(1)), "Posted yesterday")
        self.assertEqual(matcher.posted_text(days_ago(3)), "Posted 3 days ago")
        self.assertEqual(matcher.posted_text(days_ago(21)), "Posted 3 weeks ago")
        self.assertEqual(matcher.posted_text(""), "Date not listed")
        self.assertEqual(matcher.posted_text(None), "Date not listed")
        self.assertEqual(matcher.posted_text("not a date"), "Date not listed")
        self.assertEqual(matcher.posted_text("Fri, 11 Dec 2026 09:00:00 GMT"),
                         matcher.posted_text("2026-12-11"))

    def test_old_ads_hidden_when_enough_fresh_ones(self):
        jobs = [job(1, age=2), job(2, age=40), job(3, age=5), job(4, age=None), job(5, age=10)]
        kept, n_old = matcher.fresh_first(jobs)
        self.assertEqual([j["id"] for j in kept], ["t1", "t3", "t4", "t5"])  # no date = kept
        self.assertEqual(n_old, 0)

    def test_old_ads_kept_and_flagged_when_fewer_than_3_left(self):
        jobs = [job(1, age=2), job(2, age=40), job(3, age=60)]
        kept, n_old = matcher.fresh_first(jobs)
        self.assertEqual(len(kept), 3)
        self.assertEqual(n_old, 2)

    def test_fresher_ranks_higher(self):
        prof = {"role": "Data analyst", "skills": [], "level": None, "location": None}
        new = matcher.keyword_score(prof, job(1, age=1))["score"]
        old = matcher.keyword_score(prof, job(2, age=45))["score"]
        self.assertGreater(new, old)

    def test_card_shows_freshness_badge_and_date_not_listed(self):
        res = {"role": "Data analyst", "location": "London", "matches": [job(1, age=3), job(2, age=None)]}
        root_el = json.loads(cards.results_card(res)[1]["card_payload"])["root"]
        text = all_text(root_el)
        self.assertIn("🕒 Posted 3 days ago", text)
        self.assertIn("🕒 Date not listed", text)
        md = matcher.results_markdown(res)
        self.assertIn("Posted 3 days ago", md)
        self.assertIn("Date not listed", md)


class SearchFreshnessTests(Base):
    def test_search_hides_old_jobs_and_says_so_when_it_cannot(self):
        self.ranked[:] = [job(i, age=a) for i, a in enumerate([1, 2, 3, 50, 4])]
        self.say("Data analyst jobs in London")
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertNotIn("t3", ids)
        self.ranked[:] = [job(1, age=1), job(2, age=45), job(3, age=50)]
        r = self.say("Data analyst jobs in Leeds")
        self.assertEqual(len(agent._get_state(S)["ranked"]), 3)
        self.assertIn("posted over a month ago", all_text(root(r)))


class WhyThisFitTests(Base):
    def test_breakdown_adds_up_to_the_score(self):
        prof = {"role": "Data analyst", "skills": ["SQL", "Python"], "level": "mid", "location": "London"}
        j = job(1, desc="We use SQL and Tableau daily", age=3)
        j.update(matcher.keyword_score(prof, j))
        bd = matcher.fit_breakdown(j, prof)
        labels = [t.split(":")[0] for _, t in bd["rows"]]
        for want in ("Role", "Skills", "Missing", "Level", "Place", "Freshness", "Salary"):
            self.assertIn(want, labels)
        self.assertIn(f"How {j['score']}% adds up", bd["how"])
        import re
        expr = bd["how"].split(": ", 1)[1].split(" =")[0]  # 'title 50 + skills 12 + base 20 + place 6 + freshness 4'
        total = 0
        for sign, n in re.findall(r"(^|[+-])\s*[a-z ]+?\s(\d+)", expr):
            total += -int(n) if sign == "-" else int(n)
        self.assertEqual(total, j["score"])  # the breakdown is the score, not a story about it
        self.assertIn("Tableau", bd["gap"])
        self.assertTrue(bd["tip"])

    def test_capped_scores_say_why(self):
        prof = {"role": "Data analyst", "skills": ["SQL"], "level": "junior", "location": None}
        j = job(1, title="Senior Data Analyst", desc="SQL")
        j.update(matcher.keyword_score(prof, j))
        bd = matcher.fit_breakdown(j, prof)
        self.assertLessEqual(bd["score"], 69)
        self.assertIn("level looks above", bd["gap"])
        self.assertTrue(any(m == "⚠️" and t.startswith("Level") for m, t in bd["rows"]))

    def test_visa_row_only_when_sponsors_needed(self):
        prof = {"role": "Data analyst", "skills": [], "level": None, "location": "London"}
        j = job(1)
        self.assertFalse(any(t.startswith("Visa") for _, t in matcher.fit_breakdown(j, prof)["rows"]))
        self.assertTrue(any(t.startswith("Visa") for _, t in matcher.fit_breakdown(j, prof, sponsors=True)["rows"]))

    def test_results_card_has_inline_why_per_job_and_regression_parser_still_reads_jobs(self):
        self.ranked[:] = [job(i, age=2) for i in range(6)]
        r = self.say("Data analyst jobs in London")
        acc = [c for g in root(r)["children"] if g.get("type") == "group" for c in g.get("children") or []
               if c.get("type") == "accordion"]
        self.assertEqual(len(acc), 3)
        self.assertTrue(acc[0]["items"][0]["label"].startswith("Why 85%?"))
        labels = all_labels(acc[0])
        self.assertIn("🎤 Prep me", labels)
        self.assertIn("👎 Not for me", labels)
        shown = checks.shown_jobs(r)
        self.assertEqual(len(shown), 3)
        self.assertTrue(all(s["url"].startswith("https://") for s in shown))
        self.assertTrue(all(checks.fit_of(s) == 85 for s in shown))
        self.assertTrue(checks.check_card(r)[0])

    def test_typed_why_and_tapped_why(self):
        self.ranked[:] = [job(i, age=2) for i in range(6)]
        self.say("Data analyst jobs in London")
        r = self.say("why 2")
        self.assertIn("Co1", r["text"])
        self.assertIn("85% fit", r["text"])
        # no CV: the gap line says how to see your gaps, never 'none' (launch readiness P5)
        self.assertIn("Add your CV to see your gaps", r["text"] + r["narration"])
        r2 = self.say(tap("why", "t0"))
        self.assertIn("Co0", r2["text"])
        r3 = self.say("why 85%?")
        self.assertEqual(r3["title"], "Job Elf · Why 85% fit")


class NotForMeTests(Base):
    def setUp(self):
        super().setUp()
        self.ranked[:] = [job(0), job(1, title="Senior Data Analyst"), job(2), job(3, title="Lead Data Analyst"),
                          job(4), job(5), job(6, title="Marketing Data Analyst"), job(7)]

    def test_asks_why_with_chips(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("notforme", "t1"))
        labels = all_labels(root(r))
        for chip in ("Too senior", "Too junior", "Wrong place", "Not my field", "Pay too low", "Seen it already"):
            self.assertIn(chip, labels)

    def test_too_senior_filters_now_and_for_later_searches(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("nfm_reason", "Too senior", job="t1"))
        ranked = agent._get_state(S)["ranked"]
        self.assertFalse(any("Senior" in j["title"] or "Lead" in j["title"] for j in ranked))
        self.assertIn("fewer senior roles", r["narration"])
        self.assertTrue(checks.shown_jobs(r))  # replacement jobs shown straight away
        self.assertEqual(memory.dislikes(S)[0]["reason"], "Too senior")
        self.say("Data analyst jobs in Leeds")  # remembered for the rest of the session
        self.assertFalse(any("Senior" in j["title"] for j in agent._get_state(S)["ranked"]))

    def test_not_my_field_and_seen_it(self):
        self.say("Data analyst jobs in London")
        self.say(tap("nfm_reason", "Not my field", job="t6"))
        self.assertFalse(any("Marketing" in j["title"] for j in agent._get_state(S)["ranked"]))
        self.say(tap("nfm_reason", "Seen it already", job="t0"))
        self.assertNotIn("t0", [j["id"] for j in agent._get_state(S)["ranked"]])
        self.assertIn("t2", [j["id"] for j in agent._get_state(S)["ranked"]])

    def test_pay_too_low_and_wrong_place(self):
        self.ranked[:] = [job(0, salary="£25,000"), job(1, salary="£24,000"), job(2, salary="£40,000"),
                          job(3, loc="Croydon, UK"), job(4, loc="Croydon"), job(5)]
        self.say("Data analyst jobs in London")
        self.say(tap("nfm_reason", "Pay too low", job="t0"))
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertNotIn("t1", ids)
        self.assertIn("t2", ids)
        self.say(tap("nfm_reason", "Wrong place", job="t3"))
        ids = [j["id"] for j in agent._get_state(S)["ranked"]]
        self.assertNotIn("t4", ids)

    def test_typed_not_for_me(self):
        self.say("Data analyst jobs in London")
        r = self.say("not for me 1")
        self.assertIn("Co0", r["text"])


class PreferencesTests(Base):
    def test_preferences_card_and_forget_me(self):
        self.ranked[:] = [job(i) for i in range(6)]
        self.say("Junior data analyst jobs in London, SQL")
        self.say(tap("nfm_reason", "Seen it already", job="t0"))
        for q in ("my preferences", "what do you know about me", "What I'm using"):
            r = self.say(q)
            self.assertEqual(r["title"], "Job Elf · What I'm using", q)
        for want in ("Data analyst", "London", "0-1 years", "SQL", "seen it already"):
            self.assertIn(want.lower(), r["text"].lower())
        labels = all_labels(root(r))
        for b in ("💼 Job", "📍 Place", "📈 Experience", "📝 Skills / CV", "🗑️ Forget me"):
            self.assertIn(b, labels)
        self.assertTrue(memory.known(S))
        c = self.say(tap("forget"))
        self.assertIn("Delete", c["title"])
        d = self.say(tap("delete_yes"))
        self.assertIn("forgotten everything", d["text"])
        self.assertFalse(memory.known(S))
        self.assertEqual(agent._get_state(S), {})

    def test_preferences_with_nothing_known(self):
        r = self.say("what do you know about me?")
        self.assertIn("don't know anything about you yet", r["text"])

    def test_results_card_links_to_preferences(self):
        self.ranked[:] = [job(i) for i in range(6)]
        r = self.say("Data analyst jobs in London")
        self.assertIn("⚙️ What I'm using", all_labels(root(r)))
        self.assertIn("🔍 Check a job link", all_labels(root(r)))
        p = self.say(tap("prefs"))
        self.assertEqual(p["title"], "Job Elf · What I'm using")


class WelcomeBackTests(Base):
    def test_returning_user_sees_only_new_jobs(self):
        self.ranked[:] = [job(i) for i in range(6)]
        self.say("Data analyst jobs in London")
        seen = set(agent._get_state(S)["seen"])
        memory.get(S)["search"]["ts"] -= 2 * 86400
        agent._SENDER_STATE.clear()  # the chat state expired; the longer memory is still here
        self.ranked[:] = [job(i) for i in range(6)] + [job(i) for i in range(10, 13)]
        r = self.say("hi")
        self.assertEqual(r["title"], "Job Elf · Welcome back")
        self.assertRegex(r["narration"], r"\d+ new data analyst jobs in London")
        self.assertIn("since", r["narration"])
        s = self.say(tap("since_last"))
        shown = {j["id"] for j in agent._get_state(S)["ranked"]}
        self.assertFalse(shown & seen)
        self.assertIn("new", s["title"])

    def test_first_visit_is_not_welcome_back(self):
        r = self.say("hi")
        self.assertNotEqual(r["title"], "Job Elf · Welcome back")
        self.assertIn("free", r["narration"])
        self.assertIn("only for you", r["narration"])


class ReflectiveQuestionTests(Base):
    def test_more_of_chip_after_level_and_used_lightly(self):
        self.ranked[:] = [job(0, desc="Office based SQL work"), job(1, desc="Hybrid and flexible hours, SQL")] + \
            [job(i) for i in range(2, 6)]
        self.say("hi")
        for a in ("United Kingdom", "London", "Data analyst", "2-4 years"):
            r = self.say(tap("intake", a))
        labels = all_labels(root(r))
        for chip in ("Working with people", "Building things", "Stability", "Higher pay", "Learning", "Flexibility"):
            self.assertIn(chip, labels)
        self.assertTrue(any("Show my jobs" in l for l in labels))  # = skip
        r = self.say(tap("intake", "Flexibility"))
        st = agent._get_state(S)
        self.assertEqual(st["want_more"], "Flexibility")
        self.assertEqual(st["ranked"][0]["id"], "t1")  # nudged up (same score)
        self.assertEqual(st["ranked"][0]["score"], 85)  # the fit % is never changed
        self.assertIn("Offers flexibility", st["ranked"][0]["why"])


class CheckJobTests(Base):
    AD = ("Junior Data Analyst\nWe are looking for a Junior Data Analyst to join our team in Manchester.\n"
          "About the role: you will build dashboards in Power BI and write SQL queries for the finance team, "
          "working with stakeholders across the business every day.\n"
          "Requirements: SQL, Excel, Power BI. Python is a nice to have.\n"
          "What we offer: hybrid working, training budget, pension. Salary £28,000 - £32,000 per annum.\n"
          "How to apply: send your CV.")

    def test_pasted_ad_gets_fit_skills_flags_and_verdict(self):
        self.ranked[:] = [job(i) for i in range(6)]
        self.say("Junior data analyst jobs in Manchester, SQL and Excel")
        r = self.say(self.AD)
        self.assertIn("Job check", r["title"])
        self.assertIn("Verdict: Apply", r["text"])
        self.assertIn("SQL", r["text"])
        self.assertIn("Missing", r["text"])
        self.assertIn("Red flags", r["text"])
        self.assertIn("Tip", r["text"])
        self.assertIn("🎤 Prep me", all_labels(root(r)))

    def test_scam_ad_is_skip(self):
        r = self.say("check this job: Sales rep, earn £500 a day from home. Commission only. Message us on WhatsApp "
                     "and pay a registration fee for your starter kit. You will love it. Apply now.")
        self.assertIn("Verdict: Skip", r["text"])
        self.assertIn("Never pay", r["text"])

    def test_no_profile_asks_for_one(self):
        r = self.say(self.AD)
        self.assertIn("Verdict: Maybe", r["text"])
        self.assertIn("fit %", r["text"])

    def test_private_and_blocked_links_are_never_fetched(self):
        with patch.object(coach.urllib.request, "build_opener") as opener:
            self.assertEqual(coach.fetch_job("http://127.0.0.1:8001/admin")[1], "not_public")
            self.assertEqual(coach.fetch_job("http://localhost/x")[1], "not_public")
            self.assertEqual(coach.fetch_job("https://www.linkedin.com/jobs/view/123")[1], "blocked_site")
            self.assertEqual(coach.fetch_job("ftp://example.com/x")[1], "not_a_link")
            opener.assert_not_called()
        r = self.say("http://10.0.0.1/job")
        self.assertIn("Paste the job ad text", r["text"])
        self.assertTrue(agent._get_state(S).get("awaiting_job"))
        r2 = self.say(self.AD)
        self.assertIn("Job check", r2["title"])

    def test_check_button_then_text(self):
        r = self.say(tap("check_job"))
        self.assertIn("Paste a job link", r["text"])
        r2 = self.say(self.AD)
        self.assertIn("Job check", r2["title"])

    def test_json_ld_job_page_is_parsed(self):
        html_page = ("<html><head><title>Careers</title><script type=\"application/ld+json\">"
                     + json.dumps({"@context": "https://schema.org", "@type": "JobPosting", "title": "Barista",
                                   "datePosted": days_ago(2)[:10], "description": "<p>Make great coffee. Customer "
                                   "service. You will work with a friendly team.</p>",
                                   "hiringOrganization": {"@type": "Organization", "name": "Bean Co"},
                                   "jobLocation": {"address": {"addressLocality": "Leeds", "addressCountry": "GB"}},
                                   "baseSalary": {"currency": "GBP", "value": {"minValue": 12.5, "unitText": "HOUR"}}})
                     + "</script></head><body><nav>menu</nav><p>Hello</p></body></html>")
        j = coach.parse_html(html_page, "https://example.com/job")
        self.assertEqual(j["title"], "Barista")
        self.assertEqual(j["company"], "Bean Co")
        self.assertIn("Leeds", j["location"])
        self.assertEqual(j["salary"], "£12.50 per hour")
        self.assertEqual(matcher.posted_text(j["created"]), "Posted 2 days ago")
        self.assertNotIn("menu", j["description"])

    def test_a_cv_is_still_a_cv(self):
        cv = ("Jane Smith - Data Analyst\nLondon, UK\n\nData analyst with 3 years of experience in SQL, Python, "
              "Tableau and Excel. Built dashboards for finance and marketing teams. Education: BSc Maths.")
        self.assertFalse(agent._wants_job_check(cv))


class PrepTests(Base):
    def test_prep_from_results_and_typed(self):
        self.ranked[:] = [job(i, desc="We need SQL, Tableau and Python for reporting") for i in range(6)]
        self.say("Data analyst jobs in London, SQL")
        r = self.say(tap("prep", "t0"))
        self.assertEqual(r["title"], "Job Elf · Interview prep")
        self.assertEqual(r["text"].count("\n1. ") + r["text"].count("\n5. "), 2)
        self.assertIn("2 questions to ask them", r["text"])
        self.assertIn("biggest gap", r["text"].lower())
        r2 = self.say("prep 2")
        self.assertIn("Co1", r2["text"])

    def test_prep_content(self):
        p = coach.prep_for({"title": "Staff Nurse", "company": "City Hospital", "description": "NHS ward, patient care",
                            "salary": ""}, {"role": "Nurse", "skills": [], "level": "mid"})
        self.assertEqual(len(p["questions"]), 5)
        self.assertEqual(len(p["gap_answer"]), 2)
        self.assertEqual(len(p["ask_them"]), 2)
        self.assertTrue(any("patient" in q for q in p["questions"]))
        self.assertTrue(any("salary" in q.lower() for q in p["ask_them"]))  # no salary listed: ask them


class TypicalPayTests(Base):
    def test_typical_pay_line(self):
        jobs = [{"salary": "£30,000 - £40,000"}, {"salary": "£35K"}, {"salary": "£50,000"}, {"salary": ""}]
        self.assertEqual(matcher.typical_pay_line(jobs), "💷 Typical pay here: £35K-£50K a year (from 3 live listings)")
        self.assertEqual(matcher.typical_pay_line([{"salary": "£30,000"}]), "")
        self.assertIn("an hour", matcher.typical_pay_line([{"salary": "£12 per hour"}, {"salary": "£13.50/hr"}]))

    def test_typical_pay_on_results(self):
        self.ranked[:] = [job(i, salary=s) for i, s in enumerate(["£30,000", "£40,000", "", "£35,000", "", ""])]
        r = self.say("Data analyst jobs in London")
        self.assertIn("Typical pay here: £", all_text(root(r)))
        self.assertIn("from 3 live listings", r["text"])


if __name__ == "__main__":
    unittest.main()
