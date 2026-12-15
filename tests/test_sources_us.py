"""Offline tests for the US / non-UK non-tech sources (sources_us.py). Small fixture payloads, no network."""

from __future__ import annotations

import datetime
import gzip
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import places  # noqa: E402
import sources  # noqa: E402
import sources_uk  # noqa: E402
import sources_us  # noqa: E402

NYC = [
    {"job_id": "813469", "agency": "DEPARTMENT OF FINANCE", "business_title": "Exemptions Processor",
     "civil_service_title": "PRINCIPAL ADMINISTRATIVE ASSOC", "job_category": "Policy, Research & Analysis",
     "full_time_part_time_indicator": "F", "career_level": "Experienced (non-manager)",
     "salary_range_from": "61656", "salary_range_to": "70904", "salary_frequency": "Annual",
     "work_location": "59 Maiden Lane", "posting_date": "2026-12-08T00:00:00.000", "post_until": "22-DEC-2026"},
    {"job_id": "813469", "agency": "DEPARTMENT OF FINANCE", "business_title": "Exemptions Processor"},  # duplicate
    {"job_id": "700001", "agency": "DEPT OF HEALTH/MENTAL HYGIENE", "business_title": "ADMINISTRATIVE ASSISTANT",
     "civil_service_title": "COMMUNITY ASSOCIATE", "full_time_part_time_indicator": "P",
     "salary_range_from": "22.5", "salary_range_to": "25", "salary_frequency": "Hourly",
     "work_location": "30-30 Thomson Ave L I City Qns", "posting_date": "2026-12-01T00:00:00.000"},
    {"job_id": "700002", "agency": "NYC HOUSING AUTHORITY", "business_title": "Caretaker",
     "civil_service_title": "CARETAKER", "work_location": "198 E161St Street Bronx N.Y.",
     "posting_date": "2026-11-20T00:00:00.000", "post_until": ""},
    {"job_id": "", "business_title": "No id"},
]

NEOGOV_ITEM = """<item xmlns:joblisting="http://www.neogov.com/namespaces/JobListing">
  <guid>https://www.governmentjobs.com/careers/{agency}/jobs/{id}-0</guid>
  <link>https://www.governmentjobs.com/careers/{agency}/jobs/{id}-0</link>
  <title>{title}</title>
  <description>&lt;p&gt;Answer &lt;b&gt;phones&lt;/b&gt; and greet visitors&lt;/p&gt;</description>
  <pubDate>Sat, 12 Dec 2026 00:13:55 GMT</pubDate>
  <joblisting:jobId>{id}</joblisting:jobId>
  <joblisting:advertiseFromDate>Fri, 11 Dec 2026 00:00:00:0</joblisting:advertiseFromDate>
  <joblisting:advertiseToDateTime>Tue, 05 Jan 2027 16:00:00:0</joblisting:advertiseToDateTime>
  <joblisting:minimumSalary>{lo}</joblisting:minimumSalary>
  <joblisting:maximumSalary>{hi}</joblisting:maximumSalary>
  <joblisting:salaryCurrency>USD</joblisting:salaryCurrency>
  <joblisting:salaryInterval>{interval}</joblisting:salaryInterval>
  <joblisting:jobType>Regular, Full-time</joblisting:jobType>
  <joblisting:department>Parks</joblisting:department>
  <joblisting:continuous>No</joblisting:continuous>
  <joblisting:location>{where}</joblisting:location>
</item>"""


def neogov_feed(agency: str, items: list[dict], cut: int | None = None) -> bytes:
    body = "".join(NEOGOV_ITEM.format(agency=agency, **it) for it in items)
    raw = ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Jobs</title>'
           + body + "</channel></rss>").encode()
    return raw[:cut] if cut else raw


SEATTLE_ITEMS = [
    {"id": "5578311", "title": "Administrative Specialist II", "lo": "34.5", "hi": "40.1", "interval": "Hour",
     "where": "Seattle Municipal Tower, 700 5th Ave., Seattle"},
    {"id": "5578312", "title": "CUSTODIAN", "lo": "1500", "hi": "1700", "interval": "Bi-Weekly",
     "where": "Roads Maintenance - 155 Monroe Ave NE, Renton"},
]

WORKDAY = {"total": 3, "jobPostings": [
    {"title": "Patient Service Representative", "externalPath": "/job/Boston-MA/PSR_R1", "locationsText": "Boston-MA",
     "postedOn": "Posted Today", "bulletFields": ["R1"]},
    {"title": "Store Associate", "externalPath": "/job/MN/SA_R2", "locationsText": "MN - Detroit Lakes",
     "postedOn": "Posted 3 Days Ago", "bulletFields": ["R2"]},
    {"title": "Medical Assistant", "externalPath": "/job/x/MA_R3", "locationsText": "34 Locations",
     "postedOn": "Posted 30+ Days Ago", "bulletFields": ["R3"]},
    {"title": "", "externalPath": "/job/x"},
]}

CALGARY = [{"job_opening_id": "315777", "title": "Finance Consultant", "area": "Accounting/Finance",
            "closing_date": "2026-12-22T00:00:00.000",
            "job_description": "https://recruiting.calgary.ca/psc/hcm/X?JobOpeningId=315777"}]
EDMONTON = [{"job_type": "Casual Ongoing", "category": "Recreation & Sports", "title": "Reuse Centre Attendant",
             "posted_date": "2026-10-16", "reqid": "56262", "company": "City Of Edmonton", "city": "Edmonton",
             "url": "https://recruitment.edmonton.ca/job/C56262/Reuse-Centre-Attendant?utm_source=indeed&utm_medium=x"}]

SR_US = {"totalFound": 2, "content": [
    {"id": "9", "name": "Sales Advisor - 34th St", "releasedDate": "2026-12-12T10:00:00Z",
     "company": {"identifier": "HMGroup"}, "location": {"fullLocation": "New York, NY, United States"}},
    {"id": "10", "name": "Someone else", "company": {"identifier": "Other"}, "location": {"city": "Boston"}},
]}

GREENHOUSE = {"jobs": [{"id": 1, "title": "Front Desk Coordinator", "location": {"name": "New York, NY"},
                        "absolute_url": "https://job-boards.greenhouse.io/onemedical/jobs/1", "content": "&lt;p&gt;Greet patients&lt;/p&gt;",
                        "first_published": "2026-12-10T10:00:00-05:00"}]}


class _Resp(io.BytesIO):
    def __init__(self, data: bytes, headers: dict | None = None):
        super().__init__(data)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(routes: dict[str, object], calls: list | None = None):
    def _urlopen(req, timeout=None, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if calls is not None:
            calls.append((url, req.get_method(), req.data, req.get_header("User-agent"), timeout))
        for needle, payload in routes.items():
            if needle in url:
                if isinstance(payload, Exception):
                    raise payload
                return _Resp(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        raise OSError("no route")

    return _urlopen


class HelperTests(unittest.TestCase):
    def test_us_location_forms(self) -> None:
        self.assertEqual(sources_us.us_location("Seattle, WA"), "Seattle, WA, United States")
        self.assertEqual(sources_us.us_location("Boston-MA"), "Boston, MA, United States")
        self.assertEqual(sources_us.us_location("MN - Detroit Lakes"), "Detroit Lakes, MN, United States")
        self.assertEqual(sources_us.us_location("3001 Archer Dr, Chambersburg,PA 17202-7736"),
                         "Chambersburg, PA, United States")
        self.assertEqual(sources_us.us_location("New York, New York"), "New York, NY, United States")
        self.assertEqual(sources_us.us_location("34 Locations", "Chicago", "IL"), "Chicago, IL, United States")
        self.assertEqual(sources_us.us_location("Statewide", "", "MA"), "Massachusetts, MA, United States")
        self.assertEqual(sources_us.us_location("34 Locations"), "")

    def test_normalised_locations_pass_city_and_country_filters(self) -> None:
        for loc, city in (("New York, NY, United States", "new york"), ("Brooklyn, New York, NY, United States", "new york"),
                          ("Los Angeles, CA, United States", "los angeles"), ("Chicago, IL, United States", "chicago"),
                          ("San Francisco, CA, United States", "san francisco"), ("Boston, MA, United States", "boston"),
                          ("Austin, TX, United States", "austin"), ("Seattle, WA, United States", "seattle")):
            self.assertTrue(places.in_city(loc, city), loc)
            self.assertTrue(places.in_country(loc, "united states"), loc)
            self.assertFalse(places.in_country(loc, "united kingdom"), loc)
        self.assertTrue(places.in_country("Calgary, AB, Canada", "canada"))

    def test_nice_case_and_dates(self) -> None:
        self.assertEqual(sources_us._nice_case("ADMINISTRATIVE SPECIALIST"), "Administrative Specialist")
        self.assertEqual(sources_us._nice_case("Office Aide"), "Office Aide")
        self.assertEqual(sources_us._rfc822_iso("Tue, 05 Jan 2027 16:00:00:0"), "2027-01-05")
        self.assertEqual(sources_us._rfc822_iso("Sat, 12 Dec 2026 00:13:55 GMT"), "2026-12-12")
        self.assertEqual(sources_us._rfc822_iso("soon"), "")

    def test_pay_labels(self) -> None:
        self.assertEqual(sources_us._pay("61656", "70904", "USD", "Annual"), "$62k–$71k")
        self.assertEqual(sources_us._pay("22.5", "25", "USD", "Hourly"), "$22–$25 /hour")
        self.assertEqual(sources_us._pay("1500", "1700", "USD", "Bi-Weekly"), "$39k–$44k")
        self.assertEqual(sources_us._pay("", "", "USD", "Annual"), "")


class ParserTests(unittest.TestCase):
    def test_nyc_jobs(self) -> None:
        jobs = sources_us.parse_nyc_jobs(NYC)
        self.assertEqual([j["id"] for j in jobs], ["nyc-813469", "nyc-700001", "nyc-700002"])
        first = jobs[0]
        self.assertEqual(first["company"], "NYC Department Of Finance")
        self.assertEqual(first["location"], "New York, NY, United States")
        self.assertEqual(first["url"], "https://cityjobs.nyc.gov/job/813469")
        self.assertEqual(first["salary"], "$62k–$71k")
        self.assertEqual(first["created"], "2026-12-08T00:00:00Z")
        self.assertEqual(first["closes"], "2026-12-22")
        self.assertEqual(first["source"], "NYC Jobs")
        self.assertIn("Principal Administrative Assoc", first["match_text"])
        self.assertIn("Full-time", first["description"])
        self.assertEqual(jobs[1]["title"], "Administrative Assistant")
        self.assertEqual(jobs[1]["location"], "Queens, New York, NY, United States")
        self.assertEqual(jobs[1]["salary"], "$22–$25 /hour")
        self.assertEqual(jobs[2]["location"], "Bronx, New York, NY, United States")
        self.assertNotIn("closes", jobs[2])
        self.assertNotIn("match_text", jobs[2])  # civil service title adds nothing to 'Caretaker'

    def test_neogov_rss(self) -> None:
        jobs = sources_us.parse_neogov_rss(neogov_feed("kingcounty", SEATTLE_ITEMS), "kingcounty", "King County",
                                           "Seattle", "WA", ("Renton", "Kent"))
        self.assertEqual(len(jobs), 2)
        a, b = jobs
        self.assertEqual(a["id"], "neogov-kingcounty-5578311")
        self.assertEqual(a["title"], "Administrative Specialist II")
        self.assertEqual(a["location"], "Seattle, WA, United States")
        self.assertEqual(a["salary"], "$34–$40 /hour")
        self.assertEqual(a["created"], "2026-12-11")
        self.assertEqual(a["closes"], "2027-01-05")
        self.assertIn("Answer phones", a["description"])
        self.assertEqual(a["source"], "King County (governmentjobs.com)")
        self.assertEqual(b["title"], "Custodian")
        self.assertEqual(b["location"], "Renton, WA, United States")  # a town named in the location wins
        self.assertEqual(b["salary"], "$39k–$44k")

    def test_neogov_truncated_feed_keeps_whole_items_only(self) -> None:
        full = neogov_feed("seattle", SEATTLE_ITEMS)
        cut = full[: full.index(b"CUSTODIAN")]
        jobs = sources_us.parse_neogov_rss(cut, "seattle", "City of Seattle", "Seattle", "WA")
        self.assertEqual([j["title"] for j in jobs], ["Administrative Specialist II"])

    def test_la_city_class_code_dropped(self) -> None:
        items = [{"id": "1", "title": "EVENT ATTENDANT 3172", "lo": "55000", "hi": "59000", "interval": "Year",
                  "where": "CITY OF LOS ANGELES"}]
        jobs = sources_us.parse_neogov_rss(neogov_feed("lacity", items), "lacity", "City of Los Angeles",
                                           "Los Angeles", "CA")
        self.assertEqual(jobs[0]["title"], "Event Attendant")
        self.assertEqual(jobs[0]["location"], "Los Angeles, CA, United States")

    def test_state_feed_without_known_town_uses_the_state(self) -> None:
        items = [{"id": "2", "title": "Paralegal 4", "lo": "75000", "hi": "100000", "interval": "Year",
                  "where": "Statewide"}]
        jobs = sources_us.parse_neogov_rss(neogov_feed("massachusetts", items), "massachusetts", "Mass", "", "MA",
                                           ("Boston",))
        self.assertEqual(jobs[0]["location"], "Massachusetts, MA, United States")
        self.assertTrue(places.in_country(jobs[0]["location"], "united states"))

    def test_workday_us(self) -> None:
        today = datetime.date(2026, 12, 14)
        jobs = sources_us.parse_workday_us(WORKDAY, "Mass General Brigham", "mgb.wd1.myworkdayjobs.com",
                                           "MGBExternal", "Boston", "MA", today=today)
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0]["location"], "Boston, MA, United States")
        self.assertEqual(jobs[0]["url"], "https://mgb.wd1.myworkdayjobs.com/en-US/MGBExternal/job/Boston-MA/PSR_R1")
        self.assertEqual(jobs[0]["created"], "2026-12-14")
        self.assertEqual(jobs[1]["location"], "Detroit Lakes, MN, United States")
        self.assertEqual(jobs[2]["location"], "Boston, MA, United States")  # '34 Locations' -> the default
        self.assertEqual(jobs[2]["created"], "2026-11-14")

    def test_canada_open_data(self) -> None:
        cal = sources_us.parse_calgary(CALGARY)
        self.assertEqual(cal[0]["location"], "Calgary, AB, Canada")
        self.assertEqual(cal[0]["closes"], "2026-12-22T00:00:00Z")
        self.assertTrue(cal[0]["url"].startswith("https://recruiting.calgary.ca/"))
        edm = sources_us.parse_edmonton(EDMONTON)
        self.assertEqual(edm[0]["url"], "https://recruitment.edmonton.ca/job/C56262/Reuse-Centre-Attendant")
        self.assertEqual(edm[0]["created"], "2026-10-16")
        self.assertEqual(edm[0]["location"], "Edmonton, AB, Canada")


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()
        sources.clear_index()

    def tearDown(self) -> None:
        sources_uk._BLOCKED_UNTIL.clear()
        sources.clear_index()

    def test_nyc_one_trimmed_call_with_user_agent_and_timeout(self) -> None:
        calls: list = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"data.cityofnewyork.us": NYC}, calls)):
            jobs = sources_us.fetch_nyc_jobs()
        self.assertEqual(len(jobs), 3)
        self.assertEqual(len(calls), 1)
        url, method, _, ua, timeout = calls[0]
        self.assertEqual(method, "GET")
        self.assertIn("kpav-sd4t.json", url)
        self.assertIn("%24select=", url)  # only the columns we use (the full rows are ~1 MB)
        self.assertNotIn("job_description", url)
        self.assertIn("posting_type%3D%27External%27", url)
        self.assertEqual(ua, "JobElf/1.0 (job search agent)")
        self.assertLessEqual(timeout, 8.0)

    def test_gzip_responses_are_decoded(self) -> None:
        def _urlopen(req, timeout=None, **kw):
            self.assertEqual(req.get_header("Accept-encoding"), "gzip")
            return _Resp(gzip.compress(json.dumps(NYC).encode()), {"Content-Encoding": "gzip"})

        with patch("urllib.request.urlopen", side_effect=_urlopen):
            self.assertEqual(len(sources_us.fetch_nyc_jobs()), 3)

    def test_neogov_reads_a_capped_number_of_bytes(self) -> None:
        reads: list = []

        class _Big(_Resp):
            def read(self, n=-1):
                reads.append(n)
                return super().read(n)

        feed = neogov_feed("lacounty", SEATTLE_ITEMS * 3)
        with patch.object(sources_us, "FEED_MAX_BYTES", 1500), \
             patch("urllib.request.urlopen", side_effect=lambda req, timeout=None, **kw: _Big(feed)):
            jobs = sources_us.fetch_neogov("lacounty", "Los Angeles County", "Los Angeles", "CA")
        self.assertEqual(reads, [1500])
        self.assertLess(len(jobs), 6)

    def test_workday_is_one_small_post_and_keeps_recent_jobs(self) -> None:
        old = {"id": "wdus-UWHires-OLD", "title": "Office Assistant", "created": datetime.date.today().isoformat(),
               "location": "Seattle, WA, United States"}
        stale = {"id": "wdus-UWHires-STALE", "title": "Cook", "created": "2020-01-01"}
        sources._store("workday-us:uw", "UW careers", [old, stale])
        calls: list = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"myworkdayjobs.com": WORKDAY}, calls)):
            jobs = sources_us.fetch_workday_us("uw", "University of Washington", "uw.wd5.myworkdayjobs.com", "uw",
                                               "UWHires", "", "Seattle", "WA")
        self.assertEqual(len(calls), 1)
        url, method, body, _, _ = calls[0]
        self.assertEqual(url, "https://uw.wd5.myworkdayjobs.com/wday/cxs/uw/UWHires/jobs")
        self.assertEqual(method, "POST")
        self.assertEqual(json.loads(body)["limit"], 20)
        ids = [j["id"] for j in jobs]
        self.assertIn("wdus-UWHires-OLD", ids)
        self.assertNotIn("wdus-UWHires-STALE", ids)
        self.assertEqual(len(ids), len(set(ids)))

    def test_blocked_source_is_paused(self) -> None:
        calls: list = []
        err = urllib.error.HTTPError("https://data.cityofnewyork.us", 429, "Too Many", {}, None)
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"data.cityofnewyork.us": err}, calls)):
            for _ in range(2):
                with self.assertRaises(sources_uk.SourceBlocked):
                    sources_us.fetch_nyc_jobs()
        self.assertEqual(len(calls), 1)

    AGENCIES = (("seattle", "City of Seattle", "Seattle", "WA", ()),
                ("kingcounty", "King County", "Seattle", "WA", ("Renton",)),
                ("lacity", "City of Los Angeles", "Los Angeles", "CA", ()))

    def test_neogov_agencies_are_fetched_one_at_a_time(self) -> None:
        active = {"now": 0, "max": 0}
        calls: list = []
        routes = fake_urlopen({"governmentjobs.com": neogov_feed("x", SEATTLE_ITEMS[:1])}, calls)

        def _urlopen(req, timeout=None, **kw):
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            try:
                return routes(req, timeout)
            finally:
                active["now"] -= 1

        with patch("urllib.request.urlopen", side_effect=_urlopen), patch("time.sleep") as slept:
            jobs = sources_us.fetch_neogov_all(self.AGENCIES)
        self.assertEqual(len(calls), 3)
        self.assertEqual(active["max"], 1)
        self.assertEqual(slept.call_count, 2)  # a pause between agencies
        self.assertTrue(all("agency=" in c[0] for c in calls))
        self.assertEqual({j["id"].split("-")[1] for j in jobs}, {"seattle", "kingcounty", "lacity"})

    def test_neogov_timeout_stops_the_run_and_keeps_old_jobs(self) -> None:
        old = [{"id": "neogov-kingcounty-1", "title": "Clerk"}, {"id": "neogov-lacity-2", "title": "Aide"},
               {"id": "neogov-seattle-3", "title": "Old Seattle job"}]
        sources._store("neogov", "governmentjobs.com", old)
        calls: list = []
        routes = {"agency=seattle": neogov_feed("seattle", SEATTLE_ITEMS[:1]),
                  "agency=kingcounty": urllib.error.URLError(TimeoutError("timed out"))}
        with patch("urllib.request.urlopen", side_effect=fake_urlopen(routes, calls)), patch("time.sleep"):
            jobs = sources_us.fetch_neogov_all(self.AGENCIES)
        self.assertEqual(len(calls), 2)  # Los Angeles was not tried after the timeout
        ids = {j["id"] for j in jobs}
        self.assertEqual(ids, {"neogov-seattle-5578311", "neogov-kingcounty-1", "neogov-lacity-2"})

    def test_neogov_blocked_with_nothing_old_raises(self) -> None:
        err = urllib.error.HTTPError("https://www.governmentjobs.com", 429, "Too Many", {}, None)
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"governmentjobs.com": err})), \
             patch("time.sleep"):
            with self.assertRaises(sources_uk.SourceBlocked):
                sources_us.fetch_neogov_all(self.AGENCIES)

    def test_sr_us_keeps_only_that_company_and_sends_city(self) -> None:
        calls: list = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"api.smartrecruiters.com": SR_US}, calls)):
            jobs = sources_us.fetch_sr_us("HMGroup", "H&M", "New York")
        self.assertEqual([j["title"] for j in jobs], ["Sales Advisor - 34th St"])
        self.assertIn("country=us", calls[0][0])
        self.assertIn("city=New+York", calls[0][0])

    def test_board_uses_job_elf_user_agent(self) -> None:
        calls: list = []
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"boards-api.greenhouse.io": GREENHOUSE}, calls)):
            jobs = sources_us.fetch_board_us("greenhouse", "onemedical", "One Medical")
        self.assertEqual(jobs[0]["title"], "Front Desk Coordinator")
        self.assertEqual(calls[0][3], "JobElf/1.0 (job search agent)")

    def test_calgary_first_seen_date_is_kept(self) -> None:
        sources._store("opendata:calgary", "City of Calgary", [{"id": "calgary-315777", "created": "2026-12-01"}])
        with patch("urllib.request.urlopen", side_effect=fake_urlopen({"data.calgary.ca": CALGARY})):
            jobs = sources_us.fetch_canada("calgary", "https://data.calgary.ca/resource/5fsi-n9xm.json")
        self.assertEqual(jobs[0]["created"], "2026-12-01")

    def test_one_flag_turns_off_unpublished_endpoints(self) -> None:
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", True):
            on = {k.split(":")[0] for k, *_ in sources_us.index_tasks()}
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
            off = {k.split(":")[0] for k, *_ in sources_us.index_tasks()}
        self.assertIn("workday-us", on)
        self.assertNotIn("workday-us", off)
        self.assertIn("neogov", on)  # governmentjobs.com bans scraping: owner decision 14 Dec, same switch
        self.assertNotIn("neogov", off)
        self.assertTrue({"nyc-jobs", "greenhouse-us", "smartrecruiters-us", "opendata"} <= off)

    def test_registered_in_background_index(self) -> None:
        with patch.object(sources, "load_companies", return_value=[]), \
                patch.object(sources_uk, "UNPUBLISHED_SOURCES", True):
            keys = [t[0] for t in sources._index_tasks()]
        self.assertIn("nyc-jobs", keys)
        self.assertIn("neogov", keys)
        self.assertEqual(sum(k.startswith("neogov") for k in keys), 1)  # one sequential task, never a burst
        self.assertIn("nhs", keys)  # the UK feeds are still there
        self.assertEqual(len(keys), len(set(keys)))

    def test_refresh_index_end_to_end_role_and_city_matching(self) -> None:
        routes = {
            "data.cityofnewyork.us": NYC,
            "agency=seattle": neogov_feed("seattle", SEATTLE_ITEMS[:1]),
            "myworkdayjobs.com": WORKDAY,
        }
        # NEOGOV and Workday are behind JOB_ELF_UNPUBLISHED_SOURCES: switch it on BEFORE building the task list (in a
        # full run an earlier test's .env load leaves it off), and start from no 429 pauses left by earlier tests.
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", True), \
             patch.dict(sources_uk._BLOCKED_UNTIL, {}, clear=True):
            tasks = [t for t in sources_us.index_tasks() if t[0] in ("nyc-jobs", "neogov", "workday-us:mgb")]
            self.assertEqual(len(tasks), 3, [t[0] for t in tasks])
            with patch.object(sources, "save_snapshot"), \
                 patch.object(sources_us, "NEOGOV_AGENCIES", (("seattle", "City of Seattle", "Seattle", "WA", ()),)), \
                 patch.object(sources, "_index_tasks", return_value=tasks), \
                 patch("urllib.request.urlopen", side_effect=fake_urlopen(routes)):
                sources.refresh_index(wait_seconds=10)

        def titles(role: str, where: str | None) -> list[str]:
            return [h["title"] for h in sources.search_index(role, where)]

        self.assertIn("Administrative Assistant", titles("admin", "New York"))
        self.assertIn("Exemptions Processor", titles("administrative", "New York"))  # via the civil service title
        self.assertIn("Administrative Assistant", titles("administrative assistant", "United States"))
        self.assertIn("Administrative Specialist II", titles("admin", "Seattle"))
        self.assertNotIn("Administrative Specialist II", titles("admin", "New York"))
        self.assertIn("Patient Service Representative", titles("patient service representative", "Boston"))
        self.assertNotIn("Administrative Assistant", titles("admin", "London"))


if __name__ == "__main__":
    unittest.main()
