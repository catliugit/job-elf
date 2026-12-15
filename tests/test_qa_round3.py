"""Regressions from QA round 3: one company per results page, the user's role kept through a same-family
fallback, honest 'Remote / anywhere' results, people links for a widened search. Offline (mocked)."""
import re
import unittest
from unittest.mock import patch

import agent
import extras
import matcher
from tests.test_qa_conversations import Base, S, make_jobs, tap


def shown_companies(text):
    return re.findall(r"^\*\*\d+\. .+?\*\* · ([^·\n]+?) · ", text, re.M)


class OneCompanyPerPageTests(Base):
    def test_first_page_never_repeats_a_company_and_more_shows_the_second_role(self):
        names = ["Zopa", "Motorway", "Wise", "Trainline", "Back Market", "Wise"]
        self.ranked[:] = make_jobs(6, company_fn=lambda i: names[i])
        r = self.say("Data analyst jobs in London")
        comps = shown_companies(r["text"])
        self.assertEqual(comps, ["Zopa", "Motorway", "Wise"])
        self.assertIn("See 3 more good matches", r["metadata"]["card_payload"])
        more = self.say(tap("more"))
        self.assertEqual(shown_companies(more["text"]), ["Trainline", "Back Market", "Wise"])  # Wise's 2nd role
        self.assertIn("every live", self.say(tap("more"))["title"])

    def test_more_button_only_when_something_is_held_back(self):
        self.ranked[:] = make_jobs(3)
        r = self.say("Data analyst jobs in London")
        self.assertNotIn('"action":"more"', r["metadata"]["card_payload"])
        self.ranked[:] = make_jobs(4)
        r = self.say("Data analyst jobs in London")
        self.assertIn("See 1 more good match", r["metadata"]["card_payload"])

    def test_more_pages_never_repeat_a_company(self):
        names = ["Databricks", "Databricks", "SumUp", "SumUp", "N26", "Celonis", "Celonis", "GitLab", "GitLab",
                 "Stripe", "Stripe", "Wolt", "Zalando", "Delivery Hero"]
        self.ranked[:] = make_jobs(len(names), company_fn=lambda i: names[i])
        r = self.say("Data analyst jobs in London")
        pages = [shown_companies(r["text"])]
        for _ in range(10):
            more = self.say(tap("more"))
            comps = shown_companies(more["text"])
            if not comps:
                break
            pages.append(comps)
        for comps in pages:
            self.assertEqual(len(comps), len(set(comps)), pages)
        shown = [c for p in pages for c in p]
        self.assertEqual(len(shown), len(names))  # every job reachable (max 2 per company here)

    def test_next_unseen_is_one_per_company(self):
        ranked = [{"id": str(i), "company": c} for i, c in enumerate(["A", "A Ltd", "B", "B", "C"])]
        self.assertEqual([j["id"] for j in matcher.next_unseen(ranked, [])], ["0", "2", "4"])
        self.assertEqual([j["id"] for j in matcher.next_unseen(ranked, ["0", "2", "4"])], ["1", "3"])


class FallbackRoleKeptTests(Base):
    def test_same_family_fallback_does_not_overwrite_the_saved_role(self):
        note = "No strong Graphic designer jobs in London right now, so here are brand designer jobs in London."
        with patch.object(agent, "_localize", return_value=("brand designer", "London", note)) as loc:
            r = self.say("Graphic designer jobs in London")
            self.assertEqual(self.requests, [])  # a related role is never searched unasked (option A)
            self.assertIn("brand designer", r["text"])
            r = self.say(tap("related", "brand designer"))  # one tap: the related role's jobs
            st = agent._get_state(S)
            self.assertEqual(self.requests[-1]["role"], "brand designer")  # the fallback search ran
            self.assertEqual(st["role"].lower(), "graphic designer")  # but the user's role is kept
            self.assertIn("brand designer", r["title"].lower())
            self.assertIn("brand designer", self.say(tap("weaker"))["text"].lower())  # the next page: this result
            self.say("in Manchester")  # a refinement searches what the user asked for
            self.assertEqual(loc.call_args[0][0].lower(), "graphic designer")

    def test_remote_fallback_keeps_the_saved_role(self):
        support = [{"id": "s1", "title": "Customer Support Associate", "company": "A", "location": "Remote",
                    "description": ""}]
        with patch.object(agent.sources, "search_index",
                          side_effect=lambda r, p, limit=None: support if "support" in r.lower() else []), \
                patch.object(agent.sources, "index_stats", return_value=(100, 5)):
            self.say("hi")
            for a in ("Europe", "United Kingdom", "Remote", "Marketing & sales", "Social media manager"):
                self.say(tap("intake", a))
            self.say("actually customer success")
            self.say(tap("intake", "0-1 years"))
            r = self.say(tap("intake", "Skip, show my jobs"))
            self.assertIn("Show customer support jobs (closest)", r["metadata"].get("card_payload", ""))
            self.say(tap("related", "customer support"))
        self.assertEqual(self.requests[-1]["role"], "customer support")
        self.assertEqual(agent._get_state(S)["role"].lower(), "customer success")


class RemoteAnywhereTests(Base):
    def guided(self):
        self.say("hi")
        for a in ("Remote / anywhere", "Marketing & sales", "Marketing assistant", "0-1 years", "Skip, show my jobs"):
            r = self.say(tap("intake", a))
        return r

    def test_only_on_site_strong_jobs_says_so_up_front(self):
        self.ranked[:] = [{**j, "title": "Marketing Assistant", "location": "Valbonne, France"} for j in make_jobs(1)]
        r = self.guided()
        self.assertIn("No strong remote", r["text"])
        self.assertIn("on-site", r["text"])
        self.assertLess(r["text"].index("No strong remote"), r["text"].index("Valbonne"))

    def test_remote_jobs_lead_and_no_on_site_note(self):
        self.ranked[:] = [{**j, "title": "Marketing Assistant", "location": loc}
                          for j, loc in zip(make_jobs(2), ["Valbonne, France", "Remote"])]
        r = self.guided()
        self.assertNotIn("No strong remote", r["text"])
        self.assertIn("Remote", r["text"])
        # known issue: an on-site job abroad must not pad a 'Remote / anywhere' list that has good remote jobs
        self.assertNotIn("Valbonne", r["text"])
        self.assertNotIn("Valbonne", agent._top10_reply(agent._get_state(S))["text"])


class PeopleLinksFollowTheSearchTests(unittest.TestCase):
    def people_city(self, state):
        with patch.object(extras, "recruiters_reply", return_value={"markdown": ""}) as rec, \
                patch.object(extras, "events_reply", return_value={"markdown": ""}) as ev:
            agent._auto_extras(state)
        return rec.call_args.kwargs["default_city"], ev.call_args.kwargs["default_city"]

    def test_widened_to_the_country_uses_the_country(self):
        state = {"role": "Sales assistant", "location": "United Kingdom", "city": "Manchester",
                 "country": "United Kingdom", "ranked": []}
        people, events = self.people_city(state)
        self.assertNotIn("Manchester", people)
        self.assertIn("UK", people)
        self.assertEqual(events, "Manchester")  # events stay near the user

    def test_city_search_keeps_the_city(self):
        state = {"role": "Data analyst", "location": "London", "city": "London", "country": "United Kingdom"}
        self.assertEqual(self.people_city(state)[0], "London")

    def test_remote_search_uses_home_place(self):
        state = {"role": "Data analyst", "location": "Remote UK", "city": "Leeds", "country": "United Kingdom"}
        self.assertEqual(self.people_city(state)[0], "Leeds")


if __name__ == "__main__":
    unittest.main()
