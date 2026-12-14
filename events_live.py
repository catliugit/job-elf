"""Job Elf live events: up to 3 REAL upcoming events for a role + city (stdlib only, no keys).

Sources (public, no key, no sign-up; one small request per source per (city, topic), cached in memory):
- Luma discover API  : api.lu.ma/discover/get-paginated-events?latitude=..&longitude=..&query=..
                       (keyword search, nearest first; we keep events within ~50 km, or online ones)
- Eventbrite browse  : www.eventbrite.<tld>/d/<place>/<topic>/ -> <script type="application/ld+json"> ItemList
                       (the page's own schema.org Event data; robots.txt allows /d/)
Meetup is NOT fetched (its terms forbid scraping): extras.search_links keeps a Meetup search link instead.
confs.tech (tech conferences) stays in extras.find_conferences.

Nothing about the user is sent anywhere: only a city's coordinates and a topic word (e.g. "nursing").
Public API: find_events(role, city, start, end) -> list[event dict]; prefetch(role, city); topic_for(role).
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import html
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

USER_AGENT = "JobElf/1.0 (job search agent)"
FETCH_TIMEOUT_SECONDS = 8.0     # per request (hard rule: <= 8s); a slow page keeps filling the cache
TOTAL_BUDGET_SECONDS = 6.0      # whole find_events call
CACHE_TTL_SECONDS = 6 * 3600    # events change slowly
FAIL_TTL_SECONDS = 10 * 60      # don't retry a failing source for 10 minutes
EMPTY_TTL_SECONDS = 10 * 60     # an empty answer is re-asked after 10 minutes (a full one is kept for CACHE_TTL)
MAX_RESULTS = 3
NEAR_KM = 50.0
MIN_SCORE = 5               # one weak keyword in the title is not enough
LUMA_URL = "https://api.lu.ma/discover/get-paginated-events"

_CACHE: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}
_FAILED: dict[tuple, float] = {}
_BLOCKED: dict[str, float] = {}  # source -> when it last answered 429/403
BLOCKED_TTL_SECONDS = 60 * 60    # a rate-limited source is left alone for an hour (all cities and topics)
_INFLIGHT: dict[tuple, cf.Future] = {}
_LOCK = threading.Lock()
_POOL = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="events")

# ---------------------------------------------------------------- topics

# (role pattern, key, label, Eventbrite topic slug, Luma query, relevance pattern)
_CAREER_WORDS = (r"careers?|jobs? fairs?|career fairs?|careers fairs?|recruitment (?:events?|days?|fairs?|open days?)|"
                 r"hiring (?:events?|days?)|open days?|employability|graduate|job ?seekers?")
TOPICS: list[tuple[str, str, str, str, str, str]] = [
    (r"nurs|midwi|\bhca\b|healthcare assistant|health ?care|care assistant|carer|support worker|\bcare\b|"
     r"doctor|\bgp\b|pharmac|physio|paramedic|dental|dentist|clinical|nhs|radiograph|occupational therap|"
     r"phlebotom|hospital|medical",
     "healthcare", "healthcare & nursing", "nursing", "healthcare",
     r"nurs\w*|midwi\w*|health\s?care|health|clinical|nhs|hospitals?|patients?|medical|hospice|care homes?|"
     r"\bcare\b|carers?|wellbeing|pharmac\w*|dementia|gp"),
    (r"teach|\bta\b|tutor|lecturer|school|\bsen\b|\bsend\b|education|nursery|early years|headteacher|senco|"
     r"teaching assistant|learning support",
     "education", "education & teaching", "teaching", "education",
     r"teach\w*|education\w*|schools?|\bsend?\b|classroom|pupils?|\bite\b|tutor\w*|early years|lecturer|"
     r"learning|curriculum|edtech|safeguarding|qts"),
    (r"\bux\b|\bui\b|user research|product design|interaction design|service design",
     "ux", "UX & product design", "ux-design", "ux design",
     r"\bux\b|\bui\b|user research|usability|figma|accessibility|product design\w*|service design\w*|"
     r"interaction design|design (?:systems?|thinking|principles|leaders?|leadership|ops|critique|meetup)|designers?"),
    (r"design|illustrat|creative|graphic|motion|art director|animator|brand designer",
     "design", "design & creative", "graphic-design", "design",
     r"design\w*|creative\w*|illustrat\w*|figma|\bux\b|\bui\b|branding|typograph\w*|animation|portfolio|"
     r"art direction"),
    (r"data|analyst|analytics|\bbi\b|machine learning|\bml\b|scientist|statistic|\bsql\b",
     "data", "data & analytics", "data-analytics", "data analytics",
     r"data|analytics|analyst|\bsql\b|python|excel|power ?bi|tableau|machine learning|\bai\b|\bml\b|"
     r"statistic\w*|dashboards?|\bllms?\b"),
    (r"software|developer|engineer|devops|\bsre\b|frontend|front-end|backend|back-end|full ?stack|programmer|"
     r"\bit\b|cloud|cyber|security (?:engineer|analyst|architect)|\bqa\b|tester|web dev|mobile dev|\bios\b|android",
     "tech", "tech & software", "software-development", "software engineering",
     r"software|developers?|engineer\w*|coding|code|tech|\bai\b|hackathon|devops|cloud|python|javascript|"
     r"react|open source|programming|cyber|security|startups?|\bllms?\b|\bapi\b"),
    (r"chef|cook|waiter|waitress|barista|bartender|bar staff|hotel|hospitality|kitchen|catering|housekeep|"
     r"front of house|restaurant|porter|receptionist",
     "hospitality", "hospitality", "hospitality", "hospitality",
     r"hospitality|chefs?|culinary|catering|hotels?|restaurants?|barista|kitchen|food|front of house"),
    (r"retail|shop|store|customer assistant|sales assistant|cashier|merchandis|stock|warehouse|"
     r"customer service|delivery driver|driver",
     "retail", "retail & customer service", "careers-fair", "careers fair",
     r"retail|shop\w*|stores?|customer service|customer experience|merchandis\w*|supply chain|logistics"),
    (r"marketing|seo|content|social media|brand|growth|copywrit|\bpr\b|communications",
     "marketing", "marketing", "marketing", "marketing",
     r"marketing|marketers?|brand\w*|content|social media|seo|growth|digital|advertising|\bpr\b|comms"),
    (r"financ|accountan|accounting|audit|bookkeep|\btax\b|payroll|actuar|banking|investment|fp&a",
     "finance", "finance & accounting", "finance", "finance",
     r"financ\w*|accounting|accountants?|fintech|audit\w*|\btax\b|investment|banking|\bcfo\b|payroll"),
    (r"\bsales\b|business development|account (?:manager|executive)|\bbdr\b|\bsdr\b",
     "sales", "sales", "sales", "sales",
     r"\bsales\b|selling|business development|revenue|\bb2b\b|account management"),
    (r"\bhr\b|human resources|people partner|recruit|talent|\bl&d\b",
     "hr", "HR & people", "human-resources", "hr",
     r"\bhr\b|human resources|people (?:teams?|leaders?|ops)|recruit\w*|talent|employee|workplace"),
    (r"lawyer|solicitor|paralegal|legal|barrister|compliance",
     "legal", "legal", "law", "legal",
     r"\blaw\b|legal|solicitors?|paralegal|lawyers?|barristers?|compliance|legaltech"),
]
_DEFAULT = ("careers", "careers & networking", "careers-fair", "careers fair", r"networking|professionals?")
_CAREER_RE = re.compile(rf"\b(?:{_CAREER_WORDS})\b", re.I)
_EXCLUDE_RE = re.compile(r"\b(?:cancel+ed|postponed|sold out|for kids|kids'? class(?:es)?|toddlers?|"
                         r"baby class|speed dating|singles)\b", re.I)


def topic_for(role: str | None) -> dict[str, str]:
    """'Staff nurse' -> {'key': 'healthcare', 'label': ..., 'eventbrite': 'nursing', 'luma': 'healthcare', 'match': ...}."""
    low = str(role or "").lower()
    for pat, key, label, eb, luma, match in TOPICS:
        if re.search(pat, low):
            if key == "healthcare" and re.search(r"nurs|midwi", low):
                eb = "nursing"
            elif key == "healthcare":
                eb = "healthcare"
            return {"key": key, "label": label, "eventbrite": eb, "luma": luma, "match": match}
    key, label, eb, luma, match = _DEFAULT
    return {"key": key, "label": label, "eventbrite": eb, "luma": luma, "match": match}


# ---------------------------------------------------------------- places

# Approximate centres (lat, lon). UK towns come from places.UK_COORDS; these cover the world cities places.py knows.
WORLD_COORDS: dict[str, tuple[float, float]] = {
    "new york": (40.71, -74.01), "san francisco": (37.77, -122.42), "austin": (30.27, -97.74),
    "seattle": (47.61, -122.33), "chicago": (41.88, -87.63), "boston": (42.36, -71.06),
    "los angeles": (34.05, -118.24), "denver": (39.74, -104.99), "atlanta": (33.75, -84.39),
    "miami": (25.76, -80.19), "washington dc": (38.91, -77.04), "washington": (38.91, -77.04),
    "philadelphia": (39.95, -75.17), "san diego": (32.72, -117.16), "san jose": (37.34, -121.89),
    "dallas": (32.78, -96.80), "houston": (29.76, -95.37), "portland": (45.52, -122.68),
    "pittsburgh": (40.44, -79.99), "raleigh": (35.78, -78.64), "nashville": (36.16, -86.78),
    "salt lake city": (40.76, -111.89), "palo alto": (37.44, -122.14), "mountain view": (37.39, -122.08),
    "menlo park": (37.45, -122.18), "sunnyvale": (37.37, -122.04), "minneapolis": (44.98, -93.27),
    "detroit": (42.33, -83.05), "toronto": (43.65, -79.38), "vancouver": (49.28, -123.12),
    "montreal": (45.50, -73.57), "ottawa": (45.42, -75.70), "calgary": (51.05, -114.07), "waterloo": (43.46, -80.52),
    "berlin": (52.52, 13.40), "munich": (48.14, 11.58), "hamburg": (53.55, 9.99), "frankfurt": (50.11, 8.68),
    "cologne": (50.94, 6.96), "stuttgart": (48.78, 9.18), "dusseldorf": (51.23, 6.77), "nuremberg": (49.45, 11.08),
    "leipzig": (51.34, 12.37), "dresden": (51.05, 13.74), "hanover": (52.38, 9.73),
    "amsterdam": (52.37, 4.90), "rotterdam": (51.92, 4.48), "utrecht": (52.09, 5.12), "the hague": (52.08, 4.30),
    "eindhoven": (51.44, 5.47), "paris": (48.86, 2.35), "lyon": (45.76, 4.84), "marseille": (43.30, 5.37),
    "toulouse": (43.60, 1.44), "bordeaux": (44.84, -0.58), "lille": (50.63, 3.06), "nantes": (47.22, -1.55),
    "dublin": (53.35, -6.26), "cork": (51.90, -8.47), "galway": (53.27, -9.05), "limerick": (52.66, -8.63),
    "madrid": (40.42, -3.70), "barcelona": (41.39, 2.17), "valencia": (39.47, -0.38), "seville": (37.39, -5.98),
    "malaga": (36.72, -4.42), "lisbon": (38.72, -9.14), "porto": (41.15, -8.61), "milan": (45.46, 9.19),
    "rome": (41.90, 12.50), "turin": (45.07, 7.69), "warsaw": (52.23, 21.01), "krakow": (50.06, 19.94),
    "wroclaw": (51.11, 17.04), "gdansk": (54.35, 18.65), "zurich": (47.38, 8.54), "geneva": (46.20, 6.14),
    "basel": (47.56, 7.59), "lausanne": (46.52, 6.63), "vienna": (48.21, 16.37), "brussels": (50.85, 4.35),
    "antwerp": (51.22, 4.40), "stockholm": (59.33, 18.07), "gothenburg": (57.71, 11.97),
    "copenhagen": (55.68, 12.57), "oslo": (59.91, 10.75), "helsinki": (60.17, 24.94), "prague": (50.08, 14.44),
    "bangalore": (12.97, 77.59), "mumbai": (19.08, 72.88), "delhi": (28.61, 77.21), "hyderabad": (17.39, 78.49),
    "pune": (18.52, 73.86), "chennai": (13.08, 80.27), "gurgaon": (28.46, 77.03), "noida": (28.54, 77.39),
    "kolkata": (22.57, 88.36), "singapore": (1.35, 103.82), "tokyo": (35.68, 139.69), "osaka": (34.69, 135.50),
    "hong kong": (22.32, 114.17), "manila": (14.60, 120.98), "sydney": (-33.87, 151.21),
    "melbourne": (-37.81, 144.96), "brisbane": (-27.47, 153.03), "perth": (-31.95, 115.86),
    "adelaide": (-34.93, 138.60), "canberra": (-35.28, 149.13), "auckland": (-36.85, 174.76),
    "wellington": (-41.29, 174.78), "sao paulo": (-23.55, -46.63), "rio de janeiro": (-22.91, -43.17),
    "mexico city": (19.43, -99.13), "guadalajara": (20.66, -103.35), "monterrey": (25.69, -100.32),
    "buenos aires": (-34.60, -58.38), "bogota": (4.71, -74.07), "medellin": (6.24, -75.58),
    "cape town": (-33.92, 18.42), "johannesburg": (-26.20, 28.05), "lagos": (6.52, 3.38), "nairobi": (-1.29, 36.82),
    "cairo": (30.04, 31.24), "dubai": (25.20, 55.27), "abu dhabi": (24.45, 54.38), "riyadh": (24.71, 46.68),
    "tel aviv": (32.09, 34.78), "doha": (25.29, 51.53),
}
_US_STATE = {
    "new york": "ny", "san francisco": "ca", "austin": "tx", "seattle": "wa", "chicago": "il", "boston": "ma",
    "los angeles": "ca", "denver": "co", "atlanta": "ga", "miami": "fl", "washington dc": "dc", "washington": "dc",
    "philadelphia": "pa", "san diego": "ca", "san jose": "ca", "dallas": "tx", "houston": "tx", "portland": "or",
    "pittsburgh": "pa", "raleigh": "nc", "nashville": "tn", "salt lake city": "ut", "palo alto": "ca",
    "mountain view": "ca", "menlo park": "ca", "sunnyvale": "ca", "minneapolis": "mn", "detroit": "mi",
}


def _fold(s: str) -> str:
    try:
        import places
        return places.fold(s).strip(" .")
    except Exception:  # noqa: BLE001
        return re.sub(r"\s+", " ", str(s or "").lower()).strip(" .")


def _canon(city: str) -> str:
    try:
        import places
        return places.canonical_city(_fold(city))
    except Exception:  # noqa: BLE001
        return _fold(city)


def city_coords(city: str | None) -> tuple[float, float] | None:
    if not city:
        return None
    try:
        import places
        hit = places.coords(city)
        if hit:
            return tuple(hit)  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    c = _canon(city)
    return WORLD_COORDS.get(c) or WORLD_COORDS.get(_fold(city))


def _country(city: str) -> str | None:
    try:
        import places
        return places.country_of(city)
    except Exception:  # noqa: BLE001
        return None


def _slug(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def is_remote(city: str | None) -> bool:
    return not city or bool(re.search(r"\b(remote|online|anywhere|virtual)\b", str(city), re.I))


def eventbrite_url(city: str | None, topic_slug: str) -> str:
    """Eventbrite browse page for a city (or online) + topic."""
    if is_remote(city):
        return f"https://www.eventbrite.com/d/online/{topic_slug}/"
    name = re.sub(r"^the\s+", "", str(city).strip(), flags=re.I)
    c = _canon(name)
    country = _country(name) or ""
    if country == "united kingdom":
        return f"https://www.eventbrite.co.uk/d/united-kingdom--{_slug(c)}/{topic_slug}/"
    if country == "united states" or c in _US_STATE:
        state = _US_STATE.get(c)
        place = f"{state}--{_slug(c)}" if state else f"united-states--{_slug(c)}"
        return f"https://www.eventbrite.com/d/{place}/{topic_slug}/"
    place = f"{_slug(country)}--{_slug(c)}" if country else _slug(c)
    return f"https://www.eventbrite.com/d/{place}/{topic_slug}/"


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


# ---------------------------------------------------------------- fetching

def _http_get(url: str, accept: str = "*/*") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept,
                                               "Accept-Language": "en-GB,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
        return resp.read(3_000_000).decode("utf-8", errors="replace")


def _cached(key: tuple, fn: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Run fn at most once per key per TTL; failures are remembered for FAIL_TTL_SECONDS (raise)."""
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        # an empty page (blocked, rate-limited, a layout hiccup) is kept only briefly: never hours of 'no events'
        if hit and now - hit[0] < (CACHE_TTL_SECONDS if hit[1] else EMPTY_TTL_SECONDS):
            return hit[1]
        failed_at = _FAILED.get(key)
        if failed_at and now - failed_at < FAIL_TTL_SECONDS:
            raise RuntimeError(f"{key[0]} failed recently")
        blocked_at = _BLOCKED.get(key[0])
        if blocked_at and now - blocked_at < BLOCKED_TTL_SECONDS:
            raise RuntimeError(f"{key[0]} is rate-limiting us")
    try:
        rows = fn()
    except Exception as exc:
        with _LOCK:
            _FAILED[key] = time.time()
            if getattr(exc, "code", None) in (403, 429):
                _BLOCKED[key[0]] = time.time()  # the site asked us to slow down: pause the whole source, every URL
        raise
    with _LOCK:
        _CACHE[key] = (time.time(), rows)
        _FAILED.pop(key, None)
    return rows


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        _FAILED.clear()
        _BLOCKED.clear()
        _INFLIGHT.clear()


# ---------------------------------------------------------------- parsers (pure: tested offline with fixtures)

def _local_dt(iso: str, tz: str | None) -> dt.datetime | None:
    try:
        when = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    if tz and ZoneInfo is not None:
        try:
            when = when.astimezone(ZoneInfo(tz))
        except Exception:  # noqa: BLE001 - unknown tz name
            pass
    return when


MAX_PRICE = 20.0  # a ticket dearer than this (any currency) is a paid course or dinner, not a networking event


def _price_of(value: Any) -> float | None:
    """A ticket price from a feed value: 12, '12.50', {'cents': 2500}, {'amount': 25}; None when unknown."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
        return float(m.group(0)) if m else None
    if isinstance(value, dict):
        if value.get("cents") is not None:
            p = _price_of(value.get("cents"))
            return p / 100 if p is not None else None
        for k in ("amount", "price", "lowPrice", "value"):
            if value.get(k) is not None:
                return _price_of(value.get(k))
    return None


def _luma_price(entry: dict) -> float | None:
    info = entry.get("ticket_info") if isinstance(entry, dict) else None
    if not isinstance(info, dict):
        return None
    if info.get("is_free"):
        return 0.0
    return _price_of(info.get("price"))


def _eventbrite_price(item: dict) -> float | None:
    offers = item.get("offers")
    offers = offers if isinstance(offers, list) else [offers] if isinstance(offers, dict) else []
    prices = [p for p in (_price_of(o.get("lowPrice", o.get("price"))) for o in offers if isinstance(o, dict))
              if p is not None]
    return min(prices) if prices else None


def parse_luma(data: Any) -> list[dict[str, Any]]:
    """Luma discover JSON -> normalised events (all of them; filtering happens later)."""
    out: list[dict[str, Any]] = []
    entries = (data or {}).get("entries") if isinstance(data, dict) else None
    for entry in entries or []:
        ev = (entry or {}).get("event") if isinstance(entry, dict) else None
        if not isinstance(ev, dict) or not ev.get("name") or not ev.get("url") or not ev.get("start_at"):
            continue
        start = _local_dt(ev["start_at"], ev.get("timezone"))
        if start is None:
            continue
        geo = ev.get("geo_address_info") or {}
        online = ev.get("location_type") == "online"
        coord = ev.get("coordinate") or (geo.get("place_coordinate") if isinstance(geo, dict) else None) or {}
        lat, lon = coord.get("latitude"), coord.get("longitude")
        venue = ""
        if isinstance(geo, dict) and geo.get("mode", "shown") == "shown":
            venue = str(geo.get("address") or geo.get("short_address") or "")
        url = str(ev["url"])
        out.append({
            "title": html.unescape(str(ev["name"])).strip(),
            "start": start.isoformat(), "date": start.date().isoformat(), "has_time": True,
            "venue": "Online" if online else venue,
            "city": "Online" if online else str((geo or {}).get("city") or ""),
            "online": online,
            "coords": (float(lat), float(lon)) if lat is not None and lon is not None else None,
            "url": url if url.startswith("http") else f"https://luma.com/{url.lstrip('/')}",
            "source": "Luma", "text": "", "price": _luma_price(entry),
        })
    return out


_LDJSON_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)


def parse_eventbrite(page: str) -> list[dict[str, Any]]:
    """Eventbrite /d/ browse page -> events from its schema.org ItemList JSON-LD."""
    out: list[dict[str, Any]] = []
    for block in _LDJSON_RE.findall(page or ""):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        lists = data if isinstance(data, list) else [data]
        for lst in lists:
            if not isinstance(lst, dict):
                continue
            for li in lst.get("itemListElement") or []:
                item = li.get("item") if isinstance(li, dict) else None
                if not isinstance(item, dict) or item.get("@type") != "Event":
                    continue
                name, url, start = item.get("name"), item.get("url"), item.get("startDate")
                if not name or not url or not start:
                    continue
                s = str(start)
                try:
                    has_time = "T" in s
                    when = dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if has_time \
                        else dt.datetime.combine(dt.date.fromisoformat(s[:10]), dt.time())
                except ValueError:
                    continue
                loc = item.get("location") or {}
                if isinstance(loc, list):
                    loc = loc[0] if loc else {}
                addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                if not isinstance(addr, dict):
                    addr = {}
                geo = (loc.get("geo") or {}) if isinstance(loc, dict) else {}
                mode = str(item.get("eventAttendanceMode") or "")
                online = "Online" in mode or (isinstance(loc, dict) and loc.get("@type") == "VirtualLocation")
                try:
                    coords = (float(geo["latitude"]), float(geo["longitude"]))
                except (KeyError, TypeError, ValueError):
                    coords = None
                venue = html.unescape(str(loc.get("name") or "")).strip() if isinstance(loc, dict) else ""
                venue = re.sub(r"\s+", " ", venue)
                city = str(addr.get("addressLocality") or "").strip()
                if not online and (not city or city == "-") and (not venue or venue.lower() == "online"):
                    online = venue.lower() == "online"
                out.append({
                    "title": re.sub(r"\s+", " ", html.unescape(str(name))).strip(),
                    "start": when.isoformat(), "date": when.date().isoformat(), "has_time": has_time,
                    "venue": "Online" if online else venue,
                    "city": "Online" if online else ("" if city == "-" else city),
                    "online": online, "coords": coords,
                    "url": str(url).split("?")[0], "source": "Eventbrite",
                    "text": re.sub(r"\s+", " ", html.unescape(str(item.get("description") or "")))[:400],
                    "price": _eventbrite_price(item),
                })
    return out


# ---------------------------------------------------------------- source calls

def _luma(city: str | None, topic: dict[str, str]) -> list[dict[str, Any]]:
    where = city_coords(city) if not is_remote(city) else None
    if not is_remote(city) and where is None:
        return []  # unknown place: don't fall back to the server's own location
    key = ("luma", round(where[0], 2) if where else None, round(where[1], 2) if where else None, topic["luma"])

    def go() -> list[dict[str, Any]]:
        q: dict[str, Any] = {"pagination_limit": 50, "query": topic["luma"]}
        if where:
            q.update({"latitude": where[0], "longitude": where[1]})
        return parse_luma(json.loads(_http_get(f"{LUMA_URL}?{urllib.parse.urlencode(q)}", "application/json")))

    return _cached(key, go)


def _eventbrite(city: str | None, topic: dict[str, str]) -> list[dict[str, Any]]:
    url = eventbrite_url(city, topic["eventbrite"])
    return _cached(("eventbrite", url), lambda: parse_eventbrite(_http_get(url, "text/html")))


SOURCES: list[Callable[[str | None, dict[str, str]], list[dict[str, Any]]]] = [_luma, _eventbrite]


# ---------------------------------------------------------------- ranking

def _other_field(title: str, key: str) -> bool:
    """True when the title is clearly about a different field (its own topic words, not this topic's)."""
    for _pat, k, _label, _eb, _luma, match in TOPICS:
        if k != key and re.search(rf"\b(?:{match})", title, re.I):
            return True
    return False


def _score(ev: dict[str, Any], topic: dict[str, str], role: str) -> int:
    hay = f"{ev.get('title', '')} {ev.get('text', '')}"
    title = str(ev.get("title", ""))
    match_re = re.compile(rf"\b(?:{topic['match']})", re.I)
    in_title = {m.group(0).lower() for m in match_re.finditer(title)}
    hits_title = len(in_title)
    hits_desc = min(2, len({m.group(0).lower() for m in match_re.finditer(hay)} - in_title))
    career = bool(_CAREER_RE.search(title))
    if not hits_title and not career:
        return 0  # the title itself must be about the field (descriptions alone are too loose)
    if not hits_title and _other_field(title, topic["key"]):
        return 0  # a nurses' recruitment day is a careers event, but not for a software engineer
    score = 3 * hits_title + hits_desc + (4 if career else 0)
    if re.search(r"\b(?:networking|meet-?ups?|careers?|recruitment|conference|summit|open days?|workshops?|"
                 r"talks?|panel|hackathon|fair|webinar|seminar|study days?|forum|expo|festival|open evenings?|mixer|"
                 r"social|breakfast|roundtable)\b", title, re.I):
        score += 2
    for w in {w for w in re.findall(r"[a-z]{4,}", role.lower())} - {"senior", "junior", "assistant", "manager"}:
        if re.search(rf"\b{re.escape(w)}", title, re.I):
            score += 3
    return score


# Not networking or careers events: paid courses and bootcamps, sales webinars, college/campus open days (for
# would-be students), and pay-to-present 'International Conference on ...' events
_NOT_NETWORKING_RE = re.compile(
    r"\b(?:training|course|courses|bootcamp|boot camp|intensive|certification|certificate (?:course|program\w*)|"
    r"diploma|crash course|masterclass(?:es)?|learn (?:to|how)|become an?|(?:\d+|one|two|three|five)[- ]day|"
    r"program(?:me)? (?:for|in)|transform your|"
    r"(?:\d+(?:st|nd|rd|th)\s+)?(?:global|international|world|annual) conference on|"
    r"(?:campus|college|university|sixth form|school)\b[^|]{0,30}\bopen (?:day|evening)s?|"
    r"open (?:day|evening)s?\b[^|]{0,15}\b(?:campus|college|university|sixth form)|"
    r"education festival|prospective students?|undergraduate|postgraduate open|"
    # paid courses and sales webinars: 'SQL Power Skills: Master Queries...', 'Free Career Growth Webinar',
    # '... Workshop', 'Financial Modelling', '2nd Global Summit on ...'
    r"master (?:queries|excel|sql|python|power bi|tableau|data)\w*|power skills|workshop|"
    r"free career (?:growth|guidance|advice)|explore a career in|financial modell?ing|"
    r"(?:\d+(?:st|nd|rd|th)\s+)?(?:global|international|world) summit on|"
    # 'AI for Excel in a Week', '2027 - February - Data Analytics on Power BI', 'Break into Data Analytics'
    r"in\s+(?:a|one|two|\d+)\s+(?:week|weeks|days|weekend)|break\s+into|get\s+certified|"
    r"(?:19|20)\d\d\s*[-–:]\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s*[-–:])", re.I)
# Courses and CPD sold as events, for every field (teachers too): 'Intro to Adobe Illustrator (Online) Jan 12th - Mar
# 9th', 'Power BI: Intelligence to Insights' webinars, 'Teacher Development Workshop', accredited diplomas
_COURSE_RE = re.compile(
    r"\b(?:intro(?:duction)?\s+to|workshop|cpd|accredited|diploma|masterclass(?:es)?|bootcamp|"
    r"certification|certificate\s+(?:in|course)|level\s+[1-7]\s+(?:award|certificate|course)|course|"
    r"teacher\s+development|professional\s+development|online\s+learning|e-?learning)\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}(?:st|nd|rd|th)?\s*[-–]\s*"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}", re.I)
# Online events run for one country's job seekers (US federal fairs, US nursing boards, Canadian agencies): never shown
# to someone looking in the UK or Europe
_AMERICAS_ONLY_RE = re.compile(
    r"\b(?:usps|irs|veterans?|military\s+spouses?|board\s+of\s+nursing|post-?bon|nclex|usa|u\.s\.a?\.?|"
    r"united\s+states|america|american|canada|canadian|ontario|toronto|quebec|california|texas|florida|new\s+york|"
    r"nyc|chicago|san\s+francisco|\bsf\b|chamber\s+of\s+commerce|pst|pdt|est|edt|cst|cdt|pacific\s+time|"
    r"eastern\s+time|von\s+canada|"
    r"alabama|alaska|arizona|arkansas|colorado|connecticut|delaware|georgia\s+(?:state|usa)|hawaii|idaho|illinois|"
    r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|"
    r"montana|nebraska|nevada|new\s+hampshire|new\s+jersey|new\s+mexico|north\s+carolina|north\s+dakota|ohio|"
    r"oklahoma|oregon|pennsylvania|rhode\s+island|south\s+carolina|south\s+dakota|tennessee|utah|vermont|virginia|"
    r"washington\s+(?:state|dc|d\.c\.)|wisconsin|wyoming|atlanta|houston|dallas|seattle|boston|los\s+angeles|"
    r"philadelphia|phoenix|denver|detroit|miami|vancouver|montreal|calgary|alberta|british\s+columbia)\b", re.I)
# Eventbrite sites for other countries: an online event listed there is run for that country's job seekers
# (the plain .com site is the US one: UK and European organisers list on .co.uk, .de, .ie, .fr ...)
_FAR_EVENTBRITE_RE = re.compile(r"//(?:www\.)?eventbrite\.(?:ca|com\.au|co\.nz|com\.mx|com\.br|sg|hk|com)/", re.I)
_EUROPE_RE = re.compile(r"\b(?:uk|united\s+kingdom|england|scotland|wales|northern\s+ireland|ireland|europe|germany|"
                        r"france|spain|italy|netherlands|portugal|poland|belgium|austria|switzerland|sweden|norway|"
                        r"denmark|finland)\b", re.I)


def _far_online(ev: dict[str, Any], city: str | None) -> bool:
    """An online event that is really for the Americas, shown to a UK/Europe job seeker."""
    if not _EUROPE_RE.search(str(city or "")):
        return False
    if _AMERICAS_ONLY_RE.search(f"{ev.get('title') or ''} {ev.get('venue') or ''}"):
        return True
    if _FAR_EVENTBRITE_RE.search(str(ev.get("url") or "")) and not _EUROPE_RE.search(str(ev.get("title") or "")):
        return True
    try:
        when = dt.datetime.fromisoformat(str(ev.get("start")))
    except (TypeError, ValueError):
        return False
    off = when.utcoffset() if when.tzinfo else None
    return off is not None and off.total_seconds() <= -3 * 3600  # an organiser in an American time zone


# Words that make 'design' another trade: urban planning, interiors, gardens; 'integrated care' is health policy
_OFF_DESIGN_RE = re.compile(r"\b(?:urban|interior|landscape|garden|kitchen|architectur\w*|integrated care|"
                            r"bathroom|floral|nail|cake)\b", re.I)
# Recruitment events for people who aren't teachers yet: never for a qualified teacher (only trainees and changers)
_INTO_TEACHING_RE = re.compile(r"\bget into teaching\b|\bITE\b|initial teacher (?:training|education)|"
                               r"train(?:ing)? to (?:teach|be a teacher)", re.I)
_NEW_TO_TEACHING_RE = re.compile(r"trainee|student|graduate|career chang|unqualified|aspiring|teaching assistant", re.I)
_TEACHING_ROLE_RE = re.compile(r"teach|tutor|lectur|trainer|instructor|coach|educat", re.I)


def select_events(rows: list[dict[str, Any]], role: str, city: str | None, start: dt.date, end: dt.date,
                  now: dt.datetime | None = None, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
    """Pure: keep relevant, upcoming (never past), in-window, nearby (or online) events; best first."""
    topic = topic_for(role)
    now = now or dt.datetime.now(dt.timezone.utc)
    today = max(start, now.date() if now.tzinfo is None else now.astimezone().date())
    remote = is_remote(city)
    home = None if remote else city_coords(city)
    home_names = set() if remote else {_fold(city or ""), _canon(city or "")}
    scored: list[tuple[int, str, dict[str, Any]]] = []
    seen: set[str] = set()
    for ev in rows:
        title = str(ev.get("title") or "")
        if not title or _EXCLUDE_RE.search(title):
            continue
        if _NOT_NETWORKING_RE.search(title) and not _TEACHING_ROLE_RE.search(role or ""):
            continue  # a course or a student open day is not a place to meet people who hire
        if _COURSE_RE.search(title):
            continue  # a paid course, webinar or CPD session (Eventbrite browse pages carry no price to cap)
        price = ev.get("price")
        if isinstance(price, (int, float)) and price > MAX_PRICE:
            continue  # a £25 dinner or a $199 course: not a free or cheap place to meet people who hire
        if topic["key"] in ("design", "ux") and _OFF_DESIGN_RE.search(title) \
                and not _OFF_DESIGN_RE.search(role or ""):
            continue  # 'Urban Design Festive Social' is not for a graphic designer
        if _INTO_TEACHING_RE.search(title) and not (_NEW_TO_TEACHING_RE.search(role or "")
                                                     or not _TEACHING_ROLE_RE.search(role or "")):
            continue  # 'Get Into Teaching' is for people who aren't teachers yet
        try:
            when = dt.datetime.fromisoformat(str(ev["start"]))
        except (KeyError, ValueError):
            continue
        if when.date() < today or when.date() > end:
            continue
        if ev.get("has_time") and when.tzinfo is not None and when < now.astimezone(when.tzinfo):
            continue  # already started today
        if ev.get("online") and _far_online(ev, city if remote else _country(city or "") or city):
            continue
        if remote:
            if not ev.get("online"):
                continue
        elif not ev.get("online"):
            c = ev.get("coords")
            if home and c:
                if _km(home, tuple(c)) > NEAR_KM:
                    continue
            elif _fold(str(ev.get("city") or "")) not in home_names:
                continue
        norm = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:60]
        if norm in seen:
            continue
        s = _score(ev, topic, role or "")
        if s < MIN_SCORE:
            continue
        if ev.get("online") and not remote:
            s -= 2  # in-person events near the user first
        seen.add(norm)
        scored.append((s, str(ev["start"]), ev))
    scored.sort(key=lambda t: (-t[0], t[1]))
    picked = [dict(e) for _, _, e in scored[:limit]]
    picked.sort(key=lambda e: e["start"])
    for e in picked:
        e["when"] = format_when(e)
        e.pop("text", None)
        e.pop("coords", None)
    return picked


def format_when(ev: dict[str, Any]) -> str:
    try:
        when = dt.datetime.fromisoformat(str(ev["start"]))
    except (KeyError, ValueError):
        return str(ev.get("date") or "")
    day = f"{when.strftime('%a')} {when.day} {when.strftime('%b')}"
    if ev.get("has_time"):
        return f"{day}, {when.strftime('%H:%M')}"
    return day


# ---------------------------------------------------------------- public

def _jobs(role: str, city: str | None) -> list[tuple[str, cf.Future]]:
    """One future per source; a fetch already running for the same (source, city, topic) is shared."""
    topic = topic_for(role)
    futs = []
    for fn in SOURCES:
        key = (fn.__name__, _fold(city or "online"), topic["key"], topic["eventbrite"], topic["luma"])
        with _LOCK:
            fut = _INFLIGHT.get(key)
            if fut is None or fut.done():  # finished fetches live on in _CACHE / _FAILED
                fut = _POOL.submit(fn, city, topic)
                _INFLIGHT[key] = fut
        futs.append((fn.__name__.strip("_").title(), fut))
    return futs


def find_events(role: str | None, city: str | None, start: dt.date | None = None, end: dt.date | None = None, *,
                budget: float = TOTAL_BUDGET_SECONDS, now: dt.datetime | None = None,
                limit: int = MAX_RESULTS) -> dict[str, Any]:
    """-> {"events": [...up to `limit`], "sources_ok": [...], "sources_failed": [...], "topic": label}.

    Each event: title, start (ISO), when ('Tue 15 Dec, 18:30'), venue ('Online' when online), city, url, source.
    Fetches run in parallel and share one time budget; slow sources are skipped (they keep filling the cache)."""
    role = str(role or "")
    now = now or dt.datetime.now(dt.timezone.utc)
    start = start or now.date()
    end = end or (start + dt.timedelta(days=30))
    topic = topic_for(role)
    futs = _jobs(role, city)
    done, _ = cf.wait([f for _, f in futs], timeout=max(0.1, budget))
    rows: list[dict[str, Any]] = []
    ok, failed = [], []
    for name, fut in futs:
        if fut in done and fut.exception() is None:
            rows += fut.result() or []
            ok.append(name)
        else:
            failed.append(name)
    events = select_events(rows, role, city, start, end, now=now, limit=limit)
    return {"events": events, "sources_ok": ok, "sources_failed": failed, "topic": topic["label"]}


def prefetch(role: str | None, city: str | None) -> None:
    """Start the fetches in the background (no waiting) so a later find_events is instant."""
    try:
        _jobs(str(role or ""), city)
    except Exception:  # noqa: BLE001
        pass
