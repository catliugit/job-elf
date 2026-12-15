"""ASI:One Interactive Card shape tests (no network)."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import cards  # noqa: E402
import matcher  # noqa: E402

REQUIRED_KEYS = {"card_protocol_version", "requires_card_interaction", "card_kind", "card_payload"}
VALID_KINDS = {"carousel", "detail", "form", "review", "custom"}
ELEMENT_TYPES = {"section", "group", "divider", "heading", "text", "badge", "button"}


def sample_result(n: int = 3, gap: str | None = "Tableau") -> dict:
    return {
        "role": "Data analyst",
        "location": "Manchester",
        "mode": "AI match",
        "n_jobs": 18,
        "biggest_gap": gap,
        "matches": [
            {
                "id": f"j{i}",
                "title": f"Data Analyst {i}",
                "company": f"Co {i}",
                "location": "Manchester",
                "salary": "£40k–£50k" if i % 2 == 0 else "",
                "url": f"https://www.adzuna.co.uk/jobs/land/ad/j{i}",
                "why": "Matches your SQL, Python",
                "score": 85 - i * 10,
                "missing_skills": ["Tableau"],
            }
            for i in range(n)
        ],
    }


class CardShapeMixin:
    def assert_valid_metadata(self, metadata: dict) -> dict:
        self.assertTrue(REQUIRED_KEYS.issubset(metadata))
        for key, value in metadata.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(value, str, key)
        self.assertEqual(metadata["card_protocol_version"], "1")
        self.assertEqual(metadata["requires_card_interaction"], "true")
        self.assertIn(metadata["card_kind"], VALID_KINDS)
        self.assertLessEqual(len(metadata["card_payload"].encode("utf-8")), cards.MAX_PAYLOAD_BYTES)
        payload = json.loads(metadata["card_payload"])
        self.assertIsInstance(payload, dict)
        self.assertNotIn("payload", payload)  # top level, no wrapper
        return payload

    def walk(self, element: dict):
        yield element
        for child in element.get("children") or []:
            yield from self.walk(child)


class FormCardTests(CardShapeMixin, unittest.TestCase):
    def test_form_card_shape(self) -> None:
        narration, metadata = cards.search_form_card()
        self.assertTrue(narration.strip())
        payload = self.assert_valid_metadata(metadata)
        self.assertEqual(metadata["card_kind"], "form")
        self.assertEqual(payload["title"], "Find my top 3 jobs")
        fields = {f["name"]: f for f in payload["fields"]}
        self.assertEqual(set(fields), {"role", "city", "level", "skills", "cv"})
        self.assertTrue(fields["role"]["required"])
        self.assertFalse(fields["skills"]["required"])
        self.assertFalse(fields["cv"]["required"])
        self.assertEqual(fields["cv"]["label"], "Paste your CV or LinkedIn 'About + Experience' (optional)")
        for f in payload["fields"]:
            self.assertIn(f["kind"], {"text", "number", "email", "select", "checkbox"})
            self.assertIsInstance(f["label"], str)
            if f["kind"] == "select":
                self.assertTrue(f["options"])
                for opt in f["options"]:
                    self.assertEqual(set(opt), {"value", "label"})
        # City is free text so any city/country (or Remote) works worldwide.
        self.assertEqual(fields["city"]["kind"], "text")
        self.assertFalse(fields["city"]["required"])
        self.assertEqual(payload["submit_cta"]["selection"], {"action": "search"})
        self.assertIn("Find my top 3", payload["submit_cta"]["label"])

    def test_form_submission_round_trip_parses(self) -> None:
        # ASI:One merges field values with submit_cta.selection.
        submitted = {"role": "UX designer", "city": "Leeds", "level": "Senior (5+ yrs)", "skills": "Figma", "action": "search"}
        p = matcher.parse_request(json.loads(json.dumps(submitted)))
        self.assertEqual((p["role"], p["location"], p["level"], p["skills"]), ("UX designer", "Leeds", "senior", ["Figma"]))


class ResultsCardTests(CardShapeMixin, unittest.TestCase):
    def test_results_card_shape(self) -> None:
        narration, metadata = cards.results_card(sample_result())
        payload = self.assert_valid_metadata(metadata)
        self.assertEqual(metadata["card_kind"], "custom")
        self.assertEqual(set(payload), {"root"})
        root = payload["root"]
        self.assertLessEqual(cards.element_depth(root), cards.MAX_DEPTH)
        self.assertEqual(root["type"], "section")
        self.assertIn("Your top 3 · Data analyst jobs in Manchester", root["title"])

        elements = list(self.walk(root))
        for el in elements:
            self.assertIn(el["type"], ELEMENT_TYPES)
            if el["type"] == "group":
                self.assertIn(el["direction"], {"row", "column"})
            if el["type"] == "badge":
                self.assertIn(el["variant"], {"info", "success", "warning", "danger"})
            if el["type"] == "button":
                action = el["action"]
                self.assertTrue("selection" in action or "redirect" in action)
                if "redirect" in action:
                    self.assertTrue(action["redirect"].startswith(("http://", "https://")))

        buttons = [el for el in elements if el["type"] == "button"]
        # one Apply button per job, each naming its company (screen readers can tell them apart)
        applies = [b for b in buttons if "redirect" in b["action"]]
        self.assertEqual([b["label"] for b in applies], ["Apply at Co 0", "Apply at Co 1", "Apply at Co 2"])
        self.assertTrue(all(b.get("primary") for b in applies))
        selections = [b["action"]["selection"] for b in buttons if "selection" in b["action"]]
        self.assertIn({"action": "more"}, selections)
        self.assertIn({"action": "refine"}, selections)
        self.assertLessEqual(len(selections), cards.MAX_ACTION_BUTTONS + 1)  # never an 8-button wall
        badges = [el for el in elements if el["type"] == "badge"]
        fits = [b for b in badges if b["label"].endswith("% fit")]
        self.assertEqual([b["label"] for b in fits], ["85% fit", "75% fit", "65% fit"])  # same unit as the text
        # design round 4: green 80%+ = strong, blue 70-79% = worth a look (as the explainer says), amber under 70
        self.assertEqual([b["variant"] for b in fits], ["success", "info", "warning"])
        self.assertTrue(any(b["variant"] == "info" and "£" in b["label"] for b in badges))
        self.assertTrue(any(b["label"] == "Salary not listed" for b in badges))
        self.assertTrue(any(el.get("value", "").startswith("💡 3 of these 3 jobs ask for Tableau") for el in elements))
        self.assertTrue(any(el.get("value") == matcher.FIT_EXPLAINER for el in elements))
        self.assertNotIn("quick match", root.get("subtitle", ""))
        self.assertFalse(any(str(el.get("value", "")).startswith("via ") for el in elements))

        # Narration = full plain-text fallback, same fit unit, no coloured circles.
        for job in sample_result()["matches"]:
            self.assertIn(job["title"], narration)
            self.assertIn(job["url"], narration)
        self.assertIn("**85% fit**", narration)
        self.assertNotIn("🟢", narration)
        self.assertNotIn("🟡", narration)
        self.assertIn("ask for Tableau", narration)

    def test_results_card_without_gap_or_url(self) -> None:
        result = sample_result(gap=None)
        result["matches"][0]["url"] = ""
        _narration, metadata = cards.results_card(result)
        root = json.loads(metadata["card_payload"])["root"]
        elements = list(self.walk(root))
        self.assertEqual(sum(1 for el in elements if el.get("type") == "button" and "redirect" in el.get("action", {})), 2)
        self.assertFalse(any("ask for" in str(el.get("value", "")) for el in elements))

    def test_one_off_gap_and_swap_note(self) -> None:
        result = sample_result(gap="Tableau")
        for j in result["matches"][1:]:
            j["missing_skills"] = []
        result["card_title"] = "No graphic designer jobs in London today · closest: brand designer"
        _n, metadata = cards.results_card(result, note="No graphic designer jobs in London, so these are brand designer jobs.")
        root = json.loads(metadata["card_payload"])["root"]
        self.assertEqual(root["title"], "No graphic designer jobs in London today · closest: brand designer")
        first = root["children"][0]
        self.assertEqual((first["type"], first["style"]), ("text", "emphasis"))  # the swap is the first thing seen
        self.assertTrue(first["value"].startswith("⚠️ No graphic designer"))
        self.assertFalse(any("ask for" in str(el.get("value", "")) for el in self.walk(root)))  # 1 job is no pattern

    def test_buttons_wrap_in_rows_of_two(self) -> None:
        row = cards.button_rows([("A", "a"), ("B", "b"), ("C", "c"), ("D", "d")])
        self.assertEqual(row["direction"], "column")
        self.assertEqual([len(r["children"]) for r in row["children"]], [2, 2])


class AgentCardWiringTests(CardShapeMixin, unittest.TestCase):
    def setUp(self) -> None:
        agent.reset_history()

    def test_greeting_returns_form_card_and_results_return_custom_card(self) -> None:
        text, metadata = asyncio.run(agent.handle_user_query_with_card("hi", sender="agent1qcard", track_usage=False))
        self.assertIn("### Job Elf", text)
        self.assertEqual(metadata["card_kind"], "custom")  # guided question card with tap buttons
        self.assertIn("Other country", metadata["card_payload"])

        fake = [
            {"id": f"j{i}", "title": "Data Analyst", "company": f"Co {i}", "location": "Leeds", "salary": "",
             "url": f"https://e.com/{i}", "description": "SQL and Python", "created": ""}
            for i in range(15)
        ]
        no_llm = {"provider": "local-stub", "api_key": "", "base_url": "", "model_id": ""}
        with patch.object(matcher, "adzuna_search", return_value=fake), patch.object(matcher, "resolve_llm_config", return_value=no_llm):
            text, metadata = asyncio.run(
                agent.handle_user_query_with_card("Data analyst jobs in Leeds, SQL, junior", sender="agent1qcard", track_usage=False)
            )
            more_text, more_meta = asyncio.run(
                agent.handle_user_query_with_card('{"action": "more"}', sender="agent1qcard", track_usage=False)
            )
        self.assertIn("### Job Elf", text)
        self.assertNotIn("status:", text)  # telemetry goes to the log, never into the chat
        self.assertIn("Tap **Apply**", text)  # one narration line: the card carries the jobs
        self.assertNotIn("https://e.com/", text)
        self.assert_valid_metadata(metadata)
        self.assertEqual(metadata["card_kind"], "custom")
        self.assertIn("### Job Elf", more_text)
        self.assertEqual(more_meta["card_kind"], "custom")

    def test_fallbacks_are_text_only(self) -> None:
        async def slow(_t: str) -> dict:
            await asyncio.sleep(1)
            return {}

        text, metadata = asyncio.run(
            agent.handle_user_query_with_card("x", sla_seconds=0.05, worker=slow, track_usage=False)
        )
        self.assertIn("Job Elf · Fast Fallback", text)
        self.assertIsNone(metadata)



FAKE_JOBS = [
    {"id": f"j{i}", "title": "Data Analyst", "company": f"Co {i}", "location": "Leeds", "salary": "",
     "url": f"https://e.com/{i}", "description": "SQL and Python", "created": ""}
    for i in range(5)
]
NO_LLM = {"provider": "local-stub", "api_key": "", "base_url": "", "model_id": ""}


class QuickActionRoutingTests(CardShapeMixin, unittest.TestCase):
    SENDER = "agent1qquick"

    def setUp(self) -> None:
        agent.reset_history()

    def ask(self, text: str):
        return asyncio.run(agent.handle_user_query_with_card(text, sender=self.SENDER, track_usage=False))

    def test_remote_action_reruns_last_search_remote(self) -> None:
        with patch.object(matcher, "adzuna_search", return_value=FAKE_JOBS), \
                patch.object(matcher, "resolve_llm_config", return_value=NO_LLM), \
                patch.object(agent, "find_matches", wraps=agent.find_matches) as spy:
            self.ask("Data analyst jobs in Leeds, SQL, junior")
            text, meta = self.ask('{"action": "remote"}')
        self.assertEqual(spy.call_args_list[-1].args[0]["location"], "Remote UK")
        self.assertEqual(spy.call_args_list[-1].args[0]["role"], spy.call_args_list[0].args[0]["role"])
        self.assertEqual(meta["card_kind"], "custom")

    def test_remote_action_without_search_asks_for_role(self) -> None:
        text, meta = self.ask('{"action": "remote"}')
        self.assertIn("role", text)
        self.assertEqual(meta["card_kind"], "custom")  # guided first question (region bubbles) replaced the form

    def test_cv_action_and_text_show_cv_prompt_with_form(self) -> None:
        for msg in ('{"action": "cv"}', "Paste my CV"):
            text, meta = self.ask(msg)
            self.assertIn("About + Experience", text)
            self.assertEqual(meta["card_kind"], "custom")

    def test_events_and_recruiters_fallback_when_extras_missing(self) -> None:
        with patch.dict(sys.modules, {"extras": None}):  # import extras -> ImportError
            for msg, what in (('{"action": "events"}', "Local meetups"), ("events", "Local meetups"),
                              ('{"action": "recruiters"}', "Recruiter searches"), ("recruiters", "Recruiter searches")):
                text, meta = self.ask(msg)
                self.assertIn(f"Job Elf · {what} are coming soon", text)
                self.assertIsNone(meta)

    def test_form_with_cv_uses_cv_skills_and_level(self) -> None:
        cv = "Senior analyst. 6 years building dashboards in Tableau and Power BI, Python, SQL, stakeholder reporting."
        submitted = json.dumps({"role": "Data analyst", "city": "Leeds", "skills": "", "cv": cv, "action": "search"})
        with patch.object(matcher, "adzuna_search", return_value=FAKE_JOBS), \
                patch.object(matcher, "resolve_llm_config", return_value=NO_LLM), \
                patch.object(agent, "find_matches", wraps=agent.find_matches) as spy:
            text, meta = self.ask(submitted)
        request = spy.call_args.args[0]
        self.assertEqual(request["role"], "Data analyst")
        self.assertTrue({"Tableau", "Python", "SQL"} <= set(request["skills"]), request["skills"])
        self.assertEqual(request["level"], "senior")
        self.assertEqual(meta["card_kind"], "custom")
        self.assertTrue(agent._get_state(self.SENDER).get("cv", "").startswith("Senior analyst"))

    def test_form_without_cv_unchanged(self) -> None:
        submitted = json.dumps({"role": "Data analyst", "city": "Leeds", "skills": "SQL", "action": "search"})
        with patch.object(matcher, "adzuna_search", return_value=FAKE_JOBS), \
                patch.object(matcher, "resolve_llm_config", return_value=NO_LLM):
            _text, meta = self.ask(submitted)
        self.assertEqual(meta["card_kind"], "custom")
        self.assertNotIn("cv", agent._get_state(self.SENDER))


class LinkedInUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        agent.reset_history()

    def test_linkedin_url_gets_save_to_pdf_steps_and_is_never_fetched(self) -> None:
        for msg in ("https://www.linkedin.com/in/jane-doe-123/", "here's my profile linkedin.com/in/janedoe"):
            with patch("urllib.request.urlopen", side_effect=AssertionError("must not fetch")):
                reply = agent.route_message(msg, "agent1qli")
            self.assertEqual(reply["title"], "Job Elf · I can't open LinkedIn links")
            for step in ("your profile", "More", "Save to PDF", "copy all the text", "Paste it here", "About", "Experience"):
                self.assertIn(step, reply["text"])

    def test_linkedin_url_inside_search_still_searches(self) -> None:
        self.assertFalse(agent._is_linkedin_only(
            "Data analyst jobs in Leeds, SQL and Python, here is my profile linkedin.com/in/janedoe and some more context"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
