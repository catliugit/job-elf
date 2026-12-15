"""sources_more (Workable XML, BambooHR, Breezy, Personio, JSON-LD careers sites): offline, inline payloads."""

from __future__ import annotations

import datetime
import gzip
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources  # noqa: E402
import sources_more  # noqa: E402
import sources_uk  # noqa: E402

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.timezone.utc)


def _wk_job(ref: str, title: str, date: str, city: str, country: str, company: str = "Acme",
            remote: str = "false", postcode: str = "", state: str = "") -> str:
    return f"""
  <job>
    <title><![CDATA[{title}]]></title>
    <date><![CDATA[{date}]]></date>
    <referencenumber><![CDATA[{ref}]]></referencenumber>
    <url><![CDATA[https://apply.workable.com/j/{ref}]]></url>
    <company><![CDATA[{company}]]></company>
    <city><![CDATA[{city}]]></city>
    <state><![CDATA[{state}]]></state>
    <country><![CDATA[{country}]]></country>
    <remote><![CDATA[{remote}]]></remote>
    <postalcode><![CDATA[{postcode}]]></postalcode>
    <description><![CDATA[<p>Serve <b>great</b> coffee &amp; food.</p>]]></description>
    <jobtype><![CDATA[Full-time]]></jobtype>
    <category><![CDATA[Other]]></category>
  </job>"""


WORKABLE_XML = ("""<?xml version="1.0" encoding="utf-8"?>
<source>
  <publisher>Workable</publisher>
  <publisherurl>https://www.workable.com</publisherurl>"""
                + _wk_job("OLD1", "Barista", "Wed, 28 Jul 2021 10:24:17 UTC", "Leeds", "GB")
                + _wk_job("GB1", "Barista", "Fri, 11 Dec 2026 09:00:00 UTC", "Manchester", "GB", postcode="M1 1AA",
                          state="England")
                + _wk_job("GB2", "Sales Lead", "Sat, 12 Dec 2026 09:00:00 UTC", "", "GB", remote="true")
                + _wk_job("US1", "Chef", "Fri, 11 Dec 2026 09:00:00 UTC", "Austin", "US", state="TX")
                + _wk_job("US2", "Cook", "Sun, 13 Dec 2026 09:00:00 UTC", "Boston", "US", state="MA")
                + _wk_job("US3", "Server", "Thu, 10 Dec 2026 09:00:00 UTC", "Denver", "US", state="CO")
                + _wk_job("IN1", "Engineer", "Sun, 13 Dec 2026 09:00:00 UTC", "Pune", "IN")
                + _wk_job("BUP1", "Nurse", "Sun, 13 Dec 2026 09:00:00 UTC", "Leeds", "GB", company="Bupa")
                + "\n</source>\n")


class WorkableXmlTests(unittest.TestCase):
    def parse(self, **kw):
        countries = kw.pop("countries", {"GB": ("United Kingdom", 10), "US": ("United States", 2)})
        return sources_more.parse_workable_xml(io.BytesIO(WORKABLE_XML.encode()), now=NOW, countries=countries, **kw)

    def test_keeps_recent_jobs_in_chosen_countries_newest_capped(self):
        jobs = self.parse(skip_companies=frozenset({"bupa"}))
        ids = [j["id"] for j in jobs]
        self.assertNotIn("wkx-OLD1", ids)  # older than 45 days
        self.assertNotIn("wkx-IN1", ids)  # country not kept
        self.assertNotIn("wkx-BUP1", ids)  # already read from its own Workable board
        self.assertIn("wkx-US2", ids)
        self.assertIn("wkx-US1", ids)
        self.assertNotIn("wkx-US3", ids)  # US cap 2: the oldest US job goes
        self.assertEqual(ids[0], "wkx-US2")  # newest first

    def test_job_shape_location_and_description(self):
        jobs = {j["id"]: j for j in self.parse()}
        gb = jobs["wkx-GB1"]
        self.assertEqual(set(gb) >= {"id", "title", "company", "location", "salary", "url", "description",
                                     "created", "source"}, True)
        self.assertEqual(gb["location"], "Manchester, M1 1AA, United Kingdom")
        self.assertTrue(sources._is_uk(gb["location"]))
        self.assertEqual(gb["created"], "2026-12-11T09:00:00Z")
        self.assertEqual(gb["url"], "https://apply.workable.com/j/GB1")
        self.assertEqual(gb["source"], "Workable · Acme")
        self.assertTrue(gb["description"].startswith("Full-time · Serve great coffee & food."))
        self.assertNotIn("Other", gb["description"])
        self.assertEqual(jobs["wkx-GB2"]["location"], "United Kingdom (Remote)")
        self.assertEqual(jobs["wkx-US1"]["location"], "Austin, TX, United States")

    def test_total_cap_and_stats(self):
        stats: dict = {}
        jobs = self.parse(total_cap=3, stats=stats)
        self.assertEqual(len(jobs), 3)
        self.assertEqual(stats["jobs_in_feed"], 8)
        self.assertEqual(stats["kept"], 3)

    def test_gzip_stream(self):
        payload = gzip.compress(WORKABLE_XML.encode())
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
            jobs = sources_more.parse_workable_xml(stream, now=NOW, countries={"GB": ("United Kingdom", 5)})
        self.assertEqual({j["id"] for j in jobs}, {"wkx-GB1", "wkx-GB2", "wkx-BUP1"})

    def test_deadline_stops_parse(self):
        big = WORKABLE_XML.replace("</source>", _wk_job("X", "Y", "Sun, 13 Dec 2026 09:00:00 UTC", "A", "GB") * 2100
                                   + "</source>")
        with self.assertRaises(TimeoutError):
            sources_more.parse_workable_xml(io.BytesIO(big.encode()), now=NOW, deadline=0.0)

    def test_failed_download_not_retried_for_hours(self):
        with patch.dict(sources_more._WKX_STATE, {"last_attempt": 0.0}), \
                patch.object(sources, "network_enabled", return_value=True), \
                patch("urllib.request.urlopen", side_effect=OSError("down")) as op:
            with self.assertRaises(OSError):
                sources_more.fetch_workable_xml()
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_more.fetch_workable_xml()
            self.assertEqual(op.call_count, 1)

    def test_long_jobs_never_start_offline(self):
        with patch.object(sources, "network_enabled", return_value=False), \
                patch("urllib.request.urlopen", side_effect=AssertionError("went online")):
            with self.assertRaises(sources.SkipSource):
                sources_more.fetch_workable_xml()
            with self.assertRaises(sources.SkipSource):
                sources_more.fetch_jsonld_site("k", "E", "https://x.example/live-jobs.xml", "")

    def test_daily_background_task_registered(self):
        tasks = {key: interval for key, _, _, interval in sources_more.index_tasks()}
        self.assertEqual(tasks["workable-xml"], 24 * 3600.0)
        self.assertIn("workable-xml", {t[0] for t in sources._index_tasks()})


BAMBOO = {"meta": {"totalCount": 2}, "result": [
    {"id": "39", "jobOpeningName": "Care Assistant (Nights) - Poole", "departmentLabel": "Care Team",
     "employmentStatusLabel": "Flexible", "location": {"city": "Poole", "state": "Dorset"},
     "atsLocation": {"country": None, "state": None, "province": None, "city": None}, "isRemote": None,
     "locationType": "0"},
    {"id": "", "jobOpeningName": "No id"},
]}

BREEZY = [
    {"id": "bc8e34c02e3201", "friendly_id": "bc8e34c02e3201-care-assistant", "name": "Care Assistant",
     "url": "https://the-care-bureau.breezy.hr/p/bc8e34c02e3201-care-assistant",
     "published_date": "2026-12-01T10:00:00.000Z", "type": {"id": "fullTime", "name": "Full-Time"},
     "location": {"country": {"name": "United Kingdom", "id": "GB"}, "state": {"id": "ENG", "name": "England"},
                  "city": "Rugby", "is_remote": False, "name": "Rugby, England"},
     "department": "Care", "salary": "£12.71 - £13.40 / hr"},
    {"name": "Broken"},
]

PERSONIO = """<?xml version="1.0" encoding="UTF-8"?>
<workzag-jobs>
  <position>
    <id>1234</id><subcompany>Acme Ltd</subcompany><office>London</office><department>Ops</department>
    <name>Warehouse Operative</name>
    <jobDescriptions><jobDescription><name>Role</name><value><![CDATA[<p>Pick &amp; pack.</p>]]></value></jobDescription></jobDescriptions>
    <employmentType>permanent</employmentType><schedule>full-time</schedule><applyUrl>https://acme.jobs.personio.de/job/1234?src=feed</applyUrl>
    <createdAt>2026-12-02T08:00:00+00:00</createdAt>
  </position>
  <position><id></id><name>No id</name></position>
</workzag-jobs>"""


class AtsFeedTests(unittest.TestCase):
    def test_bamboohr(self):
        jobs = sources_more.parse_bamboohr(BAMBOO, "Bluebird Care", "bluebirdcare")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["location"], "Poole, Dorset, United Kingdom")
        self.assertEqual(j["url"], "https://bluebirdcare.bamboohr.com/careers/39")
        self.assertEqual(j["source"], "BambooHR · Bluebird Care")
        self.assertEqual(j["description"], "Flexible · Care Team")

    def test_breezy(self):
        jobs = sources_more.parse_breezy(BREEZY, "The Care Bureau", "the-care-bureau")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["location"], "Rugby, United Kingdom")
        self.assertEqual(j["created"], "2026-12-01T10:00:00Z")
        self.assertEqual(j["salary"], "£12.71 - £13.40 / hr")
        self.assertEqual(j["id"], "bz-the-care-bureau-bc8e34c02e3201")
        self.assertEqual(sources_more.parse_breezy({"not": "a list"}, "X", "x"), [])

    def test_personio(self):
        jobs = sources_more.parse_personio(PERSONIO, "Acme", "acme")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["title"], j["company"], j["location"]), ("Warehouse Operative", "Acme Ltd", "London"))
        self.assertEqual(j["url"], "https://acme.jobs.personio.de/job/1234?src=feed")
        uk = sources_more.parse_personio(PERSONIO, "Acme", "acme", country="United Kingdom")[0]
        self.assertEqual(uk["location"], "London, United Kingdom")
        self.assertIn("Pick & pack.", j["description"])
        self.assertEqual(j["created"], "2026-12-02T08:00:00Z")
        self.assertEqual(sources_more.parse_personio("<not xml", "A", "a"), [])

    def test_board_tasks_registered_with_feed_keys(self):
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", True):
            keys = {t[0] for t in sources_more.index_tasks()}
            old = {t[0] for t in sources_uk.index_tasks()}
        self.assertIn("teamtailor:theworks", keys)
        self.assertIn("pinpoint:butlins", keys)
        self.assertIn("bamboohr:bluebirdcare", keys)
        self.assertIn("breezy:the-care-bureau", keys)
        self.assertIn("jsonld:boots", keys)
        self.assertFalse(keys & old, "a board must not be fetched twice")

    def test_grey_sources_off_with_the_switch(self):
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
            keys = {t[0].split(":")[0] for t in sources._index_tasks()}
            self.assertTrue(sources_more.skip_feed("jsonld:boots"))
            self.assertTrue(sources_more.skip_feed("oracle:ms"))
            self.assertTrue(sources_more.skip_feed("neogov"))
            self.assertFalse(sources_more.skip_feed("teamtailor:theworks"))
        self.assertFalse(keys & set(sources_more.GREY_PREFIXES), keys & set(sources_more.GREY_PREFIXES))
        self.assertIn("workable-xml", keys)
        self.assertIn("teamtailor", keys)
        for prefix in ("bamboohr", "breezy", "jsonld", "workable-xml", "personio"):
            self.assertIn(prefix, sources_more.SOURCE_TERMS)

    def test_old_grey_feeds_not_loaded_when_off(self):
        import json
        import tempfile
        snap = {"saved": 0, "feeds": {
            "oracle:ms": {"label": "M&S", "fetched": 1, "jobs": [{"id": "o1", "title": "A", "url": "https://m"}]},
            "teamtailor:x": {"label": "X", "fetched": 1, "jobs": [{"id": "t1", "title": "B", "url": "https://t",
                                                                 "source": "via Remote OK"}]}}}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "snap.json"
            path.write_text(json.dumps(snap))
            with patch.dict(sources._FEEDS, {}, clear=True), patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
                sources.load_snapshot(path)
                self.assertEqual(set(sources._FEEDS), {"teamtailor:x"})
                job = sources._FEEDS["teamtailor:x"]["jobs"][0]
                self.assertEqual((job["source_name"], job["source_url"]), ("Remote OK", "https://t"))


class SourceFieldTests(unittest.TestCase):
    def test_every_stored_job_keeps_source_name_and_url(self):
        jobs = [sources._job(id="1", title="Dev", url="https://remoteok.com/remote-jobs/1", source="via Remote OK"),
                sources._job(id="2", title="Nurse", url="https://x/2", source="City of Seattle (governmentjobs.com)"),
                sources._job(id="3", title="Chef", url="https://x/3", source="Greenhouse · Monzo")]
        with patch.dict(sources._FEEDS, {}, clear=True):
            sources._store("k", "K", jobs)
            got = [(j["source_name"], j["source_url"]) for j in sources._FEEDS["k"]["jobs"]]
        self.assertEqual(got, [("Remote OK", "https://remoteok.com/remote-jobs/1"),
                               ("governmentjobs.com", "https://x/2"), ("Greenhouse", "https://x/3")])


EPLOY_PAGE = """<html><head><title>Teacher</title>
<script type="application/ld+json">[{"@context":"http://schema.org","@type":"JobPosting","datePosted":"2026-12-10",
"validThrough":"2027-01-14","title":"Teacher","description":"<p>Teach KS2 &amp; more.</p>",
"employmentType":"FULL_TIME","hiringOrganization":{"@type":"Organization","name":"Internal & External Website"},
"jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Manchester",
"addressRegion":"Greater Manchester","postalCode":"M14 5ZZ","addressCountry":"GB"}},
"baseSalary":{"@type":"MonetaryAmount","currency":"GBP","value":{"@type":"QuantitativeValue","minValue":32916,
"maxValue":45352,"unitText":"YEAR"}}}]</script></head><body></body></html>"""

CAREUK_PAGE = """<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"JobPosting",
"title":"Bank Care Assistant","description":"Caring people wanted","employmentType":"BANK",
"jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Blaydon",
"addressRegion":"Gateshead","postalCode":"Tyne &amp; Wear ?? ''","addressCountry":"UK"}},
"baseSalary":{"@type":"MonetaryAmount","currency":"GBP","value":{"@type":"QuantitativeValue",
"maxValue":"Up to &#xA3;12.71","unitText":"Hourly"}},"url":"https://apply.example.com/8236/apply/"}]}</script>"""

SITEMAP = """<?xml version="1.0" encoding="utf-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://jobs.example.gov.uk/vacancies/7727/ks2-teacher.html</loc><lastmod>2026-12-10T09:00:00+00:00</lastmod></url>
<url><loc>https://jobs.example.gov.uk/vacancies/7730/cook.html</loc>
  <xhtml:link rel="alternate" hreflang="en-GB" href="x"/><lastmod>2026-12-12</lastmod></url>
<url><loc>https://jobs.example.gov.uk/about-us</loc><lastmod>2026-12-13</lastmod></url>
</urlset>"""


class JsonLdTests(unittest.TestCase):
    def test_eploy_jobposting(self):
        url = "https://jobs.example.gov.uk/vacancies/7727/ks2-teacher.html"
        jobs = sources_more.parse_jobposting_html(EPLOY_PAGE, url, "Manchester City Council", "Manchester", "mcc")
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j["id"], "ld-mcc-7727")
        self.assertEqual(j["company"], "Manchester City Council")  # not the portal's 'Internal & External Website'
        self.assertEqual(j["location"], "Manchester, Greater Manchester, M14 5ZZ, United Kingdom")
        self.assertEqual(j["salary"], "£33k–£45k")
        self.assertEqual((j["created"], j["closes"]), ("2026-12-10", "2027-01-14"))
        self.assertEqual(j["url"], url)
        self.assertTrue(j["description"].startswith("full time · Teach KS2 & more."))

    def test_graph_bad_postcode_and_text_salary(self):
        page = "https://www.careuk.com/careers/vacancies/sys-8236-bank-care-assistant"
        j = sources_more.parse_jobposting_html(CAREUK_PAGE, page, "Care UK", "", "careuk", lastmod="2026-12-14")[0]
        self.assertEqual(j["location"], "Blaydon, Gateshead, United Kingdom")
        self.assertEqual(j["salary"], "£12.71 an hour")
        self.assertEqual(j["url"], page)  # the advert page, not the apply form
        self.assertEqual(j["created"], "2026-12-14")  # no datePosted: the sitemap date
        self.assertEqual(j["id"], "ld-careuk-8236")

    def test_sitemap_filter_and_order(self):
        pairs = sources_more.parse_sitemap(SITEMAP, r"/vacancies/\d+/")
        self.assertEqual([u.rsplit("/", 1)[-1] for u, _ in pairs], ["cook.html", "ks2-teacher.html"])
        self.assertEqual(pairs[0][1], "2026-12-12")

    def test_title_fallback_for_pages_without_jsonld(self):
        html = "<html><head><title>\n Joiner in Duncrue - Belfast City Council\n</title></head></html>"
        today = datetime.date.today().isoformat()
        jobs = sources_more.page_title_job(html, "https://x.eploy.net/vacancies/2380/joiner.html", "Belfast City Council",
                                           "Belfast", "belfast-cc", today)
        self.assertEqual(jobs[0]["title"], "Joiner in Duncrue")
        self.assertEqual(jobs[0]["location"], "Belfast, United Kingdom")
        self.assertEqual(sources_more.page_title_job(html, "https://x/vacancies/1/a.html", "Belfast City Council",
                                                     "Belfast", "b", "2023-01-01"), [])  # stale page

    def _crawl(self, robots: str, previous=None):
        pages = {
            "https://jobs.example.gov.uk/robots.txt": robots.encode(),
            "https://jobs.example.gov.uk/live-jobs.xml": SITEMAP.encode(),
            "https://jobs.example.gov.uk/vacancies/7727/ks2-teacher.html": EPLOY_PAGE.encode(),
            "https://jobs.example.gov.uk/vacancies/7730/cook.html": EPLOY_PAGE.replace("Teacher", "Cook").encode(),
        }
        calls = []

        def fake(key, url, timeout, accept, body=None):
            calls.append(url)
            return pages[url]

        with patch.object(sources_uk, "_request", side_effect=fake), patch.object(sources_more.time, "sleep"), \
                patch.object(sources, "network_enabled", return_value=True):
            jobs = sources_more.fetch_jsonld_site("mcc", "Manchester City Council",
                                                  "https://jobs.example.gov.uk/live-jobs.xml", "Manchester",
                                                  r"/vacancies/\d+/", previous=previous or [])
        return jobs, calls

    def test_crawl_reads_new_adverts_and_carries_old_ones(self):
        jobs, calls = self._crawl("User-agent: *\nDisallow: /admin\n")
        self.assertEqual({j["title"] for j in jobs}, {"Teacher", "Cook"})
        again, calls2 = self._crawl("", previous=jobs)
        self.assertEqual(len(again), 2)
        self.assertFalse([c for c in calls2 if "/vacancies/" in c], "adverts already read are not fetched again")

    def test_crawl_obeys_robots(self):
        jobs, calls = self._crawl("User-agent: *\nDisallow: /vacancies/\n")
        self.assertEqual(jobs, [])
        self.assertFalse([c for c in calls if "/vacancies/" in c])
        jobs, calls = self._crawl("User-agent: *\nDisallow: /\n")
        self.assertEqual(calls, ["https://jobs.example.gov.uk/robots.txt"])


class DedupeTests(unittest.TestCase):
    def test_employer_posting_beats_aggregator(self):
        agg = {"id": "an-1", "title": "Barista", "company": "Acme", "location": "Leeds", "source": "Arbeitnow"}
        own = {"id": "wkx-1", "title": "Barista", "company": "Acme", "location": "Leeds", "source": "Workable · Acme"}
        self.assertEqual(sources.merge_jobs([agg], [own]), [own])


class SnapshotMemoryTests(unittest.TestCase):
    """rc1 review #7: the snapshot is written one feed per line and read one feed at a time."""

    def setUp(self) -> None:
        sources.clear_index()

    def tearDown(self) -> None:
        sources.clear_index()

    def test_one_feed_per_line_and_still_valid_json(self) -> None:
        import json
        import tempfile

        sources._store("greenhouse:a", "Greenhouse · A", [{"id": "1", "title": "Barista \u2019\U0001f600", "company": "A"}])
        sources._store("greenhouse:b", "Greenhouse · B", [{"id": "2", "title": "Chef\nline", "company": "B"}])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            sources.save_snapshot(path)
            text = path.read_text(encoding="utf-8")
            self.assertEqual(len(text.strip().splitlines()), 4)  # head, 2 feeds, tail
            self.assertEqual(set(json.loads(text)["feeds"]), {"greenhouse:a", "greenhouse:b"})
            sources.clear_index()
            self.assertEqual(sources.load_snapshot(path), 2)
        with sources._LOCK:
            got = sorted(j["title"] for f in sources._FEEDS.values() for j in f["jobs"])
        self.assertEqual(got, ["Barista \u2019\U0001f600", "Chef\nline"])

    def test_old_one_line_snapshot_still_loads(self) -> None:
        import json
        import tempfile
        import time

        feed = {"label": "Greenhouse · A", "fetched": time.time(), "jobs": [{"id": "1", "title": "Barista", "company": "A"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            path.write_text(json.dumps({"saved": time.time(), "feeds": {"greenhouse:a": feed}}), encoding="utf-8")
            self.assertEqual(sources.load_snapshot(path), 1)
        self.assertEqual(sources.index_stats(), (1, 1))

    def test_save_keeps_another_process_feeds_without_parsing_the_whole_file(self) -> None:
        import json
        import tempfile
        import time

        sources._store("greenhouse:a", "Greenhouse · A", [{"id": "1", "title": "Barista", "company": "A"}])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            sources.save_snapshot(path)
            sources.clear_index()
            sources._store("greenhouse:b", "Greenhouse · B", [{"id": "2", "title": "Chef", "company": "B"}])
            with patch.object(sources.json, "load", side_effect=AssertionError("whole-file parse")):
                sources.save_snapshot(path)  # the other 'process' never loaded greenhouse:a
            self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))["feeds"]), {"greenhouse:a", "greenhouse:b"})
            # a feed older than SNAPSHOT_KEEP_SECONDS from another process is dropped
            with patch.object(sources.time, "time", return_value=time.time() + sources.SNAPSHOT_KEEP_SECONDS + 60):
                sources.clear_index()
                sources._store("greenhouse:c", "Greenhouse · C", [{"id": "3", "title": "Cook", "company": "C"}])
                sources.save_snapshot(path)
            self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))["feeds"]), {"greenhouse:c"})

    def test_unpublished_switch_defaults_off(self) -> None:
        import os
        import subprocess

        env = {k: v for k, v in os.environ.items() if k != "JOB_ELF_UNPUBLISHED_SOURCES"}
        code = "import sources_uk; print(sources_uk.UNPUBLISHED_SOURCES)"
        root = str(Path(__file__).resolve().parent.parent)
        for value, want in ((None, "False"), ("on", "True"), ("off", "False"), ("bogus", "False")):
            run_env = dict(env) if value is None else {**env, "JOB_ELF_UNPUBLISHED_SOURCES": value}
            out = subprocess.run([sys.executable, "-c", code], cwd=root, env=run_env, capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), want, (value, out.stderr[-500:]))

    def test_workable_caps_keep_the_uk_share(self) -> None:
        caps = {c: n for c, (_, n) in sources_more.WORKABLE_COUNTRIES.items()}
        self.assertLessEqual(sources_more.WORKABLE_TOTAL_CAP, 8000)
        self.assertLessEqual(sum(caps.values()), sources_more.WORKABLE_TOTAL_CAP)  # the total cap never trims the UK
        self.assertGreaterEqual(caps["GB"], 4800)  # every recent UK job in the feed (4.8k, Dec 2026)


if __name__ == "__main__":
    unittest.main()
