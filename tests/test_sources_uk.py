"""Offline tests for the UK non-tech sources (sources_uk.py). Small fixture payloads, no network."""

from __future__ import annotations

import datetime
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources  # noqa: E402
import sources_uk  # noqa: E402

NHS_XML = b"""<?xml version='1.0' encoding='UTF-8'?><nhsJobs>
<vacancyDetails><id>5779013</id><reference>C9824-26-00084</reference><title>Staff  Nurse</title>
<description>Join our ward team...</description><employer>The Christie NHS FT</employer><type>Permanent</type>
<salary>\xc2\xa332073.00 to \xc2\xa339043.00</salary><closeDate>2026-12-20</closeDate>
<postDate>2026-12-09T10:13:49.764512003</postDate><url>https://beta.jobs.nhs.uk/candidate/jobadvert/C9824-26-00084</url>
<locations><location>Manchester, M20 4BX</location></locations></vacancyDetails>
<vacancyDetails><id>5777549</id><reference>C9259-26-00089</reference><title>Registered Nurse (Adult)</title>
<description>Adult ward</description><employer>Whittington Health NHS Trust</employer><type>Fixed-Term</type>
<salary>\xc2\xa312.21 to \xc2\xa312.60 an hour</salary><closeDate>2026-12-22</closeDate>
<postDate>2026-12-08T13:52:42</postDate><url>https://beta.jobs.nhs.uk/candidate/jobadvert/C9259-26-00089</url>
<locations><location>Tottenham, N15 4RH</location></locations></vacancyDetails>
<vacancyDetails><id>1</id><title>Care Assistant</title><employer>Leeds Care</employer><salary>Depending on experience</salary>
<postDate>2026-12-07T09:00:00</postDate><url>https://beta.jobs.nhs.uk/candidate/jobadvert/X1</url>
<locations><location>Leeds, LS18 4EJ</location></locations></vacancyDetails>
<vacancyDetails><id>2</id><title>No link</title></vacancyDetails>
<totalPages>1</totalPages><totalResults>3</totalResults></nhsJobs>"""

TEACHING = {"meta": {"totalPages": 1, "count": 3}, "data": [
    {"@type": "JobPosting", "title": "Teacher of Maths", "datePosted": "2026-12-13",
     "description": "<p>Inspire <b>KS3</b> pupils</p>", "occupationalCategory": "teacher",
     "employmentType": ["FULL_TIME", "PERMANENT"],
     "jobLocation": {"@type": "Place", "address": {"addressLocality": "Birmingham", "postalCode": "B21 9NH",
                                                   "addressCountry": "GB"}},
     "baseSalary": {"currency": "GBP", "value": {"value": "MPR", "unitText": "YEAR"}},
     "url": "https://teaching-vacancies.service.gov.uk/jobs/teacher-of-maths-st-x",
     "hiringOrganization": {"name": "St X Academy", "identifier": "145234"},
     "validThrough": "2027-01-13T12:00:00+00:00"},
    {"title": "Teaching Assistant", "datePosted": "2026-12-12", "occupationalCategory": "teaching_assistant",
     "jobLocation": [{"address": {"addressLocality": "Leeds", "postalCode": "LS12 3QE"}},
                     {"address": {"addressLocality": "Bradford", "postalCode": "BD1 1AA"}}],
     "baseSalary": {"value": {"value": "Full time & Full Year Equivalent £35,570 to £39,481"}},
     "url": "https://teaching-vacancies.service.gov.uk/jobs/teaching-assistant-y",
     "hiringOrganization": {"name": "Y Primary"}},
    {"title": "", "url": "https://teaching-vacancies.service.gov.uk/jobs/blank"},
]}

ORACLE_MS = {"items": [{"TotalJobsCount": 3, "requisitionList": [
    {"Id": "143163", "Title": "Customer Assistant - Lingerie - Glasgow Silverburn", "PostedDate": "2026-12-13",
     "PrimaryLocationCountry": "GB", "PrimaryLocation": "United Kingdom", "ShortDescriptionStr": "Help customers"},
    {"Id": "143164", "Title": "Colleague Manager - Foods - Cork", "PostedDate": "2026-12-13",
     "PrimaryLocationCountry": "IE", "PrimaryLocation": "Ireland"},
]}]}
ORACLE_NEXT = {"items": [{"requisitionList": [
    {"Id": "9", "Title": "Team Member - Leeds Birstall Retail Park (N133626)", "PostedDate": "2026-12-13",
     "PrimaryLocationCountry": "GB", "PrimaryLocation": "Leeds, West Yorkshire, United Kingdom"},
]}]}

WORKDAY = {"total": 2, "jobPostings": [
    {"title": "Service Colleague (Express)", "externalPath": "/job/Crewe/Service-Colleague_R123",
     "locationsText": "EXPPFS - 5163 Crewe Bastford West PFS", "postedOn": "Posted 3 Days Ago",
     "bulletFields": ["R123"]},
    {"title": "Warehouse Colleague", "externalPath": "/job/Leeds/Warehouse_R124", "locationsText": "Leeds",
     "postedOn": "Posted Today"},
    {"title": "", "externalPath": "/x"},
]}

AMAZON = {"hits": 2, "jobs": [
    {"id_icims": "10619871", "title": "Warehouse Associate", "normalized_location": "Manchester, England, GBR",
     "country_code": "GBR", "job_path": "/en/jobs/10619871/warehouse-associate", "posted_date": "December  3, 2026",
     "description_short": "Pick, pack and ship"},
    {"id_icims": "2", "title": "Warehouse Associate", "normalized_location": "Seattle, WA, USA",
     "country_code": "USA", "job_path": "/en/jobs/2/x", "posted_date": "December  3, 2026"},
]}

TEAMTAILOR = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>Pret</title>
<item><title>Barista</title><description>&lt;p&gt;Make coffee&lt;/p&gt;</description>
<pubDate>Fri, 11 Dec 2026 12:00:04 +0000</pubDate><link>https://pret.teamtailor.com/jobs/1-barista</link>
<guid>g1</guid><tt:locations><tt:location><tt:name>Pret - Soho</tt:name><tt:zip>W1D 3QU</tt:zip>
<tt:city>Soho</tt:city><tt:country>United Kingdom</tt:country></tt:location></tt:locations></item>
</channel></rss>"""

PINPOINT = {"data": [
    {"id": "631514", "title": "Housing Coach", "url": "https://crisis.pinpointhq.com/en/postings/abc",
     "location": {"city": "Birmingham", "postal_code": "B9 4AE"}, "compensation_visible": True,
     "compensation_minimum": 30000, "compensation_maximum": 33000, "compensation_currency": "GBP",
     "compensation_frequency": "year", "description": "<p>Coach people</p>", "deadline_at": "2027-01-05T23:59:00Z"},
]}
PINPOINT_DEMO = {"data": [{"id": "1", "title": "Head of DEI - UK", "url": "https://x.pinpointhq.com/p/1"},
                          {"id": "2", "title": "Barista", "url": "https://x.pinpointhq.com/p/2"}]}

SR_MIXED = {"totalFound": 2, "content": [
    {"id": "1", "name": "Chef De Partie", "releasedDate": "2026-12-12T10:00:00Z",
     "company": {"identifier": "GreeneKing"}, "location": {"city": "Manchester", "country": "gb"}},
    {"id": "2", "name": "Chef", "company": {"identifier": "SomeoneElse"}, "location": {"city": "Leeds"}},
]}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(routes: dict[str, object], calls: list[str] | None = None):
    def _urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if calls is not None:
            calls.append(url)
        for needle, payload in routes.items():
            if needle in url:
                if isinstance(payload, Exception):
                    raise payload
                return _Resp(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        raise OSError("no route")

    return _urlopen


class HelperTests(unittest.TestCase):
    def test_uk_location_adds_city_and_country(self) -> None:
        self.assertEqual(sources_uk.uk_location("Tottenham", "N15 4RH"), "Tottenham, London N15 4RH, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Manchester, M20 4BX"), "Manchester, M20 4BX, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Morden, SM45DX"), "Morden, SM45DX, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Nottingham, England"), "Nottingham, England")
        self.assertEqual(sources_uk.uk_location(""), "United Kingdom")
        # only districts inside the city get its name: BS22 is Weston-super-Mare, LS29 is Ilkley
        self.assertEqual(sources_uk.uk_location("Pudsey", "LS28 5PQ"), "Pudsey, Leeds LS28 5PQ, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Weston-super-Mare", "BS22 9UZ"), "Weston-super-Mare, BS22 9UZ, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Ilkley", "LS29 7QZ"), "Ilkley, LS29 7QZ, United Kingdom")
        self.assertEqual(sources_uk.uk_location("Soho", "W1D 3QU"), "Soho, London W1D 3QU, United Kingdom")

    def test_money_label(self) -> None:
        self.assertEqual(sources_uk.money_label("£33262.00 to £36027.00"), "£33k–£36k")
        self.assertEqual(sources_uk.money_label("£12.21 to £12.60 an hour"), "£12.21–£12.60 an hour")
        self.assertEqual(sources_uk.money_label("MPR"), "MPR")
        self.assertEqual(sources_uk.money_label(""), "")

    def test_dates_from_words(self) -> None:
        today = datetime.date(2026, 12, 14)
        self.assertEqual(sources_uk._date_from_words("December  3, 2026"), "2026-12-03")
        self.assertEqual(sources_uk._date_from_words("Posted Today", today), "2026-12-14")
        self.assertEqual(sources_uk._date_from_words("Posted Yesterday", today), "2026-12-13")
        self.assertEqual(sources_uk._date_from_words("Posted 30+ Days Ago", today), "2026-11-14")
        self.assertEqual(sources_uk._date_from_words("soon", today), "")


class ParserTests(unittest.TestCase):
    def test_nhs(self) -> None:
        jobs = sources_uk.parse_nhs_xml(NHS_XML)
        self.assertEqual([j["title"] for j in jobs], ["Staff Nurse", "Registered Nurse (Adult)", "Care Assistant"])
        j = jobs[0]
        self.assertEqual(j["id"], "nhs-5779013")
        self.assertEqual(j["company"], "The Christie NHS FT")
        self.assertEqual(j["location"], "Manchester, M20 4BX, United Kingdom")
        self.assertEqual(j["salary"], "£32k–£39k")
        self.assertEqual(j["url"], "https://beta.jobs.nhs.uk/candidate/jobadvert/C9824-26-00084")
        self.assertEqual(j["created"], "2026-12-09T10:13:49Z")
        self.assertEqual(j["closes"], "2026-12-20")
        self.assertEqual(j["source"], "NHS Jobs")
        self.assertIn("Permanent", j["description"])
        self.assertEqual(jobs[1]["location"], "Tottenham, London N15 4RH, United Kingdom")
        self.assertEqual(jobs[1]["salary"], "£12.21–£12.60 an hour")
        self.assertEqual(jobs[2]["salary"], "Depending on experience")
        self.assertEqual(sources_uk.parse_nhs_xml(b"<html>Service Domain Information"), [])

    def test_teaching_vacancies(self) -> None:
        jobs = sources_uk.parse_teaching_vacancies(TEACHING)
        self.assertEqual(len(jobs), 2)
        j = jobs[0]
        self.assertEqual(j["title"], "Teacher of Maths")
        self.assertEqual(j["company"], "St X Academy")
        self.assertEqual(j["location"], "Birmingham, B21 9NH, United Kingdom")
        self.assertEqual(j["salary"], "Main pay range (MPR)")
        self.assertEqual(j["created"], "2026-12-13")
        self.assertEqual(j["closes"], "2027-01-13T12:00:00Z")
        self.assertEqual(j["source"], "Teaching Vacancies")
        self.assertIn("Inspire KS3 pupils", j["description"])
        self.assertEqual(jobs[1]["location"], "Leeds, LS12 3QE, Bradford, BD1 1AA, United Kingdom")
        self.assertEqual(jobs[1]["salary"], "£36k–£39k")

    def test_oracle(self) -> None:
        ms = sources_uk.parse_oracle_ce(ORACLE_MS, "M&S", "fa-x.oraclecloud.com", "CX_1")
        self.assertEqual(len(ms), 1)  # Ireland skipped
        self.assertEqual(ms[0]["location"], "Glasgow Silverburn, United Kingdom")
        self.assertEqual(ms[0]["url"], "https://fa-x.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/143163")
        self.assertEqual(ms[0]["created"], "2026-12-13")
        self.assertEqual(ms[0]["source"], "M&S careers")
        nxt = sources_uk.parse_oracle_ce(ORACLE_NEXT, "Next", "h", "CX_3001")
        self.assertEqual(nxt[0]["title"], "Team Member - Leeds Birstall Retail Park")
        self.assertEqual(nxt[0]["location"], "Leeds, West Yorkshire, United Kingdom")
        self.assertEqual(sources_uk.parse_oracle_ce({"items": []}, "M&S", "h", "s"), [])

    def test_workday(self) -> None:
        jobs = sources_uk.parse_workday(WORKDAY, "Asda", "asda.wd103.myworkdayjobs.com", "AsdaJobs",
                                        today=datetime.date(2026, 12, 14))
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["location"], "Crewe Bastford West PFS, United Kingdom")
        self.assertEqual(jobs[0]["url"], "https://asda.wd103.myworkdayjobs.com/en-GB/AsdaJobs/job/Crewe/Service-Colleague_R123")
        self.assertEqual(jobs[0]["created"], "2026-12-11")
        self.assertEqual(jobs[0]["id"], "wd-AsdaJobs-R123")
        self.assertEqual(jobs[1]["created"], "2026-12-14")

    def test_amazon(self) -> None:
        jobs = sources_uk.parse_amazon(AMAZON)
        self.assertEqual(len(jobs), 1)  # US job skipped
        self.assertEqual(jobs[0]["location"], "Manchester, England")
        self.assertEqual(jobs[0]["url"], "https://www.amazon.jobs/en/jobs/10619871/warehouse-associate")
        self.assertEqual(jobs[0]["created"], "2026-12-03")
        self.assertEqual(jobs[0]["company"], "Amazon")

    def test_teamtailor(self) -> None:
        jobs = sources_uk.parse_teamtailor_rss(TEAMTAILOR, "Pret A Manger", "pret")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["title"], "Barista")
        self.assertEqual(jobs[0]["location"], "Soho, London W1D 3QU, United Kingdom")
        self.assertEqual(jobs[0]["created"], "2026-12-11T12:00:04Z")
        self.assertEqual(jobs[0]["description"], "Make coffee")

    def test_pinpoint_and_demo_board(self) -> None:
        jobs = sources_uk.parse_pinpoint(PINPOINT, "Crisis", "crisis")
        self.assertEqual(jobs[0]["salary"], "£30k–£33k")
        self.assertEqual(jobs[0]["location"], "Birmingham, B9 4AE, United Kingdom")
        self.assertEqual(jobs[0]["closes"], "2027-01-05T23:59:00Z")
        self.assertEqual(sources_uk.parse_pinpoint(PINPOINT_DEMO, "X", "x"), [])


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()
        sources_uk._NHS_LIVE_CACHE.clear()
        sources.clear_index()

    def tearDown(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()
        sources_uk._NHS_LIVE_CACHE.clear()
        sources.clear_index()

    def test_user_agent_and_timeout_cap(self) -> None:
        seen = []

        def _urlopen(req, timeout=None):
            seen.append((req.get_header("User-agent"), timeout))
            return _Resp(NHS_XML)

        with patch("urllib.request.urlopen", side_effect=_urlopen):
            sources_uk.fetch_nhs(keywords=("nurse",), pages=1, cities=())
        self.assertEqual(seen, [("JobElf/1.0 (job search agent)", 8.0)])

    def test_nhs_stops_at_last_page(self) -> None:
        calls: list[str] = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"jobs.nhs.uk": NHS_XML}, calls)):
            jobs = sources_uk.fetch_nhs(keywords=("nurse", "care assistant"), pages=3, cities=())
        self.assertEqual(len(calls), 2)  # totalPages=1 -> one page per keyword
        self.assertEqual(len(jobs), 3)  # same jobs for both keywords: deduped
        self.assertIn("keyword=care+assistant", calls[1])

    def test_nhs_city_pulls_are_one_page_each(self) -> None:
        calls: list[str] = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"jobs.nhs.uk": NHS_XML}, calls)):
            sources_uk.fetch_nhs(keywords=(), cities=("Leeds", "Bristol"), city_keywords=("nurse",))
        self.assertEqual(len(calls), 2)
        self.assertIn("location=Leeds", calls[0])
        self.assertIn("distance=10", calls[0])

    def test_blocked_source_is_paused(self) -> None:
        calls: list[str] = []
        err = urllib.error.HTTPError("https://asda.wd103.myworkdayjobs.com", 429, "Too Many", {}, None)
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"myworkdayjobs.com": err}, calls)):
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_uk.fetch_workday("Asda", "asda.wd103.myworkdayjobs.com", "asda", "AsdaJobs")
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_uk.fetch_workday("Asda", "asda.wd103.myworkdayjobs.com", "asda", "AsdaJobs")
        self.assertEqual(len(calls), 1)  # second try made no request

    def test_sr_keyword_pull_keeps_only_that_company(self) -> None:
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"api.smartrecruiters.com": SR_MIXED})):
            jobs = sources_uk.fetch_sr_keyword("GreeneKing", "Greene King", "chef")
        self.assertEqual([j["title"] for j in jobs], ["Chef De Partie"])
        self.assertEqual(jobs[0]["source"], "SmartRecruiters · Greene King")

    def test_one_flag_turns_off_unpublished_endpoints(self) -> None:
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", True):
            on = {k.split(":")[0] for k, *_ in sources_uk.index_tasks()}
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
            off = {k.split(":")[0] for k, *_ in sources_uk.index_tasks()}
        self.assertTrue({"oracle", "workday", "amazon"} <= on)
        self.assertFalse({"oracle", "workday", "amazon"} & off)
        self.assertTrue({"nhs", "teaching", "smartrecruiters-uk"} <= off)

    def test_registered_in_background_index(self) -> None:
        with patch.object(sources, "load_companies", return_value=[]):
            keys = [t[0] for t in sources._index_tasks()]
        self.assertIn("nhs", keys)
        self.assertIn("teaching", keys)

    def test_teaching_keeps_still_open_jobs_from_last_pull(self) -> None:
        old_open = {"id": "tv-old", "title": "Teacher of Art", "created": datetime.date.today().isoformat(),
                    "closes": "2999-01-01", "location": "Leeds, United Kingdom"}
        old_closed = {"id": "tv-closed", "title": "Teacher of PE", "created": "2026-11-01", "closes": "2020-01-01"}
        sources._store("teaching", "Teaching Vacancies", [old_open, old_closed])
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"teaching-vacancies": TEACHING})):
            jobs = sources_uk.fetch_teaching_vacancies(max_pages=3)
        ids = [j["id"] for j in jobs]
        self.assertIn("tv-old", ids)
        self.assertNotIn("tv-closed", ids)
        self.assertIn("tv-teacher-of-maths-st-x", ids)

    def test_refresh_index_end_to_end_role_matching(self) -> None:
        routes = {
            "jobs.nhs.uk": NHS_XML,
            "teaching-vacancies": TEACHING,
            "api.smartrecruiters.com": {"totalFound": 1, "content": [
                {"id": "7", "name": "Chef De Partie", "company": {"identifier": "GreeneKing"},
                 "location": {"fullLocation": "Manchester, Greater Manchester, United Kingdom"}}]},
            "pret.teamtailor.com": TEAMTAILOR,
            "oraclecloud.com": ORACLE_MS,
            "myworkdayjobs.com": WORKDAY,
            "amazon.jobs": AMAZON,
            "securitas": {},
        }
        extra = [("sec", "Securitas", lambda: [sources._job(
            id="sr-sec-1", title="Security Officer", company="Securitas", location="Manchester, United Kingdom",
            url="https://x", created="2026-12-10", source="SmartRecruiters · Securitas")], 60.0)]
        with patch.object(sources, "load_companies", return_value=[]), \
             patch.object(sources, "save_snapshot"), \
             patch.object(sources_uk, "UNPUBLISHED_SOURCES", True), \
             patch.object(sources, "_index_tasks", side_effect=lambda: sources_uk.index_tasks() + extra), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen(routes)):
            sources.refresh_index(wait_seconds=10)

        def titles(role: str, where: str | None) -> list[str]:
            return [h["title"] for h in sources.search_index(role, where)]

        self.assertIn("Staff Nurse", titles("nurse", "Manchester"))
        self.assertIn("Registered Nurse (Adult)", titles("nurse", "London"))
        self.assertIn("Registered Nurse (Adult)", titles("registered nurse", None))
        self.assertIn("Teacher of Maths", titles("teacher", "Birmingham"))
        self.assertIn("Barista", titles("barista", "London"))
        self.assertIn("Chef De Partie", titles("chef", "Manchester"))
        self.assertIn("Warehouse Associate", titles("warehouse operative", "Manchester"))
        self.assertIn("Warehouse Colleague", titles("warehouse operative", None))
        self.assertIn("Customer Assistant - Lingerie - Glasgow Silverburn", titles("retail assistant", "Glasgow"))
        self.assertIn("Security Officer", titles("security officer", "Manchester"))
        self.assertIn("Care Assistant", titles("care assistant", "Leeds"))
        self.assertIn("Care Assistant", titles("carer", "Leeds"))
        self.assertNotIn("Care Assistant", titles("nurse", None))
        nurse = sources.search_index("nurse", "Manchester")[0]
        self.assertEqual(nurse["source"], "NHS Jobs")
        self.assertTrue(nurse["created"].startswith("2026-12-09"))


class NhsLiveTests(unittest.TestCase):
    def setUp(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()
        sources_uk._NHS_LIVE_CACHE.clear()

    def test_non_health_role_makes_no_call(self) -> None:
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            with self.assertRaises(sources.SkipSource):
                sources.nhs_search("software engineer", "London")
            with self.assertRaises(sources.SkipSource):
                sources.nhs_search("nurse", "")
            self.assertEqual(sources_uk.nhs_live_search("nurse", "Remote"), [])
            self.assertEqual(sources_uk.nhs_live_search("nurse", "Berlin"), [])

    def test_health_role_one_cached_call(self) -> None:
        calls: list[str] = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"jobs.nhs.uk": NHS_XML}, calls)):
            first = sources.nhs_search("staff nurse", "Manchester")
            second = sources.nhs_search("Staff Nurse", "manchester")
        self.assertEqual(len(calls), 1)
        self.assertIn("keyword=staff+nurse", calls[0])
        self.assertIn("location=Manchester", calls[0])
        self.assertEqual(len(first), 3)
        self.assertEqual(first, second)

    def test_live_search_does_not_count_skipped_source(self) -> None:
        with patch.dict(sources.LIVE_SOURCES, {"NHS Jobs": sources.nhs_search,
                                               "Other": lambda r, l, t: []}, clear=True), \
             patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            jobs, ok = sources.live_search("data analyst", "London")
        self.assertEqual(ok, ["Other"])
        self.assertEqual(jobs, [])


if __name__ == "__main__":
    unittest.main()
