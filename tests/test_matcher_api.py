"""Tests for the one-line matcher API: parse_query / keyword_rank / skill_gap / find_jobs (no network)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import matcher  # noqa: E402
from jobs import AdzunaConfigError  # noqa: E402

LLM_CFG = {"provider": "nebius-token-factory", "api_key": "k", "base_url": "http://x", "model_id": "test-model"}
STUB_CFG = {"provider": "local-stub", "api_key": "", "base_url": "http://x", "model_id": ""}


def job(i: int, title: str, desc: str) -> dict:
    return {"id": str(i), "title": title, "company": f"Co{i}", "location": "Manchester", "salary": "",
            "url": f"https://x/{i}", "description": desc, "created": ""}


def analyst_jobs() -> list[dict]:
    return [
        job(1, "Marketing Executive", "Social media and SEO."),
        job(2, "Data Analyst", "SQL and Python reporting, Tableau dashboards."),
        job(3, "Senior Data Analyst", "SQL, Excel and Tableau."),
        job(4, "Business Analyst", "Excel and stakeholder management."),
        job(5, "Data Analyst", "Python only, plus Tableau."),
        job(6, "Analyst", "Tableau and Power BI."),
        job(7, "Data Engineer", "Spark and Airflow."),
        job(8, "Reporting Analyst", "SQL and Tableau."),
        job(9, "Data Analyst Apprentice", "Excel."),
        job(10, "Shop Assistant", "Customer service."),
    ]


def llm_reply(text: str) -> dict:
    return {"text": text, "model": "test-model", "provider": "nebius-token-factory", "latency_ms": 5}


class ParseQueryTests(unittest.TestCase):
    def test_data_analyst_starter(self) -> None:
        self.assertEqual(
            matcher.parse_query("Data analyst jobs in Manchester, SQL and Python"),
            {"role": "Data analyst", "location": "Manchester", "skills": ["SQL", "Python"]},
        )

    def test_nursing_starter(self) -> None:
        self.assertEqual(matcher.parse_query("Nursing jobs in Birmingham"),
                         {"role": "Nursing", "location": "Birmingham", "skills": []})

    def test_graphic_designer_starter(self) -> None:
        q = matcher.parse_query("Junior graphic designer jobs in London")
        self.assertEqual((q["role"], q["location"]), ("Junior graphic designer", "London"))

    def test_other_shapes(self) -> None:
        q = matcher.parse_query("Data analyst in Leeds with excel, tableau")
        self.assertEqual(q, {"role": "Data analyst", "location": "Leeds", "skills": ["Excel", "Tableau"]})
        self.assertEqual(matcher.parse_query("remote UX designer")["location"], "Remote UK")
        q = matcher.parse_query("Software engineer roles near Bristol")
        self.assertEqual((q["role"], q["location"]), ("Software engineer", "Bristol"))
        q = matcher.parse_query("junior graphic designer London")
        self.assertEqual((q["role"], q["location"]), ("Junior graphic designer", "London"))
        q = matcher.parse_query("find me teaching assistant vacancies in York, safeguarding and first aid")
        self.assertEqual(q["role"], "Teaching assistant")
        self.assertEqual(q["skills"], ["Safeguarding", "First aid"])
        self.assertEqual(matcher.parse_query("hello")["role"], "")


class KeywordRankTests(unittest.TestCase):
    def setUp(self) -> None:
        self.query = {"role": "Data analyst", "location": "Manchester", "skills": ["SQL", "Python"]}

    def test_ordering_and_clamp(self) -> None:
        ranked = matcher.keyword_rank(analyst_jobs(), self.query)
        self.assertEqual(ranked[0]["id"], "2")  # title + both skills
        self.assertEqual(ranked[0]["fit"], 97)  # clamped below 100
        self.assertEqual(ranked[-1]["fit"], 35)  # clamped above 0
        fits = [j["fit"] for j in ranked]
        self.assertEqual(fits, sorted(fits, reverse=True))
        self.assertTrue(all(35 <= f <= 97 for f in fits))
        self.assertNotIn("fit", analyst_jobs()[0])  # inputs not mutated

    def test_why_only_cites_shared_skills(self) -> None:
        ranked = {j["id"]: j for j in matcher.keyword_rank(analyst_jobs(), self.query)}
        self.assertEqual(ranked["2"]["why"], "Title match; mentions SQL and Python")
        self.assertEqual(ranked["5"]["why"], "Title match; mentions Python")
        self.assertNotIn("Tableau", ranked["3"]["why"])  # in job, not in user input
        self.assertNotIn("Python", ranked["3"]["why"])  # in user input, not in job
        self.assertNotIn("mentions", ranked["10"]["why"])

    def test_no_skills_uses_title_only(self) -> None:
        ranked = matcher.keyword_rank(analyst_jobs(), {"role": "Data analyst", "location": None, "skills": []})
        self.assertEqual(ranked[0]["fit"], 97)
        self.assertEqual(ranked[0]["why"], "Title match")


class SkillGapTests(unittest.TestCase):
    def test_most_common_missing_skill(self) -> None:
        self.assertEqual(matcher.skill_gap(analyst_jobs(), ["SQL", "Python"]), "Tableau")
        self.assertEqual(matcher.skill_gap(analyst_jobs(), ["sql", "python", "tableau"]), "Excel")

    def test_none(self) -> None:
        self.assertEqual(matcher.skill_gap([job(1, "Analyst", "SQL")], ["SQL"]), "")
        self.assertEqual(matcher.skill_gap([], []), "")


class FindJobsTests(unittest.TestCase):
    TEXT = "Data analyst jobs in Manchester, SQL and Python"

    def test_keyword_only_when_llm_not_configured(self) -> None:
        with patch.object(matcher, "adzuna_search", return_value=analyst_jobs()) as search, \
             patch.object(matcher, "resolve_llm_config", return_value=STUB_CFG), \
             patch.object(matcher, "complete_sync") as llm:
            res = matcher.find_jobs(self.TEXT)
        search.assert_called_once_with("Data analyst", "Manchester", 30, 4.0)
        llm.assert_not_called()
        self.assertEqual(res["model"], "keyword")
        self.assertEqual(res["scanned"], 10)
        self.assertEqual(len(res["jobs"]), 10)  # ALL ranked, not only 3
        self.assertEqual(res["jobs"][0]["id"], "2")
        self.assertEqual(res["gap"], "Tableau")
        self.assertEqual(res["note"], "")
        self.assertEqual(res["query"]["skills"], ["SQL", "Python"])
        self.assertIsInstance(res["latency_ms"], int)

    def test_uk_wide_retry(self) -> None:
        calls = []

        def fake(role, location, limit, timeout):
            calls.append(location)
            return [] if location else analyst_jobs()

        with patch.object(matcher, "adzuna_search", side_effect=fake), \
             patch.object(matcher, "resolve_llm_config", return_value=STUB_CFG):
            res = matcher.find_jobs("Data analyst jobs in Leeds, SQL")
        self.assertEqual(calls, ["Leeds", None])
        self.assertEqual(res["note"], "No jobs in Leeds, showing UK-wide")
        self.assertEqual(res["scanned"], 10)

    def test_adzuna_config_error_propagates(self) -> None:
        with patch.object(matcher, "adzuna_search", side_effect=AdzunaConfigError("no keys")):
            with self.assertRaises(AdzunaConfigError):
                matcher.find_jobs(self.TEXT)

    def test_llm_rerank_happy_path(self) -> None:
        keyword_ids = [j["id"] for j in matcher.keyword_rank(analyst_jobs(), matcher.parse_query(self.TEXT))]
        top8 = keyword_ids[:8]
        # LLM puts the keyword #8 first and #1 last; cites SQL for job 8 (shared) and invents Rust for job 2.
        scores = [{"id": jid, "fit": 50 + i, "why": "Solid fit"} for i, jid in enumerate(top8)]
        for item in scores:
            if item["id"] == "8":  # Reporting Analyst: "SQL and Tableau" -> SQL is shared
                item["why"] = "Uses SQL daily"
        scores[0]["why"] = "Strong Rust and Python match"
        reply = "Sure! ```json\n" + json.dumps(scores) + "\n```"
        with patch.object(matcher, "adzuna_search", return_value=analyst_jobs()), \
             patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG), \
             patch.object(matcher, "complete_sync", return_value=llm_reply(reply)) as llm:
            res = matcher.find_jobs(self.TEXT)
        prompt = llm.call_args.args[0]
        self.assertEqual(sum(1 for line in prompt.splitlines() if line.startswith("- id=")), 8)
        self.assertLessEqual(llm.call_args.kwargs["timeout_seconds"], 7)
        self.assertIn("invent", llm.call_args.kwargs["system_prompt"].lower())
        ids = [j["id"] for j in res["jobs"]]
        self.assertEqual(ids[:8], list(reversed(top8)))
        self.assertEqual(ids[8:], keyword_ids[8:])  # rest keep keyword order after the top 8
        self.assertEqual(res["model"], "test-model")
        by_id = {j["id"]: j for j in res["jobs"]}
        self.assertIn("8", top8)
        self.assertEqual(by_id["8"]["why"], "Uses SQL daily")
        self.assertNotIn("Rust", by_id[top8[0]]["why"])  # invented skill replaced by factual line

    def test_llm_garbage_json_falls_back(self) -> None:
        with patch.object(matcher, "adzuna_search", return_value=analyst_jobs()), \
             patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG), \
             patch.object(matcher, "complete_sync", return_value=llm_reply("[{id: 2, fit: lots")):
            res = matcher.find_jobs(self.TEXT)
        self.assertEqual(res["model"], "keyword")
        self.assertEqual([j["id"] for j in res["jobs"]],
                         [j["id"] for j in matcher.keyword_rank(analyst_jobs(), matcher.parse_query(self.TEXT))])

    def test_llm_timeout_falls_back(self) -> None:
        with patch.object(matcher, "adzuna_search", return_value=analyst_jobs()), \
             patch.object(matcher, "resolve_llm_config", return_value=LLM_CFG), \
             patch.object(matcher, "complete_sync", side_effect=TimeoutError("timed out")):
            res = matcher.find_jobs(self.TEXT)
        self.assertEqual(res["model"], "keyword")
        self.assertEqual(res["jobs"][0]["id"], "2")
        self.assertEqual(len(res["jobs"]), 10)

    def test_logs_never_contain_user_text(self) -> None:
        with patch.object(matcher, "adzuna_search", return_value=analyst_jobs()), \
             patch.object(matcher, "resolve_llm_config", return_value=STUB_CFG), \
             self.assertLogs("job_elf.matcher", level="INFO") as logs:
            matcher.find_jobs(self.TEXT)
        joined = "\n".join(logs.output)
        for word in ("Manchester", "analyst", "SQL"):
            self.assertNotIn(word, joined)


if __name__ == "__main__":
    unittest.main()
