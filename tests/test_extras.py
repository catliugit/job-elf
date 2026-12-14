import datetime as dt
import io
import json
import unittest
import urllib.error
import urllib.parse
from unittest import mock

import extras

NOW = "2026-12-12T14:00:00"

ROWS = [
    {"name": "London Data Summit", "url": "https://ex.com/lds", "startDate": "2026-12-15", "endDate": "2026-12-16",
     "city": "London", "country": "U.K."},
    {"name": "Manchester Data Day", "url": "https://ex.com/mdd", "startDate": "2026-12-20", "endDate": "2026-12-20",
     "city": "Manchester", "country": "U.K."},
    {"name": "Online Data Conf", "url": "https://ex.com/odc", "startDate": "2026-12-22", "endDate": "2026-12-22",
     "online": True},
    {"name": "Berlin Data Fest", "url": "https://ex.com/bdf", "startDate": "2026-12-18", "endDate": "2026-12-18",
     "city": "Berlin", "country": "Germany"},
    {"name": "Next Year Data", "url": "https://ex.com/nyd", "startDate": "2027-03-01", "endDate": "2027-03-02",
     "city": "London", "country": "U.K."},
    {"name": "Past Data", "url": "https://ex.com/pd", "startDate": "2026-11-01", "endDate": "2026-11-02",
     "city": "London", "country": "U.K."},
]


def _resp(rows):
    r = io.BytesIO(json.dumps(rows).encode())
    r.__enter__ = lambda s=r: s
    r.__exit__ = lambda *a: False
    return r


class _Fake:
    """urlopen stand-in: serves ROWS for the 2026 file, 404 for anything else."""

    def __init__(self, rows=ROWS):
        self.rows, self.urls = rows, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        if "/2026/" in url:
            return _resp(self.rows)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


class Base(unittest.TestCase):
    def setUp(self):
        extras._CACHE.clear()


class IntentTests(unittest.TestCase):
    def test_events_positive(self):
        for t in ["data events in London this week", "networking meetups in Manchester",
                  "any UX conferences next month?", "what's on this week in Leeds", "hackathons in Bristol"]:
            self.assertTrue(extras.wants_events(t), t)

    def test_events_negative(self):
        for t in ["Events manager jobs in London", "events coordinator roles in Leeds",
                  "Data analyst jobs in London", "python jobs posted this week", "Recruiter jobs in London"]:
            self.assertFalse(extras.wants_events(t), t)

    def test_recruiters_positive(self):
        for t in ["recruiters for data analyst roles in London", "who should I contact about UX jobs in Berlin",
                  "hiring managers for marketing", "who to message for product roles", "talent acquisition data London"]:
            self.assertTrue(extras.wants_recruiters(t), t)

    def test_recruiters_negative(self):
        for t in ["Recruiter jobs in London", "Technical recruiter roles in Manchester",
                  "talent acquisition jobs in Leeds", "Data analyst jobs in London", "data meetups this week"]:
            self.assertFalse(extras.wants_recruiters(t), t)


class WindowTests(unittest.TestCase):
    def test_windows(self):
        d = dt.date(2026, 12, 12)
        self.assertEqual(extras.parse_window("data events", NOW)[:2], (d, d + dt.timedelta(days=30)))
        self.assertEqual(extras.parse_window("this week", NOW)[:2], (d, d + dt.timedelta(days=7)))
        self.assertEqual(extras.parse_window("next week", NOW)[:2],
                         (d + dt.timedelta(days=7), d + dt.timedelta(days=14)))
        self.assertEqual(extras.parse_window("this month", NOW)[:2], (d, d + dt.timedelta(days=30)))

    def test_topic_files(self):
        self.assertEqual(extras.topic_files("data analyst"), ["data"])
        self.assertIn("ux", extras.topic_files("UX designer"))
        self.assertEqual(extras.topic_files(""), ["general"])


class EventsTests(Base):
    def test_date_window_filter(self):
        with mock.patch("urllib.request.urlopen", _Fake()):
            r = extras.events_reply("data events this week", NOW)
        names = [i["name"] for i in r["items"] if i["kind"] == "conference"]
        self.assertIn("London Data Summit", names)
        self.assertIn("Berlin Data Fest", names)
        self.assertNotIn("Manchester Data Day", names)  # 20 Dec is outside 12-19 Dec
        self.assertNotIn("Past Data", names)
        self.assertNotIn("Next Year Data", names)
        self.assertTrue(r["title"].startswith("Job Elf · Local meetups"))
        self.assertIn("Conferences", r["markdown"])  # tech/data roles still get the confs.tech list

    def test_no_tech_conferences_for_non_tech_roles(self):
        r = extras.events_reply("", NOW, default_role="care assistant", default_city="Glasgow")
        self.assertNotIn("Conferences", r["markdown"])
        self.assertFalse([i for i in r["items"] if i["kind"] == "conference"])
        self.assertIn("Local meetups", r["title"])

    def test_city_filter_and_country_fallback(self):
        with mock.patch("urllib.request.urlopen", _Fake()):
            r = extras.events_reply("data meetups in London", NOW)
        confs = [i for i in r["items"] if i["kind"] == "conference"]
        self.assertEqual(confs[0]["name"], "London Data Summit")
        names = [c["name"] for c in confs]
        self.assertIn("Manchester Data Day", names)  # elsewhere in the UK
        self.assertIn("Online Data Conf", names)
        self.assertNotIn("Berlin Data Fest", names)
        self.assertIn("elsewhere in the UK", r["markdown"])

    def test_city_with_no_local_falls_back_labelled(self):
        with mock.patch("urllib.request.urlopen", _Fake()):
            r = extras.events_reply("data events in Leeds", NOW)
        self.assertIn("No confs.tech conferences in Leeds", r["markdown"])
        self.assertIn("(elsewhere in the UK)", r["markdown"])

    def test_cache_hit(self):
        fake = _Fake()
        with mock.patch("urllib.request.urlopen", fake):
            extras.events_reply("data events in London", NOW)
            n = len(fake.urls)
            extras.events_reply("data events in London", NOW)
        self.assertEqual(len(fake.urls), n)
        self.assertTrue(all("tech-conferences/conference-data/main/conferences/" in u for u in fake.urls))

    def test_ten_cap(self):
        rows = [{"name": f"C{i}", "url": f"https://ex.com/{i}", "startDate": "2026-12-14", "endDate": "2026-12-14",
                 "city": "London", "country": "U.K."} for i in range(25)]
        with mock.patch("urllib.request.urlopen", _Fake(rows)):
            r = extras.events_reply("data events in London", NOW)
        self.assertEqual(len([i for i in r["items"] if i["kind"] == "conference"]), 10)
        self.assertEqual(len([i for i in r["items"] if i["kind"] == "search"]), 3)

    def test_network_failure_links_only(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("boom")):
            r = extras.events_reply("data events in London next week", NOW)
        self.assertEqual([i["kind"] for i in r["items"]], ["search"] * 3)
        self.assertIn("couldn't be reached", r["markdown"])

    def test_search_links(self):
        s, e = dt.date(2026, 12, 19), dt.date(2026, 12, 26)
        luma, meetup, eb = [l["link"] for l in extras.search_links("data", "London", s, e)]
        self.assertEqual(luma, "https://luma.com/london")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(meetup).query)
        self.assertEqual(q, {"keywords": ["data"], "location": ["gb--London"], "source": ["EVENTS"]})
        self.assertEqual(eb, "https://www.eventbrite.co.uk/d/united-kingdom--london/data/"
                             "?start_date=2026-12-19&end_date=2026-12-26")
        _, m2, eb2 = [l["link"] for l in extras.search_links("UX design", "Berlin", s, e)]
        self.assertIn("keywords=UX+design+Berlin", m2)
        self.assertTrue(eb2.startswith("https://www.eventbrite.com/d/germany--berlin/ux-design/"))
        l3 = [l["link"] for l in extras.search_links("data", None, s, e)]
        self.assertEqual(l3[0], "https://luma.com/discover")
        self.assertIn("/d/online/data/", l3[2])


class RecruiterTests(unittest.TestCase):
    def test_without_companies(self):
        r = extras.recruiters_reply("who should I contact for data analyst roles in London")
        self.assertTrue(r["title"].startswith("Job Elf · LinkedIn searches: recruiters for"))
        self.assertIn("Each link opens a LinkedIn search", r["markdown"])
        self.assertEqual(len(r["items"]), 5)
        names = [i["name"] for i in r["items"]]
        self.assertIn("Technical Recruiter data London", names)
        self.assertIn("Talent Acquisition data analyst London", names)
        self.assertIn("Head of Data London", names)
        self.assertIn("Analytics Manager London", names)
        self.assertEqual(len(set(n.lower() for n in names)), 5)
        self.assertIn("never scrapes LinkedIn", r["markdown"])
        self.assertIn("Tip:", r["markdown"])

    def test_with_companies(self):
        r = extras.recruiters_reply("recruiters for software engineer roles", ["Monzo", "Marks & Spencer"])
        names = [i["name"] for i in r["items"]]
        self.assertEqual(names[:4], ["Engineering Manager Monzo", "Recruiter Monzo",
                                     "Engineering Manager Marks & Spencer", "Recruiter Marks & Spencer"])
        self.assertEqual(len(r["items"]), 5)

    def test_cap_with_many_companies(self):
        r = extras.recruiters_reply("hiring managers for design", [f"Co{i}" for i in range(20)])
        self.assertEqual(len(r["items"]), 5)
        self.assertIn("Head of Design Co0", [i["name"] for i in r["items"]])

    def test_link_encoding(self):
        url = extras.linkedin_people_url("Recruiter Marks & Spencer")
        self.assertEqual(url, "https://www.linkedin.com/search/results/people/?keywords=Recruiter%20Marks%20%26%20Spencer")
        for it in extras.recruiters_reply("recruiters for marketing in Leeds")["items"]:
            self.assertTrue(it["link"].startswith("https://www.linkedin.com/search/results/people/?keywords="))
            self.assertNotIn(" ", it["link"])

    def test_defaults_from_last_search(self):
        r = extras.recruiters_reply("who should I contact?", ["Monzo"], default_role="data analyst",
                                    default_city="London")
        self.assertIn("Head of Data Monzo", [i["name"] for i in r["items"]])
        self.assertIn("data analyst jobs in London", r["title"])

    def test_role_titles(self):
        self.assertEqual(extras.hiring_manager_titles("marketing executive")[0], "Head of Marketing")
        self.assertEqual(extras.hiring_manager_titles("backend developer"), ["Engineering Manager", "CTO"])


if __name__ == "__main__":
    unittest.main()
