"""Efficiency round (14 Dec): fit tiers with a one-line reason, Top 20 (70%+ only, never padded), never the same
job twice (seen-before jobs move to the end), and recruiters who hire for the KIND of job in the place."""
import json
import os
import sys
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402
import cards  # noqa: E402
import extras  # noqa: E402
import matcher  # noqa: E402
from test_qa_conversations import Base, make_jobs, tap  # noqa: E402

S = "qa-user"


def card_root(r):
    return json.loads(r["metadata"]["card_payload"])["root"]


def walk(n, out=None):
    out = [] if out is None else out
    if isinstance(n, dict):
        out.append(n)
        for v in n.values():
            walk(v, out)
    elif isinstance(n, list):
        for v in n:
            walk(v, out)
    return out


def labels(r):
    return [e["label"] for e in walk(card_root(r)) if e.get("type") == "button"]


def texts(r):
    return [e.get("value") for e in walk(card_root(r)) if e.get("type") == "text"]


class FitTierTests(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(matcher.fit_tier({"score": 84}), "🌟 Top pick")
        self.assertEqual(matcher.fit_tier({"score": 74}), "✅ Good fit")
        self.assertEqual(matcher.fit_tier({"score": 64}), "🎯 Long shot")
        self.assertEqual(matcher.fit_tier({"score": 90, "related": True}), "🎯 Long shot")
        self.assertEqual(matcher.fit_tier({"score": 78, "miles": 120}), "🧳 Relocation")

    def test_every_job_on_the_card_has_a_tier_and_a_reason(self):
        job = {"id": "a", "title": "Data Analyst", "company": "Co", "location": "London", "score": 84,
               "why": "Ad asks for SQL (you have it)", "url": "https://x"}
        el = cards._job_element(job, "London")
        lines = [c.get("value") for c in el["children"] if c.get("type") == "text"]
        self.assertIn("🌟 Top pick · Ad asks for SQL (you have it)", lines)
        self.assertEqual(matcher.tier_line({"score": 72}), "✅ Good fit")  # no reason known: the tier alone


class Top20Tests(Base):
    def setUp(self):
        super().setUp()
        self.ranked = make_jobs(30)

    def test_button_and_list_are_top_20(self):
        r = self.say("Data analyst jobs in London")
        self.assertIn("🏆 Top 20 (70%+ fit)", labels(r))
        top = self.say(tap("top10"))
        self.assertEqual(top["title"], "Job Elf · Your top 20 of 30 good matches: data analyst jobs in London")
        self.assertIn("20. ", top["text"])
        self.assertNotIn("21. ", top["text"])
        self.assertNotIn("🏆 Top 20 (70%+ fit)", labels(top))  # never a button for the page you're on
        self.assertIn("See 3 more good matches", labels(top))  # 21-23 are one tap away
        self.assertIn("17 of these are new to you.", " ".join(t for t in texts(top) if t))

    def test_typed_top_20(self):
        self.say("Data analyst jobs in London")
        self.assertIn("top 20", self.say("top 20")["title"])
        self.assertIn("top 20", self.say("show me the top twenty")["title"])

    def test_fewer_than_20_is_said_plainly_and_never_padded(self):
        self.ranked = make_jobs(7) + [{**j, "id": f"w{i}", "company": f"Weak{i}", "score": 60, "fit": 60}
                                      for i, j in enumerate(make_jobs(5))]
        r = self.say("Data analyst jobs in London")
        self.assertIn("🏆 All 7 good matches (70%+)", labels(r))
        top = self.say(tap("top10"))
        self.assertIn("All 7 good matches", top["title"])
        self.assertNotIn("Weak", top["text"])
        self.assertIn("These are all 7 jobs at 70%+ fit right now.", " ".join(t for t in texts(top) if t))

    def test_long_list_still_fits_one_card(self):
        long_jobs = [{**j, "why": "Ad asks for SQL, Python and Tableau (you have them) · " + "x" * 120,
                      "description": "y" * 3000} for j in make_jobs(30)]
        st = {"role": "Data analyst", "location": "London", "ranked": long_jobs}
        r = agent._top10_reply(st)
        self.assertLessEqual(len(r["metadata"]["card_payload"].encode()), cards.MAX_PAYLOAD_BYTES)


class SeenBeforeTests(Base):
    def test_a_repeat_search_shows_new_jobs_first(self):
        first = self.say("Data analyst jobs in London")
        shown = agent._get_state(S)["seen"]
        again = self.say("Data analyst jobs in London")
        self.assertFalse(set(agent._get_state(S)["seen"]) & set(shown))  # never the same top 3 twice
        self.assertIn("🆕 New to you first. 3 jobs you've seen before are at the end, marked 👀.",
                      " ".join(t for t in texts(again) if t))
        ranked = agent._get_state(S)["ranked"]
        self.assertEqual([j["id"] for j in ranked[-3:]], shown)
        self.assertTrue(all(j.get("seen_before") for j in ranked[-3:]))
        self.assertTrue(first["title"].startswith("Job Elf"))

    def test_forget_me_forgets_what_was_seen(self):
        self.say("Data analyst jobs in London")
        agent.forget_sender(S)
        again = self.say("Data analyst jobs in London")
        self.assertNotIn("seen before", json.dumps(card_root(again)))


class RoleRecruiterTests(unittest.TestCase):
    def test_no_company_in_any_link(self):
        for role, place in [("Nurse", "Birmingham"), ("Junior graphic designer", "London"),
                            ("Data analyst", "Manchester"), ("Admin assistant", "New York")]:
            rr = extras.role_recruiters(role, place)
            for l in rr["linkedin"]:
                self.assertTrue(l["link"].startswith("https://www.linkedin.com/search/results/people/?keywords="))
            for a in rr["agencies"]:
                self.assertTrue(a["link"].startswith("https://www.google.com/search?q="))
            self.assertTrue(rr["heading"].startswith("Recruiters who hire for"))

    def test_the_examples_from_the_brief(self):
        def kw(rr, i=0):
            return urllib.parse.unquote(rr["linkedin"][i]["link"].split("keywords=")[1])
        self.assertEqual(kw(extras.role_recruiters("Junior graphic designer", "London")),
                         '"recruitment consultant" "graphic design" London')
        self.assertEqual(kw(extras.role_recruiters("Nurse", "Birmingham")), '"nurse recruiter" Birmingham')
        self.assertEqual(kw(extras.role_recruiters("Data analyst", "Manchester")),
                         '"technical recruiter" "data" Manchester')
        hays = [a for a in extras.role_recruiters("Nurse", "Birmingham")["agencies"] if a["name"] == "Hays"][0]
        self.assertEqual(urllib.parse.unquote(hays["link"].split("q=")[1]), "Hays nursing jobs Birmingham")

    def test_agencies_fit_the_field_and_country(self):
        names = lambda r, p: [a["name"] for a in extras.role_recruiters(r, p)["agencies"]]  # noqa: E731
        self.assertIn("Tradewind", names("Primary teacher", "Leeds"))
        self.assertIn("Protocol Education", names("Teaching assistant", "Leeds"))
        self.assertIn("Aquent", names("Junior graphic designer", "London"))
        self.assertIn("Harnham", names("Data analyst", "Manchester"))
        self.assertIn("Aya Healthcare", names("Nurse", "New York"))
        self.assertIn("Robert Half", names("Admin assistant", "New York"))
        self.assertNotIn("Harnham", names("Nurse", "Birmingham"))
        self.assertNotIn("Tradewind", names("Software engineer", "London"))
        self.assertEqual(extras.role_family("Healthcare assistant"), "care")
        self.assertEqual(extras.role_family("Security officer"), "security")

    def test_whole_country_reads_naturally(self):
        rr = extras.role_recruiters("Barista", "the UK")
        self.assertEqual(rr["heading"], "UK recruiters who hire for barista jobs")
        self.assertNotIn("the UK", rr["markdown"])


class WhoToContactCardTests(Base):
    def test_who_to_contact_leads_with_role_recruiters_then_employers(self):
        self.say("Data analyst jobs in London")
        r = self.say(tap("recruiters"))
        root = card_root(r)
        headings = [e["value"] for e in walk(root) if e.get("type") == "heading"]
        self.assertEqual(headings[0], "Recruiters who hire for data analyst jobs in London")
        self.assertIn("Co0", headings)  # the per-employer contacts are still there
        self.assertIn("At the employers on your list", [t for t in texts(r)])
        self.assertIn("🏢 Harnham ↗", labels(r))
        self.assertIn("Recruiters who hire for data analyst jobs in London", r["text"])

    def test_results_card_quick_links_are_role_recruiters(self):
        r = self.say("Data analyst jobs in London")
        quick = [l for l in labels(r) if l.startswith(("👥 ", "🏢 "))]
        self.assertIn("👥 Tech recruiters · data", quick)
        self.assertIn("🏢 Harnham", quick)
        self.assertFalse([l for l in quick if "Co0" in l])  # no company in these links


class CopyTests(unittest.TestCase):
    def test_greeting_has_no_contrast_phrasing(self):
        for text in (agent.INTRO_LINE, agent.HELP_TEXT):
            self.assertNotIn("not employers", text)
            self.assertNotIn("never for employers", text)
            self.assertIn("only for you", text)


if __name__ == "__main__":
    unittest.main()


class FarAwayJobsTests(unittest.TestCase):
    def test_no_local_jobs_says_how_many_further_away_and_where(self):
        weak = [{"id": "a", "title": "Care Assistant", "company": "A", "location": "Harrogate, HG1, United Kingdom",
                 "score": 66, "miles": 168},
                {"id": "b", "title": "Care Assistant", "company": "B", "location": "Leeds, United Kingdom",
                 "score": 66, "miles": 190}]
        state = {"role": "Care assistant", "location": "Glasgow", "city": "Glasgow", "weak": weak}
        text = agent._no_strong_reply(state)["text"]
        self.assertIn("I found **2** further away; the nearest is in Harrogate (~168 miles)", text)
        self.assertIn("Show weaker matches", text)

    def test_weak_related_roles_keep_the_plain_wording(self):
        state = {"role": "Care assistant", "location": "Glasgow", "city": "Glasgow",
                 "weak": [{"id": "a", "title": "Support Worker", "location": "Glasgow", "score": 60, "related": True}]}
        text = agent._no_strong_reply(state)["text"]
        self.assertNotIn("further away", text)
        self.assertIn("see the closest ones anyway", text)
