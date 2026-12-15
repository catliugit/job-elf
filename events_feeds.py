"""Job Elf event feeds: open, rule-friendly event feeds (iCal, Localist API, The Events Calendar REST, IEEE vTools API).

Every feed is listed in data/events_sources.json ("feeds") with its place, role families, terms URL and verdict.
Only feeds whose terms clearly allow reading are listed: official iCal subscriptions, documented keyless APIs,
and open data. robots.txt is checked at run time for every feed URL (cached 24h). This module parses only;
events_live.py fetches (cache 6h, shared thread pool = concurrency cap, per-source backoff).

Row shape (same as events_live): {title, start (ISO), date, has_time, venue, city, online, coords, url, source, text,
price, series}
"""
from __future__ import annotations

import datetime as dt
import html
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.robotparser
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

USER_AGENT = "JobElf/1.0 (job search agent)"
FEED_RADIUS_KM = 60.0       # feeds whose home is this close to the user are fetched (events are then kept within 40 km)
ROBOTS_TTL_SECONDS = 24 * 3600

_ONLINE_RE = re.compile(r"\b(?:online|virtual(?:ly)?|zoom|webinar|microsoft teams|google meet|livestream|"
                        r"live stream|remote)\b", re.I)


def _clean(s: Any) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _row(title: str, when: dt.datetime, has_time: bool, *, url: str, source: str, venue: str = "", city: str = "",
         online: bool = False, coords: tuple[float, float] | None = None, text: str = "",
         price: float | None = None, series: str = "") -> dict[str, Any]:
    return {"title": _clean(title)[:200], "start": when.isoformat(), "date": when.date().isoformat(),
            "has_time": has_time, "venue": "Online" if online else _clean(venue)[:120],
            "city": "Online" if online else _clean(city), "online": online, "coords": coords, "url": url,
            "source": source, "text": _clean(text)[:600], "price": price, "series": series}


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


def _coords(lat: Any, lon: Any) -> tuple[float, float] | None:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return (la, lo) if (la, lo) != (0.0, 0.0) and -90 <= la <= 90 and -180 <= lo <= 180 else None


def _tz(name: str | None):
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001
            return None
    return None


# ---------------------------------------------------------------- iCal (RFC 5545), stdlib only

def _ics_lines(body: str) -> list[str]:
    return re.sub(r"\r?\n[ \t]", "", body or "").splitlines()


def _ics_unescape(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _ics_dt(value: str, params: str, cal_tz: str | None) -> tuple[dt.datetime, bool] | None:
    v = value.strip()
    if "VALUE=DATE" in params.upper() and "DATE-TIME" not in params.upper() or re.fullmatch(r"\d{8}", v):
        try:
            return dt.datetime.strptime(v[:8], "%Y%m%d"), False
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{8}T\d{4,6})(Z?)", v)
    if not m:
        return None
    raw = m.group(1).ljust(15, "0")
    try:
        when = dt.datetime.strptime(raw, "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    if m.group(2) == "Z":
        when = when.replace(tzinfo=dt.timezone.utc)
    else:
        tzm = re.search(r"TZID=\"?([^;:\"]+)", params)
        tz = _tz(tzm.group(1)) if tzm else _tz(cal_tz)
        if tz is not None:
            when = when.replace(tzinfo=tz)
    return when, True


def parse_ics(body: str, source: str, *, home: tuple[float, float] | None = None, local_tz: str | None = None,
              city: str = "") -> list[dict[str, Any]]:
    """iCal feed -> rows. Times are shown in the feed's local zone (local_tz). An event with a street address or GEO
    is in person; one whose location/description says Zoom/online and has no address is online. A recurring event
    (RRULE) gives its first date only; date-only events have has_time False."""
    out: list[dict[str, Any]] = []
    lines = _ics_lines(body)
    cal_tz = None
    for ln in lines:
        if ln.startswith("X-WR-TIMEZONE:"):
            cal_tz = ln.split(":", 1)[1].strip()
            break
    show_tz = _tz(local_tz or cal_tz)
    ev: dict[str, tuple[str, str]] | None = None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            ev = {}
            continue
        if ln == "END:VEVENT" and ev is not None:
            out.extend(_ics_event(ev, source, home, cal_tz, show_tz, city))
            ev = None
            continue
        if ev is None or ":" not in ln:
            continue
        head, value = ln.split(":", 1)
        name, _, params = head.partition(";")
        name = name.upper()
        if name not in ev:
            ev[name] = (params, value)
    return out


_URL_RE = re.compile(r"https?://[^\s<>\"']+")


def _ics_event(ev: dict[str, tuple[str, str]], source: str, home, cal_tz, show_tz, city) -> list[dict[str, Any]]:
    if "SUMMARY" not in ev or "DTSTART" not in ev:
        return []
    status = ev.get("STATUS", ("", ""))[1].upper()
    if status == "CANCELLED":
        return []
    got = _ics_dt(ev["DTSTART"][1], ev["DTSTART"][0], cal_tz)
    if not got:
        return []
    when, has_time = got
    if has_time and when.tzinfo is not None and show_tz is not None:
        when = when.astimezone(show_tz)
    title = _ics_unescape(ev["SUMMARY"][1])
    desc = _ics_unescape(ev.get("DESCRIPTION", ("", ""))[1])
    loc = _ics_unescape(ev.get("LOCATION", ("", ""))[1]).strip()
    url = ev.get("URL", ("", ""))[1].strip()
    if not url.startswith("http"):
        cand = [u for u in _URL_RE.findall(f"{desc} {loc}") if not re.search(r"zoom\.us|teams\.microsoft|meet\.google", u)]
        url = cand[0].rstrip(".,)") if cand else ""
    if not url.startswith("http"):
        return []
    geo = ev.get("GEO", ("", ""))[1]
    coords = None
    if ";" in geo:
        coords = _coords(*geo.split(";", 1))
    loc_is_url = loc.startswith("http")
    address = "" if loc_is_url else loc
    online = coords is None and not address and bool(_ONLINE_RE.search(f"{loc} {desc[:300]}"))
    if coords is None and re.match(r"https://(?:luma\.com|lu\.ma)/event/", loc) and "Address:" not in desc:
        # Luma's feed puts the event page as LOCATION and writes 'Address: ...' for every in-person event (even a
        # hidden one: 'Check event page'); no address line = a Zoom / Meet / YouTube event (checked by hand, Dec 2026)
        online = True
    if not online and coords is None and address and _ONLINE_RE.fullmatch(address.strip().lower() or "x"):
        online = True
    venue = address.split(",")[0] if address else ""
    town = city if (coords is not None and home is not None and km(coords, home) < 40) else ""
    if not town and address:
        parts = [p.strip() for p in address.split(",") if p.strip()]
        town = parts[-2] if len(parts) >= 3 else (parts[-1] if parts else "")
        town = re.sub(r"\b[A-Z]{1,2}\d[\dA-Z]?\s*\d[A-Z]{2}\b|\b\d{5}(?:-\d{4})?\b|\b[A-Z]{2}\b$", "", town).strip()
    return [_row(title, when, has_time, url=url, source=source, venue=venue, city=town, online=online,
                 coords=coords, text=desc)]


# ---------------------------------------------------------------- Localist (documented public API: /api/2/events)

def parse_localist(data: Any, source: str, *, local_tz: str | None = None,
                   home: tuple[float, float] | None = None) -> list[dict[str, Any]]:
    """A Localist calendar belongs to one campus: an in-person event with no map pin is on that campus (home)."""
    out: list[dict[str, Any]] = []
    show_tz = _tz(local_tz)
    for wrap in (data or {}).get("events") or [] if isinstance(data, dict) else []:
        e = wrap.get("event") if isinstance(wrap, dict) else None
        if not isinstance(e, dict) or not e.get("title"):
            continue
        url = str(e.get("localist_url") or e.get("url") or "")
        if not url.startswith("http"):
            continue
        for inst_wrap in (e.get("event_instances") or [])[:1]:
            inst = inst_wrap.get("event_instance") if isinstance(inst_wrap, dict) else None
            if not isinstance(inst, dict) or not inst.get("start"):
                continue
            try:
                when = dt.datetime.fromisoformat(str(inst["start"]).replace("Z", "+00:00"))
            except ValueError:
                continue
            all_day = bool(inst.get("all_day"))
            if when.tzinfo is not None and show_tz is not None:
                when = when.astimezone(show_tz)
            geo = e.get("geo") if isinstance(e.get("geo"), dict) else {}
            exp = str(e.get("experience") or "").lower()
            online = exp == "virtual" or (not e.get("location_name") and not geo.get("latitude")
                                          and bool(_ONLINE_RE.search(str(e.get("room_number") or ""))))
            price = 0.0 if e.get("free") else None
            pin = _coords(geo.get("latitude"), geo.get("longitude")) or home
            out.append(_row(str(e["title"]), when, not all_day, url=url, source=source,
                            venue=str(e.get("location_name") or "Campus"), city=str(geo.get("city") or ""),
                            online=online, coords=None if online else pin,
                            text=str(e.get("description_text") or ""), price=price))
    return out


# ---------------------------------------------------------------- The Events Calendar (WordPress) REST API

def parse_tribe(data: Any, source: str, *, home: tuple[float, float] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in (data or {}).get("events") or [] if isinstance(data, dict) else []:
        if not isinstance(e, dict) or not e.get("title") or not str(e.get("url") or "").startswith("http"):
            continue
        try:
            when = dt.datetime.strptime(str(e.get("start_date")), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        tz = _tz(str(e.get("timezone") or ""))
        if tz is not None:
            when = when.replace(tzinfo=tz)
        venue = e.get("venue") if isinstance(e.get("venue"), dict) else {}
        name = str(venue.get("venue") or "")
        online = bool(e.get("is_virtual")) and not venue.get("address") or \
            (bool(_ONLINE_RE.search(name)) and not venue.get("address"))
        if not online and not venue:
            continue  # no place and not marked virtual: can't tell where it is
        cost = str(e.get("cost") or "")
        price = 0.0 if re.search(r"\bfree\b", cost, re.I) else None
        out.append(_row(str(e["title"]), when, not e.get("all_day"), url=str(e["url"]), source=source, venue=name,
                        city=str(venue.get("city") or ""), online=online,
                        coords=None if online else (_coords(venue.get("geo_lat"), venue.get("geo_lng"))
                                                    or (home if not venue.get("city") else None)),
                        text=str(e.get("description") or ""), price=price))
    return out


# ---------------------------------------------------------------- IEEE vTools Events API (public, documented)

def parse_ieee(data: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in (data or {}).get("data") or [] if isinstance(data, dict) else []:
        a = item.get("attributes") if isinstance(item, dict) else None
        if not isinstance(a, dict) or not a.get("title") or not a.get("start-time"):
            continue
        if str(a.get("cancelled")).lower() == "true":
            continue
        try:
            when = dt.datetime.fromisoformat(str(a["start-time"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        tzinfo = a.get("time-zone") if isinstance(a.get("time-zone"), dict) else {}
        tz = _tz(tzinfo.get("name"))
        if tz is not None:
            when = when.astimezone(tz)
        loc_type = str(a.get("location-type") or "").lower()
        online = loc_type == "virtual"
        url = str(a.get("link") or "")
        if not url.startswith("http"):
            continue
        cost = a.get("cost")
        out.append(_row(f"IEEE: {a['title']}" if "ieee" not in str(a["title"]).lower() else str(a["title"]), when,
                        True, url=url, source="IEEE", venue=str(a.get("building") or a.get("address1") or ""),
                        city=str(a.get("city") or ""), online=online,
                        coords=None if online else _coords(a.get("latitude"), a.get("longitude")),
                        text=f"{a.get('description') or ''} engineering {a.get('keywords') or ''}",
                        price=0.0 if cost in (False, "false", "False", None) else None))
    return out


# ---------------------------------------------------------------- catalogue + selection

_FEEDS_CACHE: tuple[float, list[dict[str, Any]]] | None = None


def load_feeds() -> list[dict[str, Any]]:
    """Enabled feeds from data/events_sources.json (re-read only when the file changes)."""
    global _FEEDS_CACHE
    try:
        import os
        import events_sources
        mtime = os.path.getmtime(events_sources.CATALOGUE_PATH)
        if _FEEDS_CACHE is not None and _FEEDS_CACHE[0] == mtime:
            return _FEEDS_CACHE[1]
        feeds = events_sources.load_catalogue().get("feeds") or []
    except Exception:  # noqa: BLE001
        return []
    out = [f for f in feeds if isinstance(f, dict) and f.get("url") and f.get("enabled", True)]
    _FEEDS_CACHE = (mtime, out)
    return out


def tz_near(where: tuple[float, float] | None, max_km: float = 800.0) -> str | None:
    """Time zone of the nearest catalogue feed with one (feeds carry their city's tz): times are shown in the user's
    local time, whatever zone the feed wrote them in."""
    if where is None:
        return None
    best = None
    for f in load_feeds():
        if f.get("tz") and f.get("lat") is not None:
            d = km(where, (float(f["lat"]), float(f["lon"])))
            if d <= max_km and (best is None or d < best[0]):
                best = (d, f["tz"])
    return best[1] if best else None


def feeds_for(where: tuple[float, float] | None, family: str, *, remote: bool, country: str = "",
              flags: dict[str, bool] | None = None) -> list[dict[str, Any]]:
    """Feeds worth fetching for a place + role family: global feeds, and feeds whose home is within FEED_RADIUS_KM."""
    flags = flags or {}
    out = []
    for f in load_feeds():
        grp = f.get("switch")
        if grp and not flags.get(grp, True):
            continue
        fams = f.get("families") or ["*"]
        if "*" not in fams and family not in fams:
            continue
        if f.get("countries") and country and country not in f["countries"]:
            continue
        if f.get("scope") == "global" or f.get("online_share"):
            # worldwide feeds, and city feeds full of online events (webinars, virtual workshops): for everyone we
            # can place (their in-person events are then dropped by distance, their online ones kept)
            if remote or where is not None:
                out.append(f)
        elif remote:
            continue  # city feeds are mostly in person: remote users get global (online-heavy) feeds only
        elif where is not None and f.get("lat") is not None:
            if km(where, (float(f["lat"]), float(f["lon"]))) <= FEED_RADIUS_KM:
                out.append(f)
    return out


def parse_feed(feed: dict[str, Any], body: str) -> list[dict[str, Any]]:
    kind = feed.get("kind")
    name = str(feed.get("name") or "Events")
    home = (float(feed["lat"]), float(feed["lon"])) if feed.get("lat") is not None else None
    tz = feed.get("tz")
    if kind == "ics":
        rows = parse_ics(body, feed.get("source") or name, home=home, local_tz=tz, city=feed.get("city") or "")
    elif kind == "localist":
        rows = parse_localist(json.loads(body), feed.get("source") or name, local_tz=tz, home=home)
    elif kind == "tribe":
        rows = parse_tribe(json.loads(body), feed.get("source") or name, home=home)
    elif kind == "ieee":
        rows = parse_ieee(json.loads(body))
    else:
        rows = []
    for r in rows:
        r["country"] = str(feed.get("country") or "")  # whose job fair it is (an online fair is still for one country)
    return rows


def feed_url(feed: dict[str, Any], today: dt.date) -> str:
    """The URL with its date window filled in ({start}, {end} = today, today+7)."""
    return str(feed["url"]).format(start=today.isoformat(), end=(today + dt.timedelta(days=7)).isoformat())


# ---------------------------------------------------------------- robots.txt (stdlib parser, cached per host)

_ROBOTS: dict[str, tuple[float, urllib.robotparser.RobotFileParser]] = {}
_ROBOTS_LOCK = threading.Lock()


def robots_allowed(url: str, fetch: Callable[[str], str]) -> bool:
    """True when robots.txt lets USER_AGENT read url (RFC 9309). A missing robots.txt (404/410, other 4xx) allows;
    401/403, a server error (5xx), a timeout or an unreachable host disallow. Either answer is kept for 24h."""
    p = urllib.parse.urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    now = time.time()
    with _ROBOTS_LOCK:
        hit = _ROBOTS.get(base)
    if hit and now - hit[0] < ROBOTS_TTL_SECONDS:
        return hit[1].can_fetch(USER_AGENT, url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        rp.parse(fetch(base + "/robots.txt").splitlines())
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", None)
        missing = isinstance(code, int) and 400 <= code < 500 and code not in (401, 403)
        rp.parse([] if missing else ["User-agent: *", "Disallow: /"])
    with _ROBOTS_LOCK:
        _ROBOTS[base] = (now, rp)
    return rp.can_fetch(USER_AGENT, url)


def clear_robots() -> None:
    with _ROBOTS_LOCK:
        _ROBOTS.clear()
