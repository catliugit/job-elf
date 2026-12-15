"""Offline tests for the extra index sources: university RSS (sources_uk), NHS page size, Greene King paging,
and the remote feeds in sources_remote (We Work Remotely, Working Nomads, Jobicy, Himalayas). No network."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import sources
import sources_remote
import sources_uk
import sources_us
from tests.test_sources_uk import NHS_XML, fake_urlopen

STONEFISH = b"""<?xml version="1.0" encoding="UTF-8" ?>
<rss version="2.0"><channel><title>Jobs at the University of Leeds</title>
<item>
  <title><![CDATA[Student Education &amp; Experience Officer (SESAH1017)]]></title>
  <link>https://jobs.leeds.ac.uk/rss/click.aspx?ref=SESAH1017</link>
  <guid>https://jobs.leeds.ac.uk/rss/click.aspx?ref=SESAH1017</guid>
  <description><![CDATA[<p>Grade 6, &pound;30,378 to &pound;34,132 per annum.</p><p>Join our team.</p>
    <p> Closing Date: 05 Jan 2027<br /> Category: Administrative and Clerical Support </p>]]></description>
  <category><![CDATA[Administrative and Clerical Support]]></category>
  <pubDate>Sat, 12 Dec 2026 00:00:00 GMT</pubDate>
</item>
<item><title><![CDATA[No link]]></title></item>
</channel></rss>"""

WWR = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss"><channel><title>WWR</title>
<item>
  <media:content url="https://example.com/logo.gif" type="image/png"/>
  <title>Acme Ltd: Marketing Manager</title>
  <region>UK Only</region><country></country><state></state>
  <category>Sales and Marketing</category><type>Full-Time</type>
  <description>&lt;p&gt;Lead our &lt;b&gt;marketing&lt;/b&gt;.&lt;/p&gt;</description>
  <pubDate>Thu, 10 Dec 2026 08:59:22 +0000</pubDate>
  <expires_at>Sat, 09 Jan 2027 08:59:22 +0000</expires_at>
  <guid>https://weworkremotely.com/remote-jobs/acme-marketing-manager</guid>
  <link>https://weworkremotely.com/remote-jobs/acme-marketing-manager?utm_source=rss</link>
</item>
<item>
  <title>Beta: Product Designer</title><region>Anywhere in the World</region>
  <country>\xf0\x9f\x87\xba\xf0\x9f\x87\xb8 United States</country>
  <pubDate>Wed, 09 Dec 2026 08:00:00 +0000</pubDate>
  <guid>https://weworkremotely.com/remote-jobs/beta-product-designer</guid>
</item>
<item><title>cut short"""

NOMADS = [
    {"url": "https://www.workingnomads.com/job/go/2087212/", "title": "Data Analyst", "company_name": "Gamma",
     "category_name": "Development", "description": "<p>SQL</p>", "location": "Global",
     "pub_date": "2026-12-10T08:12:10-05:00"},
    {"title": "no url"},
]

HIMALAYAS = {"jobs": [
    {"guid": "https://himalayas.app/companies/acme/jobs/pm", "title": "Product Manager", "companyName": "Acme",
     "locationRestrictions": ["Albania", "Andorra", "Austria", "Belgium", "United Kingdom"],
     "applicationLink": "https://himalayas.app/companies/acme/jobs/pm", "pubDate": 1797000000},
    {"guid": "https://himalayas.app/companies/b/jobs/x", "title": "Analyst", "companyName": "B",
     "locationRestrictions": [], "pubDate": 1797000000},
]}

JOBICY = {"jobs": [{"id": 1, "jobTitle": "Marketing Manager", "companyName": "Acme", "jobGeo": "UK",
                    "url": "https://jobicy.com/jobs/1", "pubDate": "2026-12-10"}]}


class StonefishTests(unittest.TestCase):
    def test_parse(self) -> None:
        jobs = sources_uk.parse_stonefish_rss(STONEFISH, "University of Leeds", "Leeds", "jobs.leeds.ac.uk")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["title"], "Student Education & Experience Officer")  # reference code dropped
        self.assertEqual(j["id"], "uni-jobs.leeds.ac.uk-SESAH1017")
        self.assertEqual(j["company"], "University of Leeds")
        self.assertEqual(j["location"], "Leeds, United Kingdom")
        self.assertEqual(j["salary"], "£30k–£34k")
        self.assertEqual(j["created"], "2026-12-12")
        self.assertEqual(j["closes"], "2027-01-05")
        self.assertTrue(j["description"].startswith("Administrative and Clerical Support"))
        self.assertTrue(sources.role_matches("education officer", j["title"]))

    def test_bad_xml(self) -> None:
        self.assertEqual(sources_uk.parse_stonefish_rss(b"<html>", "U", "Leeds"), [])

    def test_fetch_uses_shared_request_and_feed_url(self) -> None:
        calls = []

        def fake(key, url, accept, *a, **k):
            calls.append((key, url))
            return STONEFISH

        with patch.object(sources_us, "_request", side_effect=fake):
            jobs = sources_uk.fetch_uni_rss("jobs.leeds.ac.uk", "University of Leeds", "Leeds")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(calls, [("uni:jobs.leeds.ac.uk", "https://jobs.leeds.ac.uk/rss/rss.aspx")])

    def test_registered_as_published_source(self) -> None:
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
            keys = [k for k, *_ in sources_uk.index_tasks()]
        self.assertIn("uni:jobs.leeds.ac.uk", keys)
        self.assertEqual(len([k for k in keys if k.startswith("uni:")]), len(sources_uk.UNI_RSS))


class UkPagingTests(unittest.TestCase):
    def setUp(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()

    def tearDown(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()

    def test_nhs_asks_for_100_per_page(self) -> None:
        calls: list[str] = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"jobs.nhs.uk": NHS_XML}, calls)):
            sources_uk.fetch_nhs(keywords=("nurse",), pages=1, cities=("Leeds",), city_keywords=("support worker",))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("limit=100" in c for c in calls))
        self.assertIn("keyword=support+worker", calls[1])

    def test_sr_keyword_pages_until_total(self) -> None:
        calls: list[str] = []
        page = {"totalFound": 150, "content": [
            {"id": str(i), "name": "Chef", "company": {"identifier": "GreeneKing"},
             "location": {"city": "Bristol", "country": "gb"}} for i in range(100)]}
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"api.smartrecruiters.com": page}, calls)):
            jobs = sources_uk.fetch_sr_keyword("GreeneKing", "Greene King", "chef", pages=5)
        self.assertEqual(len(calls), 2)  # 150 found: two pages, not five
        self.assertNotIn("offset", calls[0])
        self.assertIn("offset=100", calls[1])
        self.assertEqual(len(jobs), 100)  # same ids on both fake pages: deduped

    def test_sr_keyword_tasks_accept_page_counts(self) -> None:
        keys = [k for k, *_ in sources_uk.index_tasks()]
        self.assertIn("smartrecruiters-uk:GreeneKing:chef", keys)
        self.assertIn("smartrecruiters-uk:Securitas:security", keys)


class RemoteParserTests(unittest.TestCase):
    def test_wwr(self) -> None:
        jobs = sources_remote.parse_wwr_rss(WWR)
        self.assertEqual([j["title"] for j in jobs], ["Marketing Manager", "Product Designer"])  # cut item skipped
        a, b = jobs
        self.assertEqual(a["company"], "Acme Ltd")
        self.assertEqual(a["location"], "Remote (UK)")
        self.assertEqual(a["url"], "https://weworkremotely.com/remote-jobs/acme-marketing-manager")
        self.assertEqual(a["id"], "wwr-acme-marketing-manager")
        self.assertEqual(a["created"], "2026-12-10T08:59:22Z")
        self.assertEqual(a["closes"], "2027-01-09")
        self.assertIn("Lead our marketing", a["description"])
        self.assertEqual(b["location"], "Remote (United States)")  # flag emoji dropped
        self.assertEqual(a["source"], "We Work Remotely")

    def test_working_nomads(self) -> None:
        jobs = sources_remote.parse_working_nomads(NOMADS)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["id"], "wn-2087212")
        self.assertEqual(jobs[0]["location"], "Remote (Worldwide)")
        self.assertEqual(jobs[0]["created"], "2026-12-10T08:12:10Z")
        self.assertEqual(sources_remote.parse_working_nomads({"not": "a list"}), [])

    def test_himalayas_country_first(self) -> None:
        jobs = sources.parse_himalayas(sources_remote._country_first(HIMALAYAS, "United Kingdom"))
        self.assertTrue(jobs[0]["location"].startswith("Remote (United Kingdom, "))
        self.assertEqual(jobs[1]["location"], "Remote (Worldwide)")
        self.assertEqual(sources_remote._country_first([], "United Kingdom"), [])


class RemoteFetchTests(unittest.TestCase):
    def setUp(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()

    def tearDown(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()

    def test_wwr_reads_each_category_capped(self) -> None:
        calls = []

        def fake(key, url, accept, *a, **k):
            calls.append((key, url, k.get("max_bytes")))
            return WWR

        with patch.object(sources_us, "_request", side_effect=fake):
            jobs = sources_remote.fetch_wwr(categories=("remote-product-jobs", "remote-design-jobs"), gap=0)
        self.assertEqual(len(jobs), 2)  # same jobs in both feeds: deduped
        self.assertEqual([c[1] for c in calls], ["https://weworkremotely.com/categories/remote-product-jobs.rss",
                                                 "https://weworkremotely.com/categories/remote-design-jobs.rss"])
        self.assertTrue(all(c[2] == sources_remote.FEED_MAX_BYTES for c in calls))

    def test_himalayas_search_urls(self) -> None:
        urls = []

        def fake(key, url, accept, *a, **k):
            urls.append(url)
            return json.dumps(HIMALAYAS).encode()

        with patch.object(sources_us, "_request", side_effect=fake):
            jobs = sources_remote.fetch_himalayas_search(queries=("product manager",),
                                                         countries=(("United Kingdom", 2),), gap=0)
        self.assertEqual(len(urls), 2)
        self.assertIn("q=product+manager", urls[0])
        self.assertIn("country=United+Kingdom", urls[0])
        self.assertIn("page=2", urls[1])
        self.assertEqual(len(jobs), 2)
        self.assertTrue(jobs[0]["location"].startswith("Remote (United Kingdom"))

    def test_jobicy_more_reuses_parser_ids(self) -> None:
        with patch.object(sources_us, "_request", return_value=json.dumps(JOBICY).encode()):
            jobs = sources_remote.fetch_jobicy_more(pulls=("geo=usa", "industry=marketing"), gap=0)
        self.assertEqual([j["id"] for j in jobs], ["jc-1"])  # same id as sources.fetch_jobicy: one job

    def test_one_failure_is_skipped_but_all_failures_raise(self) -> None:
        answers = [OSError("down"), json.dumps(JOBICY).encode()]

        def fake(*a, **k):
            ans = answers.pop(0)
            if isinstance(ans, Exception):
                raise ans
            return ans

        with patch.object(sources_us, "_request", side_effect=fake):
            self.assertEqual(len(sources_remote.fetch_jobicy_more(pulls=("a", "b"), gap=0)), 1)
        with patch.object(sources_us, "_request", side_effect=OSError("down")):
            with self.assertRaises(sources_uk.SourceBlocked):  # nothing came back: keep the old index entry
                sources_remote.fetch_jobicy_more(pulls=("a", "b"), gap=0)

    def test_three_failures_in_a_row_stop_the_run(self) -> None:
        calls = []

        def fake(key, url, *a, **k):
            calls.append(url)
            raise OSError("down")

        with patch.object(sources_us, "_request", side_effect=fake):
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_remote.fetch_himalayas_search(gap=0)
        self.assertEqual(len(calls), 3)

    def test_blocked_stops_the_run(self) -> None:
        calls = []

        def fake(key, url, *a, **k):
            calls.append(url)
            raise sources_uk.SourceBlocked(key)

        with patch.object(sources_us, "_request", side_effect=fake):
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_remote.fetch_wwr(gap=0)
        self.assertEqual(len(calls), 1)

    def test_registered_in_background_index(self) -> None:
        with patch.object(sources, "load_companies", return_value=[]):
            keys = [t[0] for t in sources._index_tasks()]
        for key in ("wwr", "workingnomads", "jobicy-more", "himalayas-search"):
            self.assertIn(key, keys)
        intervals = {k: iv for k, _, _, iv in sources_remote.index_tasks()}
        self.assertTrue(all(iv >= 6 * 3600 for iv in intervals.values()))


class CompaniesTests(unittest.TestCase):
    def test_companies_file_is_valid_and_unique(self) -> None:
        companies = sources.load_companies()
        raw = json.loads(sources.COMPANIES_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(companies), len(raw))  # every entry has a known ATS, slug and name
        keys = [(c["ats"], c["slug"].lower()) for c in companies]
        self.assertEqual(len(keys), len(set(keys)))
        us_keys = {(a, s.lower()) for a, s, _ in sources_us.US_BOARDS}
        self.assertFalse(us_keys & set(keys))  # a board is fetched once, not from both lists


if __name__ == "__main__":
    unittest.main()
