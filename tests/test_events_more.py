"""More event sources (events_sources.py) + relevance, labels, paging, tiered fetching and backoff in events_live.
Offline: every page is an inline sample payload shaped like the live one (checked Dec 2026)."""
import datetime as dt
import io
import json
import unittest
import urllib.error
from unittest import mock

import events_live
import events_sources

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)
TODAY = NOW.date()
END = TODAY + dt.timedelta(days=30)


def ev(title, start="2026-12-17T18:30:00", *, city="Manchester", online=False, source="Eventbrite", url=None,
       coords=(53.48, -2.24), has_time=True, price=None, series="", text=""):
    return {"title": title, "start": start, "date": start[:10], "has_time": has_time,
            "venue": "Online" if online else "The Venue", "city": "Online" if online else city, "online": online,
            "coords": None if online else coords, "url": url or f"https://x/{abs(hash(title))}", "source": source,
            "text": text, "price": price, "series": series}


# ---------------------------------------------------------------- sample payloads

AE_PAGE = "<html><script>var d = {\"results\":[" + ",".join(json.dumps(o) for o in [
    {"event_id": "1", "eventname": "Manchester Jobs Fair", "eventname_raw": "Manchester Jobs Fair",
     "start_time": "1797960600", "start_time_display": "Thu Dec 17 2026 at 10:30 am", "location": "Central Library",
     "venue": {"city": "Manchester", "latitude": "53.478", "longitude": "-2.244"},
     "event_url": "https://allevents.in/manchester/manchester-jobs-fair/1?ref=x", "organizer": {"org_id": "9"},
     "categories": ["business"], "tickets": {"min_ticket_price": 0}, "display_price_label": "Free",
     "short_description": "Meet <b>employers</b> hiring now"},
    {"event_id": "2", "eventname_raw": "Pub Crawl", "start_time_display": "Fri Dec 18 2026 at 08:00 pm",
     "location": "Bar", "venue": {"city": "Manchester"}, "event_url": "https://allevents.in/manchester/pub/2",
     "tickets": {"min_ticket_price": 12.5}, "display_price_label": "GBP 13"},
    {"event_id": "3", "eventname_raw": "No date", "event_url": "https://allevents.in/x/3"},
]) + "]};</script></html>"

DEV_PAGE = ('<script type="application/ld+json">{"@context":"http://schema.org","@type":"EducationEvent",'
            '"name":"DevFest London","eventAttendanceMode":"https://schema.org/OfflineEventAttendanceMode",'
            '"description":"Tech conference in London, United Kingdom","startDate":"2026-12-19T00:00:00.000+00:00",'
            '"url":"https://dev.events/conferences/devfest-london"}</script>'
            '<script type="application/ld+json">{"@type":"BreadcrumbList","itemListElement":'
            '[{"@type":"ListItem","item":"https://dev.events/"}]}</script>')

EB_SERVER = ('<script type="application/ld+json">' + json.dumps({"@type": "ItemList", "itemListElement": [
    {"@type": "ListItem", "item": {"@type": "Event", "name": "Manchester Careers Fair", "startDate": "2026-12-18",
                                   "url": "https://www.eventbrite.co.uk/e/manchester-careers-fair-tickets-1991045200793?aff=1",
                                   "location": {"@type": "Place", "name": "Conference Centre",
                                                "address": {"addressLocality": "Manchester"},
                                                "geo": {"latitude": "53.47", "longitude": "-2.23"}}}},
    {"@type": "ListItem", "item": {"@type": "Event", "name": "Nurses Social", "startDate": "2026-12-19",
                                   "url": "https://www.eventbrite.co.uk/e/nurses-social-tickets-2000000000001",
                                   "location": {"@type": "Place", "name": "Pub", "address": {"addressLocality": "Manchester"}}}},
]}) + '</script><script>window.__SERVER_DATA__ = {"search_data":{"events":{"results":['
             '{"_type":"event","name":"Manchester Careers Fair","start_date":"2026-12-18","start_time":"10:00",'
             '"series_id":"55","is_cancelled":false,"tags":[{"display_name":"Jobsfair"}],'
             '"summary":"Meet local employers","eventbrite_event_id":"1991045200793","id":"1991045200793"},'
             '{"_type":"event","name":"Nurses Social","start_date":"2026-12-19","start_time":"19:00",'
             '"is_cancelled":true,"eventbrite_event_id":"2000000000001","id":"2000000000001"}]}}};</script>')

GIT_PAGE = '''<ul>
<li class="event event--regular event--training-provider"> <div class="event__top-bar"> <div class="event__top-bar--left">
<div>Tuesday 15 December 2026</div> <div>17:00–18:00</div> </div> <div class="event__top-bar--right">
<div class="event__info__type">Training provider</div> </div> </div> <div class="event__info"> <div class="event__info__name">
<a href="/events/261215-barr-beacon">Barr Beacon SCITT Train to Teach Information Session</a> </div> </div>
<div class="event__bottom-bar"> <div class="event__bottom-bar--left"> <div class="event__bottom-bar--left__location"> Walsall </div>
<div class="event__bottom-bar--left__setting online"> Online </div> </div> </div> </li>
<li class="event event--regular"> <div class="event__top-bar"> <div class="event__top-bar--left">
<div>Saturday 9 January 2027</div> <div>10:00–13:00</div> </div></div> <div class="event__info"><div class="event__info__name">
<a href="/events/270109-leeds">Get Into Teaching event Leeds</a></div></div> <div class="event__bottom-bar">
<div class="event__bottom-bar--left"> <div class="event__bottom-bar--left__location"> Leeds </div> </div></div> </li>
</ul>'''

BCS_PAGE = '''<a href="/events-calendar/2026/december/hybrid-ai-assured/" class="postlistitem"> <div class="postlistitem-imgwrap"></div>
<div class="postlistitem-content"> <div class="postlistitem-title">Hybrid: Can AI Be Assured?</div>
<div class="postlistitem-date">Thursday 17 December, 6:30pm - 9:00pm</div> </div> </a>
<a href="/events-calendar/2026/december/bcs-manchester-branch-social/" class="postlistitem"> <div class="postlistitem-content">
<div class="postlistitem-title">BCS Manchester Branch: Tech Social</div>
<div class="postlistitem-date">Friday 18 December, 6pm - 8pm</div> </div> </a>'''

CIOB_PAGE = '''<article class="event-listing-card "> <div class="event-listing-card__wrapper "><div class="event-listing-card__body ">
<div class="event-listing-card__info"> <div class="event-listing-card__format ">NETWORKING</div>
<div class="event-listing-card__type"> IN PERSON </div> </div> <div class="event-listing-card__title"> <h3>
<a href="/events/ciob-manchester-hub-networking-1"> CIOB Manchester Hub Networking Breakfast </a> </h3> </div>
<div class="event-listing-card__date">7 January 2027</div> <div class="event-listing-card__time">08:30 AM - 10:00 AM GMT</div>
<div class="event-listing-card__location">Shed, Manchester</div> </div></div></article>'''

CIM_PAGE = '''<a title="CIM North West Christmas Social 2026" class="listing-card__link stretched-link" href="/events/cim-nw-social/">
<div class="listing-card__card-content"> <div class="listing-card__card-header"> <h3 class="listing-card__title">
CIM North West Christmas Social 2026 </h3> </div> <div class="listing-card__card-footer"> <div class="listing-card-footer-item">
<div class='listing-card-footer-item__text'> Co-op Live - Manchester </div> </div> <div class="listing-card-footer-item">
<div class='listing-card-footer-item__text'> 17 Dec 2026 </div> </div> </div> </div> </a>'''

RIBA_PAGE = '''<div class="listing-card__text"> <a class="listing-card__title title--small" href="/whats-on/dorset-winter-social/">
Dorset Winter Social </a> <div class="listing-card__tags">
<div class="listing-card__tag body-text--large">Poole</div>
<div class="listing-card__tag body-text--large">16 December 2026, 6.30pm to 9pm</div> </div> </div>'''


_UNBLOCK = []


def setUpModule():
    from _offline import block_network
    _UNBLOCK.append(block_network())  # fully offline: a real fetch fails at once instead of hanging


def tearDownModule():
    while _UNBLOCK:
        _UNBLOCK.pop()()


class ParserTests(unittest.TestCase):
    def test_allevents(self):
        rows = events_sources.parse_allevents(AE_PAGE)
        self.assertEqual([r["title"] for r in rows], ["Manchester Jobs Fair", "Pub Crawl"])  # no-date row skipped
        fair = rows[0]
        self.assertEqual(fair["start"], "2026-12-17T10:30:00")  # local time from the display string
        self.assertTrue(fair["has_time"])
        self.assertEqual(fair["url"], "https://allevents.in/manchester/manchester-jobs-fair/1")
        self.assertEqual((fair["city"], fair["price"], fair["series"]), ("Manchester", 0.0, "ae-org:9"))
        self.assertAlmostEqual(fair["coords"][0], 53.478)
        self.assertIn("employers", fair["text"])
        self.assertEqual(rows[1]["price"], 12.5)
        self.assertEqual(events_sources.parse_allevents(""), [])

    def test_jsonld_day_only_and_city_from_description(self):
        rows = events_sources.parse_jsonld_events(DEV_PAGE, "dev.events")
        self.assertEqual(len(rows), 1)  # the breadcrumb list is not an event
        self.assertEqual((rows[0]["city"], rows[0]["has_time"], rows[0]["start"]),
                         ("London", False, "2026-12-19T00:00:00"))
        self.assertEqual(events_sources.parse_jsonld_events("<script type=\"application/ld+json\">{bad", "x"), [])

    def test_eventbrite_gets_times_and_drops_cancelled(self):
        rows = events_live.parse_eventbrite(EB_SERVER)
        self.assertEqual([r["title"] for r in rows], ["Manchester Careers Fair"])  # 'Nurses Social' is cancelled
        self.assertEqual(rows[0]["start"], "2026-12-18T10:00:00")
        self.assertTrue(rows[0]["has_time"])
        self.assertEqual(rows[0]["series"], "eb-series:55")
        self.assertIn("Jobsfair", rows[0]["text"])

    def test_get_into_teaching(self):
        rows = events_sources.parse_get_into_teaching(GIT_PAGE)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["online"])
        self.assertEqual(rows[0]["start"], "2026-12-15T17:00:00")
        self.assertEqual((rows[1]["city"], rows[1]["online"]), ("Leeds", False))
        self.assertTrue(rows[1]["url"].startswith("https://getintoteaching.education.gov.uk/events/"))

    def test_bcs_year_from_link_and_hybrid_is_online(self):
        rows = events_sources.parse_bcs(BCS_PAGE, TODAY)
        self.assertEqual([r["start"] for r in rows], ["2026-12-17T18:30:00", "2026-12-18T18:00:00"])
        self.assertTrue(rows[0]["online"])
        self.assertFalse(rows[1]["online"])

    def test_ciob_cim_riba(self):
        c = events_sources.parse_ciob(CIOB_PAGE)[0]
        self.assertEqual((c["title"], c["start"], c["city"]),
                         ("CIOB Manchester Hub Networking Breakfast", "2027-01-07T08:30:00", "Manchester"))
        m = events_sources.parse_cim(CIM_PAGE)[0]
        self.assertEqual((m["venue"], m["city"], m["has_time"]), ("Co-op Live", "Manchester", False))
        r = events_sources.parse_riba(RIBA_PAGE, TODAY)[0]
        self.assertEqual((r["title"], r["city"], r["start"]), ("Dorset Winter Social", "Poole", "2026-12-16T18:30:00"))

    def test_catalogue(self):
        cat = events_sources.load_catalogue()
        names = {s["name"] for s in cat["sources"]}
        self.assertTrue({"Luma", "Eventbrite", "AllEvents", "dev.events", "BCS", "CIOB", "CIM", "RIBA"} <= names)
        self.assertTrue(any("Meetup" in s["name"] for s in cat["skipped"]))
        self.assertTrue(cat["blocked_series"])


class RelevanceTests(unittest.TestCase):
    def pick(self, rows, role, city="Manchester", **kw):
        return [e["title"] for e in events_live.select_events(rows, role, city, TODAY, END, now=NOW, limit=None, **kw)]

    def test_new_families(self):
        self.assertEqual(events_live.topic_for("electrician")["key"], "trades")
        self.assertEqual(events_live.topic_for("care assistant")["key"], "care")
        self.assertEqual(events_live.topic_for("office administrator")["key"], "admin")
        self.assertEqual(events_live.topic_for("software architect")["key"], "tech")
        self.assertEqual(events_live.topic_for("architect")["key"], "trades")

    def test_qa_mismatches_are_gone(self):
        rows = [ev("Actors & Film Networking Night"), ev("Health & Beauty Networking"),
                ev("Hair and Wellness Networking Social"), ev("Construction Christmas Networking"),
                ev("NHS Nurses Networking Evening")]
        self.assertEqual(self.pick(rows, "electrician"), ["Construction Christmas Networking"])
        self.assertEqual(self.pick(rows, "staff nurse"), ["NHS Nurses Networking Evening"])

    def test_generic_paid_series_dropped(self):
        rows = [ev(f"{f} and Business Networking | Elevating Your Potential - Manchester", f"2026-12-{d}T18:00:00")
                for d, f in [(15, "Finance"), (16, "Healthcare"), (17, "Tech"), (18, "Engineering")]]
        rows += [ev("Founders & Entrepreneurs Mixer"), ev("Unlock Your Potential: Career Mindset Night")]
        for role in ("accountant", "staff nurse", "software engineer", "electrician", "retail assistant"):
            self.assertEqual(self.pick(rows, role), [], role)

    def test_jobs_fair_is_for_everyone_but_not_another_fields_fair(self):
        rows = [ev("Manchester Jobs Fair"), ev("NHS Recruitment Open Day: Nurses")]
        self.assertEqual(self.pick(rows, "retail assistant"), ["Manchester Jobs Fair"])
        self.assertEqual(self.pick(rows, "security officer"), ["Manchester Jobs Fair"])
        self.assertIn("NHS Recruitment Open Day: Nurses", self.pick(rows, "staff nurse"))

    def test_one_slot_per_series(self):
        rows = [ev("Data Drinks Manchester", f"2026-12-{d}T18:00:00", series="eb-series:7") for d in (15, 16, 17)]
        rows += [ev("SQL Meetup Manchester", "2026-12-20T18:00:00")]
        self.assertEqual(sorted(self.pick(rows, "data analyst")), ["Data Drinks Manchester", "SQL Meetup Manchester"])

    def test_city_match_or_online_and_30_days(self):
        rows = [ev("Nurses Networking Leeds", city="Leeds", coords=(53.80, -1.55)),
                ev("Nurses Webinar", online=True),
                ev("Nurses Networking Far Future", "2027-02-20T18:00:00"),
                ev("CIOB Manchester Hub Breakfast", city="", coords=None, source="CIOB")]
        self.assertEqual(self.pick(rows, "nurse"), ["Nurses Webinar"])
        self.assertEqual(self.pick(rows, "electrician"), ["CIOB Manchester Hub Breakfast"])  # town named in title
        far = events_live.select_events(rows, "nurse", "Manchester", TODAY, TODAY + dt.timedelta(days=90), now=NOW,
                                        limit=None)
        self.assertNotIn("Nurses Networking Far Future", [e["title"] for e in far])  # never past 30 days

    def test_labels(self):
        rows = [ev("UX Night: Accessibility in Practice at Big Agency Ltd", "2026-12-17T18:30:00", price=0),
                ev("Design Systems Meetup", "2026-12-18T19:00:00", online=True, price=5.0),
                ev("Figma Social", "2026-12-19T00:00:00", has_time=False)]
        got = {e["title"]: e for e in events_live.select_events(rows, "ux designer", "Manchester", TODAY, END,
                                                                 now=NOW, limit=None)}
        a = got["UX Night: Accessibility in Practice at Big Agency Ltd"]
        self.assertEqual(a["when"], "Thu 17 Dec, 6:30pm")
        self.assertEqual(a["price_label"], "Free")
        self.assertEqual(a["where"], "The Venue, Manchester")
        self.assertEqual(a["button_label"], "Open: UX Night")
        b = got["Design Systems Meetup"]
        self.assertEqual((b["when"], b["where"], b["price_label"]), ("Fri 18 Dec, 7pm", "🌐 Online", "£5"))
        self.assertNotIn("Figma Social", got)  # no start time listed: never shown (every event shows a time)
        self.assertEqual(events_live.format_when_12h(rows[2]), "Sat 19 Dec")
        self.assertEqual(len({e["button_label"] for e in got.values()}), 2)  # distinct buttons
        self.assertTrue(all(len(e["button_label"]) <= 34 for e in got.values()))

    def test_exclude_pages_through_new_events(self):
        rows = [ev(f"Data Meetup {n}", f"2026-12-{15 + i}T18:00:00", url=f"https://x/{n}")
                for i, n in enumerate(["Alpha", "Bravo", "Charlie", "Delta", "Echo"])]
        first = events_live.select_events(rows, "data analyst", "Manchester", TODAY, END, now=NOW)
        second = events_live.select_events(rows, "data analyst", "Manchester", TODAY, END, now=NOW,
                                           exclude={e["url"] for e in first})
        self.assertEqual(len(first), 3)
        self.assertEqual(len(second), 2)
        self.assertFalse({e["url"] for e in first} & {e["url"] for e in second})


# ---------------------------------------------------------------- fetching: tiers, paging, backoff

def _resp(body):
    r = io.BytesIO(body.encode())
    r.__enter__ = lambda s=r: s
    r.__exit__ = lambda *a: False
    return r


class FakeWeb:
    def __init__(self, pages, fail=None):
        self.pages, self.fail, self.urls = pages, fail or {}, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        assert timeout is not None and timeout <= 6, timeout
        assert req.get_header("User-agent") == "JobElf/1.0 (job search agent)"
        for frag, code in self.fail.items():
            if frag in url:
                raise urllib.error.HTTPError(url, code, "x", {"Retry-After": "7200"} if code == 429 else {}, None)
        for frag, body in self.pages.items():
            if frag in url:
                return _resp(body)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def _luma(*names):
    return json.dumps({"entries": [{"event": {
        "name": n, "start_at": f"2026-12-{16 + i}T18:30:00.000Z", "timezone": "Europe/London", "url": f"l-{i}",
        "location_type": "offline", "coordinate": {"latitude": 53.48, "longitude": -2.24},
        "geo_address_info": {"city": "Manchester", "address": "Hall", "mode": "shown"}}} for i, n in enumerate(names)]})


class FetchTests(unittest.TestCase):
    """Legacy grey mode (JOB_ELF_EVENTS_GREY=on): Luma discover + Eventbrite first, extras when short."""

    def setUp(self):
        g = mock.patch.dict("os.environ", {"JOB_ELF_EVENTS_GREY": "on", "JOB_ELF_EVENTS_LUMA_ICS": "off"})
        g.start()
        self.addCleanup(g.stop)
        events_live.clear_cache()
        p = mock.patch.dict(events_live.HOST_GAP_SECONDS, {}, clear=True)  # no polite sleeps in tests
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(events_live.clear_cache)

    def test_extras_run_when_the_core_is_short(self):
        web = FakeWeb({"api.lu.ma": _luma(), "eventbrite": "<html></html>", "allevents.in/manchester/jobs": AE_PAGE})
        with mock.patch("urllib.request.urlopen", web):
            r = events_live.find_events("retail assistant", "Manchester", now=NOW)
        self.assertEqual([e["title"] for e in r["events"]], ["Manchester Jobs Fair"])
        self.assertEqual(r["events"][0]["source"], "AllEvents")
        self.assertIn("AllEvents", r["sources_ok"])
        self.assertEqual(r["sources_failed"], [])  # a niche 404 never reads as 'Eventbrite didn't answer'
        self.assertTrue(any("eventbrite.co.uk/d/united-kingdom--manchester/jobs-fair/" in u for u in web.urls))
        self.assertFalse(any("bcs.org" in u or "dev.events" in u for u in web.urls))  # not for retail

    def test_no_extras_when_the_core_is_enough_but_cached_extras_are_used(self):
        names = ("Software Meetup A", "Software Meetup B", "Software Meetup C", "Software Meetup D")
        web = FakeWeb({"api.lu.ma": _luma(*names), "eventbrite": "<html></html>"})
        with mock.patch("urllib.request.urlopen", web):
            r = events_live.find_events("software engineer", "Manchester", now=NOW)
        self.assertEqual(len(web.urls), 2)
        self.assertTrue(r["more"])
        # a warm extra (prefetched earlier) joins without a request
        key = ("bcs", "https://www.bcs.org/events-calendar/")
        events_live._CACHE[key] = (events_live.time.time(), events_sources.parse_bcs(BCS_PAGE, TODAY))
        with mock.patch("urllib.request.urlopen", web):
            r2 = events_live.find_events("software engineer", "Manchester", now=NOW, limit=10)
        self.assertIn("BCS", r2["sources_ok"])
        self.assertIn("BCS Manchester Branch: Tech Social", [e["title"] for e in r2["events"]])

    def test_more_events_never_repeats(self):
        names = ("Data Meetup A", "Data Meetup B", "Data Meetup C", "Data Meetup D", "Data Meetup E")
        web = FakeWeb({"api.lu.ma": _luma(*names), "eventbrite": "<html></html>"})
        with mock.patch("urllib.request.urlopen", web):
            first = events_live.find_events("data analyst", "Manchester", now=NOW)
            second = events_live.more_events("data analyst", "Manchester", first["events"], now=NOW)
        self.assertEqual(len(first["events"]), 3)
        self.assertEqual(sorted(e["title"] for e in second["events"]), ["Data Meetup D", "Data Meetup E"])
        self.assertFalse(second["more"])

    def test_429_backs_off_exponentially_and_honours_retry_after(self):
        web = FakeWeb({"api.lu.ma": _luma()}, fail={"eventbrite": 429})
        with mock.patch("urllib.request.urlopen", web):
            events_live.find_events("nurse", "Manchester", now=NOW)
        until = events_live._BLOCKED["eventbrite"]
        self.assertGreater(until - events_live.time.time(), 7000)  # Retry-After: 7200 beats the 15-min first pause
        events_live.clear_cache()
        with mock.patch("urllib.request.urlopen", FakeWeb({}, fail={"eventbrite": 403})):
            events_live.find_events("nurse", "Manchester", now=NOW)
            first = events_live._BLOCKED["eventbrite"] - events_live.time.time()
            events_live._BLOCKED["eventbrite"] = 0.0
            events_live._FAILED.clear()
            events_live.find_events("nurse", "Leeds", now=NOW)
            second = events_live._BLOCKED["eventbrite"] - events_live.time.time()
        self.assertAlmostEqual(first, events_live.BLOCKED_TTL_SECONDS, delta=5)
        self.assertAlmostEqual(second, 2 * events_live.BLOCKED_TTL_SECONDS, delta=5)

    def test_extra_plans_by_family_and_place(self):
        def names(role, city):
            return {p[0] for p in events_live.extra_plans(city, events_live.topic_for(role), role)}
        self.assertIn("Get Into Teaching", names("teaching assistant", "Leeds"))
        self.assertNotIn("Get Into Teaching", names("teaching assistant", "Glasgow"))  # England only
        self.assertNotIn("Get Into Teaching", names("teaching assistant", "Dublin"))
        self.assertIn("CIOB", names("electrician", "Bristol"))
        self.assertNotIn("RIBA", names("electrician", "Bristol"))
        self.assertIn("RIBA", names("architect", "Bristol"))
        self.assertIn("dev.events", names("software engineer", "Dublin"))
        self.assertNotIn("dev.events", names("chef", "Dublin"))
        urls = {p[1][1] for p in events_live.extra_plans("New York", events_live.topic_for("chef"), "chef")}
        self.assertIn("https://allevents.in/new-york/jobs", urls)

    def test_budget_and_timeouts(self):
        self.assertLessEqual(events_live.FETCH_TIMEOUT_SECONDS, 6)
        self.assertLess(events_live.TOTAL_BUDGET_SECONDS, 8)


if __name__ == "__main__":
    unittest.main()
