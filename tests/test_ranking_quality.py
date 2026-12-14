"""Ranking quality: company dedupe, seniority, location, calibrated scores, why lines, no-location label (no network)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import matcher  # noqa: E402
import sources  # noqa: E402

NO_LLM_CFG = {"provider": "local-stub", "api_key": "", "base_url": "http://x", "model_id": ""}


def job(i, title, company="Acme", location="London", desc=""):
    return {"id": str(i), "title": title, "company": company, "location": location, "description": desc,
            "url": "https://x", "salary": "", "created": "2026-12-01", "source": "test"}


class CompanyDedupeTests(unittest.TestCase):
    def test_company_stem_strips_legal_suffixes(self) -> None:
        self.assertEqual(matcher.company_stem("Whalar"), matcher.company_stem("Whalar Group"))
        self.assertEqual(matcher.company_stem("Acme Ltd."), "acme")
        self.assertEqual(matcher.company_stem("Acme UK Limited"), "acme")
        self.assertNotEqual(matcher.company_stem("Acme"), matcher.company_stem("Apex"))

    def test_next_unseen_prefers_distinct_companies(self) -> None:
        ranked = [job(1, "A", "Whalar"), job(2, "B", "Whalar Group"), job(3, "C", "Monzo"), job(4, "D", "Wise")]
        self.assertEqual([j["id"] for j in matcher.next_unseen(ranked, [])], ["1", "3", "4"])

    def test_next_unseen_one_company_per_page_rest_on_later_pages(self) -> None:
        # QA round 3: never the same company twice on a page; its other jobs still come on later pages
        ranked = [job(1, "A", "Primark"), job(2, "B", "Primark Ltd"), job(3, "C", "Primark")]
        seen: list = []
        for want in (["1"], ["2"], ["3"], []):
            page = matcher.next_unseen(ranked, seen)
            self.assertEqual([j["id"] for j in page], want)
            seen += [j["id"] for j in page]


class SeniorityAndParseTests(unittest.TestCase):
    def test_level_parsed_from_query(self) -> None:
        self.assertEqual(matcher.parse_request("junior graphic designer London Figma")["level"], "junior")
        self.assertEqual(matcher.parse_request("graduate finance analyst London Excel")["level"], "entry")

    def test_skills_after_role_noun_are_not_part_of_role(self) -> None:
        p = matcher.parse_request("data analyst London SQL Python")
        self.assertEqual(p["role"], "data analyst")
        self.assertEqual(p["location"], "London")
        self.assertIn("SQL", p["skills"])
        self.assertIn("Python", p["skills"])
        p = matcher.parse_request("frontend developer London React TypeScript")
        self.assertEqual(p["role"], "frontend developer")
        self.assertIn("React", p["skills"])
        self.assertIn("TypeScript", p["skills"])

    def test_world_city_is_a_location(self) -> None:
        p = matcher.parse_request("software engineer Berlin Python")
        self.assertEqual((p["role"], p["location"]), ("software engineer", "Berlin"))

    def test_senior_title_penalised_for_junior_query(self) -> None:
        profile = {"role": "graphic designer", "skills": [], "level": "junior", "location": None}
        senior = matcher.keyword_score(profile, job(1, "Senior Graphic Designer"))
        junior = matcher.keyword_score(profile, job(2, "Junior Graphic Designer"))
        self.assertGreater(junior["score"], senior["score"] + 15)
        self.assertIn("junior-friendly", junior["why"].lower())

    def test_junior_title_penalised_for_senior_query(self) -> None:
        profile = {"role": "data analyst", "skills": [], "level": "senior", "location": None}
        self.assertLess(matcher.keyword_score(profile, job(1, "Graduate Data Analyst"))["score"],
                        matcher.keyword_score(profile, job(2, "Senior Data Analyst"))["score"])


class CalibrationAndWhyTests(unittest.TestCase):
    profile = {"role": "data analyst", "skills": ["SQL", "Python"], "level": None, "location": "London"}

    def test_title_only_match_never_99(self) -> None:
        profile = {"role": "nurse", "skills": [], "level": None, "location": None}
        self.assertLess(matcher.keyword_score(profile, job(1, "Nurse"))["score"], 90)

    def test_scores_spread_strong_partial_weak(self) -> None:
        strong = matcher.keyword_score(self.profile, job(1, "Data Analyst", desc="SQL and Python daily"))["score"]
        partial = matcher.keyword_score(self.profile, job(2, "Data Engineer", desc="SQL pipelines"))["score"]
        weak = matcher.keyword_score(self.profile, job(3, "Barista", location="Paris"))["score"]
        self.assertTrue(80 <= strong <= 92, strong)
        self.assertTrue(55 <= partial <= 75, partial)
        self.assertLess(weak, 50)

    def test_location_mismatch_penalised(self) -> None:
        here = matcher.keyword_score(self.profile, job(1, "Data Analyst", location="London, UK"))["score"]
        remote = matcher.keyword_score(self.profile, job(2, "Data Analyst", location="Remote"))["score"]
        abroad = matcher.keyword_score(self.profile, job(3, "Data Analyst", location="Manila, Philippines"))["score"]
        self.assertGreater(here, remote)
        self.assertGreater(remote, abroad)

    def test_why_cites_matched_skills_and_location(self) -> None:
        why = matcher.keyword_score(self.profile, job(1, "Data Analyst", desc="We use SQL and Python"))["why"]
        self.assertIn("SQL", why)
        self.assertIn("Python", why)
        self.assertNotIn("in London", why)  # never just echo the search back

    def test_why_never_cites_skills_missing_from_job(self) -> None:
        why = matcher.keyword_score(self.profile, job(1, "Data Analyst", desc="Excel only"))["why"]
        self.assertNotIn("Ad asks for", why)
        self.assertIn("The ad doesn't list SQL or Python", why)  # what's missing is said, never claimed
        self.assertIn("Title match only", why)


class NoLocationTests(unittest.TestCase):
    def test_no_location_label_is_anywhere_plus_remote(self) -> None:
        found = [job(1, "Data Analyst", location="Berlin"), job(2, "Data Analyst", "Beta", location="Remote")]
        with (
            patch.object(matcher.sources, "enabled", return_value=False),
            patch.object(matcher, "adzuna_search", return_value=found),
            patch.object(matcher, "resolve_llm_config", return_value=NO_LLM_CFG),
        ):
            result = matcher.find_matches("data analyst jobs")
        self.assertEqual(result["location"], "anywhere + remote")

    def test_index_filter_has_no_uk_bias_without_location(self) -> None:
        jobs = [job(i, "Data Analyst", f"C{i}", location=loc) for i, loc in enumerate(["London", "Berlin", "Austin, TX", "Remote"])]
        self.assertEqual(len(sources.location_filter(jobs, None)), 4)

    def test_no_role_prompt_and_examples(self) -> None:
        reply = agent.route_message("in the city please", "no-role-tester")
        self.assertIn("where", reply["text"])  # no role: guided questions with bubbles
        self.assertIsNotNone(reply["metadata"])
        self.assertIn("Job Elf", reply["text"])
        self.assertIn("Tap one, or type a city", reply["text"])


if __name__ == "__main__":
    unittest.main()
