"""Offline tests for the open event feeds (events_feeds) and the default no-grey mode of events_live."""
import datetime as dt
import json
import os
import time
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


_UNBLOCK = []


def setUpModule():
    from _offline import block_network
    _UNBLOCK.append(block_network())  # fully offline: a real fetch fails at once instead of hanging


def tearDownModule():
    while _UNBLOCK:
        _UNBLOCK.pop()()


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

        def get(url, accept="*/*", **_kw):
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
        # the local meetup first, then the online resume clinic (a job-seeker workshop is for every role), shown in
        # London time with the online label
        self.assertEqual([e["title"] for e in out["events"]], ["London Data Engineers Meetup", "Resume clinic (online)"])
        self.assertEqual(out["events"][0]["when"], "Wed 16 Dec, 6:30pm")
        self.assertEqual((out["events"][1]["when"], out["events"][1]["where"]), ("Thu 17 Dec, 5pm", "🌐 Online"))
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


class HangingServerTests(unittest.TestCase):
    """A server that accepts and never answers, or trickles one byte at a time: every fetch still ends on time and
    the reply comes back within its budget."""

    @classmethod
    def setUpClass(cls):
        import socket
        import threading
        cls.socks = []

        def serve(handler):
            srv = socket.socket()
            srv.bind(("127.0.0.1", 0))
            srv.listen(16)
            cls.socks.append(srv)

            def loop():
                while True:
                    try:
                        conn, _ = srv.accept()
                    except OSError:
                        return
                    cls.socks.append(conn)
                    threading.Thread(target=handler, args=(conn,), daemon=True).start()
            threading.Thread(target=loop, daemon=True).start()
            return f"http://127.0.0.1:{srv.getsockname()[1]}"

        def silent(conn):
            pass  # accept, read nothing, send nothing

        def drip(conn):
            import time as t
            try:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/calendar\r\nContent-Length: 100000\r\n\r\n")
                for _ in range(1000):
                    conn.sendall(b"x")
                    t.sleep(0.2)
            except OSError:
                pass
        cls.silent_url = serve(silent)
        cls.drip_url = serve(drip)

    @classmethod
    def tearDownClass(cls):
        for s in cls.socks:
            try:
                s.close()
            except OSError:
                pass

    def setUp(self):
        events_live.clear_cache()
        events_feeds.clear_robots()
        self.addCleanup(events_live.clear_cache)
        self.addCleanup(events_feeds.clear_robots)

    def _timed(self, fn):
        t0 = time.monotonic()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            return time.monotonic() - t0, exc
        return time.monotonic() - t0, None

    def test_silent_server_times_out(self):
        took, exc = self._timed(lambda: events_live._http_get(self.silent_url + "/x.ics", timeout=1.0))
        self.assertIsNotNone(exc)
        self.assertLess(took, 2.0)

    def test_trickling_server_hits_the_hard_deadline(self):
        took, exc = self._timed(lambda: events_live._http_get(self.drip_url + "/x.ics", timeout=1.0))
        self.assertIsInstance(exc, TimeoutError)
        self.assertLess(took, 2.0)

    def test_reply_comes_back_within_budget(self):
        feeds = [{"id": f"hang-{i}", "name": "Hang", "kind": "ics", "source": "Hang", "scope": "city",
                  "city": "London", "lat": 51.507, "lon": -0.128, "tz": "Europe/London", "families": ["*"],
                  "url": (self.silent_url if i % 2 else self.drip_url) + f"/feed{i}.ics"} for i in range(12)]
        env = {k: v for k, v in os.environ.items() if k != "JOB_ELF_EVENTS_GREY"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(events_live, "FETCH_TIMEOUT_SECONDS", 1.0), \
                mock.patch.object(events_feeds, "load_feeds", return_value=feeds):
            t0 = time.monotonic()
            out = events_live.find_events("data analyst", "London", budget=1.5)
            took = time.monotonic() - t0
            self.assertLess(took, 2.5)
            self.assertEqual(out["events"], [])
            self.assertTrue(out["sources_failed"])
            import extras
            t0 = time.monotonic()
            r = extras.events_reply("", default_role="nurse", default_city="London", live=True)
            self.assertLess(time.monotonic() - t0, 8.0)  # find_events' 6s budget, plus formatting
            self.assertIn("Eventbrite", r["markdown"])  # the search links still come back
            time.sleep(2.5)  # let the shared pool's timed-out fetches (robots + feed, 1s each) finish before other tests


class RobotsAnswerTests(unittest.TestCase):
    """RFC 9309: robots.txt missing -> allow; 401/403, 5xx, timeout or unreachable -> disallow (kept 24h)."""

    def setUp(self):
        events_feeds.clear_robots()
        self.addCleanup(events_feeds.clear_robots)

    def _raise(self, exc):
        def fetch(url):
            raise exc
        return fetch

    def test_missing_robots_allows(self):
        import urllib.error
        for code in (404, 410):
            events_feeds.clear_robots()
            err = urllib.error.HTTPError("https://a.example/robots.txt", code, "x", {}, None)
            self.assertTrue(events_feeds.robots_allowed("https://a.example/f.ics", self._raise(err)), code)

    def test_server_errors_and_timeouts_disallow_for_a_day(self):
        import urllib.error
        cases = [urllib.error.HTTPError("https://b.example/robots.txt", c, "x", {}, None) for c in (401, 403, 500, 503)]
        cases += [TimeoutError("slow"), urllib.error.URLError("unreachable")]
        for exc in cases:
            events_feeds.clear_robots()
            self.assertFalse(events_feeds.robots_allowed("https://b.example/f.ics", self._raise(exc)), exc)
            # kept: the next check within 24h asks nothing
            calls = []
            self.assertFalse(events_feeds.robots_allowed("https://b.example/g.ics", lambda u: calls.append(u) or ""))
            self.assertEqual(calls, [])

    def test_robots_rechecked_after_a_day(self):
        events_feeds.robots_allowed("https://c.example/f.ics", self._raise(TimeoutError("slow")))
        later = time.time() + events_feeds.ROBOTS_TTL_SECONDS + 1
        with mock.patch.object(events_feeds.time, "time", return_value=later):
            self.assertTrue(events_feeds.robots_allowed("https://c.example/f.ics", lambda u: ""))


class RedirectRobotsTests(unittest.TestCase):
    """A feed that redirects to another host is followed only when that host's robots.txt allows it."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if self.path == "/robots.txt":
                    body = b"User-agent: *\nDisallow: /private\n"
                    self.send_response(200)
                elif self.path == "/feed.ics":
                    self.send_response(302)
                    self.send_header("Location", "/private/feed.ics")
                    body = b""
                elif self.path == "/open.ics":
                    self.send_response(302)
                    self.send_header("Location", "/public/feed.ics")
                    body = b""
                else:
                    body = ICS.encode()
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        events_feeds.clear_robots()
        self.addCleanup(events_feeds.clear_robots)
        self.feed = {"id": "r", "name": "R", "kind": "ics", "source": "R", "lat": 51.5, "lon": -0.1,
                     "tz": "Europe/London", "city": "London"}

    def test_redirect_into_disallowed_path_is_refused(self):
        with self.assertRaises(PermissionError):
            events_live._feed_fetch(self.feed, self.base + "/feed.ics")

    def test_allowed_redirect_is_followed(self):
        rows = events_live._feed_fetch(self.feed, self.base + "/open.ics")
        self.assertIn("London Data Engineers Meetup", [r["title"] for r in rows])


class CacheEvictionTests(unittest.TestCase):
    def setUp(self):
        events_live.clear_cache()
        self.addCleanup(events_live.clear_cache)

    def test_lru_cap(self):
        with mock.patch.object(events_live, "MAX_CACHE_ENTRIES", 5):
            for i in range(8):
                events_live._cached(("src", i), lambda i=i: [{"n": i}])
                if i == 3:
                    events_live._fresh(("src", 0))  # recently used: survives
            keys = list(events_live._CACHE)
        self.assertEqual(len(keys), 5)
        self.assertIn(("src", 0), keys)
        self.assertNotIn(("src", 1), keys)  # least recently used went first

    def test_expired_entries_and_finished_fetches_go(self):
        old = time.time() - events_live.CACHE_TTL_SECONDS - 5
        events_live._CACHE[("old", 1)] = (old, [{"n": 1}])
        events_live._CACHE[("empty", 1)] = (time.time() - events_live.EMPTY_TTL_SECONDS - 5, [])
        events_live._FAILED[("bad", 1)] = time.time() - events_live.FAIL_TTL_SECONDS - 5
        events_live._BLOCKED["paused"] = time.time() - 1
        done = events_live.cf.Future()
        done.set_result([])
        events_live._INFLIGHT[("done", 1)] = done
        events_live._cached(("new", 1), lambda: [{"n": 2}])
        self.assertEqual(list(events_live._CACHE), [("new", 1)])
        self.assertEqual(events_live._FAILED, {})
        self.assertEqual(events_live._BLOCKED, {})
        self.assertNotIn(("done", 1), events_live._INFLIGHT)

    def test_inflight_capped(self):
        with mock.patch.object(events_live, "MAX_CACHE_ENTRIES", 3):
            pending = []
            for i in range(6):
                f = events_live.cf.Future()  # never finishes
                pending.append(f)
                with events_live._LOCK:
                    events_live._INFLIGHT[("p", i)] = f
                    events_live._prune()
            self.assertEqual(list(events_live._INFLIGHT), [("p", 3), ("p", 4), ("p", 5)])


class OnlineMixTests(unittest.TestCase):
    """Online events: after local ones, at most 3 when there are local ones, 7am-10pm local time, the user's own
    time zone, a public job centre's generic class only in its own country, a city chapter's online meetup only there."""
    NOW = dt.datetime(2026, 12, 14, 9, tzinfo=dt.timezone.utc)

    def _row(self, title, hour_utc, online=True, country="", day=16, coords=None):
        when = dt.datetime(2026, 12, day, hour_utc, 0, tzinfo=dt.timezone.utc)
        return {"title": title, "start": when.isoformat(), "date": when.date().isoformat(), "has_time": True,
                "venue": "" if online else "Hub", "city": "" if online else "London", "online": online,
                "coords": coords, "url": "https://e.example/" + title.replace(" ", "-"), "source": "S",
                "text": "", "price": 0.0, "series": "", "country": country}

    def pick(self, rows, role="data analyst", city="London"):
        start = self.NOW.date()
        return events_live.select_events(rows, role, city, start, start + dt.timedelta(days=7), now=self.NOW,
                                         limit=None)

    def test_locals_first_then_at_most_three_online(self):
        rows = [self._row(t, 18, online=False, coords=(51.51, -0.12)) for t in ("Data Meetup", "SQL Networking")]
        rows += [self._row(t, 12 + i, day=15 + i) for i, t in enumerate(
            ["Data Analytics Webinar", "Python for Analysts Talk", "Dashboards Panel", "Machine Learning Q&A",
             "Statistics Seminar"])]
        got = self.pick(rows)
        online = [e for e in got if e["online"]]
        self.assertEqual(len(online), 3)
        self.assertTrue(all(e["where"] == "🌐 Online" for e in online))

    def test_online_needs_daytime_in_the_users_zone(self):
        rows = [self._row("Online Data Talk late", 23), self._row("Online Data Talk noon", 12)]
        self.assertEqual([e["title"] for e in self.pick(rows)], ["Online Data Talk noon"])
        # 11pm UTC is 3pm in Seattle: fine there
        self.assertEqual(len(self.pick(rows, city="Seattle")), 1)
        self.assertEqual(self.pick(rows, city="Seattle")[0]["when"], "Wed 16 Dec, 3pm")

    def test_generic_job_centre_class_stays_in_its_country(self):
        rows = [self._row("Resume Writing", 15, country="united states")]
        self.assertEqual(self.pick(rows), [])  # London
        self.assertEqual(len(self.pick(rows, city="Austin")), 1)
        field = [self._row("Data Analytics Webinar", 15, country="united states")]
        self.assertEqual(len(self.pick(field)), 1)  # about the user's field: travels

    def test_city_chapter_online_meetup_stays_there(self):
        rows = [self._row("[Kanpur] Data community meetup (online)", 12)]
        self.assertEqual(self.pick(rows), [])

    def test_luma_online_detection(self):
        ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261216T120000Z\r\nSUMMARY:Data Webinar\r\n"
               "DESCRIPTION:Get up-to-date information at: https://luma.com/abc\\n\\nHosted by X\r\n"
               "LOCATION:https://luma.com/event/evt-1\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\n"
               "DTSTART:20261216T180000Z\r\nSUMMARY:Data Social\r\nDESCRIPTION:Get up-to-date information at: "
               "https://luma.com/def\\n\\nAddress:\\nCheck event page for more details.\r\n"
               "LOCATION:https://luma.com/event/evt-2\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        rows = {r["title"]: r for r in events_feeds.parse_ics(ics, "Luma")}
        self.assertTrue(rows["Data Webinar"]["online"])
        self.assertFalse(rows["Data Social"]["online"])  # hidden address: in person


if __name__ == "__main__":
    unittest.main()
