"""Mocked parser/fetch tests for SmartRecruiters, Workable, Recruitee, Himalayas, Jobicy and Remote OK."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources  # noqa: E402
from tests.test_sources import fake_urlopen_factory  # noqa: E402

SMARTRECRUITERS = {"offset": 0, "limit": 100, "totalFound": 1, "content": [{
    "id": "744000166788569", "name": "Kitchen Assistant", "releasedDate": "2026-12-12T13:51:17.201Z",
    "company": {"identifier": "GreeneKing", "name": "Greene King"},
    "location": {"city": "Soho", "region": "Greater London", "country": "gb", "remote": False,
                 "fullLocation": "Soho, Greater London, United Kingdom"},
    "industry": {"id": "hospitality", "label": "Hospitality"}, "function": {"id": "other", "label": "Other"},
    "typeOfEmployment": {"id": "part-time", "label": "Part-time"},
}]}
WORKABLE = {"name": "Zoopla", "jobs": [{
    "title": "Compliance Executive", "shortcode": "FA245077DB", "employment_type": "Full-time",
    "telecommuting": False, "department": "Customer Operations", "url": "https://apply.workable.com/j/FA245077DB",
    "published_on": "2026-12-07", "country": "United Kingdom", "city": "London",
}]}
RECRUITEE = {"offers": [
    {"id": 2861327, "title": "Finance Analyst", "company_name": "bunq", "status": "published",
     "location": "Amsterdam, Noord-Holland, Netherlands", "remote": False,
     "careers_url": "https://careers.bunq.com/o/finance-analyst", "description": "<p>Excel</p>",
     "published_at": "2026-12-09 10:27:30 UTC", "salary": {"min": 50000, "max": 60000, "currency": "EUR", "period": "year"}},
    {"id": 2, "title": "Old", "status": "closed", "careers_url": "https://x"},
]}
HIMALAYAS = {"nextCursor": None, "jobs": [{
    "title": "Education Experience Manager", "companyName": "Aya Healthcare", "excerpt": "Coaching teachers",
    "minSalary": 60000, "maxSalary": 70000, "currency": "USD", "salaryPeriod": "annual",
    "locationRestrictions": ["United Kingdom", "Ireland"], "pubDate": 1797080758,
    "applicationLink": "https://himalayas.app/companies/aya/jobs/edu", "guid": "https://himalayas.app/companies/aya/jobs/edu",
}]}
JOBICY = {"jobs": [{
    "id": 168646, "url": "https://jobicy.com/jobs/168646-account-manager", "jobTitle": "Account Manager",
    "companyName": "SafeLease", "jobGeo": "UK", "jobExcerpt": "Insurance &amp; more", "pubDate": "2026-12-12T09:31:32+00:00",
}]}
REMOTEOK = [
    {"last_updated": 1797080409, "legal": "API Terms of Service: link back to Remote OK"},
    {"id": "1138871", "position": "Sales Manager", "company": "Hostaway", "location": "Europe",
     "url": "https://remoteOK.com/remote-jobs/sales-manager-1138871", "salary_min": 80000, "salary_max": 100000,
     "date": "2026-12-11T12:40:14+00:00", "description": "<p>Sell</p>"},
]


class ExtraParserTests(unittest.TestCase):
    def test_smartrecruiters(self) -> None:
        jobs = sources.parse_smartrecruiters(SMARTRECRUITERS, "Greene King", "GreeneKing")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["title"], "Kitchen Assistant")
        self.assertEqual(j["location"], "Soho, Greater London, United Kingdom")
        self.assertEqual(j["url"], "https://jobs.smartrecruiters.com/GreeneKing/744000166788569")
        self.assertEqual(j["source"], "SmartRecruiters · Greene King")
        self.assertEqual(j["description"], "Part-time · Hospitality")
        self.assertTrue(sources._is_uk(j["location"]))
        raw = {"content": [{"id": "1", "name": "Retail Assistant", "location": {"fullLocation": "Ballymena, , United Kingdom"}}]}
        self.assertEqual(sources.parse_smartrecruiters(raw, "Primark", "Primark")[0]["location"], "Ballymena, United Kingdom")

    def test_workable(self) -> None:
        jobs = sources.parse_workable(WORKABLE, "Zoopla", "zoopla")
        self.assertEqual(jobs[0]["location"], "London, United Kingdom")
        self.assertEqual(jobs[0]["url"], "https://apply.workable.com/j/FA245077DB")
        self.assertEqual(jobs[0]["source"], "Workable · Zoopla")

    def test_recruitee_skips_unpublished(self) -> None:
        jobs = sources.parse_recruitee(RECRUITEE, "bunq", "bunq")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["salary"], "€50k–€60k")
        self.assertEqual(jobs[0]["description"], "Excel")
        self.assertEqual(jobs[0]["created"], "2026-12-09 10:27:30")

    def test_himalayas(self) -> None:
        j = sources.parse_himalayas(HIMALAYAS)[0]
        self.assertEqual(j["location"], "Remote (United Kingdom, Ireland)")
        self.assertEqual(j["salary"], "$60k–$70k")
        self.assertTrue(j["created"].startswith("2026-12-"))
        self.assertEqual(j["source"], "Himalayas")

    def test_jobicy(self) -> None:
        j = sources.parse_jobicy(JOBICY)[0]
        self.assertEqual(j["location"], "Remote (UK)")
        self.assertEqual(j["description"], "Insurance & more")
        self.assertEqual(j["source"], "Jobicy")

    def test_remoteok_skips_legal_and_links_back(self) -> None:
        jobs = sources.parse_remoteok(REMOTEOK)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source"], "via Remote OK")
        self.assertIn("remoteok.com", jobs[0]["url"].lower())
        self.assertEqual(jobs[0]["location"], "Remote (Europe)")

    def test_bad_payloads_give_empty_lists(self) -> None:
        for fn in (sources.parse_himalayas, sources.parse_jobicy, sources.parse_remoteok):
            self.assertEqual(fn(None), [])
            self.assertEqual(fn({"unexpected": 1}), [])
        self.assertEqual(sources.parse_smartrecruiters([], "x", "x"), [])


class ExtraFetchTests(unittest.TestCase):
    def setUp(self) -> None:
        sources.clear_index()

    def tearDown(self) -> None:
        sources.clear_index()
        sources.set_enabled(False)

    def test_smartrecruiters_country_filter_in_url(self) -> None:
        seen: list[str] = []

        def _fetch(url: str, timeout: float):
            seen.append(url)
            return SMARTRECRUITERS

        with patch.object(sources, "fetch_json", side_effect=_fetch):
            jobs = sources.fetch_board({"name": "Greene King", "ats": "smartrecruiters", "slug": "GreeneKing", "country": "gb"}, 5)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(seen), 1)  # totalFound=1 -> no second page
        self.assertIn("/companies/GreeneKing/postings?limit=100&country=gb&offset=0", seen[0])

    def test_new_ats_and_remote_feeds_in_refresh(self) -> None:
        companies = [
            {"name": "Greene King", "ats": "smartrecruiters", "slug": "GreeneKing", "country": "gb"},
            {"name": "Zoopla", "ats": "workable", "slug": "zoopla"},
            {"name": "bunq", "ats": "recruitee", "slug": "bunq"},
        ]
        routes = {
            "api.smartrecruiters.com": SMARTRECRUITERS,
            "apply.workable.com/api/v1/widget/accounts/zoopla": WORKABLE,
            "bunq.recruitee.com/api/offers": TimeoutError("slow"),
            "himalayas.app/jobs/api": HIMALAYAS,
            "jobicy.com/api": JOBICY,
            "remoteok.com/api": REMOTEOK,
        }
        with patch.object(sources, "load_companies", return_value=companies), \
             patch.object(sources, "save_snapshot"), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen_factory(routes)), \
             self.assertLogs("job_elf.sources", level="INFO") as logs:
            sources.refresh_index(wait_seconds=5)
        counts = sources.source_counts()
        self.assertEqual(counts.get("smartrecruiters"), 1)
        self.assertEqual(counts.get("workable"), 1)
        self.assertEqual(counts.get("himalayas"), 1)
        self.assertEqual(counts.get("jobicy"), 1)
        self.assertEqual(counts.get("remoteok"), 1)
        self.assertNotIn("recruitee", counts)
        joined = "\n".join(logs.output)
        self.assertIn("Recruitee · bunq TimeoutError", joined)
        self.assertIn("smartrecruiters=1", joined)
        hits = sources.search_index("Kitchen assistant", "London")
        self.assertEqual([h["source"] for h in hits], ["SmartRecruiters · Greene King"])


if __name__ == "__main__":
    unittest.main()
