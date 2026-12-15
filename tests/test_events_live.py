"""Live events (events_live + extras.events_reply(live=True)). Offline: Luma JSON and Eventbrite HTML are fixtures."""
import datetime as dt
import io
import json
import unittest
import urllib.error
from unittest import mock

import events_live
import extras

_GREY = mock.patch.dict("os.environ", {"JOB_ELF_EVENTS_GREY": "on"})


_UNBLOCK = []


def setUpModule():
    # These tests cover the legacy Luma-discover + Eventbrite readers, which are off by default since the Dec 2026
    # owner decision (JOB_ELF_EVENTS_GREY). The default open-feed mode is tested in test_events_more / test_events_feeds.
    _GREY.start()
    from _offline import block_network
    _UNBLOCK.append(block_network())  # fully offline: a real fetch fails at once instead of hanging


def tearDownModule():
    _GREY.stop()
    while _UNBLOCK:
        _UNBLOCK.pop()()


NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)
NOW_ISO = "2026-12-14T12:00:00+00:00"


def _luma_event(name, start, city="Manchester", lat=53.48, lon=-2.24, online=False, url="abc-123"):
    return {"event": {
        "name": name, "start_at": start, "timezone": "Europe/London", "url": url,
        "location_type": "online" if online else "offline",
        "coordinate": None if online else {"latitude": lat, "longitude": lon},
        "geo_address_info": None if online else {"city": city, "address": "Bridgewater Hall", "mode": "shown"},
    }}


LUMA = {"entries": [
    _luma_event("Nurses Networking Evening", "2026-12-16T18:30:00.000Z", url="nurses-mcr"),
    _luma_event("Healthcare Careers Meetup", "2026-12-20T10:00:00.000Z", url="hc-careers"),
    _luma_event("Past Nursing Drinks", "2026-12-10T18:00:00.000Z", url="past"),             # past
    _luma_event("Nursing Gala in the Bronx", "2026-12-18T18:00:00.000Z", city="Bronx",
                lat=40.84, lon=-73.86, url="bronx"),                                       # too far
    _luma_event("Christmas Ceramic Painting", "2026-12-17T18:00:00.000Z", url="pottery"),  # off-topic
    _luma_event("Nursing Conference 2027", "2027-03-01T09:00:00.000Z", url="later"),        # outside 30 days
    _luma_event("Online Nursing Webinar", "2026-12-19T19:00:00.000Z", online=True, url="webinar"),
    {"event": {"name": "Broken", "url": "x"}},                                              # no start_at
]}


def _eb_page(items):
    data = {"@context": "http://schema.org", "@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "item": it} for i, it in enumerate(items)]}
    crumbs = [{"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "item": {"name": "Home"}}]}]
    return ("<html><head><script type=\"application/ld+json\">" + json.dumps(data) + "</script>"
            "<script type=\"application/ld+json\">" + json.dumps(crumbs) + "</script></head></html>")


def _eb_item(name, date, locality="Manchester", venue="The Venue", lat="53.48", lon="-2.24", url="https://eb/e/1",
             online=False, description=""):
    return {"@type": "Event", "name": name, "startDate": date, "endDate": date, "url": url + "?aff=x",
            "description": description,
            "location": {"@type": "Place", "name": "Online" if online else venue,
                         "address": {"addressLocality": "-" if online else locality, "addressCountry": "GB"},
                         "geo": {} if online else {"latitude": lat, "longitude": lon}},
            "eventAttendanceMode": "https://schema.org/OnlineEventAttendanceMode" if online
            else "https://schema.org/OfflineEventAttendanceMode"}


EB = _eb_page([
    _eb_item("NHS Recruitment Open Day: Staff Nurses", "2026-12-15", venue="Wythenshawe Hospital",
             url="https://eb/e/open-day"),
    _eb_item("Salsa Classes", "2026-12-15", url="https://eb/e/salsa"),                        # off-topic
    _eb_item("Cancelled: Nursing Study Day", "2026-12-17", url="https://eb/e/cancelled"),    # cancelled
    _eb_item("Health Connect Manchester", "2027-03-02", url="https://eb/e/later"),           # outside window
    _eb_item("Nurses Networking Evening", "2026-12-16", url="https://eb/e/dup"),             # duplicate title
])


class _Fake:
    """urlopen stand-in: Luma JSON for api.lu.ma, the Eventbrite page for eventbrite, 404 otherwise."""

    def __init__(self, luma=LUMA, eb=EB, fail=()):
        self.luma, self.eb, self.fail, self.urls = luma, eb, fail, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        assert timeout is not None and timeout <= 8, timeout
        assert "JobElf" in req.get_header("User-agent")
        for f in self.fail:
            if f in url:
                raise TimeoutError("slow")
        if "api.lu.ma" in url:
            body = json.dumps(self.luma).encode()
        elif "eventbrite" in url:
            body = self.eb.encode()
        else:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        r = io.BytesIO(body)
        r.__enter__ = lambda s=r: s
        r.__exit__ = lambda *a: False
        return r


class Base(unittest.TestCase):
    def setUp(self):
        events_live.clear_cache()
        extras._CACHE.clear()

    def tearDown(self):
        events_live.clear_cache()


class TopicTests(unittest.TestCase):
    def test_roles_map_to_topics(self):
        cases = {"Staff nurse": ("healthcare", "nursing"), "healthcare assistant": ("healthcare", "healthcare"),
                 "Primary teacher": ("education", "teaching"), "teaching assistant": ("education", "teaching"),
                 "UX designer": ("ux", "ux-design"), "graphic designer": ("design", "graphic-design"),
                 "data analyst": ("data", "data-analytics"), "software engineer": ("tech", "software-development"),
                 "retail assistant": ("retail", "careers-fair"), "sales assistant": ("retail", "careers-fair"),
                 "chef": ("hospitality", "hospitality"), "accountant": ("finance", "finance"),
                 "marketing executive": ("marketing", "marketing"), "": ("careers", "careers-fair"),
                 "security officer": ("careers", "careers-fair")}
        for role, (key, slug) in cases.items():
            t = events_live.topic_for(role)
            self.assertEqual((t["key"], t["eventbrite"]), (key, slug), role)

    def test_eventbrite_urls(self):
        self.assertEqual(events_live.eventbrite_url("Manchester", "nursing"),
                         "https://www.eventbrite.co.uk/d/united-kingdom--manchester/nursing/")
        self.assertEqual(events_live.eventbrite_url("New York", "software-development"),
                         "https://www.eventbrite.com/d/ny--new-york/software-development/")
        self.assertEqual(events_live.eventbrite_url("Berlin", "ux-design"),
                         "https://www.eventbrite.com/d/germany--berlin/ux-design/")
        self.assertEqual(events_live.eventbrite_url("Remote UK", "data-analytics"),
                         "https://www.eventbrite.com/d/online/data-analytics/")
        self.assertEqual(events_live.eventbrite_url(None, "x"), "https://www.eventbrite.com/d/online/x/")

    def test_coords(self):
        self.assertIsNotNone(events_live.city_coords("Manchester"))
        self.assertIsNotNone(events_live.city_coords("Berlin"))
        self.assertIsNotNone(events_live.city_coords("New York"))
        self.assertIsNone(events_live.city_coords("Atlantis"))


class ParserTests(unittest.TestCase):
    def test_parse_luma(self):
        rows = events_live.parse_luma(LUMA)
        self.assertEqual(len(rows), 7)  # the broken entry is skipped
        first = rows[0]
        self.assertEqual(first["title"], "Nurses Networking Evening")
        self.assertEqual(first["url"], "https://luma.com/nurses-mcr")
        self.assertEqual(first["city"], "Manchester")
        self.assertTrue(first["start"].startswith("2026-12-16T18:30"))  # Europe/London = UTC in December
        online = [r for r in rows if r["online"]][0]
        self.assertEqual((online["venue"], online["city"]), ("Online", "Online"))
        self.assertEqual(events_live.parse_luma({"bad": 1}), [])
        self.assertEqual(events_live.parse_luma(None), [])

    def test_parse_eventbrite(self):
        rows = events_live.parse_eventbrite(EB)
        self.assertEqual(len(rows), 5)  # breadcrumbs ignored
        self.assertEqual(rows[0]["venue"], "Wythenshawe Hospital")
        self.assertEqual(rows[0]["url"], "https://eb/e/open-day")  # tracking query dropped
        self.assertFalse(rows[0]["has_time"])
        self.assertEqual(events_live.parse_eventbrite("<html>no data</html>"), [])
        self.assertEqual(events_live.parse_eventbrite('<script type="application/ld+json">{bad</script>'), [])

    def test_parse_eventbrite_online(self):
        rows = events_live.parse_eventbrite(_eb_page([_eb_item("Data Analytics Webinar", "2026-12-20", online=True)]))
        self.assertTrue(rows[0]["online"])
        self.assertEqual(rows[0]["city"], "Online")


class SelectTests(unittest.TestCase):
    def _rows(self):
        return events_live.parse_luma(LUMA) + events_live.parse_eventbrite(EB)

    def test_filters_and_ranks(self):
        start, end = NOW.date(), NOW.date() + dt.timedelta(days=30)
        got = events_live.select_events(self._rows(), "staff nurse", "Manchester", start, end, now=NOW)
        titles = [e["title"] for e in got]
        self.assertEqual(len(got), 3)
        self.assertIn("NHS Recruitment Open Day: Staff Nurses", titles)
        self.assertIn("Nurses Networking Evening", titles)
        for bad in ["Past Nursing Drinks", "Nursing Gala in the Bronx", "Christmas Ceramic Painting",
                    "Nursing Conference 2027", "Salsa Classes", "Cancelled: Nursing Study Day"]:
            self.assertNotIn(bad, titles)
        self.assertEqual(len(set(titles)), 3)  # the Eventbrite duplicate is dropped
        self.assertEqual([e["start"] for e in got], sorted(e["start"] for e in got))  # shown by date
        for e in got:
            self.assertTrue(e["when"])
            self.assertIn(e["source"], ("Luma", "Eventbrite"))
            self.assertTrue(e["url"].startswith("https://"))
            self.assertGreaterEqual(dt.date.fromisoformat(e["start"][:10]), NOW.date())

    def test_never_past_even_earlier_today(self):
        rows = events_live.parse_luma({"entries": [
            _luma_event("Nurses Breakfast Networking", "2026-12-14T08:00:00.000Z", url="early")]})
        got = events_live.select_events(rows, "nurse", "Manchester", NOW.date(), NOW.date() + dt.timedelta(days=30),
                                        now=NOW)
        self.assertEqual(got, [])

    def test_remote_keeps_only_online(self):
        got = events_live.select_events(self._rows(), "nurse", "Remote UK", NOW.date(),
                                        NOW.date() + dt.timedelta(days=30), now=NOW)
        self.assertEqual([e["title"] for e in got], ["Online Nursing Webinar"])
        self.assertEqual(got[0]["venue"], "Online")

    def test_off_topic_role_gets_nothing(self):
        got = events_live.select_events(self._rows(), "software engineer", "Manchester", NOW.date(),
                                        NOW.date() + dt.timedelta(days=30), now=NOW)
        self.assertEqual(got, [])

    def test_format_when(self):
        self.assertEqual(events_live.format_when({"start": "2026-12-15T18:30:00+00:00", "has_time": True}),
                         "Tue 15 Dec, 18:30")
        self.assertEqual(events_live.format_when({"start": "2026-12-15T00:00:00", "has_time": False}), "Tue 15 Dec")


class FindEventsTests(Base):
    def test_parallel_fetch_and_cache(self):
        fake = _Fake()
        with mock.patch("urllib.request.urlopen", fake):
            r1 = events_live.find_events("staff nurse", "Manchester", now=NOW)
            n = len(fake.urls)
            r2 = events_live.find_events("staff nurse", "Manchester", now=NOW)
        self.assertEqual(n, 2)  # one Luma call + one Eventbrite page
        self.assertEqual(len(fake.urls), n)  # second call served from the in-memory cache
        self.assertEqual(r1["events"], r2["events"])
        self.assertEqual(sorted(r1["sources_ok"]), ["Eventbrite", "Luma"])
        luma_url = [u for u in fake.urls if "api.lu.ma" in u][0]
        self.assertIn("latitude=53.48", luma_url)
        self.assertIn("query=healthcare", luma_url)
        self.assertTrue(any("/d/united-kingdom--manchester/nursing/" in u for u in fake.urls))

    def test_one_source_down(self):
        with mock.patch("urllib.request.urlopen", _Fake(fail=("api.lu.ma",))):
            r = events_live.find_events("staff nurse", "Manchester", now=NOW)
        self.assertEqual(r["sources_failed"], ["Luma"])
        self.assertTrue(r["events"])
        self.assertTrue(all(e["source"] == "Eventbrite" for e in r["events"]))

    def test_failure_is_not_retried_straight_away(self):
        fake = _Fake(fail=("api.lu.ma", "eventbrite"))
        with mock.patch("urllib.request.urlopen", fake):
            events_live.find_events("nurse", "Manchester", now=NOW)
            n = len(fake.urls)
            r = events_live.find_events("nurse", "Manchester", now=NOW)
        self.assertEqual(len(fake.urls), n)
        self.assertEqual(r["events"], [])
        self.assertEqual(r["sources_ok"], [])

    def test_unknown_city_skips_luma(self):
        fake = _Fake()
        with mock.patch("urllib.request.urlopen", fake):
            events_live.find_events("nurse", "Atlantis", now=NOW)
        self.assertFalse([u for u in fake.urls if "api.lu.ma" in u])

    def test_budget_is_respected(self):
        import threading
        import time
        gate = threading.Event()

        def slow(city, topic):
            gate.wait(3)
            return []
        slow.__name__ = "_slow"
        with mock.patch.object(events_live, "SOURCES", [slow]):
            t = time.time()
            r = events_live.find_events("nurse", "Manchester", now=NOW, budget=0.3)
            took = time.time() - t
        gate.set()
        self.assertLess(took, 2.0)
        self.assertEqual(r["sources_failed"], ["Slow"])


class EventsReplyLiveTests(Base):
    def test_live_events_lead_the_reply(self):
        with mock.patch("urllib.request.urlopen", _Fake()):
            r = extras.events_reply("", NOW_ISO, default_role="staff nurse", default_city="Manchester", live=True)
        md = r["markdown"]
        self.assertIn("### Upcoming events (3)", md)
        self.assertIn("[NHS Recruitment Open Day: Staff Nurses](https://eb/e/open-day)", md)
        self.assertLess(md.index("Upcoming events"), md.index("Live search links"))
        self.assertEqual(len(r["live_events"]), 3)
        self.assertEqual([i["kind"] for i in r["items"]][:3], ["event"] * 3)
        self.assertEqual(len([i for i in r["items"] if i["kind"] == "search"]), 3)  # links kept as backup
        first = [l for l in md.splitlines() if l.startswith("1. [")][0]
        self.assertRegex(first, r"· (Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d+ \w{3}")

    def test_nothing_found_is_said_honestly(self):
        with mock.patch("urllib.request.urlopen", _Fake(luma={"entries": []}, eb=_eb_page([]))):
            r = extras.events_reply("", NOW_ISO, default_role="teacher", default_city="Birmingham", live=True)
        # Dec 2026 spec (team lead): one honest line when nothing is listed, then the search links
        self.assertIn("No open event listings near Birmingham this week yet", r["markdown"])
        self.assertNotIn("couldn't reach", r["markdown"])
        self.assertIn("### Live search links", r["markdown"])
        self.assertEqual(r["live_events"], [])

    def test_sites_down_is_said_honestly(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("down")):
            r = extras.events_reply("", NOW_ISO, default_role="teacher", default_city="Birmingham", live=True)
        self.assertIn("couldn't reach the event sites", r["markdown"])
        self.assertEqual([i["kind"] for i in r["items"]], ["search"] * 3)

    def test_live_off_by_default(self):
        fake = _Fake()
        with mock.patch("urllib.request.urlopen", fake):
            r = extras.events_reply("", NOW_ISO, default_role="care assistant", default_city="Glasgow")
        self.assertFalse(fake.urls)
        self.assertNotIn("Upcoming events", r["markdown"])

    def test_event_line(self):
        line = extras.event_line({"title": "UX [Night]", "url": "https://x", "when": "Tue 15 Dec, 18:30",
                                  "venue": "Spiced Academy", "city": "Berlin", "source": "Luma"})
        self.assertEqual(line, "[UX Night](https://x) · Tue 15 Dec, 18:30 · Spiced Academy, Berlin · Luma")
        online = extras.event_line({"title": "Webinar", "url": "https://y", "when": "Fri 18 Dec", "venue": "Online",
                                    "city": "Online", "online": True, "source": "Eventbrite"})
        self.assertIn("· Online ·", online)


if __name__ == "__main__":
    unittest.main()
