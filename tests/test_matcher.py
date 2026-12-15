"""Job Elf matcher, job source and routing tests (no network)."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import jobs  # noqa: E402
import matcher  # noqa: E402

LLM_CFG = {"provider": "nebius-token-factory", "api_key": "k", "base_url": "http://x", "model_id": "test-model"}
NO_LLM_CFG = {"provider": "local-stub", "api_key": "", "base_url": "http://x", "model_id": ""}


def fake_jobs(n: int = 8) -> list[dict]:
    descs = [
        "SQL and Python reporting with Tableau dashboards",
        "Excel and SQL stakeholder reporting",
        "Power BI and SQL, Tableau a plus",
        "Python, Google Analytics and SQL",
        "Excel and SQL; Tableau desirable",
        "Python and statistics, Tableau",
        "Customer service and Excel",
        "SQL, Python, Snowflake and dbt",
    ]
    return [
        {
            "id": f"j{i}",
            "title": "Data Analyst" if i % 2 else "Reporting Analyst",
            "company": f"Co {i}",
            "location": "Manchester",
            "salary": "£40k–£50k",
            "url": f"https://example.com/j{i}",
            "description": descs[i % len(descs)],
            "created": "2026-12-01",
        }
        for i in range(n)
    ]


class ParseRequestTests(unittest.TestCase):
    def test_data_analyst_one_liner(self) -> None:
        p = matcher.parse_request("Data analyst jobs in Manchester, SQL and Python, junior")
        self.assertEqual(p["role"], "Data analyst")
        self.assertEqual(p["location"], "Manchester")
        self.assertEqual(p["skills"], ["SQL", "Python"])

    def test_nursing_one_liner(self) -> None:
        p = matcher.parse_request("Nursing jobs in Birmingham, NHS band 5, 2 years experience")
        self.assertEqual(p["role"], "Nursing")
        self.assertEqual(p["location"], "Birmingham")
        self.assertIn("NHS band 5", p["skills"])
        self.assertEqual(p["years"], 2)
        self.assertEqual(p["level"], "mid")
        self.assertFalse(any("year" in s.lower() for s in p["skills"]))

    def test_junior_designer_one_liner(self) -> None:
        p = matcher.parse_request("Junior graphic designer jobs in London, Figma and Adobe")
        self.assertEqual(p["role"].lower(), "graphic designer")
        self.assertEqual(p["location"], "London")
        self.assertEqual(p["level"], "junior")
        self.assertEqual(p["skills"], ["Figma", "Adobe"])

    def test_other_shapes(self) -> None:
        self.assertEqual(matcher.parse_request("data analyst in Leeds")["role"], "data analyst")
        self.assertEqual(matcher.parse_request("Senior UX designer roles, remote, Figma")["location"], "Remote UK")
        p = matcher.parse_request("frontend developer jobs, React, TypeScript")
        self.assertIsNone(p["location"])  # UK-wide is fine
        self.assertEqual(p["skills"], ["React", "TypeScript"])

    def test_no_role_for_chit_chat(self) -> None:
        for text in ["hello", "what can you do", "tell me a joke", "help me find a job"]:
            self.assertIsNone(matcher.parse_request(text)["role"], text)

    def test_form_payload(self) -> None:
        p = matcher.parse_request(
            {"action": "search", "role": "Nurse", "city": "Leeds", "level": "Mid (2-5 yrs)", "skills": "NHS, safeguarding"}
        )
        self.assertEqual(p["role"], "Nurse")
        self.assertEqual(p["location"], "Leeds")
        self.assertEqual(p["level"], "mid")
        self.assertEqual(p["skills"], ["NHS", "safeguarding"])


class JobSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        jobs.clear_cache()
        self._env = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        jobs.clear_cache()

    def test_salary_formatting(self) -> None:
        self.assertEqual(jobs.format_salary(45000, 55000, "0"), "£45k–£55k")
        self.assertEqual(jobs.format_salary(45000, 55000, "1"), "£45k–£55k est.")
        self.assertEqual(jobs.format_salary(None, 30000), "£30k")
        self.assertEqual(jobs.format_salary(None, None), "")

    def test_normalize_and_dedupe(self) -> None:
        raw = {
            "id": 1, "title": "<strong>Data</strong> Analyst", "company": {"display_name": "Acme"},
            "location": {"display_name": "Leeds"}, "redirect_url": "https://a", "description": "x" * 900,
            "salary_min": 30000, "salary_max": 30000, "salary_is_predicted": "1", "created": "c",
        }
        job = jobs.normalize_adzuna_job(raw)
        self.assertEqual(job["title"], "Data Analyst")
        self.assertLessEqual(len(job["description"]), 400)
        self.assertEqual(job["salary"], "£30k est.")
        dup = dict(job, id="2", title="data analyst ")
        self.assertEqual(len(jobs.dedupe_jobs([job, dup])), 1)

    def test_missing_keys_raise(self) -> None:
        os.environ.pop("ADZUNA_APP_ID", None)
        os.environ.pop("ADZUNA_APP_KEY", None)
        with self.assertRaises(jobs.AdzunaConfigError):
            jobs.adzuna_search("analyst", "Leeds")

    def test_remote_query_and_cache(self) -> None:
        os.environ["ADZUNA_APP_ID"] = "id"
        os.environ["ADZUNA_APP_KEY"] = "key"
        urls = []

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout):
            urls.append(req.full_url)
            self.assertLessEqual(timeout, 4)
            return _Resp(json.dumps({"results": []}).encode())

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            jobs.adzuna_search("UX designer", "Remote UK")
            jobs.adzuna_search("UX designer", "Remote UK")  # cached
        self.assertEqual(len(urls), 1)
        self.assertNotIn("where=", urls[0])
        self.assertIn("what=UX+designer+remote", urls[0])
        self.assertIn("max_days_old=21", urls[0])


class ScoringTests(unittest.TestCase):
    profile = {"role": "Data analyst", "location": "Manchester", "skills": ["SQL", "Python"], "level": None, "years": None}

    def test_extract_json_list(self) -> None:
        self.assertEqual(matcher.extract_json_list('```json\n[{"id":"a","score":5}]\n```'), [{"id": "a", "score": 5}])
        truncated = 'Sure: [{"id":"a","score":5},{"id":"b","score":7},{"id":"c","sc'
        self.assertEqual([o["id"] for o in matcher.extract_json_list(truncated)], ["a", "b"])

    def test_fallback_when_llm_raises(self) -> None:
        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs()),
            patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG),
            patch.object(matcher, "complete_sync", side_effect=RuntimeError("boom")),
        ):
            result = matcher.find_matches(self.profile)
        self.assertEqual(result["mode"], "quick match")
        self.assertEqual(result["path"], "quick")
        self.assertEqual(len(result["matches"]), 3)
        scores = [m["score"] for m in result["matches"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for m in result["matches"]:
            hay = f"{m['title']} {m['description']}"
            for skill in m["matched_skills"]:
                self.assertTrue(matcher.text_has_skill(hay, skill))

    def test_llm_scores_used_and_invented_skills_dropped(self) -> None:
        reply = json.dumps(
            [
                {"id": "j0", "score": 95, "why": "Strong Kubernetes and SQL background", "missing": ["Tableau", "Rust"]},
                {"id": "j3", "score": 90, "why": "Python and SQL for marketing data", "missing": []},
            ]
        )
        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs()),
            patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG),
            patch.object(matcher, "complete_sync", return_value={"text": reply, "model": "test-model", "provider": "nebius"}),
        ):
            result = matcher.find_matches(self.profile)
        self.assertEqual(result["path"], "llm")
        self.assertEqual(result["matches"][0]["id"], "j0")
        self.assertNotIn("Kubernetes", result["matches"][0]["why"])  # invented skill rejected
        self.assertEqual(result["matches"][0]["missing_skills"], ["Tableau"])  # 'Rust' not in job text
        self.assertEqual(result["matches"][1]["why"], "Python and SQL for marketing data")
        self.assertIsNone(result["biggest_gap"])  # one job asking for Tableau is not a pattern worth a 'gap' line

    def test_sla_budget_with_slow_llm(self) -> None:
        def slow_llm(*_a, **_k):
            time.sleep(6)
            return {"text": "[]", "provider": "nebius"}

        started = time.monotonic()
        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs()),
            patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG),
            patch.object(matcher, "complete_sync", side_effect=slow_llm),
        ):
            result = matcher.find_matches(self.profile, deadline_seconds=4.0)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 4.0)
        self.assertEqual(result["mode"], "quick match")
        self.assertEqual(len(result["matches"]), 3)  # never zero jobs

    def test_llm_timeout_respects_cap(self) -> None:
        seen = {}

        def capture(*_a, **kw):
            seen.update(kw)
            raise RuntimeError("x")

        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs()),
            patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG),
            patch.object(matcher, "complete_sync", side_effect=capture),
        ):
            matcher.find_matches(self.profile)
        self.assertLessEqual(seen["timeout_seconds"], 7.0)
        self.assertEqual(seen["max_tokens"], 500)

    def test_only_top8_sent_to_llm(self) -> None:
        sent = {}

        def capture(prompt, **_kw):
            sent["prompt"] = prompt
            raise RuntimeError("x")

        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs(20)),
            patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG),
            patch.object(matcher, "complete_sync", side_effect=capture),
        ):
            matcher.find_matches(self.profile)
        self.assertEqual(sent["prompt"].count("- id="), 8)

    def test_zero_results_retries_uk_wide(self) -> None:
        calls = []

        def search(role, location, limit, timeout):
            calls.append(location)
            return [] if location else fake_jobs()

        with (
            patch.object(matcher, "adzuna_search", side_effect=search),
            patch.object(matcher, "resolve_llm_config", return_value=NO_LLM_CFG),
        ):
            result = matcher.find_matches(self.profile)
        self.assertEqual(calls, ["Manchester", None])
        self.assertTrue(result["widened"])
        self.assertEqual(result["location"], "UK-wide")

    def test_logs_never_contain_user_text(self) -> None:
        secret = "Zanzibarian quantum herpetologist"
        with (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs()),
            patch.object(matcher, "resolve_llm_config", return_value=NO_LLM_CFG),
            self.assertLogs("job_elf.matcher", level="INFO") as logs,
        ):
            matcher.find_matches(f"{secret} jobs in Leeds, SQL")
        joined = "\n".join(logs.output)
        self.assertNotIn("Zanzibarian", joined)
        self.assertIn("path=quick", joined)
        self.assertIn("n_jobs=8", joined)


class RoutingTests(unittest.TestCase):
    sender = "agent1qroutingtest"

    def setUp(self) -> None:
        agent.reset_history()
        self._env = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        agent.reset_history()

    def _patches(self):
        return (
            patch.object(matcher, "adzuna_search", return_value=fake_jobs(8)),
            patch.object(matcher, "resolve_llm_config", return_value=NO_LLM_CFG),
        )

    def test_greeting_never_calls_llm(self) -> None:
        with patch.object(matcher, "complete_sync", side_effect=AssertionError("no LLM chat")):
            for text in ["hello", "what can you do", "help", "tell me a joke"]:
                agent.reset_history()
                reply = agent.route_message(text, self.sender)
                self.assertTrue(reply["title"].startswith("Job Elf"))
                if text in ("hello", "tell me a joke"):  # greetings and off-topic start the guided questions
                    self.assertIn("where", reply["text"])
                else:
                    self.assertIn("top 3", reply["text"])

    def test_more_pagination_and_exhaustion(self) -> None:
        p1, p2 = self._patches()
        with p1 as search, p2:
            first = agent.route_message("Data analyst jobs in Manchester, SQL and Python, junior", self.sender)
            second = agent.route_message("more", self.sender)
            third = agent.route_message(json.dumps({"action": "more"}), self.sender)
            fourth = agent.route_message("more", self.sender)
        self.assertEqual(search.call_count, 1)
        # First reply = the top 3 of the 5 strong (70%+) matches; "more" shows the other 2 and never pads
        # with the weaker 3 (QA: "that's every one live right now" then "more" returned another job).
        self.assertTrue(first["title"].startswith("Job Elf · Your top 3"), first["title"])
        self.assertIn("See 2 more good matches", first["metadata"]["card_payload"])
        self.assertIn("More", second["title"])
        state = agent._get_state(self.sender)
        self.assertEqual(len(state["seen"]), 5)
        self.assertIn("every live match", third["title"])
        self.assertIn("every live match", fourth["title"])

    def test_more_without_state_asks_again(self) -> None:
        reply = agent.route_message("more", "agent1qfresh")
        self.assertIn("last search", reply["text"])
        self.assertTrue(reply["title"].startswith("Job Elf"))

    def test_missing_adzuna_keys_message(self) -> None:
        os.environ["ADZUNA_APP_ID"] = ""
        os.environ["ADZUNA_APP_KEY"] = ""
        reply = agent.route_message("Data analyst jobs in Manchester, SQL and Python, junior", self.sender)
        self.assertIn("not connected", reply["title"])
        self.assertIn("job sources", reply["text"])  # users never see API key names
        self.assertEqual(reply["status"], "needs_setup")

    def test_form_submission_payload(self) -> None:
        p1, p2 = self._patches()
        with p1 as search, p2:
            reply = agent.route_message(
                json.dumps({"action": "search", "role": "Data analyst", "city": "Remote UK", "level": "Entry / Junior", "skills": "SQL"}),
                self.sender,
            )
        search.assert_called_once()
        self.assertEqual(search.call_args.args[1], "Remote UK")
        self.assertTrue(reply["title"].startswith("Job Elf · Your top 3"), reply["title"])

    def test_delete_my_data_flow(self) -> None:
        p1, p2 = self._patches()
        with p1, p2:
            agent.route_message("Data analyst jobs in Leeds, SQL, junior", self.sender)
            cv = "My CV: " + "Experienced with Tableau, SQL and Python. " * 20
            agent.route_message(cv, self.sender)
        state = agent._get_state(self.sender)
        self.assertLessEqual(len(state["cv"]), 600)
        self.assertIn("Tableau", state["skills"])
        confirm = agent.route_message("delete my data", self.sender)
        self.assertIn("yes", confirm["text"])
        self.assertTrue(agent._get_state(self.sender))  # not wiped before confirmation
        done = agent.route_message("yes", self.sender)
        self.assertIn("deleted", done["title"])
        self.assertEqual(agent._get_state(self.sender), {})

    def test_cv_never_sent_to_job_search(self) -> None:
        p1, p2 = self._patches()
        with p1 as search, p2:
            agent.route_message("Data analyst jobs in Leeds, junior", self.sender)
            agent.route_message("CV: Jane Example, 07700 900000, " + "SQL Tableau experience. " * 30, self.sender)
        for call in search.call_args_list:
            self.assertNotIn("07700", " ".join(str(a) for a in call.args))
            self.assertEqual(call.args[0], "Data analyst")


if __name__ == "__main__":
    unittest.main(verbosity=2)
