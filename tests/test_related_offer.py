"""Option A for related roles: with nothing live for the user's own role, related-role jobs are never shown
unasked. The user's own role further out comes first, with 'Show {related} jobs (closest)' one tap away; with
nothing exact anywhere, the reply says so honestly and offers that button.
Tapped results are labelled 'Related role', capped at 69%, never called a title match."""
import json
import unittest
from unittest.mock import patch

import agent
from test_qa_conversations import S, Base, tap


def card_root(r):
    return json.loads((r.get("metadata") or {}).get("card_payload") or "{}").get("root") or {}


def buttons(r):
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "button":
                out.append(e)
            for k in e.get("children") or []:
                walk(k)
    walk(card_root(r))
    return out


def labels(r):
    return [b["label"] for b in buttons(r)]


def badges(r):
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "badge":
                out.append(e["label"])
            for k in e.get("children") or []:
                walk(k)
    walk(card_root(r))
    return out


NOTE = "No live nurse jobs in Leeds right now, so these are the closest match: care assistant jobs in Leeds."


class RelatedIsAnOffer(Base):
    def first(self, wider=None):
        with patch.object(agent, "_localize", return_value=("care assistant", "Leeds", NOTE)), \
                patch.object(agent, "_localize_ring", return_value=wider):
            return self.say("Nurse jobs in Leeds")

    def test_no_related_jobs_shown_unasked(self):
        r = self.first()
        self.assertEqual(self.requests, [])  # no search ran for the related role
        self.assertIn("No live **nurse** jobs in **Leeds** right now", r["text"])
        self.assertIn("Show care assistant jobs (closest)", labels(r))
        self.assertNotIn("closest:", r["title"])
        self.assertEqual(agent._get_state(S)["role"].lower(), "nurse")

    def test_own_role_further_out_comes_first_with_the_related_role_one_tap_away(self):
        wide = ("nurse", "United Kingdom", "No live nurse jobs in Leeds right now, so here's all of the UK. "
                "Check each job's location.", None)
        r = self.first(wider=wide)
        self.assertEqual([q["role"].lower() for q in self.requests], ["nurse"])  # never the related role
        self.assertIn("Show care assistant jobs (closest)", labels(r))
        self.assertNotIn("closest:", r["title"])

    def test_tapped_results_are_related_capped_and_never_a_title_match(self):
        self.first()
        self.ranked[:] = [{**j, "title": "Care Assistant", "why": "Job title matches your search"}
                          for j in self.ranked]
        with patch.object(agent, "_localize", return_value=("care assistant", "Leeds", NOTE)):
            r = self.say(tap("related", "care assistant"))
        self.assertEqual(self.requests[-1]["role"], "care assistant")
        self.assertIn("Related role", r["title"])
        fits = [b for b in badges(r) if "% fit" in b]
        self.assertTrue(fits)
        self.assertTrue(all(b.endswith("Related role") for b in fits), fits)
        self.assertTrue(all(int(b.split("%")[0]) <= 69 for b in fits), fits)
        self.assertNotIn("Job title matches your search", r["text"] + r["metadata"].get("card_payload", ""))
        st = agent._get_state(S)
        self.assertEqual(st["role"].lower(), "nurse")  # the user's own role stays saved
        self.assertTrue(all(j.get("related") for j in st.get("weak") or []))


class ExactOnlyRings(unittest.TestCase):
    def test_exact_only_never_tries_the_family(self):
        calls = []

        def hits(r, place, near=None):
            calls.append(r)
            return []
        with patch.object(agent, "_index_hits", side_effect=hits), \
                patch.object(agent, "_near_cities", return_value=False), \
                patch.object(agent.sources, "prefetch_roles"):
            agent._localize_ring("cashier", "Leeds", "United Kingdom", {"exact_only": True})
        self.assertEqual(set(calls), {"cashier"})


class RelatedBreakdownNamesTheUsersRole(unittest.TestCase):
    def test_why_says_related_to_what_the_user_asked_for(self):
        import matcher
        bd = matcher.fit_breakdown({"title": "Insight Analyst", "score": 69, "related": True},
                                   {"role": "insight analyst", "user_role": "data analyst", "skills": []})
        self.assertIn(("⚠️", "Role: a related job to data analyst"), bd["rows"])


class SameHeadNounParent(Base):
    """A parent role with the same head noun is the same profession ('physics teacher' -> 'teacher'): it can be shown
    unasked, but jobs whose title lacks the user's specialism say so and are capped at 79% (never a Top pick)."""
    def test_parent_role_is_a_proper_suffix_with_the_same_head_noun(self):
        self.assertEqual(agent._parent_role("physics teacher", "teacher"), "physics")
        self.assertEqual(agent._parent_role("cardiac nurse", "nurse"), "cardiac")
        self.assertEqual(agent._parent_role("Pastry chef", "chef"), "pastry")
        self.assertEqual(agent._parent_role("marine biologist", "biologist"), "marine")
        for user, other in (("nurse", "care assistant"), ("bricklayer", "labourer"),
                            ("physics teacher", "teacher of science"), ("data analyst", "insight analyst"),
                            ("teacher", "teacher"), ("mental health nurse", "registered nurse")):
            self.assertIsNone(agent._parent_role(user, other), (user, other))

    def test_parent_jobs_shown_labelled_and_capped(self):
        note = "No live physics teacher jobs in Bristol right now, so these are the closest match: teacher jobs in Bristol."
        self.ranked[:] = [{**j, "title": t, "score": 88, "fit": 88, "why": "Job title matches your search"}
                          for j, t in zip(self.ranked, ["Qualified Teacher", "Physics Teacher",
                                                        "Teacher - Maternity Cover", "Teacher of RE and Geography",
                                                        "EYFS Teacher"])]
        del self.ranked[5:]
        with patch.object(agent, "_localize", return_value=("teacher", "Bristol", note)):
            r = self.say("physics teacher jobs in Bristol")
        self.assertEqual(self.requests[-1]["role"], "teacher")  # shown unasked: the same profession
        fits = [b for b in badges(r) if "% fit" in b]
        self.assertTrue(any(b.endswith("% fit") for b in fits), fits)  # 'Physics Teacher' names it: no label
        parent = [b for b in fits if "physics not in title" in b]
        self.assertTrue(parent, fits)
        self.assertTrue(all(b.endswith("% fit · Teacher · physics not in title") and int(b.split("%")[0]) <= 79
                            for b in parent), parent)
        st_jobs = [j for j in agent._get_state(S)["ranked"] if j.get("parent_label")]
        self.assertFalse(any("title match" in str(j.get("why")).lower() for j in st_jobs))
        st = agent._get_state(S)
        capped = [j for j in st["ranked"] if j.get("parent_label")]
        self.assertTrue(capped)
        self.assertTrue(all(agent.matcher.fit_tier(j) != "🌟 Top pick" for j in capped))
        self.assertEqual(st["role"].lower(), "physics teacher")
        # a sibling specialism is another job, never a parent result (team-lead decision (a))
        shown = json.dumps(r, ensure_ascii=False) + json.dumps(st.get("ranked"), ensure_ascii=False)
        self.assertNotIn("Teacher of RE", shown)
        self.assertNotIn("EYFS Teacher", shown)

    def test_parent_breakdown_never_says_title_match(self):
        import matcher
        job = {"title": "Class Teacher", "score": 79, "parent_label": "Teacher · physics not in title", "parent_qual": "physics"}
        bd = matcher.fit_breakdown(job, {"role": "teacher", "user_role": "physics teacher", "skills": []})
        self.assertIn(("⚠️", "Role: a teacher job; physics isn't in the title"), bd["rows"])
        self.assertNotIn("Title match", bd.get("title_lead", ""))
        self.assertEqual(matcher.fit_label(job), "79% fit · Teacher · physics not in title")


if __name__ == "__main__":
    unittest.main()
