"""Offline tests for the open event feeds (events_feeds) and the default no-grey mode of events_live."""
import datetime as dt
import json
import os
import unittest
from unittest import mock

import events_feeds
import events_live

ICS = """BEGIN:VCALENDAR\r
X-WR-TIMEZONE:Europe/London\r
BEGIN:VEVENT\r
DTSTART:20261216T183000Z\r
SUMMARY:London Data Engineers Meetup\r
DESCRIPTION:Get up-to-date information at: https://luma.com/abc123\\nTalks on dbt and\r
  data pipelines.\r
LOCATION:Shoreditch Works, 1 Old St, London EC1V 9HL, UK\r
GEO:51.5257;-0.0877\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;TZID=America/New_York:20261217T120000\r
SUMMARY:Resume clinic (online)\r
DESCRIPTION:Join on Zoom https://zoom.us/j/1 Details https://example.org/e/2\r
LOCATION:Online\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20261218\r
SUMMARY:All-day thing\r
URL:https://example.org/e/3\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART:20261219T100000Z\r
SUMMARY:Cancelled fair\r
STATUS:CANCELLED\r
URL:https://example.org/e/4\r
END:VEVENT\r
END:VCALENDAR\r
"""

LOCALIST = {"events": [{"event": {
    "title": "Nursing Career Fair", "localist_url": "https://events.example.edu/event/nursing-fair",
    "location_name": "Student Center", "experience": "inperson", "free": True,
    "geo": {"latitude": None, "longitude": None, "city": None},
    "description_text": "Meet hospital recruiters.",
    "event_instances": [{"event_instance": {"start": "2026-12-16T10:00:00-05:00", "all_day": False}}]}}]}

TRIBE = {"events": [{
    "title": "Job Fair At Central Texas Food Bank", "url": "https://wfs.example.com/event/job-fair/",
    "start_date": "2026-12-16 10:00:00", "timezone": "America/Chicago", "all_day": False, "cost": "Free",
    "is_virtual": False, "description": "<p>15 employers</p>",
    "venue": {"venue": "Central Texas Food Bank", "address": "6500 Metropolis Dr", "city": "Austin"}}]}


class ParseTests(unittest.TestCase):
    def test_ics(self):
        rows = events_feeds.parse_ics(ICS, "Luma", home=(51.507, -0.128), local_tz="Europe/London", city="London")
        by = {r["title"]: r for r in rows}
        self.assertNotIn("Cancelled fair", by)
        meet = by["London Data Engineers Meetup"]
        self.assertEqual(meet["start"], "2026-12-16T18:30:00+00:00")
        self.assertEqual(meet["url"], "https://luma.com/abc123")
        self.assertEqual(meet["coords"], (51.5257, -0.0877))
        self.assertEqual(meet["city"], "London")
        self.assertIn("data pipelines", meet["text"])  # folded line joined
        clinic = by["Resume clinic (online)"]
        self.assertTrue(clinic["online"])
        self.assertEqual(clinic["url"], "https://example.org/e/2")  # the Zoom link is not the event page
        self.assertEqual(clinic["start"], "2026-12-17T17:00:00+00:00")  # noon New York shown in London time
        self.assertFalse(by["All-day thing"]["has_time"])

    def test_localist_pins_campus(self):
        r = events_feeds.parse_localist(LOCALIST, "Uni", local_tz="America/New_York", home=(42.34, -71.09))[0]
        self.assertEqual((r["coords"], r["price"], r["has_time"]), ((42.34, -71.09), 0.0, True))

    def test_tribe(self):
        r = events_feeds.parse_tribe(TRIBE, "WFS", home=(30.27, -97.74))[0]
        self.assertEqual(r["start"], "2026-12-16T10:00:00-06:00")
        self.assertEqual((r["city"], r["price"], r["online"]), ("Austin", 0.0, False))

    def test_feeds_for_radius_family_and_switch(self):
        feeds = [{"id": "a", "url": "u", "scope": "city", "lat": 30.27, "lon": -97.74, "families": ["*"]},
                 {"id": "b", "url": "u", "scope": "city", "lat": 51.5, "lon": -0.1, "families": ["*"]},
                 {"id": "c", "url": "u", "scope": "global", "families": ["tech"]},
                 {"id": "d", "url": "u", "scope": "city", "lat": 30.3, "lon": -97.7, "families": ["*"],
                  "switch": "luma_ics"}]
        with mock.patch.object(events_feeds, "load_feeds", return_value=feeds):
            ids = lambda **kw: [f["id"] for f in events_feeds.feeds_for(**kw)]  # noqa: E731
            self.assertEqual(ids(where=(30.27, -97.74), family="tech", remote=False), ["a", "c", "d"])
            self.assertEqual(ids(where=(30.27, -97.74), family="healthcare", remote=False,
                                 flags={"luma_ics": False}), ["a"])
            self.assertEqual(ids(where=None, family="tech", remote=True), ["c"])

    def test_robots_respected(self):
        events_feeds.clear_robots()
        robots = "User-agent: *\nDisallow: /private\n"
        self.assertTrue(events_feeds.robots_allowed("https://x.example/api/2/events", lambda u: robots))
        self.assertFalse(events_feeds.robots_allowed("https://x.example/private/feed.ics", lambda u: robots))
        events_feeds.clear_robots()

    def test_catalogue_entries_have_terms(self):
        import events_sources
        feeds = events_sources.load_catalogue().get("feeds") or []
        self.assertGreater(len(feeds), 50)
        for f in feeds:
            self.assertTrue(f.get("terms_url", "").startswith("https://"), f["id"])
            self.assertTrue(f.get("verdict", "").startswith("use"), f["id"])
            self.assertIn(f["kind"], ("ics", "localist", "tribe", "ieee"), f["id"])


class DefaultModeTests(unittest.TestCase):
    """JOB_ELF_EVENTS_GREY off (the default): no Eventbrite, Luma discover or AllEvents request is ever made."""

    def setUp(self):
        events_live.clear_cache()
        events_feeds.clear_robots()
        self.addCleanup(events_live.clear_cache)

    def test_only_open_feeds_are_fetched(self):
        calls = []
        ics = ICS.replace("20261216T183000Z", "20261216T183000Z")
        feed = {"id": "luma-city-london", "name": "Luma London", "kind": "ics", "source": "Luma", "scope": "city",
                "city": "London", "lat": 51.507, "lon": -0.128, "tz": "Europe/London", "families": ["*"],
                "url": "https://api.lu.ma/ics/get?entity=discover&id=discplace-x"}

        def get(url, accept="*/*"):
            calls.append(url)
            return "" if url.endswith("robots.txt") else ics

        env = {k: v for k, v in os.environ.items() if k != "JOB_ELF_EVENTS_GREY"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(events_feeds, "load_feeds", return_value=[feed]), \
                mock.patch.object(events_live, "_http_get", get):
            out = events_live.find_events("data engineer", "London",
                                          now=dt.datetime(2026, 12, 14, 12, tzinfo=dt.timezone.utc))
        self.assertFalse(any(h in u for u in calls for h in ("eventbrite", "allevents", "api.lu.ma/discover",
                                                            "api2.luma.com/discover")))
        self.assertEqual([e["title"] for e in out["events"]], ["London Data Engineers Meetup"])
        self.assertEqual(out["events"][0]["when"], "Wed 16 Dec, 6:30pm")
        self.assertEqual(out["sources_ok"], ["Luma"])
        self.assertEqual(out["empty_note"], "")

    def test_no_feed_for_place(self):
        env = {k: v for k, v in os.environ.items() if k != "JOB_ELF_EVENTS_GREY"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(events_feeds, "load_feeds", return_value=[]):
            out = events_live.find_events("plumber", "Inverness")
        self.assertEqual((out["events"], out["no_sources"]), ([], True))
        self.assertEqual(out["empty_note"], "No open event listings near Inverness this week yet")
        names = " ".join(link["name"] for link in out["search_links"])
        for site in ("Luma", "Meetup", "Eventbrite"):
            self.assertIn(site, names)


if __name__ == "__main__":
    unittest.main()
