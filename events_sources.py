"""Job Elf extra event sources: pure parsers (no network) + the source catalogue (data/events_sources.json).

events_live.py fetches; this module only turns a fetched page into normalised event rows:
  {title, start (ISO), date, has_time, venue, city, online, coords, url, source, text, price, series}
Every source here needs no API key and no sign-up, and its robots.txt allows the listing page we read
(checked by hand, Dec 2026; see data/events_sources.json for each one's terms note).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
CATALOGUE_PATH = os.path.join(_HERE, "data", "events_sources.json")

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def load_catalogue() -> dict[str, Any]:
    """The source list + blocked generic series (empty dict when the file is missing or broken)."""
    try:
        with open(CATALOGUE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- small helpers

def _clean(s: Any) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _month(s: str) -> int | None:
    return _MONTHS.get(str(s or "")[:3].lower())


def _clock(s: str) -> tuple[int, int] | None:
    """'6:30pm' / '6.30pm' / '18:30' / '08:30 AM' / '6pm' -> (18, 30)."""
    m = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\.?m\.?\b", str(s or ""), re.I)
    if m:
        h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
        return (h + 12 if m.group(3).lower() == "p" else h, mi)
    m = re.search(r"\b([01]?\d|2[0-3])[:.](\d{2})\b", str(s or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _row(title: str, when: dt.datetime, has_time: bool, *, venue: str = "", city: str = "", online: bool = False,
         url: str, source: str, text: str = "", price: float | None = None, coords: tuple[float, float] | None = None,
         series: str = "") -> dict[str, Any]:
    return {
        "title": _clean(title), "start": when.isoformat(), "date": when.date().isoformat(), "has_time": has_time,
        "venue": "Online" if online else _clean(venue), "city": "Online" if online else _clean(city),
        "online": online, "coords": coords, "url": url, "source": source, "text": _clean(text)[:400],
        "price": price, "series": series,
    }


def _infer_year(day: int, month: int, today: dt.date) -> int:
    """A listing date without a year ('Monday 14 December'): this year, or next year once it has passed."""
    year = today.year
    try:
        if dt.date(year, month, day) < today - dt.timedelta(days=7):
            year += 1
    except ValueError:
        pass
    return year


# ---------------------------------------------------------------- AllEvents (allevents.in/<city>/<category>)

_AE_START = re.compile(r'\{"event_id"\s*:\s*"')


def parse_allevents(page: str) -> list[dict[str, Any]]:
    """AllEvents category page -> events from the page's own embedded event objects (local time from
    start_time_display, venue, coordinates, price label, organiser)."""
    out: list[dict[str, Any]] = []
    dec = json.JSONDecoder()
    seen: set[str] = set()
    page = page or ""
    for m in _AE_START.finditer(page):
        try:
            obj, _ = dec.raw_decode(page, m.start())
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        url = str(obj.get("event_url") or obj.get("share_url") or "")
        name = obj.get("eventname_raw") or obj.get("eventname")
        if not name or not url.startswith("http") or url in seen:
            continue
        disp = str(obj.get("start_time_display") or "")  # 'Wed Dec 23 2026 at 05:00 pm' (local time)
        dm = re.search(r"([A-Za-z]{3})\w*\s+(\d{1,2})\s+(\d{4})", disp)
        if not dm or not _month(dm.group(1)):
            continue
        clock = _clock(disp.split(" at ", 1)[1]) if " at " in disp else None
        try:
            when = dt.datetime(int(dm.group(3)), _month(dm.group(1)), int(dm.group(2)), *(clock or (0, 0)))
        except ValueError:
            continue
        seen.add(url)
        venue_obj = obj.get("venue") if isinstance(obj.get("venue"), dict) else {}
        loc = str(obj.get("location") or "")
        online = bool(re.search(r"\b(?:online|virtual|zoom|webinar)\b", loc, re.I))
        try:
            coords = (float(venue_obj["latitude"]), float(venue_obj["longitude"]))
        except (KeyError, TypeError, ValueError):
            coords = None
        tickets = obj.get("tickets") if isinstance(obj.get("tickets"), dict) else {}
        label = str(obj.get("display_price_label") or "")
        price: float | None = None
        if label.lower() == "free":
            price = 0.0
        elif tickets.get("min_ticket_price") not in (None, ""):
            try:
                price = float(tickets["min_ticket_price"])
            except (TypeError, ValueError):
                price = None
            if price == 0.0 and label.lower() != "free":
                price = None  # 0 with no 'Free' label means 'unknown' on AllEvents
        org = obj.get("organizer") if isinstance(obj.get("organizer"), dict) else {}
        cats = " ".join(str(c) for c in (obj.get("categories") or []) if isinstance(c, str))
        out.append(_row(str(name), when, clock is not None, venue=loc, city=str(venue_obj.get("city") or ""),
                        online=online, url=url.split("?")[0], source="AllEvents",
                        text=f"{obj.get('short_description') or ''} {cats}", price=price, coords=coords,
                        series=f"ae-org:{org.get('org_id')}" if org.get("org_id") else ""))
    return out


# ---------------------------------------------------------------- schema.org JSON-LD (dev.events and others)

_LDJSON_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)
_EVENT_TYPES = re.compile(r"^(?:\w+Event|Event)$")


def _ld_items(data: Any):
    if isinstance(data, list):
        for d in data:
            yield from _ld_items(d)
    elif isinstance(data, dict):
        if isinstance(data.get("@graph"), list):
            yield from _ld_items(data["@graph"])
        if isinstance(data.get("itemListElement"), list):
            for li in data["itemListElement"]:
                yield from _ld_items(li.get("item") if isinstance(li, dict) and "item" in li else li)
        if _EVENT_TYPES.match(str(data.get("@type") or "")):
            yield data


def parse_jsonld_events(page: str, source: str) -> list[dict[str, Any]]:
    """Any page's schema.org Event / EducationEvent / BusinessEvent JSON-LD -> rows. A start at 00:00 with no
    offset-specific time is treated as 'day only'. 'Tech conference in London, United Kingdom' gives the city."""
    out: list[dict[str, Any]] = []
    for block in _LDJSON_RE.findall(page or ""):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in _ld_items(data):
            name, url, start = item.get("name"), item.get("url"), item.get("startDate")
            if not name or not url or not start:
                continue
            s = str(start)
            try:
                when = dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s \
                    else dt.datetime.combine(dt.date.fromisoformat(s[:10]), dt.time())
            except ValueError:
                continue
            has_time = "T" in s and (when.hour, when.minute) != (0, 0)
            if not has_time:
                when = dt.datetime.combine(when.date(), dt.time())
            loc = item.get("location") or {}
            if isinstance(loc, list):
                loc = loc[0] if loc else {}
            loc = loc if isinstance(loc, dict) else {}
            addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
            mode = str(item.get("eventAttendanceMode") or "")
            online = "Online" in mode or loc.get("@type") == "VirtualLocation"
            desc = _clean(item.get("description"))
            city = str(addr.get("addressLocality") or "")
            if not city:
                m = re.search(r"\bin ([A-Z][\w .'-]+?),\s*[A-Z]", desc)
                city = m.group(1) if m else ""
            try:
                geo = loc.get("geo") or {}
                coords = (float(geo["latitude"]), float(geo["longitude"]))
            except (KeyError, TypeError, ValueError):
                coords = None
            out.append(_row(str(name), when, has_time, venue=str(loc.get("name") or ""), city=city, online=online,
                            url=str(url).split("?")[0], source=source, text=desc, coords=coords))
    return out


# ---------------------------------------------------------------- Eventbrite: times from the page's server data

_EB_OBJ_RE = re.compile(r'"eventbrite_event_id"\s*:\s*"(\d+)"')


def parse_eventbrite_extra(page: str) -> dict[str, dict[str, Any]]:
    """Eventbrite /d/ pages also embed the search results as JSON (start_time, series_id, is_cancelled, tags).
    -> {event id: {"time": 'HH:MM', "series": id, "cancelled": bool, "tags": 'a b c'}}. The JSON-LD list has the
    date only, so this is where the start time comes from."""
    out: dict[str, dict[str, Any]] = {}
    page = page or ""
    dec = json.JSONDecoder()
    for m in _EB_OBJ_RE.finditer(page):
        # walk back to the '{' that opens this event object
        depth, j = 0, m.start()
        while j > 0 and m.start() - j < 20000:
            c = page[j]
            if c == "}":
                depth += 1
            elif c == "{":
                if depth == 0:
                    break
                depth -= 1
            j -= 1
        try:
            obj, _ = dec.raw_decode(page, j)
        except ValueError:
            continue
        if not isinstance(obj, dict) or str(obj.get("eventbrite_event_id")) != m.group(1):
            continue
        tags = " ".join(str(t.get("display_name") or "") for t in (obj.get("tags") or []) if isinstance(t, dict))
        out[m.group(1)] = {"time": str(obj.get("start_time") or ""), "series": str(obj.get("series_id") or ""),
                           "cancelled": bool(obj.get("is_cancelled")), "tags": tags,
                           "summary": _clean(obj.get("summary"))[:300]}
    return out


def eventbrite_id(url: str) -> str:
    m = re.search(r"-(\d{6,})(?:[/?#]|$)", str(url or ""))
    return m.group(1) if m else ""


# ---------------------------------------------------------------- national listings (one page, all cities)

def parse_get_into_teaching(page: str) -> list[dict[str, Any]]:
    """getintoteaching.education.gov.uk/events: DfE teacher-training events (England; online or in person)."""
    out: list[dict[str, Any]] = []
    for card in re.findall(r'<li class="event[^"]*">(.*?)</li>', page or "", re.S):
        link = re.search(r'<a href="(/events/[^"]+)">(.*?)</a>', card, re.S)
        top = re.findall(r"<div>([^<]+)</div>", card)
        if not link or not top:
            continue
        dm = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", top[0])
        if not dm or not _month(dm.group(2)):
            continue
        clock = _clock(top[1]) if len(top) > 1 else None
        try:
            when = dt.datetime(int(dm.group(3)), _month(dm.group(2)), int(dm.group(1)), *(clock or (0, 0)))
        except ValueError:
            continue
        loc = re.search(r'__location">\s*(.*?)\s*</div>', card, re.S)
        online = bool(re.search(r'__setting online"', card))
        kind = re.search(r'event__info__type">\s*(.*?)\s*</div>', card, re.S)
        out.append(_row(link.group(2), when, clock is not None, venue="" if online else _clean(loc.group(1) if loc else ""),
                        city=_clean(loc.group(1)) if loc and not online else "", online=online,
                        url="https://getintoteaching.education.gov.uk" + link.group(1), source="Get Into Teaching",
                        text=f"teacher training teaching {_clean(kind.group(1)) if kind else ''}", price=0.0))
    return out


def parse_bcs(page: str, today: dt.date) -> list[dict[str, Any]]:
    """bcs.org/events-calendar: BCS (Chartered Institute for IT) talks, branch and specialist-group events.
    The year comes from the link (/events-calendar/2026/december/...). 'Hybrid:' and 'Webinar:' can be joined online."""
    out: list[dict[str, Any]] = []
    for href, title, when_s in re.findall(
            r'<a href="(/events-calendar/[^"]+)" class="postlistitem">.*?postlistitem-title">(.*?)</div>\s*'
            r'<div class="postlistitem-date">(.*?)</div>', page or "", re.S):
        dm = re.search(r"(\d{1,2})\s+([A-Za-z]+)", when_s)
        if not dm or not _month(dm.group(2)):
            continue
        ym = re.search(r"/events-calendar/(\d{4})/", href)
        day, month = int(dm.group(1)), _month(dm.group(2))
        year = int(ym.group(1)) if ym else _infer_year(day, month, today)
        clock = _clock(when_s.split(",", 1)[1]) if "," in when_s else None
        try:
            when = dt.datetime(year, month, day, *(clock or (0, 0)))
        except ValueError:
            continue
        t = _clean(title)
        online = bool(re.search(r"\b(?:webinar|online|virtual|hybrid)\b", t, re.I))
        out.append(_row(t, when, clock is not None, online=online, url="https://www.bcs.org" + href, source="BCS",
                        text="BCS IT tech digital"))
    return out


def parse_ciob(page: str) -> list[dict[str, Any]]:
    """ciob.org/events: Chartered Institute of Building hub events (networking, CPD, site visits)."""
    out: list[dict[str, Any]] = []
    for card in re.findall(r'<article class="event-listing-card[^"]*">(.*?)</article>', page or "", re.S):
        link = re.search(r'<a href="(/events/[^"]+)">\s*(.*?)\s*</a>', card, re.S)
        date = re.search(r'event-listing-card__date">\s*(.*?)\s*</div>', card, re.S)
        if not link or not date:
            continue
        dm = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", date.group(1))
        if not dm or not _month(dm.group(2)):
            continue
        tm = re.search(r'event-listing-card__time">\s*(.*?)\s*</div>', card, re.S)
        clock = _clock(tm.group(1)) if tm else None
        try:
            when = dt.datetime(int(dm.group(3)), _month(dm.group(2)), int(dm.group(1)), *(clock or (0, 0)))
        except ValueError:
            continue
        kind = re.search(r'event-listing-card__type">\s*(.*?)\s*</div>', card, re.S)
        fmt = re.search(r'event-listing-card__format[^"]*">\s*(.*?)\s*</div>', card, re.S)
        loc = re.search(r'event-listing-card__location">\s*(.*?)\s*</div>', card, re.S)
        online = bool(kind and re.search(r"online|virtual|webinar", kind.group(1), re.I))
        place = _clean(loc.group(1)) if loc else ""
        out.append(_row(link.group(2), when, clock is not None, venue=place, city=place.split(",")[-1].strip(),
                        online=online, url="https://www.ciob.org" + link.group(1), source="CIOB",
                        text=f"construction built environment {_clean(fmt.group(1)) if fmt else ''}"))
    return out


def parse_cim(page: str) -> list[dict[str, Any]]:
    """cim.co.uk/events: Chartered Institute of Marketing regional socials and conferences."""
    out: list[dict[str, Any]] = []
    for href, title, body in re.findall(
            r'listing-card__link stretched-link" href="(/events/[^"]+)".*?listing-card__title">\s*(.*?)\s*</h3>(.*?)</a>',
            page or "", re.S):
        items = [_clean(x) for x in re.findall(r"listing-card-footer-item__text'>\s*(.*?)\s*</div>", body, re.S)]
        date = next((x for x in items if re.search(r"\d{1,2}\s+[A-Za-z]{3}\w*\s+\d{4}", x)), "")
        dm = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", date)
        if not dm or not _month(dm.group(2)):
            continue
        try:
            when = dt.datetime(int(dm.group(3)), _month(dm.group(2)), int(dm.group(1)))
        except ValueError:
            continue
        place = next((x for x in items if x != date), "")
        online = bool(re.search(r"\b(?:online|virtual|webinar)\b", place, re.I))
        venue, _, city = place.rpartition(" - ")
        out.append(_row(title, when, False, venue=venue or place, city=city or place, online=online,
                        url="https://www.cim.co.uk" + href, source="CIM", text="marketing CIM"))
    return out


def parse_riba(page: str, today: dt.date) -> list[dict[str, Any]]:
    """architecture.com/whats-on: RIBA talks, socials and practice networks (tags: place, '16 December 2026, 6.30pm')."""
    out: list[dict[str, Any]] = []
    page = page or ""
    for m in re.finditer(r'listing-card__title[^"]*" href="(/whats-on/[^"]+)">\s*(.*?)\s*</a>', page, re.S):
        tail = page[m.end(): m.end() + 900]
        tail = tail.split('class="listing-card ', 1)[0]
        tags = [t for t in (_clean(x) for x in re.findall(r'listing-card__tag\b[^"]*">([^<]*)<', tail)) if t]
        date = next((t for t in tags if re.search(r"\d{1,2}\s+[A-Za-z]+(?:\s+\d{4})?", t)), "")
        dm = re.search(r"(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?", date)
        if not dm or not _month(dm.group(2)):
            continue
        day, month = int(dm.group(1)), _month(dm.group(2))
        year = int(dm.group(3)) if dm.group(3) else _infer_year(day, month, today)
        clock = _clock(date.split(",", 1)[1]) if "," in date else None
        try:
            when = dt.datetime(year, month, day, *(clock or (0, 0)))
        except ValueError:
            continue
        place = next((t for t in tags if t != date), "")
        online = bool(re.search(r"\b(?:online|webinar|virtual)\b", f"{place} {m.group(2)}", re.I))
        out.append(_row(m.group(2), when, clock is not None, venue=place, city=place, online=online,
                        url="https://www.architecture.com" + m.group(1), source="RIBA", text="architecture RIBA"))
    return out
