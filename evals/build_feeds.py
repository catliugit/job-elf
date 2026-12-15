"""Build + verify the event feed catalogue (data/events_sources.json "feeds") and record offline fixtures.

Run rarely and politely:  .venv/bin/python evals/build_feeds.py [--no-fetch]
Every candidate URL is checked against robots.txt, fetched once (6 at a time, User-Agent JobElf/1.0), parsed with
events_feeds.parse_feed, and kept only if it parses. The raw body is saved to evals/fixtures/<id>.gz so the eval
runs offline. Nothing about any user is sent.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import events_feeds  # noqa: E402

FIX = os.path.join(ROOT, "evals", "fixtures")
CAT = os.path.join(ROOT, "data", "events_sources.json")
UA = events_feeds.USER_AGENT

LUMA_TERMS = ("https://help.luma.com/p/ical-syncing", "Official iCal subscription Luma offers for every city page "
              "and calendar ('Subscribing to a City' / 'Subscribing to a Luma Calendar'). Read-only, no key.")
LOCALIST_TERMS = ("https://developer.localist.com/doc/api", "Documented Localist JSON API; read endpoints allow "
                  "anonymous access. Public campus calendar.")
TRIBE_TERMS = ("https://docs.theeventscalendar.com/apis/rest-api/", "Public read-only REST API of The Events "
               "Calendar plugin, switched on by the site owner. Public listing.")
IEEE_TERMS = ("https://events.vtools.ieee.org/api/doc", "IEEE vTools public Events API (documented, no key). "
              "robots.txt allows /RST; Crawl-delay 60 (we fetch once per 6h).")
TRUMBA_TERMS = ("https://www.washington.edu/calendar/", "UW public events calendar; Trumba publishes the iCal feed "
                "for subscription. robots.txt allows all.")

# Luma city discover places (ids read once from luma.com/discover) -> (name, tz, country)
LUMA_TZ = {
    "london": ("London", "Europe/London", "united kingdom"), "dublin": ("Dublin", "Europe/Dublin", "ireland"),
    "paris": ("Paris", "Europe/Paris", "france"), "amsterdam": ("Amsterdam", "Europe/Amsterdam", "netherlands"),
    "brussels": ("Brussels", "Europe/Brussels", "belgium"), "frankfurt": ("Frankfurt", "Europe/Berlin", "germany"),
    "hamburg": ("Hamburg", "Europe/Berlin", "germany"), "lausanne": ("Lausanne", "Europe/Zurich", "switzerland"),
    "geneva": ("Geneva", "Europe/Zurich", "switzerland"), "zurich": ("Zurich", "Europe/Zurich", "switzerland"),
    "munich": ("Munich", "Europe/Berlin", "germany"), "berlin": ("Berlin", "Europe/Berlin", "germany"),
    "copenhagen": ("Copenhagen", "Europe/Copenhagen", "denmark"), "milan": ("Milan", "Europe/Rome", "italy"),
    "prague": ("Prague", "Europe/Prague", "czechia"), "barcelona": ("Barcelona", "Europe/Madrid", "spain"),
    "oslo": ("Oslo", "Europe/Oslo", "norway"), "vienna": ("Vienna", "Europe/Vienna", "austria"),
    "madrid": ("Madrid", "Europe/Madrid", "spain"), "stockholm": ("Stockholm", "Europe/Stockholm", "sweden"),
    "rome": ("Rome", "Europe/Rome", "italy"), "warsaw": ("Warsaw", "Europe/Warsaw", "poland"),
    "budapest": ("Budapest", "Europe/Budapest", "hungary"), "lisbon": ("Lisbon", "Europe/Lisbon", "portugal"),
    "helsinki": ("Helsinki", "Europe/Helsinki", "finland"), "istanbul": ("Istanbul", "Europe/Istanbul", "turkey"),
    "tel-aviv": ("Tel Aviv", "Asia/Jerusalem", "israel"), "lagos": ("Lagos", "Africa/Lagos", "nigeria"),
    "montreal": ("Montreal", "America/Toronto", "canada"), "boston": ("Boston", "America/New_York", "united states"),
    "dubai": ("Dubai", "Asia/Dubai", "united arab emirates"), "nyc": ("New York", "America/New_York", "united states"),
    "philadelphia": ("Philadelphia", "America/New_York", "united states"),
    "toronto": ("Toronto", "America/Toronto", "canada"), "waterloo_ca": ("Waterloo", "America/Toronto", "canada"),
    "dc": ("Washington", "America/New_York", "united states"),
    "pittsburgh": ("Pittsburgh", "America/New_York", "united states"),
    "detroit": ("Detroit", "America/Detroit", "united states"), "raleigh": ("Raleigh", "America/New_York", "united states"),
    "chicago": ("Chicago", "America/Chicago", "united states"),
    "cincinnati": ("Cincinnati", "America/New_York", "united states"),
    "minneapolis": ("Minneapolis", "America/Chicago", "united states"),
    "new-delhi": ("New Delhi", "Asia/Kolkata", "india"), "atlanta": ("Atlanta", "America/New_York", "united states"),
    "edmonton": ("Edmonton", "America/Edmonton", "canada"), "nairobi": ("Nairobi", "Africa/Nairobi", "kenya"),
    "calgary": ("Calgary", "America/Edmonton", "canada"), "miami": ("Miami", "America/New_York", "united states"),
    "mumbai": ("Mumbai", "Asia/Kolkata", "india"), "denver": ("Denver", "America/Denver", "united states"),
    "vancouver": ("Vancouver", "America/Vancouver", "canada"), "dallas": ("Dallas", "America/Chicago", "united states"),
    "seattle": ("Seattle", "America/Los_Angeles", "united states"),
    "houston": ("Houston", "America/Chicago", "united states"),
    "salt-lake-city": ("Salt Lake City", "America/Denver", "united states"),
    "portland": ("Portland", "America/Los_Angeles", "united states"),
    "austin": ("Austin", "America/Chicago", "united states"), "bengaluru": ("Bengaluru", "Asia/Kolkata", "india"),
    "las-vegas": ("Las Vegas", "America/Los_Angeles", "united states"),
    "medellin": ("Medellin", "America/Bogota", "colombia"), "phoenix": ("Phoenix", "America/Phoenix", "united states"),
    "bogota": ("Bogota", "America/Bogota", "colombia"),
    "sacramento": ("Sacramento", "America/Los_Angeles", "united states"),
    "sf": ("San Francisco", "America/Los_Angeles", "united states"),
    "la": ("Los Angeles", "America/Los_Angeles", "united states"),
    "sd": ("San Diego", "America/Los_Angeles", "united states"), "seoul": ("Seoul", "Asia/Seoul", "south korea"),
    "mexico-city": ("Mexico City", "America/Mexico_City", "mexico"), "rio": ("Rio de Janeiro", "America/Sao_Paulo", "brazil"),
    "saopaulo": ("Sao Paulo", "America/Sao_Paulo", "brazil"), "osaka": ("Osaka", "Asia/Tokyo", "japan"),
    "bangkok": ("Bangkok", "Asia/Bangkok", "thailand"), "tokyo": ("Tokyo", "Asia/Tokyo", "japan"),
    "hongkong": ("Hong Kong", "Asia/Hong_Kong", "hong kong"), "capetown": ("Cape Town", "Africa/Johannesburg", "south africa"),
    "taipei": ("Taipei", "Asia/Taipei", "taiwan"), "ho-chi-minh-city": ("Ho Chi Minh City", "Asia/Ho_Chi_Minh", "vietnam"),
    "kuala-lumpur": ("Kuala Lumpur", "Asia/Kuala_Lumpur", "malaysia"), "manila": ("Manila", "Asia/Manila", "philippines"),
    "singapore": ("Singapore", "Asia/Singapore", "singapore"),
    "buenos-aires": ("Buenos Aires", "America/Argentina/Buenos_Aires", "argentina"),
    "honolulu": ("Honolulu", "Pacific/Honolulu", "united states"), "jakarta": ("Jakarta", "Asia/Jakarta", "indonesia"),
    "brisbane": ("Brisbane", "Australia/Brisbane", "australia"), "melbourne": ("Melbourne", "Australia/Melbourne", "australia"),
    "sydney": ("Sydney", "Australia/Sydney", "australia"), "auckland": ("Auckland", "Pacific/Auckland", "new zealand"),
}
LUMA_PLACES = [  # (slug, discover place id, lat, lon)
]

LOCALIST = [  # (id, name, host, city, lat, lon, tz)
    ("stanford", "Stanford University events", "events.stanford.edu", "Stanford", 37.4275, -122.1697, "America/Los_Angeles"),
    ("northeastern", "Northeastern University calendar", "calendar.northeastern.edu", "Boston", 42.3398, -71.0892, "America/New_York"),
    ("seattleu", "Seattle University events", "events.seattleu.edu", "Seattle", 47.6097, -122.3171, "America/Los_Angeles"),
    ("depaul", "DePaul University events", "events.depaul.edu", "Chicago", 41.9245, -87.6553, "America/Chicago"),
    ("sjsu", "San José State University events", "events.sjsu.edu", "San Jose", 37.3352, -121.8811, "America/Los_Angeles"),
    ("fiu", "Florida International University calendar", "calendar.fiu.edu", "Miami", 25.7562, -80.3755, "America/New_York"),
    ("oregonstate", "Oregon State University events", "events.oregonstate.edu", "Corvallis", 44.5638, -123.2794, "America/Los_Angeles"),
    ("howard", "Howard University events", "events.howard.edu", "Washington", 38.9227, -77.0194, "America/New_York"),
    ("purdue", "Purdue University events", "events.purdue.edu", "West Lafayette", 40.4237, -86.9212, "America/Indiana/Indianapolis"),
    ("unomaha", "University of Nebraska Omaha events", "events.unomaha.edu", "Omaha", 41.2587, -96.0105, "America/Chicago"),
    ("uta", "UT Arlington events", "events.uta.edu", "Arlington", 32.7299, -97.1140, "America/Chicago"),
    ("unt", "University of North Texas calendar", "calendar.unt.edu", "Denton", 33.2075, -97.1526, "America/Chicago"),
    ("gsu", "Georgia State University calendar", "calendar.gsu.edu", "Atlanta", 33.7530, -84.3853, "America/New_York"),
    ("ecu", "East Carolina University calendar", "calendar.ecu.edu", "Greenville", 35.6066, -77.3664, "America/New_York"),
    ("udel", "University of Delaware events", "events.udel.edu", "Newark", 39.6780, -75.7506, "America/New_York"),
    ("uri", "University of Rhode Island events", "events.uri.edu", "Kingston", 41.4807, -71.5258, "America/New_York"),
    ("bryant", "Bryant University events", "events.bryant.edu", "Smithfield", 41.9220, -71.5395, "America/New_York"),
]
TRIBE = [  # (id, name, base, city, lat, lon, tz, families)
    ("wfs-capital-area", "Workforce Solutions Capital Area (Austin)", "https://wfscapitalarea.com", "Austin", 30.2672, -97.7431, "America/Chicago", ["*"]),
    ("sbcounty-workforce", "San Bernardino County Workforce Development", "https://workforce.sbcounty.gov", "San Bernardino", 34.1083, -117.2898, "America/Los_Angeles", ["*"]),
    ("masshire-metro-north", "MassHire Metro North (Greater Boston)", "https://www.masshiremetronorth.org", "Cambridge", 42.3736, -71.1097, "America/New_York", ["*"]),
    ("worksystems-portland", "Worksystems (Portland workforce board)", "https://www.worksystems.org", "Portland", 45.5152, -122.6784, "America/Los_Angeles", ["*"]),
    ("austin-tech-council", "Austin Technology Council", "https://www.austintechnologycouncil.org", "Austin", 30.2672, -97.7431, "America/Chicago", ["tech", "data", "ux", "design", "sales", "marketing"]),
]
LUMA_CALENDARS = [  # DC community calendars that publish Luma's official calendar iCal (listed by dctech.events)
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-9cB78glcBH8tHvA",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-9zVlwIIMRLGVIWO",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-GzmqNpNKPBSmYdl",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-JKay5R7w9EMOAVl",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-Wg8JJjExSGrXXNA",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-kgY3yq1wD2o9XxI",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-mxkaa29dR0YNlaJ",
    "https://api.lu.ma/ics/get?entity=calendar&id=cal-tPiE7SLIv4FQ48E",
    "https://api.luma.com/ics/get?entity=calendar&id=cal-How3txFxfqa1UFY",
    "https://api2.luma.com/ics/get?entity=calendar&id=cal-W06JcTHge80LKy3",
    "https://api2.luma.com/ics/get?entity=calendar&id=cal-eCuIBRbS1atJOa6",
]

WORK_FAMS = ["tech", "data", "ux", "design", "marketing", "sales", "finance", "careers", "hr"]
TECH_FAMS = ["tech", "data", "ux", "design"]
# Luma community calendars (official calendar iCal). Global ones span many cities (each event has GEO, so events_live
# keeps only those within 25 miles); city ones sit in one place (home = median of their event GEO at build time).
LUMA_COMMUNITY = [  # (calendar id, name, scope, families)
    ("cal-LxSRAvoOnOWxF9M", "Lenny's Newsletter Meetups", "global", WORK_FAMS),
    ("cal-elrIS0CD88OnQv9", "Nucleate (biotech founders)", "global", ["tech", "data", "healthcare", "careers"]),
    ("cal-mc9ZW5C3TzHDv6L", "Latent.Space", "global", TECH_FAMS),
    ("cal-iOipAs7mv59Hbuz", "OpenClaw Meetups", "global", TECH_FAMS),
    ("cal-E74MDlDKBaeAwXK", "The AI Collective", "global", WORK_FAMS),
    ("cal-TOpA5LAFfuDeFpu", "Claude Community Events", "global", WORK_FAMS),
    ("cal-rKZGvZjZWgFjKWW", "n8n Community Events", "global", TECH_FAMS + ["marketing", "admin"]),
    ("cal-63UOFcweB97l2gc", "Codex Community Events", "global", TECH_FAMS),
    ("cal-npP5u5y4VjA3n4M", "Out in Climate", "global", WORK_FAMS + ["trades"]),
    ("cal-B9nVwNtKmO3qpiE", "Climate Draft Community", "global", WORK_FAMS + ["trades"]),
    ("cal-a4nsa8E4FL0FAOd", "The Climate Party", "global", WORK_FAMS + ["trades"]),
    ("cal-8nB8IN4xWZLHphA", "TechWalk", "global", WORK_FAMS),
    ("cal-qJCKF7ct5XX3pwB", "PostHog", "global", TECH_FAMS + ["marketing", "sales"]),
    ("cal-gmMOid1Rsqc3Hih", "ClickHouse Events", "global", TECH_FAMS),
    ("cal-QQGEIJl1K33N0zb", "SpaceXSI London", "city", TECH_FAMS),
    ("cal-t7iuRYDr9AsG6wZ", "Machenta (London)", "city", TECH_FAMS),
    ("cal-ObXRLmBUISp8LQh", "UK AI Agents Lab", "city", TECH_FAMS + ["careers"]),
    ("cal-4qsVhU5DksBOo2a", "The Marketing Turn", "city", ["marketing", "sales", "design"]),
    ("cal-W7qJ66WB9Uuf82c", "Humbird - hardware startups", "city", TECH_FAMS + ["trades"]),
    ("cal-inj4UfkKnAAR9X5", "Jumpstart", "city", WORK_FAMS),
    ("cal-mJXPpBb7tgosK3a", "Mason & Fifth", "city", ["design", "marketing", "sales", "careers"]),
    ("cal-BwhGlJaFM1pBN79", "London AI", "city", TECH_FAMS + ["careers"]),
    ("cal-zwOmjavlPOCH4mp", "Y Combinator", "city", TECH_FAMS + ["careers"]),
    ("cal-dWMNt952eh2WWAh", "Climate Cafe NYC", "city", WORK_FAMS + ["trades"]),
    ("cal-Lly65h9vnpM8dp4", "Soapbox Seattle", "city", WORK_FAMS),
]


def candidates() -> list[dict]:
    out = []
    places = json.load(open(os.path.join(os.path.dirname(__file__), "luma_places.json")))
    for p in places:
        name, tz, country = LUMA_TZ.get(p["slug"], (p["slug"], None, ""))
        out.append({"id": f"luma-city-{p['slug']}", "name": f"Luma: What's happening in {name}", "kind": "ics",
                    "source": "Luma", "switch": "luma_ics", "scope": "city", "city": name, "country": country,
                    "lat": p["lat"], "lon": p["lon"], "tz": tz, "families": ["*"],
                    "url": f"https://api.lu.ma/ics/get?entity=discover&id={p['id']}",
                    "terms_url": LUMA_TERMS[0], "terms": LUMA_TERMS[1], "verdict": "use (official iCal)"})
    for i, u in enumerate(LUMA_CALENDARS):
        out.append({"id": f"luma-cal-dc-{i + 1}", "name": "Luma community calendar (Washington DC tech)", "kind": "ics",
                    "source": "Luma", "switch": "luma_ics", "scope": "city", "city": "Washington",
                    "country": "united states", "lat": 38.9072, "lon": -77.0369, "tz": "America/New_York",
                    "families": ["tech", "data", "ux", "design", "marketing", "sales", "finance", "careers"],
                    "url": u, "terms_url": LUMA_TERMS[0], "terms": LUMA_TERMS[1], "verdict": "use (official iCal)"})
    for cid, name, scope, fams in LUMA_COMMUNITY:
        out.append({"id": f"luma-cal-{cid[4:].lower()}", "name": f"Luma: {name}", "kind": "ics", "source": "Luma",
                    "switch": "luma_ics", "scope": scope, "families": fams,
                    "url": f"https://api.lu.ma/ics/get?entity=calendar&id={cid}",
                    "terms_url": LUMA_TERMS[0], "terms": LUMA_TERMS[1], "verdict": "use (official iCal)"})
    here = os.path.dirname(__file__)
    seen_cals = {c for c, *_ in LUMA_COMMUNITY}
    found = json.load(open(os.path.join(here, "luma_family_cals.json"))) + \
        json.load(open(os.path.join(here, "luma_uk_cals.json")))  # found by research passes, Dec 2026
    for c in [c for c in found if c.get("cal_id")]:
        if c["cal_id"] in seen_cals:
            continue
        seen_cals.add(c["cal_id"])
        city_scope = c.get("scope") == "city" and c.get("lat") is not None
        out.append({"id": f"luma-cal-{c['cal_id'][4:].lower()}", "name": f"Luma: {c['name']}", "kind": "ics",
                    "source": "Luma", "switch": "luma_ics", "scope": "city" if city_scope else "global",
                    "city": c.get("city") or "", "country": c.get("country") or "",
                    **({"lat": c["lat"], "lon": c["lon"]} if city_scope else {}),
                    "families": c.get("families") or ["*"],
                    "url": f"https://api.lu.ma/ics/get?entity=calendar&id={c['cal_id']}",
                    "terms_url": LUMA_TERMS[0], "terms": LUMA_TERMS[1], "verdict": "use (official iCal)"})
    for c in json.load(open(os.path.join(here, "open_career_feeds.json"))):  # workforce boards, libraries, careers
        verdict = {"tribe": "use (public REST API)", "localist": "use (documented API)"}.get(c["kind"],
                                                                                         "use (public iCal)")
        terms = c.get("terms_url") or ""
        out.append({"id": f"career-{c['id']}", "name": c["name"], "kind": c["kind"],
                    "source": c["name"].split(" events")[0].split(" workshops")[0].split(" (")[0],
                    "scope": "city", "city": c["city"], "country": c["country"], "lat": c["lat"], "lon": c["lon"],
                    "tz": c["tz"], "families": c.get("families") or ["*"], "url": c["url"],
                    "terms_url": terms if terms.startswith("https://") else TRIBE_TERMS[0],
                    "terms": c.get("terms_note") or "", "verdict": verdict})
    for fid, name, host, city, lat, lon, tz in LOCALIST:
        out.append({"id": f"localist-{fid}", "name": name, "kind": "localist", "source": name.split(" events")[0]
                    .split(" calendar")[0], "scope": "city", "city": city, "country": "united states", "lat": lat,
                    "lon": lon, "tz": tz, "families": ["*"],
                    "url": f"https://{host}/api/2/events?days=7&pp=100", "terms_url": LOCALIST_TERMS[0],
                    "terms": LOCALIST_TERMS[1], "verdict": "use (documented API)"})
    for fid, name, base, city, lat, lon, tz, fams in TRIBE:
        out.append({"id": f"tribe-{fid}", "name": name, "kind": "tribe", "source": name.split(" (")[0],
                    "scope": "city", "city": city, "country": "united states", "lat": lat, "lon": lon, "tz": tz,
                    "families": fams,
                    "url": base + "/wp-json/tribe/events/v1/events?per_page=50&start_date={start}&end_date={end}",
                    "terms_url": TRIBE_TERMS[0], "terms": TRIBE_TERMS[1], "verdict": "use (public REST API)"})
    out.append({"id": "trumba-uw-seattle", "name": "University of Washington events (Seattle campus)", "kind": "ics",
                "source": "UW", "scope": "city", "city": "Seattle", "country": "united states", "lat": 47.6553,
                "lon": -122.3035, "tz": "America/Los_Angeles", "families": ["*"],
                "url": "https://www.trumba.com/calendars/sea_campus.ics", "terms_url": TRUMBA_TERMS[0],
                "terms": TRUMBA_TERMS[1], "verdict": "use (public iCal)"})
    out.append({"id": "ieee-vtools", "name": "IEEE vTools events (all sections, worldwide)", "kind": "ieee",
                "source": "IEEE", "scope": "global", "families": ["tech", "data", "trades"],
                "url": "https://events.vtools.ieee.org/RST/events/api/public/v5/events/list?span=now~now%2B8&limit=1000",
                "terms_url": IEEE_TERMS[0], "terms": IEEE_TERMS[1], "verdict": "use (documented API)"})
    return out


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(8_000_000).decode("utf-8", "replace")


def verify(feed: dict, today: dt.date) -> dict:
    url = events_feeds.feed_url(feed, today)
    try:
        if not events_feeds.robots_allowed(url, fetch):
            return {**feed, "_error": "robots.txt disallows"}
        body = fetch(url)
        rows = events_feeds.parse_feed(feed, body)
    except Exception as exc:  # noqa: BLE001
        return {**feed, "_error": f"{type(exc).__name__} {getattr(exc, 'code', '')}".strip()}
    with gzip.open(os.path.join(FIX, f"{feed['id']}.gz"), "wt", encoding="utf-8") as f:
        f.write(body)
    if feed.get("scope") == "city" and feed.get("lat") is None:  # home = median of the events' GEO
        pts = sorted(r["coords"] for r in rows if r.get("coords"))
        if not pts:
            return {**feed, "_error": "no located events"}
        lat, lon = pts[len(pts) // 2]
        feed = {**feed, "lat": round(lat, 4), "lon": round(lon, 4)}
        rows = events_feeds.parse_feed(feed, body)
    end = today + dt.timedelta(days=7)
    timed = [r for r in rows if r["has_time"] and today <= dt.date.fromisoformat(r["date"]) <= end]
    online = sum(1 for r in timed if r["online"])
    # a city feed with several online events a week is worth reading for every city (its online events only)
    # (not university calendars: their webinars are office hours and info sessions for their own students)
    share = feed.get("scope") == "city" and online >= 3 and feed["kind"] != "localist" and \
        not feed["id"].startswith("trumba-")
    return {**feed, "verified": today.isoformat(), "rows": len(rows), "next7_timed": len(timed),
            "next7_online": online, **({"online_share": True} if share else {})}


def main() -> None:
    today = dt.date.today()
    feeds = candidates()
    cat = json.load(open(CAT))
    kept: list[dict] = []
    if "--retry" in sys.argv:  # only the feeds that failed last time; keep the verified ones as they are
        kept = cat.get("feeds") or []
        have = {f["id"] for f in kept}
        feeds = [f for f in feeds if f["id"] not in have]
    with cf.ThreadPoolExecutor(6) as ex:
        done = list(ex.map(lambda f: verify(f, today), feeds))
    ok = kept + [d for d in done if "_error" not in d]
    bad = [{"name": d["name"], "url": d["url"], "why": d["_error"]} for d in done if "_error" in d]
    cat["feeds"] = ok
    cat["feeds_failed_verification"] = bad
    cat["feeds_verified_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with open(CAT, "w") as f:
        json.dump(cat, f, indent=1, ensure_ascii=False)
    # Get Into Teaching (GOV.UK, OGL) pages for the offline eval
    for i, u in enumerate(["https://getintoteaching.education.gov.uk/events",
                           "https://getintoteaching.education.gov.uk/events?page=2"]):
        try:
            if events_feeds.robots_allowed(u, fetch):
                with gzip.open(os.path.join(FIX, f"get-into-teaching-{i + 1}.gz"), "wt", encoding="utf-8") as f:
                    f.write(json.dumps({"url": u}) + "\n" + fetch(u))
        except Exception as exc:  # noqa: BLE001
            print("  Get Into Teaching fixture failed", exc)
    print(f"{len(ok)} feeds verified, {len(bad)} failed; next-7-day timed events: "
          f"{sum(d['next7_timed'] for d in ok)}")
    for b in bad:
        print("  FAILED", b["name"], b["why"])


if __name__ == "__main__":
    main()
