"""Job Elf extras: events + people-to-contact links (stdlib only).

Events: events_reply(..., live=True) adds up to 3 real upcoming events (Luma + Eventbrite via
events_live.py), then conferences from the open confs.tech dataset (GitHub JSON, cached 24h),
then pre-filled Luma / Meetup / Eventbrite search links as the always-working backup.
People: contacts_for_jobs / people_reply give, per top job, the advert's own contact (a link to the
advert, never the name), the employer's careers page, LinkedIn searches scoped to company + the right
titles (recruitment / ward manager / headteacher / store manager ...) and a <=300-char note to copy.
recruiters_reply keeps the role-level LinkedIn searches. Job Elf never fetches or scrapes LinkedIn
or adverts and stores no personal data.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

from matcher import UK_CITIES, WORLD_CITIES, parse_query

CONFS_URL = "https://raw.githubusercontent.com/tech-conferences/conference-data/main/conferences/{year}/{topic}.json"
CONFS_TIMEOUT_SECONDS = 4.0
CONFS_CACHE_SECONDS = 24 * 3600
MAX_EVENTS = 10
MAX_PEOPLE = 5

_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CACHE_LOCK = threading.Lock()

# ---------------------------------------------------------------- intent

_EVENT_WORD_RE = re.compile(
    r"\b(events?|meet-?ups?|networking|conferences?|confs?|hackathons?|workshops?|summits?|talks|"
    r"(?:careers?|jobs?|recruitment)\s+(?:fairs?|days?|open\s+days?|evenings?)|open\s+days?|"
    # 'I want to network', 'help me network', 'how do I network in this field?' (not 'network engineer')
    r"network(?=\s*(?:$|[?!.,]|\s+(?:in|for|around|near|this|these|my|more|better|locally|online|please|"
    r"at\s+(?:events?|meetups?)))))\b", re.I)
# "Events manager", "events coordinator" ... = a job title, not an events request.
_EVENT_ROLE_RE = re.compile(
    r"\b(events?|conference|hackathon)\s+(manager|coordinator|co-ordinator|assistant|executive|planner|officer|"
    r"producer|director|lead|marketing|marketer|sales|specialist|organi[sz]er|associate|intern|operations|ops)\b", re.I)
_JOB_NOUN_RE = re.compile(r"\b(jobs?|roles?|positions?|vacanc(?:y|ies)|openings?|hiring|careers?|posts?|"
                          # 'I've worked in a café ... moving to Bristol next month': a work story, not an events ask
                          r"worked|working|work\s+(?:in|as|at)|experience|employed|moving\s+to|relocating)\b", re.I)
_WINDOW_RE = re.compile(r"\b(this|next)\s+(week|month)\b|\b(today|tonight|tomorrow|this weekend)\b", re.I)

_PEOPLE_RE = re.compile(
    r"\b(recruiters?|recruitment (?:agenc(?:y|ies)|consultants?)|hiring managers?|talent acquisition|headhunters?|"
    r"talent partners?)\b|\bwho\s+(?:should|do|can|could)\s+i\s+(?:contact|message|reach out to|reach|email|talk to|"
    r"speak to|connect with)\b|\bwho\s+i\s+(?:should|could|can)\s+(?:contact|message|reach out to|email|talk to|"
    r"speak to|connect with)\b|\bwho\s+to\s+(?:contact|message|reach out to|reach|email|connect with)\b|"
    r"\bpeople\s+to\s+(?:contact|message|reach out to)\b|"
    # 'contacts for job 2', 'who's hiring at these schools?', 'who should I network with?',
    # 'people I could message at these places', 'who do I talk to at these restaurants?'
    r"\bcontacts?\s+(?:for|at|about|on)\b|\bwho(?:'s|\s+is|\s+are)\s+(?:hiring|recruiting)\s+(?:at|for)\b|"
    r"\bnetwork(?:ing)?\s+with\b|\bpeople\s+i\s+(?:could|can|should|might)\s+(?:contact|message|email|reach out to|"
    r"talk to|speak to|connect with)\b|\bwho\s+(?:should|do|can|could)\s+i\s+(?:network with|ask|write to|call)\b|"
    # 'who would be hiring for this?', 'people working at Ramp', 'who at Blank Street should I message?'
    r"\bwho\s+(?:would|might|will|could)\s+be\s+(?:hiring|recruiting)\b|\bwho(?:'s|\s+is|\s+are)\s+(?:hiring|"
    r"recruiting)\s*[?!.]*$|\bpeople\s+(?:who\s+)?(?:working|work)\s+(?:at|for|in)\b|"
    r"\bwho\s+at\s+[A-Z\w][\w&'.-]*(?:\s+[\w&'.-]+){0,3}?\s+(?:should|do|can|could)\s+i\b", re.I)
# "Recruiter jobs", "talent acquisition roles", "work as a recruiter" = a job search.
_PEOPLE_ROLE_RE = re.compile(
    r"\b(?:recruiters?|recruitment consultants?|talent acquisition(?:\s+\w+)?|hiring managers?|headhunters?|"
    r"talent partners?)\s+(?:jobs?|roles?|positions?|vacanc(?:y|ies)|openings?)\b|\bas\s+an?\s+(?:\w+\s+)?recruiter\b",
    re.I)


def wants_events(text: str) -> bool:
    """True for 'data meetups in London this week'; False for 'Events manager jobs in London'."""
    t = str(text or "")
    stripped = _EVENT_ROLE_RE.sub(" ", t)
    if _EVENT_WORD_RE.search(stripped):
        return True
    # A bare time window ("what's on this week") counts only when it isn't a job search.
    return bool(_WINDOW_RE.search(t)) and not _JOB_NOUN_RE.search(t) and not _PEOPLE_RE.search(t)


def wants_recruiters(text: str) -> bool:
    """True for 'recruiters for data roles in London'; False for 'Recruiter jobs in London'."""
    t = str(text or "")
    return bool(_PEOPLE_RE.search(_PEOPLE_ROLE_RE.sub(" ", t)))


# ---------------------------------------------------------------- parsing

_NOISE_RE = re.compile(
    r"\b(who\s+(?:should|do|can|could)\s+i\s+(?:contact|message|reach out to|reach|email|talk to|speak to|connect with)|"
    r"who\s+to\s+(?:contact|message|reach out to|reach|email|connect with)|people\s+to\s+(?:contact|message|reach out to)|"
    r"recruitment agenc(?:y|ies)|recruitment consultants?|hiring managers?|talent acquisition|talent partners?|"
    r"recruiters?|headhunters?|events?|meet-?ups?|networking|conferences?|confs?|hackathons?|workshops?|summits?|talks|"
    r"(?:this|next)\s+(?:week|month)|today|tonight|tomorrow|this weekend|jobs?|roles?|positions?|openings?|"
    r"any|some|find|show|me|give|list|upcoming|what's on|whats on|what is on|are there|is there|please|i|for|about|"
    r"on|in|at|near|around|the|a|an|to|of|tech|good|best|local|"
    # question words never become the topic: 'how do I network?' is not 'how meetups'
    r"how|what|where|when|why|who|which|do|does|can|could|should|would|my|get|go|start|network|online|virtual|"
    r"webinars?|more|better|meet|people|"
    # advice and 'coming up' words: 'any tips for networking as a teacher?', 'any job fairs coming up?'
    r"tips?|advice|as|coming\s+up|coming|soon|there|fairs?|careers?\s+fairs?|want|like|need|to|help|"
    r"field|industry|area|this|that|these|those|"
    # 'which recruiters hire chefs', 'agencies that recruit nurses': the verb is never part of the field
    r"hires?|hiring|hired|recruits?|recruiting|employs?|employing|placing|who)\b", re.I)


def _day_month(d) -> str:
    """'14 Dec' (never an ISO date in a chat reply)."""
    try:
        return f"{d.day} {d.strftime('%b')}"
    except AttributeError:
        return str(d)


def _parse(text: str) -> tuple[str, str | None]:
    """-> (role/topic words, city or None). Reuses matcher.parse_query for the location."""
    t = str(text or "")
    t = re.sub(r"\b(?:this|next|coming)\s+(?:week|weekend|month)\b|\b(?:today|tonight|tomorrow|soon)\b", " ", t, flags=re.I)
    loc = parse_query(t).get("location")
    body = t
    if loc:
        body = re.sub(re.escape(loc), " ", body, flags=re.I)
    body = re.sub(r"\b(remote(?:ly)?|online|virtual)\b", " ", body, flags=re.I)
    role = _NOISE_RE.sub(" ", re.sub(r"[^\w\s'&/+#.-]", " ", body))
    role = re.sub(r"\s+", " ", role).strip(" .-/")
    return role, loc


def _today(now_iso: str | None) -> dt.date:
    if now_iso:
        return dt.datetime.fromisoformat(now_iso.replace("Z", "+00:00")).date()
    return dt.date.today()


def parse_window(text: str, now_iso: str | None = None) -> tuple[dt.date, dt.date, str]:
    """-> (start, end, label). Default: next 30 days."""
    today = _today(now_iso)
    low = str(text or "").lower()
    if "next week" in low:
        return today + dt.timedelta(days=7), today + dt.timedelta(days=14), "next week"
    if "this week" in low:
        return today, today + dt.timedelta(days=7), "this week"
    if "this weekend" in low:
        return today, today + dt.timedelta(days=7), "this weekend"
    if "today" in low or "tonight" in low:
        return today, today, "today"
    if "tomorrow" in low:
        return today + dt.timedelta(days=1), today + dt.timedelta(days=1), "tomorrow"
    if "next month" in low:
        return today + dt.timedelta(days=30), today + dt.timedelta(days=60), "next month"
    if "this month" in low:
        return today, today + dt.timedelta(days=30), "this month"
    return today, today + dt.timedelta(days=30), "next 30 days"


# keyword -> confs.tech topic file (files verified live in 2026/ and 2027/ folders)
_TOPIC_MAP = [
    (r"\b(data|analyst|analytics|machine learning|ml|ai|scientist|bi|sql)\b", "data"),
    (r"\b(ux|ui|design|designer|product design|user research|researcher)\b", "ux"),
    (r"\b(accessibility|a11y)\b", "accessibility"),
    (r"\b(javascript|js|react|frontend|front-end|front end|node|vue|angular)\b", "javascript"),
    (r"\b(typescript)\b", "typescript"),
    (r"\b(python|django|flask)\b", "python"),
    (r"\b(devops|cloud|platform|infrastructure|kubernetes|aws)\b", "devops"),
    (r"\b(sre|reliability)\b", "sre"),
    (r"\b(product manager|product management|product owner|product)\b", "product"),
    (r"\b(security|cyber|infosec|appsec)\b", "security"),
    (r"\b(qa|test|testing|tester)\b", "testing"),
    (r"\b(ios|swift)\b", "ios"),
    (r"\b(android|kotlin)\b", "android"),
    (r"\b(java)\b", "java"),
    (r"\b(golang|go developer)\b", "golang"),
    (r"\b(\.net|dotnet|c#)\b", "dotnet"),
    (r"\b(php|laravel)\b", "php"),
    (r"\b(leadership|manager|head of|cto|engineering manager)\b", "leadership"),
    (r"\b(technical writer|tech comm|documentation)\b", "tech-comm"),
]


def topic_files(role: str) -> list[str]:
    low = (role or "").lower()
    out: list[str] = []
    for pat, topic in _TOPIC_MAP:
        if re.search(pat, low) and topic not in out:
            out.append(topic)
    return out[:2] or ["general"]


# ---------------------------------------------------------------- confs.tech

def _fetch_json(url: str) -> list[dict[str, Any]]:
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(url)
        if hit and now - hit[0] < CONFS_CACHE_SECONDS:
            return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": "job-elf/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=CONFS_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - 404 (no file that year), timeout, bad JSON
        code = getattr(exc, "code", None)
        if code == 404:
            data = []  # a missing topic/year file is a real, cacheable answer
        else:
            raise
    rows = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    with _CACHE_LOCK:
        _CACHE[url] = (now, rows)
    return rows


def _norm_country(name: str | None) -> str:
    c = re.sub(r"[.\s]+", " ", str(name or "").lower()).strip()
    c = c.replace(" ", "")
    aliases = {"uk": "uk", "unitedkingdom": "uk", "england": "uk", "scotland": "uk", "wales": "uk",
               "northernireland": "uk", "greatbritain": "uk", "gb": "uk",
               "usa": "us", "us": "us", "unitedstates": "us", "unitedstatesofamerica": "us"}
    return aliases.get(c, c)


def country_for_city(city: str | None) -> str | None:
    if not city:
        return None
    low = city.lower()
    if any(low == c.lower() for c in UK_CITIES) or low in {"uk", "remote uk"}:
        return "uk"
    for name, country in WORLD_CITIES.items():
        if low == name.lower():
            return _norm_country(country)
    return None


def _in_window(row: dict[str, Any], start: dt.date, end: dt.date) -> bool:
    try:
        s = dt.date.fromisoformat(str(row.get("startDate"))[:10])
        e = dt.date.fromisoformat(str(row.get("endDate") or row.get("startDate"))[:10])
    except ValueError:
        return False
    return s <= end and e >= start


def find_conferences(role: str, city: str | None, start: dt.date, end: dt.date,
                     online_only: bool = False) -> tuple[list[dict[str, Any]], str]:
    """-> (events, scope label). Raises on network failure (caller degrades to links-only)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for topic in topic_files(role):
        for year in sorted({start.year, end.year}):
            for r in _fetch_json(CONFS_URL.format(year=year, topic=topic)):
                key = f"{r.get('name')}|{r.get('startDate')}"
                if key not in seen and _in_window(r, start, end):
                    seen.add(key)
                    rows.append(r)
    rows.sort(key=lambda r: str(r.get("startDate")))

    def item(r: dict[str, Any], label: str) -> dict[str, Any]:
        where = "Online" if r.get("online") and not r.get("city") else ", ".join(
            x for x in (r.get("city"), r.get("country")) if x) or "Online"
        date = str(r.get("startDate"))
        if r.get("endDate") and r.get("endDate") != r.get("startDate"):
            date += f" to {r.get('endDate')}"
        return {"kind": "conference", "name": str(r.get("name") or "Conference"), "date": date,
                "city": where, "link": str(r.get("url") or ""), "scope": label}

    if not city or city.lower() == "remote uk":
        online = [r for r in rows if r.get("online")]
        if city or online_only:  # remote: online only, never an in-person conference in another country
            return [item(r, "online") for r in online][:MAX_EVENTS], ("online" if online else "none")
        return [item(r, "anywhere") for r in rows][:MAX_EVENTS], "anywhere"

    in_city = [r for r in rows if str(r.get("city") or "").lower() == city.lower()]
    country = country_for_city(city)
    in_country = [r for r in rows if country and _norm_country(r.get("country")) == country and r not in in_city]
    online = [r for r in rows if r.get("online") and r not in in_city and r not in in_country]
    out = [item(r, city) for r in in_city]
    out += [item(r, f"elsewhere in {'the UK' if country == 'uk' else (country or '').title()}") for r in in_country]
    out += [item(r, "online") for r in online]
    scope = city if in_city else ("country" if in_country else ("online" if online else "none"))
    return out[:MAX_EVENTS], scope


# ---------------------------------------------------------------- search links

# Luma city calendars checked by hand (a slug that isn't one opens whatever user or event owns it)
LUMA_CITY_SLUGS = {"london": "london", "berlin": "berlin", "toronto": "toronto", "edinburgh": "edinburgh",
                   "new-york": "nyc", "new-york-city": "nyc", "nyc": "nyc", "san-francisco": "sf", "sf": "sf"}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# Meetup's 'location' is '<country code>--<City>' ('de--Berlin', checked live), with the state or province first
# in the US, Canada and Australia ('us--ny--New York')
_MEETUP_CC = {"uk": "gb", "germany": "de", "france": "fr", "spain": "es", "italy": "it", "netherlands": "nl",
              "ireland": "ie", "portugal": "pt", "belgium": "be", "switzerland": "ch", "austria": "at", "sweden": "se",
              "denmark": "dk", "norway": "no", "finland": "fi", "poland": "pl", "india": "in", "singapore": "sg",
              "newzealand": "nz", "japan": "jp", "southafrica": "za", "nigeria": "ng", "kenya": "ke",
              "unitedarabemirates": "ae", "uae": "ae", "us": "us", "canada": "ca", "australia": "au"}
_MEETUP_STATE = {"new york": "ny", "san francisco": "ca", "los angeles": "ca", "san diego": "ca", "san jose": "ca",
                 "seattle": "wa", "boston": "ma", "chicago": "il", "austin": "tx", "dallas": "tx", "houston": "tx",
                 "denver": "co", "atlanta": "ga", "miami": "fl", "washington": "dc", "philadelphia": "pa",
                 "toronto": "on", "ottawa": "on", "vancouver": "bc", "montreal": "qc", "calgary": "ab",
                 "sydney": "nsw", "melbourne": "vic", "brisbane": "qld", "perth": "wa", "adelaide": "sa"}


def _meetup_location(city: str | None, country: str | None) -> str | None:
    cc = _MEETUP_CC.get(str(country or ""))
    if not city or not cc:
        return None
    if cc in ("us", "ca", "au"):
        st = _MEETUP_STATE.get(city.lower())
        return f"{cc}--{st}--{city}" if st else None
    return f"{cc}--{city}"


def search_links(topic: str, city: str | None, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """Luma / Meetup / Eventbrite search URLs (shapes checked live: HTTP 200 on plain GET, Dec 2026)."""
    topic = topic or "tech"
    remote = not city or city.lower().startswith(("remote", "online"))
    country = country_for_city(city)
    dates = urllib.parse.urlencode({"start_date": start.isoformat(), "end_date": end.isoformat()})

    # Luma slugs are shared with users and events, so only known city calendars get a city link
    luma_city = LUMA_CITY_SLUGS.get(_slug(city or "")) if not remote else None
    luma = f"https://luma.com/{luma_city}" if luma_city else "https://luma.com/discover"
    loc = _meetup_location(city, country) if not remote else None
    if loc:
        kw = topic if country == "uk" else f"{topic} {city}"  # abroad the city stays in the words too
        mq = urllib.parse.urlencode({"keywords": kw, "location": loc, "source": "EVENTS"})
    elif remote:  # online events only, never the user's own area
        mq = urllib.parse.urlencode({"keywords": topic, "eventType": "online", "source": "EVENTS"})
    else:
        mq = urllib.parse.urlencode({"keywords": f"{topic} {city}".strip(), "source": "EVENTS"})
    meetup = f"https://www.meetup.com/find/?{mq}"
    if remote:
        eb = f"https://www.eventbrite.co.uk/d/online/{_slug(topic)}/?{dates}"
    elif country == "uk":
        eb = f"https://www.eventbrite.co.uk/d/united-kingdom--{_slug(city or '')}/{_slug(topic)}/?{dates}"
    else:
        place = f"{_slug(country)}--{_slug(city or '')}" if country else _slug(city or "")
        eb = f"https://www.eventbrite.com/d/{place}/{_slug(topic)}/?{dates}"
    where = "online" if remote else city
    return [
        {"kind": "search", "name": f"Luma: events {'calendar' if luma_city else 'discover'} ({where})", "link": luma},
        {"kind": "search", "name": f"Meetup: {topic} meetups ({where})", "link": meetup},
        {"kind": "search", "name": f"Eventbrite: {topic} events ({where})",
         "link": eb},
    ]


# ---------------------------------------------------------------- replies

def _live_events(role: str, city: str | None, start: dt.date, end: dt.date,
                 now_iso: str | None, exclude: Any = None) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    """-> (real events from events_live, reached_any_source, the whole events_live result). Never raises.
    `exclude` = urls already shown ('More events' pages through new ones)."""
    try:
        import events_live
        now = dt.datetime.fromisoformat(now_iso.replace("Z", "+00:00")) if now_iso else None
        if now is not None and now.tzinfo is None:
            now = now.replace(tzinfo=dt.timezone.utc)
        out = events_live.find_events(role, city, start, end, now=now, exclude=set(exclude or ()))
        _LAST_FAILED[:] = list(out.get("sources_failed") or [])
        return out.get("events") or [], bool(out.get("sources_ok")), out
    except Exception:  # noqa: BLE001 - live events are a bonus; the search links below always work
        _LAST_FAILED[:] = []
        return [], False, {}


_LAST_FAILED: list[str] = []  # event sources that didn't answer for the last live lookup (this thread's reply)


def event_line(e: dict[str, Any]) -> str:
    """'[Title](url) · Tue 15 Dec, 6:30pm · Venue, City · Free · Luma' (markdown, one line)."""
    title = re.sub(r"[\[\]]", "", str(e.get("title") or "Event"))[:90]
    if e.get("where"):  # events_live already wrote the place ('Venue, City' or 'Online')
        bits = [f"[{title}]({e.get('url')})", str(e.get("when") or e.get("date") or ""), str(e["where"]),
                str(e.get("price_label") or ""), str(e.get("source") or "")]
        return " · ".join(b for b in bits if b)
    venue = str(e.get("venue") or "").strip()
    city = str(e.get("city") or "").strip()
    if e.get("online") or venue.lower() == "online":
        where = "Online"
    else:
        venue = venue[:40]
        where = f"{venue}, {city}" if venue and city and city.lower() not in venue.lower() else (venue or city)
        where = where or "See listing"
    return f"[{title}]({e.get('url')}) · {e.get('when') or e.get('date')} · {where} · {e.get('source')}"


def events_reply(text: str, now_iso: str | None = None, *, default_role: str | None = None,
                 default_city: str | None = None, live: bool = False, online_only: bool = False,
                 exclude: Any = None) -> dict[str, Any]:
    """default_role/default_city (e.g. from the sender's last search) fill gaps in the text. `exclude` = event urls
    already shown, so a 'More events' tap gets new ones; "more" in the result = another page exists.

    live=True adds up to 3 REAL upcoming events (Luma + Eventbrite, via events_live) above the conference list
    and the search links. Off by default so offline callers/tests never touch the network for them."""
    role, city = _parse(text)
    role, city = role or (default_role or ""), city or default_city
    start, end, label = parse_window(text, now_iso)
    topic = role or "tech"
    remote_city = bool(city) and str(city).lower().startswith(("remote", "online"))
    where = "online" if remote_city else (city or "anywhere")  # 'Remote UK' reads as online, never as a place
    title = f"Job Elf · Local meetups: {topic} · {where} · {label}"
    # the confs.tech list is tech conferences only: never offer a Microsoft 365 conference to a care assistant
    techy = not role or bool(_TECH_RE.search(role) or _DESIGN_PRODUCT_RE.search(role))
    real: list[dict[str, Any]] = []
    reached = False
    live_out: dict[str, Any] = {}
    if live:
        got = _live_events(role, city, start, end, now_iso, exclude)
        real, reached = got[0], got[1]
        live_out = got[2] if len(got) > 2 else {}
    try:
        events, scope = find_conferences(role, city, start, end, online_only) if techy else ([], "none")
        failed = False
    except Exception:  # noqa: BLE001 - network down: links-only reply
        events, scope, failed = [], "none", True
    links = search_links(topic, city, start, end)

    lines = [f"## {title}", ""]
    if live and real:
        lines += [f"### Upcoming events ({len(real)})"]
        lines += [f"{i}. {event_line(e)}" for i, e in enumerate(real, 1)]
        lines += ["", "_Real listings, checked just now. Dates can change, so open the link before you go._", ""]
    elif live:
        place = "online" if not city or city.lower().startswith("remote") else f"in {city}"
        note = str(live_out.get("empty_note") or "")
        if live_out.get("no_sources") and note:
            why = note  # no open listing covers this place: say so, never 'the sites didn't answer'
        elif not reached:
            why = "I couldn't reach the event sites just now"
        else:
            why = note or f"I couldn't find listed {topic} events {place} between {_day_month(start)} and {_day_month(end)}"
            if _LAST_FAILED:  # say a site was down, so 'none found' never sounds like 'none exist'
                why += f" ({' and '.join(_LAST_FAILED)} didn't answer just now, so I only checked part of the listings)"
        lines += [f"_{why}, so here are searches to browse instead._", ""]
    lines += [f"Search links for meetups {'online' if not city or str(city).lower().startswith(('remote', 'online')) else 'near you'} "
              f"({_day_month(start)} to {_day_month(end)}).", ""]
    if not techy:
        pass
    elif events:
        lines.append(f"### Conferences ({len(events)})")
        for i, e in enumerate(events, 1):
            tag = f" ({e['scope']})" if city and e["scope"] != city else ""
            lines.append(f"{i}. [{e['name']}]({e['link']}) · {e['date']} · {e['city']}{tag}")
        if city and scope != city:
            lines.append("")
            lines.append(f"_No confs.tech conferences in {city} in this window, so these are nearby/online._")
    elif failed:
        lines.append("_The confs.tech list couldn't be reached just now; the search links below still work._")
    else:
        lines.append(f"_No confs.tech conferences match {topic} in this window. Meetups are more likely below._")
    lines += ["", "### Live search links (open in your browser)"]
    lines += [f"- [{l['name']}]({l['link']})" for l in links]
    live_items = [{"kind": "event", "name": e["title"], "date": e.get("date"), "when": e.get("when"),
                   "venue": e.get("venue"), "city": e.get("city"), "link": e.get("url"), "source": e.get("source")}
                  for e in real]
    return {"title": title, "markdown": "\n".join(lines), "items": live_items + events + links,
            "live_events": real, "more": bool(live_out.get("more")),
            "empty_note": "" if real else str(live_out.get("empty_note") or "")}


_DESIGN_PRODUCT_RE = re.compile(r"\b(design\w*|ux|ui|product|creative)\b", re.I)
_TECH_RE = re.compile(r"\b(data|engineer|developer|software|devops|cloud|"
                      r"security(?!\s+(?:officer|guard|supervisor|operative|staff|team leader))|ml|ai|analyst|scientist|"
                      r"frontend|backend|full ?stack|sre|qa|python|java|javascript|it|technical|tech)\b", re.I)
_FINANCE_RE = re.compile(r"\b(finance|financial|fp&a|treasury|accountant|accounting|accounts|audit\w*|bookkeep\w*|"
                         r"tax|payroll|controller|actuar\w*)\b", re.I)
_HM_TITLES = [
    # everyday jobs first: a 'sales assistant' in a shop is hired by the store, a 'security officer' is not IT
    (r"\b(security (?:officer|guard|supervisor|operative)|door supervisor|guard|steward|concierge)\b",
     ["Security Manager", "Operations Manager"]),
    (r"\b(retail|shop|store|cashier|customer assistant|sales assistant|sales advisor|checkout|merchandiser)\b",
     ["Store Manager", "Assistant Store Manager"]),
    (r"\b(chef|cook|kitchen)\b", ["Head Chef", "Kitchen Manager"]),
    (r"\b(barista|waiter|waitress|bartender|bar staff|front of house|hospitality|hotel)\b",
     ["General Manager", "Assistant Manager"]),
    (r"\b(care assistant|carer|care worker|support worker|healthcare assistant)\b",
     ["Registered Manager", "Care Home Manager"]),
    (r"\b(warehouse|picker|packer|forklift|operative|driver)\b", ["Warehouse Manager", "Shift Manager"]),
    (r"\b(nurse|nursing|midwife)\b", ["Ward Manager", "Matron"]),
    (r"\b(teacher|teaching|tutor)\b", ["Headteacher", "Deputy Headteacher"]),
    # buying jobs: 'Marketing Category Manager, Indirect Procurement' is hired by procurement, not marketing
    (r"\b(procurement|purchasing|buyer|sourcing|supply chain|category manager)\b", ["Head of Procurement", "Procurement Manager"]),
    (_FINANCE_RE.pattern, ["Head of Finance", "Finance Manager"]),  # before data: a financial analyst is finance
    (r"\b(data|analyst|analytics|bi|scientist|machine learning|ml|ai)\b", ["Head of Data", "Analytics Manager"]),
    (r"\b(design|designer|ux|ui|research)\b", ["Head of Design", "Design Manager"]),
    (r"\b(engineer|developer|software|devops|sre|frontend|backend|full ?stack|platform|cloud)\b",
     ["Engineering Manager", "CTO"]),
    (r"\b(marketing|growth|seo|content|brand|social media)\b", ["Head of Marketing", "Marketing Manager"]),
    (r"\b(product)\b", ["Head of Product", "Product Director"]),
    (r"\b(sales|account|business development)\b", ["Head of Sales", "Sales Manager"]),
    (r"\b(security(?!\s+(?:officer|guard))|cyber)\b", ["Head of Security", "CISO"]),
    (r"\b(hr|people|talent)\b", ["Head of People", "HR Director"]),
    (r"\b(operations|ops)\b", ["Head of Operations", "COO"]),
]


def core_title(title: str) -> str:
    """The job itself, without its team or product descriptors: 'Software Engineer II - Full-Stack (User Data &
    Service team)' -> 'Software Engineer II'; 'Senior Software Engineer I - Finance Data Assurance' -> 'Senior
    Software Engineer I'."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(title or ""))
    t = re.split(r"\s+[-–—|:]\s+|,\s+|\s+[-–—]\s*|\s*[|]\s*", t)[0]
    return re.sub(r"\s+", " ", t).strip() or str(title or "")


def hiring_manager_titles(role: str) -> list[str]:
    core = core_title(role)
    for hay in (core, role or ""):  # the job's own words first, its team descriptors only as a fallback
        for pat, titles in _HM_TITLES:
            if re.search(pat, hay, re.I):
                return titles
    return ["Hiring Manager", "Head of Department"]


def linkedin_people_url(keywords: str) -> str:
    return "https://www.linkedin.com/search/results/people/?" + urllib.parse.urlencode(
        {"keywords": keywords}, quote_via=urllib.parse.quote)


_FIELD_WORDS = {"data", "software", "marketing", "product", "sales", "finance", "hr", "it", "design", "engineering",
                "security", "cloud", "frontend", "backend", "devops", "ml", "ai", "customer", "operations", "content",
                "brand", "growth", "people", "talent", "legal", "compliance", "research", "web", "mobile", "platform"}


def recruiters_reply(text: str, companies: list[str] | None = None, *, default_role: str | None = None,
                     default_city: str | None = None, jobs: list[dict[str, Any]] | None = None,
                     skills: list[str] | None = None) -> dict[str, Any]:
    """companies: from the sender's last results. default_role/default_city fill gaps in the text.

    jobs/skills (optional): the user's top ranked jobs and skills. When given, the reply starts with who to
    contact at each employer (advert contact, careers page, scoped LinkedIn searches, a note to copy);
    result["contacts"] holds the same data. "items" stays the role-level LinkedIn searches."""
    role, city = _parse(text)
    role, city = role or (default_role or ""), city or default_city
    if city and city.lower() == "remote uk":
        city = None
    role = role or "tech"
    finance = bool(_FINANCE_RE.search(role))
    first = role.split()[0].lower() if role.split() else ""
    # 'data analyst' -> 'data'; 'graphic designer' stays whole ('Recruiter graphic' reads like a cut-off)
    short = "finance" if finance else (role.split()[0] if first in _FIELD_WORDS else role)
    if city:
        city = re.sub(r"^the\s+", "", city.strip(), flags=re.I)
    loc = f" {city}" if city else ""
    recruiter = "Technical Recruiter" if _TECH_RE.search(role) and not finance else "Recruiter"
    hm = hiring_manager_titles(role)

    generic = [f"{recruiter} {short}{loc}", f"Talent Acquisition {role}{loc}", f"{short} Recruitment Consultant{loc}"]
    managers = [f"{t}{loc}" for t in hm]
    company_q: list[str] = []
    company_names = [str(c).strip() for c in (companies or []) if str(c or "").strip()][:3]
    for c in company_names:
        company_q += [f"{hm[0]} {c}", f"Recruiter {c}"]
    fillers = [f"Hiring Manager {role}{loc}", f"Talent Partner {short}{loc}", f"Recruitment Agency {short}{loc}",
               f"Team Lead {role}{loc}", f"{recruiter} {role}{loc}"]
    if short != role:
        fillers.append(f"Head of {short.title()}{loc}")
    # Company-specific first (from the user's last results), then role+city recruiters, managers, fillers.
    queries = company_q + (generic[:2] if company_q else generic) + managers + fillers
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for q in queries:
        q = re.sub(r"\s+", " ", q).strip()
        if q and q.lower() not in seen:
            seen.add(q.lower())
            link_q = q
            for c in company_names:  # quote the company in the URL so LinkedIn keeps people who work there
                if c and c in link_q:
                    link_q = link_q.replace(c, f'"{c}"')
                    break
            items.append({"kind": "linkedin_search", "name": q, "link": linkedin_people_url(link_q)})
    items = items[:MAX_PEOPLE]

    title = f"Job Elf · LinkedIn searches: recruiters for {role} jobs{' in ' + city if city else ''}"
    contacts = contacts_for_jobs(jobs, role=role if role != "tech" else default_role, skills=skills) if jobs else []
    by_role = role_recruiters(role if role != "tech" else (default_role or role), city)
    lines = [f"## {title}", "", by_role["markdown"], ""]
    if contacts:
        lines += ["### Who to contact for your top jobs", contact_markdown(contacts), "",
                  "### More LinkedIn searches"]
    lines += ["Each link opens a LinkedIn search. Message 2-3 people with a short note.", ""]
    lines += [f"{i}. [{it['name']}]({it['link']})" for i, it in enumerate(items, 1)]
    lines += ["",
              "Tip: say who you are, the role, and one line on why them. Follow up once after a week.",
              "",
              "_Job Elf never scrapes LinkedIn and stores no personal data._"]
    return {"title": title, "markdown": "\n".join(lines), "items": items, "contacts": contacts,
            "role_recruiters": by_role}


# ---------------------------------------------------------------- recruiters for the kind of job (no company)

# (family, matcher) in order: the first that matches the role wins. Care before nursing ('healthcare assistant' is
# care work), childcare before teaching ('nursery nurse'), design before product ('product designer').
_ROLE_FAMILIES: list[tuple[str, re.Pattern]] = [
    ("social work", re.compile(r"social work", re.I)),
    ("care", re.compile(r"carer|care (?:assistant|worker|giver)|caregiver|support worker|healthcare assistant|\bhca\b|"
                        r"home health aide|personal care|domiciliary|care home", re.I)),
    ("childcare", re.compile(r"nursery|childcare|child care|early years|nanny|childminder|preschool|daycare", re.I)),
    ("nursing", re.compile(r"nurs|midwi", re.I)),
    ("healthcare", re.compile(r"physio|pharmac|radiograph|paramedic|doctor|\bgp\b|dentist|dental|occupational therap|"
                              r"medical assistant|phlebotom|clinical|therapist|optometr|sonograph|surgeon|physician",
                              re.I)),
    ("teaching", re.compile(r"teach|tutor|lectur|\bsenco\b|school|classroom|\bsen\b", re.I)),
    ("design", re.compile(r"design|\bux\b|\bui\b|illustrat|animator|motion graphic|art director|creative|copywriter|"
                          r"video editor|photograph", re.I)),
    ("data", re.compile(r"\bdata\b|analytics|\bbi\b|business intelligence|machine learning|\bml\b|\bai\b|"
                        r"statistic|insight", re.I)),
    ("product", re.compile(r"\bproduct (?:manager|owner|lead|director|analyst)|\bproduct management", re.I)),
    ("finance", re.compile(_FINANCE_RE.pattern + r"|\bbank(?:ing)?\b|credit control", re.I)),
    ("legal", re.compile(r"legal|lawyer|solicitor|paralegal|barrister|attorney|conveyanc|compliance", re.I)),
    ("hr", re.compile(r"\bhr\b|human resources|people (?:partner|advisor|manager)|talent|recruit", re.I)),
    ("tech", re.compile(r"software|developer|devops|\bsre\b|front ?end|back ?end|full ?stack|cloud|cyber|\bit\b|"
                        r"helpdesk|service desk|tester|\bqa\b|programmer|network engineer|systems? (?:engineer|admin)",
                        re.I)),
    ("engineering", re.compile(r"engineer|technician|draughts|\bcad\b|surveyor", re.I)),
    ("marketing", re.compile(r"marketing|\bseo\b|content|social media|brand|\bpr\b|communications|growth", re.I)),
    ("sales", re.compile(r"sales (?:executive|manager|representative|rep|consultant)|account (?:manager|executive)|"
                         r"business development|\bbdr\b|\bsdr\b|customer service|call cent(?:re|er)|customer success",
                         re.I)),
    ("hospitality", re.compile(r"chef|cook|kitchen|waiter|waitress|barista|bartender|bar staff|hotel|hospitality|"
                               r"housekeep|front of house|restaurant|catering|porter", re.I)),
    ("retail", re.compile(r"retail|shop|store|cashier|sales assistant|sales advisor|customer assistant|merchandis",
                          re.I)),
    ("logistics", re.compile(r"warehouse|picker|packer|forklift|driver|courier|delivery|logistics|operative|"
                             r"supply chain|fulfil", re.I)),
    ("trades", re.compile(r"electrician|plumb|carpent|joiner|bricklay|plaster|labourer|construction|builder|"
                          r"site manager|roofer|welder|scaffold|decorator|mechanic|hvac|maintenance", re.I)),
    ("security", re.compile(r"security (?:officer|guard|operative|supervisor)|door supervisor|\bsia\b|steward|"
                            r"concierge", re.I)),
    ("admin", re.compile(r"admin|receptionist|secretar|\boffice\b|personal assistant|\bpa\b|executive assistant|"
                         r"data entry|clerk|coordinator|operations", re.I)),
]
# the word agencies and recruiters use for the field ('Hays nursing jobs Birmingham')
_FAMILY_FIELD = {"social work": "social work", "care": "care", "childcare": "childcare", "nursing": "nursing",
                 "healthcare": "healthcare", "teaching": "teaching", "design": "design", "data": "data",
                 "product": "product", "finance": "finance", "legal": "legal", "hr": "HR", "tech": "software",
                 "engineering": "engineering", "marketing": "marketing", "sales": "sales",
                 "hospitality": "hospitality", "retail": "retail", "logistics": "warehouse", "trades": "construction",
                 "admin": "admin", "security": "security"}
# Well-known specialist recruitment agencies per field: (name shown, name searched). Each is linked through a web
# search ('Hays nursing jobs Birmingham'), so a link always lands on something real.
_AGENCIES: dict[str, dict[str, list[tuple[str, str]]]] = {
    "uk": {
        "nursing": [("NHS Professionals", "NHS Professionals"), ("Pulse", "Pulse Jobs"),
                    ("Medacs Healthcare", "Medacs Healthcare"), ("Hays", "Hays")],
        "healthcare": [("Medacs Healthcare", "Medacs Healthcare"), ("Pulse", "Pulse Jobs"), ("Hays", "Hays"),
                       ("Randstad", "Randstad")],
        "care": [("Newcross Healthcare", "Newcross Healthcare"), ("Pertemps", "Pertemps"), ("Randstad", "Randstad")],
        "social work": [("Sanctuary Personnel", "Sanctuary Personnel"), ("Hays", "Hays"),
                        ("Liquid Personnel", "Liquid Personnel")],
        "childcare": [("Tinies", "Tinies"), ("Protocol Education", "Protocol Education"),
                      ("Randstad Education", "Randstad Education")],
        "teaching": [("Tradewind", "Tradewind Recruitment"), ("Protocol Education", "Protocol Education"),
                     ("Hays Education", "Hays Education"), ("Engage Education", "Engage Education")],
        "design": [("Aquent", "Aquent"), ("Major Players", "Major Players"), ("Vitamin T", "Vitamin T")],
        "data": [("Harnham", "Harnham"), ("Hays", "Hays"), ("Robert Walters", "Robert Walters")],
        "product": [("Harvey Nash", "Harvey Nash"), ("Robert Walters", "Robert Walters"), ("Hays", "Hays")],
        "tech": [("Harvey Nash", "Harvey Nash"), ("Hays", "Hays"), ("Computer Futures", "Computer Futures"),
                 ("Robert Walters", "Robert Walters")],
        "engineering": [("Gattaca", "Gattaca"), ("Hays", "Hays"), ("Randstad", "Randstad")],
        "finance": [("Robert Half", "Robert Half"), ("Hays", "Hays"), ("Michael Page", "Michael Page"),
                    ("Robert Walters", "Robert Walters")],
        "legal": [("Hays", "Hays"), ("Michael Page", "Michael Page"), ("Robert Walters", "Robert Walters")],
        "hr": [("Hays", "Hays"), ("Michael Page", "Michael Page"), ("Robert Walters", "Robert Walters")],
        "marketing": [("Major Players", "Major Players"), ("Michael Page", "Michael Page"), ("Hays", "Hays")],
        "sales": [("Michael Page", "Michael Page"), ("Hays", "Hays"), ("Randstad", "Randstad")],
        "hospitality": [("Berkeley Scott", "Berkeley Scott"), ("Blue Arrow", "Blue Arrow"),
                        ("Pertemps", "Pertemps")],
        "retail": [("Blue Arrow", "Blue Arrow"), ("Pertemps", "Pertemps"), ("Randstad", "Randstad")],
        "logistics": [("Driver Hire", "Driver Hire"), ("Blue Arrow", "Blue Arrow"), ("Adecco", "Adecco"),
                      ("Pertemps", "Pertemps")],
        "trades": [("Hays", "Hays"), ("Randstad", "Randstad"), ("Pertemps", "Pertemps")],
        "admin": [("Office Angels", "Office Angels"), ("Hays", "Hays"), ("Pertemps", "Pertemps")],
        "security": [("Blue Arrow", "Blue Arrow"), ("Pertemps", "Pertemps"), ("Randstad", "Randstad")],
        "general": [("Hays", "Hays"), ("Michael Page", "Michael Page"), ("Randstad", "Randstad"),
                    ("Pertemps", "Pertemps")],
    },
    "us": {
        "nursing": [("AMN Healthcare", "AMN Healthcare"), ("Aya Healthcare", "Aya Healthcare"),
                    ("Cross Country Healthcare", "Cross Country Healthcare")],
        "healthcare": [("AMN Healthcare", "AMN Healthcare"), ("Cross Country Healthcare", "Cross Country Healthcare"),
                       ("Medical Solutions", "Medical Solutions staffing")],
        "care": [("Maxim Healthcare", "Maxim Healthcare"), ("Interim HealthCare", "Interim HealthCare"),
                 ("BrightStar Care", "BrightStar Care")],
        "social work": [("AMN Healthcare", "AMN Healthcare"), ("Maxim Healthcare", "Maxim Healthcare"),
                        ("Robert Half", "Robert Half")],
        "childcare": [("Kelly Education", "Kelly Education"), ("ESS", "ESS Education"),
                      ("Swing Education", "Swing Education")],
        "teaching": [("Kelly Education", "Kelly Education"), ("ESS", "ESS Education"),
                     ("Swing Education", "Swing Education")],
        "design": [("Aquent", "Aquent"), ("Creative Circle", "Creative Circle"), ("Vitamin T", "Vitamin T")],
        "data": [("Harnham", "Harnham"), ("Robert Half", "Robert Half"), ("TEKsystems", "TEKsystems")],
        "product": [("TEKsystems", "TEKsystems"), ("Robert Half", "Robert Half"), ("Insight Global", "Insight Global")],
        "tech": [("TEKsystems", "TEKsystems"), ("Insight Global", "Insight Global"), ("Robert Half", "Robert Half")],
        "engineering": [("Aerotek", "Aerotek"), ("Kforce", "Kforce"), ("Randstad", "Randstad")],
        "finance": [("Robert Half", "Robert Half"), ("Michael Page", "Michael Page"), ("Kforce", "Kforce")],
        "legal": [("Robert Half", "Robert Half"), ("Michael Page", "Michael Page"),
                  ("Special Counsel", "Special Counsel")],
        "hr": [("Robert Half", "Robert Half"), ("Michael Page", "Michael Page"), ("Randstad", "Randstad")],
        "marketing": [("Aquent", "Aquent"), ("Creative Circle", "Creative Circle"), ("Robert Half", "Robert Half")],
        "sales": [("Michael Page", "Michael Page"), ("Randstad", "Randstad"), ("Robert Half", "Robert Half")],
        "hospitality": [("Adecco", "Adecco"), ("Kelly Services", "Kelly Services"), ("Instawork", "Instawork")],
        "retail": [("Adecco", "Adecco"), ("Randstad", "Randstad"), ("Kelly Services", "Kelly Services")],
        "logistics": [("PeopleReady", "PeopleReady"), ("Adecco", "Adecco"),
                      ("Express Employment Professionals", "Express Employment Professionals")],
        "trades": [("Tradesmen International", "Tradesmen International"), ("Aerotek", "Aerotek"),
                   ("PeopleReady", "PeopleReady")],
        "admin": [("Robert Half", "Robert Half"), ("Kelly Services", "Kelly Services"), ("Adecco", "Adecco")],
        "security": [("PeopleReady", "PeopleReady"), ("Adecco", "Adecco"), ("Randstad", "Randstad")],
        "general": [("Robert Half", "Robert Half"), ("Randstad", "Randstad"), ("Adecco", "Adecco"),
                    ("Kelly Services", "Kelly Services")],
    },
    # anywhere else: the big international agencies, searched with the field and the place
    "intl": {
        "general": [("Hays", "Hays"), ("Michael Page", "Michael Page"), ("Randstad", "Randstad"),
                    ("Adecco", "Adecco")],
        "tech": [("Hays", "Hays"), ("Michael Page", "Michael Page"), ("Robert Walters", "Robert Walters")],
        "data": [("Harnham", "Harnham"), ("Hays", "Hays"), ("Robert Walters", "Robert Walters")],
        "design": [("Aquent", "Aquent"), ("Hays", "Hays"), ("Michael Page", "Michael Page")],
        "finance": [("Robert Half", "Robert Half"), ("Michael Page", "Michael Page"), ("Hays", "Hays")],
    },
}
_FAMILY_FALLBACK = {"product": "tech", "marketing": "design"}  # for the shorter 'intl' list


def role_family(role: str | None) -> str:
    """'Nurse' -> 'nursing', 'Junior graphic designer' -> 'design', 'Admin assistant' -> 'admin'; else 'general'."""
    r = str(role or "")
    for fam, pat in _ROLE_FAMILIES:
        if pat.search(r):
            return fam
    return "general"


def role_field(role: str | None, family: str | None = None) -> str:
    """The field words recruiters use: 'graphic design' for a graphic designer, 'UX design', 'data', 'nursing'."""
    fam = family or role_family(role)
    r = re.sub(r"\b(?:junior|senior|lead|principal|graduate|trainee|entry level|mid|head of)\b", " ",
               str(role or ""), flags=re.I)
    r = " ".join(r.split())
    if fam == "design":
        m = re.search(r"([A-Za-z/]+)\s+design(?:er)?\b", r, re.I)
        word = m.group(1) if m else ""
        word = word if word.isupper() else word.lower()  # 'UX design', 'graphic design', 'product design'
        return f"{word} design" if word and word.lower() not in {"a", "the", "and", "of"} else "design"
    if fam == "tech" and re.search(r"\bit\b|support|helpdesk|service desk", r, re.I):
        return "IT"
    if fam == "sales" and re.search(r"customer service|call cent", r, re.I):
        return "customer service"
    if fam == "logistics" and re.search(r"driver|courier|delivery", r, re.I):
        return "driving"
    if fam == "general":
        return r.lower() or "jobs"
    return _FAMILY_FIELD.get(fam, r.lower())


def _country_key(country: str | None, place: str | None) -> str:
    """'uk', 'us' or 'intl' (a place I can't pin to a country counts as the UK, where most users are)."""
    import places
    c = places.canonical_country(country) if country else None
    if not c and place:
        p = re.sub(r"^the\s+", "", str(place).strip(), flags=re.I)
        c = (places.remote_country(p) if places.is_remote(p) else None) or places.country_of(p) or (
            "united kingdom" if places.fold(p).strip() in getattr(places, "UK_COORDS", {}) else None)
    return {"united kingdom": "uk", "united states": "us"}.get(c or "", "intl" if c else "uk")


def _recruiter_titles(family: str, field: str, key: str) -> list[tuple[str, str]]:
    """[(label, LinkedIn keywords)] for people who recruit for this field. No company is named."""
    uk = key != "us"
    consultant = "recruitment consultant" if uk else "recruiter"
    nice = field[:1].upper() + field[1:]
    if family == "nursing":
        return [("Nurse recruiters", '"nurse recruiter"'),
                ("Healthcare recruiters", '"healthcare recruitment consultant"' if uk else '"healthcare recruiter"')]
    if family == "healthcare":
        return [("Healthcare recruiters", '"healthcare recruitment consultant"' if uk else '"healthcare recruiter"'),
                ("Medical recruiters", '"medical recruiter"')]
    if family in ("teaching", "childcare"):
        return [("Education recruiters", '"education recruitment consultant"' if uk else '"education recruiter"'),
                ("Teacher recruiters", '"teacher recruiter"') if family == "teaching" else
                ("Childcare recruiters", f'"{consultant}" "childcare"')]
    if family in ("tech", "data", "product"):
        return [(f"Tech recruiters · {field}", f'"technical recruiter" "{field}"'),
                (f"{nice} recruiters", f'"{consultant}" "{field}"')]
    return [(f"{nice} recruiters", f'"{consultant}" "{field}"'),
            ("In-house recruiters", f'"talent acquisition" "{field}"')]


def role_recruiters(role: str | None, place: str | None = None, country: str | None = None) -> dict[str, Any]:
    """Recruiters who hire for this KIND of job in this place, at any company: specialist agency and in-house
    recruiters (LinkedIn people searches) and well-known specialist agencies for the field (web searches, so a link
    is never a wrong address). Links only: nothing is fetched or stored.
    -> {heading, family, field, place, linkedin: [{label, link}], agencies: [{name, label, link}], markdown}"""
    import places
    role = re.sub(r"\s+", " ", str(role or "")).strip() or "your field"
    p = re.sub(r"^the\s+", "", str(place or "").strip(), flags=re.I)
    if p and places.is_remote(p):
        rc = places.remote_country(p)
        p = re.sub(r"^the\s+", "", places.country_display(rc)) if rc else ""
    elif p and places.is_country(p):
        p = re.sub(r"^the\s+", "", places.country_display(p))
    whole_country = bool(p) and places.is_country(p)  # 'UK recruiters who hire for ...', never 'in UK'
    family = role_family(role)
    field = role_field(role, family)
    key = _country_key(country, p)
    table = _AGENCIES[key]
    agencies = table.get(family) or table.get(_FAMILY_FALLBACK.get(family, "general")) or table["general"]
    loc = f" {p}" if p else ""
    linkedin = [{"label": label, "link": linkedin_people_url(f"{kw}{loc}")}
                for label, kw in _recruiter_titles(family, field, key)]
    ag = [{"name": name, "label": name, "link": _search_link(f"{q} {field} jobs{loc}")} for name, q in agencies[:4]]
    role_lc = role if role[:2].isupper() else role[:1].lower() + role[1:]
    heading = (f"{p} recruiters who hire for {role_lc} jobs" if whole_country else
               f"Recruiters who hire for {role_lc} jobs{' in ' + p if p else ''}")
    lines = [f"### {heading}",
             "Specialist agencies and in-house recruiters for this kind of job, at any employer. "
             "Send one a short note with your CV.", ""]
    lines += [f"- 👥 [{l['label']}{' · ' + p if p else ''}]({l['link']}) (LinkedIn search)" for l in linkedin]
    lines += [f"- 🏢 [{a['name']}]({a['link']}) ({field} jobs{loc})" for a in ag]
    return {"heading": heading, "family": family, "field": field, "place": p, "linkedin": linkedin, "agencies": ag,
            "markdown": "\n".join(lines)}


# ---------------------------------------------------------------- people to contact, per job

_NHS_RE = re.compile(r"\bNHS\b|\bhospitals?\b|health ?board|integrated care board|\bICB\b|medical (?:practice|centre|center)|"
                     r"\bsurgery\b|health (?:centre|center)|\bhospice\b|\bGP\b|ambulance service|"
                     r"(?:foundation|health|healthcare|care) trust", re.I)
_SCHOOL_RE = re.compile(r"\bschools?\b|\bacadem(?:y|ies)\b|\bcollege\b|\bprimary\b|\binfants?\b|\bjunior\b|\bnursery\b|"
                        r"\bfederation\b|(?:learning|education|academy|schools) trust|\bMAT\b|\buniversity\b|"
                        r"\bsixth form\b", re.I)
_CARE_RE = re.compile(r"\bcare (?:homes?|group|services?|uk)\b|\bhome ?care\b|\bdomiciliary\b|\bsupported living\b|"
                      r"\bcare\s+(?:ltd|limited)\b", re.I)
# Care providers that advertise on NHS Jobs but are not the NHS: 'Aria Care', 'Agincare', 'Barchester Healthcare'
_CARE_PROVIDER_RE = re.compile(
    r"\b(?:aria care|agincare|barchester|hc-?one|care uk|four seasons health ?care|care concern|maria mallaband|"
    r"porthaven|runwood|hallmark care|avery healthcare|home instead|sanctuary care|anchor hanover|\bmha\b|"
    r"bupa care|caring homes|kingsley healthcare|colten care|cinnamon care|care south|country court|"
    r"(?:care|nursing|residential) homes?|care group|care services|home ?care|domiciliary care|supported living)\b",
    re.I)
_RETAILERS = re.compile(r"\b(?:tesco|sainsbury'?s?|asda|morrisons|marks (?:&|and) spencer|m&s|next(?: plc)?|john lewis|"
                        r"waitrose|primark|boots|aldi|lidl|co-?op|argos|b&q|currys|h&m|zara|superdrug|iceland|"
                        r"poundland|tk ?maxx|greggs|jd sports|sports direct|frasers|wilko|the range|home bargains|"
                        r"b&m|matalan|river island|new look|amazon)\b", re.I)
_HOSPITALITY = re.compile(r"\b(?:greene king|whitbread|premier inn|pret(?: a manger)?|costa|starbucks|mitchells|"
                          r"wetherspoons?|nando'?s|hilton|marriott|ihg|accor|travelodge|compass group|sodexo|"
                          r"hotels?|restaurants?|pubs?|inns?|caf[eé]s?|bars?)\b", re.I)
_RETAIL_ROLE_RE = re.compile(r"retail|shop|store|customer assistant|sales assistant|cashier|merchandis|stock|"
                             r"warehouse|picker|packer|delivery driver|colleague", re.I)
_HOSP_ROLE_RE = re.compile(r"chef|cook|waiter|waitress|barista|bartender|bar staff|hotel|hospitality|kitchen|"
                           r"catering|housekeep|front of house|restaurant|porter", re.I)
_OFFICE_ROLE_RE = re.compile(r"\b(marketing|hr|people|talent|recruit\w*|legal|lawyer|solicitor|buyer|merchandiser|"
                             r"procurement|supply chain|logistics analyst|communications|pr|project manager|"
                             r"programme manager|business analyst|operations analyst|insight\w*|crm)\b", re.I)
_CARE_ROLE_RE = re.compile(r"carer|care (?:assistant|worker)|support worker|healthcare assistant|\bhca\b", re.I)
_NURSE_ROLE_RE = re.compile(r"nurs|midwi|\bhca\b|healthcare assistant|sister|charge nurse|ward", re.I)
_ATS_TECH = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "recruitee.com", "teamtailor.com",
             "pinpointhq.com", "ycombinator.com")
_AGGREGATORS = ("remotive.com", "remoteok.com", "himalayas.app", "jobicy.com", "arbeitnow.", "themuse.com",
                "weworkremotely.com", "workingnomads.com",
                "news.ycombinator.com", "adzuna", "linkedin.com", "indeed.", "glassdoor.", "reed.co.uk",
                "totaljobs.com", "cv-library.co.uk", "google.com")
# Shared careers platforms: the bare host is the platform's own site, never the employer's careers page
_MULTI_TENANT_HOSTS = ("careerpuck.com", "breezy.hr", "jobvite.com", "icims.com", "applytojob.com", "jobs.personio.de",
                       "join.com", "wellfound.com", "dover.com", "rippling-ats.com")
_EMAILISH_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\b(?:contact|enquir(?:y|ies)|informal (?:visit|discussion|chat))\b",
                          re.I)


_CAREERS_PATHS = {"careers", "career", "jobs", "join", "join-us", "joinus", "work-with-us", "vacancies",
                  "opportunities", "en-gb", "en-us"}


def employer_kind(company: str = "", source: str = "", role: str = "", url: str = "") -> str:
    """'nhs' | 'school' | 'care' | 'retail' | 'hospitality' | 'tech' | 'general' (drives who to contact)."""
    company, source, role, url = (str(x or "") for x in (company, source, role, url))
    if (_CARE_PROVIDER_RE.search(company) or _CARE_RE.search(company)) and not re.search(
            r"\bnhs\b|\btrust\b|childcare|primary care", company, re.I):
        return "care"  # a care home group, even when its ad is on NHS Jobs
    if re.search(r"\bnhs\b", source, re.I) or "jobs.nhs.uk" in url or _NHS_RE.search(company):
        return "nhs"
    if re.search(r"teaching", source, re.I) or "teaching-vacancies" in url or _SCHOOL_RE.search(company):
        return "school"
    if _CARE_RE.search(company) or (_CARE_ROLE_RE.search(role) and not _NHS_RE.search(company)):
        return "care"
    # an office job at a retailer or pub chain (a data analyst at Sainsbury's) is reached through its own field,
    # never through store or kitchen managers
    office = bool(_TECH_RE.search(role) or _DESIGN_PRODUCT_RE.search(role) or _FINANCE_RE.search(role)
                  or _OFFICE_ROLE_RE.search(role)) and not (_RETAIL_ROLE_RE.search(role) or _HOSP_ROLE_RE.search(role))
    if (_RETAILERS.search(company) and not office) or _RETAIL_ROLE_RE.search(role):
        return "retail"
    if (_HOSPITALITY.search(company) and not office) or _HOSP_ROLE_RE.search(role):
        return "hospitality"
    if _TECH_RE.search(role) or _DESIGN_PRODUCT_RE.search(role) or any(h in url for h in _ATS_TECH):
        return "tech"
    return "general"


def _search_link(q: str) -> str:
    return "https://www.google.com/search?" + urllib.parse.urlencode({"q": q}, quote_via=urllib.parse.quote)


def careers_link(job: dict[str, Any]) -> dict[str, str]:
    """The employer's own careers / recruitment page, worked out from the job link (never fetched).
    Falls back to a web search for '<company> careers recruitment team'."""
    company = str(job.get("company") or "").strip()
    for key in ("employer_url", "company_url", "careers_url", "website"):
        if str(job.get(key) or "").startswith("http"):
            return {"label": f"{company or 'Employer'} website", "link": str(job[key])}
    url = str(job.get("url") or "")
    p = urllib.parse.urlparse(url)
    host, parts = p.netloc.lower(), [x for x in p.path.split("/") if x]
    root = None
    if host.endswith("greenhouse.io") and parts:
        root = f"https://{host}/{parts[0]}"
    elif host.endswith("lever.co") and parts:
        root = f"https://{host}/{parts[0]}"
    elif host == "jobs.ashbyhq.com" and parts:
        root = f"https://{host}/{parts[0]}"
    elif host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and parts:
        root = f"https://jobs.smartrecruiters.com/{parts[0]}"
    elif host == "apply.workable.com" and parts and parts[0].lower() not in ("j", "api"):
        root = f"https://{host}/{parts[0]}"
    elif host == "apply.workable.com" and str(job.get("id") or "").startswith("wk-"):
        # a short link (apply.workable.com/j/<code>) has no account in it: the account slug is in my job id
        slug = str(job["id"])[3:].rsplit("-", 1)[0]
        root = f"https://{host}/{slug}" if re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", slug or "") else None
    elif host.endswith((".recruitee.com", ".teamtailor.com", ".pinpointhq.com", ".bamboohr.com")):
        root = f"https://{host}"
    elif host.endswith("myworkdayjobs.com") and parts:
        site = [x for x in parts if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)][:1]
        root = f"https://{host}/{site[0]}" if site else f"https://{host}"
    elif "oraclecloud.com" in host and "sites" in parts:
        i = parts.index("sites")
        root = f"https://{host}/" + "/".join(parts[:i + 2])
    elif host.endswith("amazon.jobs"):
        root = "https://www.amazon.jobs"
    elif host.endswith(_MULTI_TENANT_HOSTS):  # one host, many employers: keep the employer's own board path
        root = f"https://{host}/{'/'.join(parts[:2])}" if len(parts) >= 2 and parts[0] in ("job-board", "jobs",
                                                                                          "company") else None
    elif host and parts and parts[0].lower() in _CAREERS_PATHS and not any(a in host for a in _AGGREGATORS) \
            and "nhs.uk" not in host and "teaching-vacancies" not in host:
        root = f"{p.scheme or 'https'}://{host}/{parts[0]}"  # brex.com/careers/123 -> brex.com/careers
    elif host and not any(a in host for a in _AGGREGATORS) and "nhs.uk" not in host and "teaching-vacancies" not in host \
            and not host.endswith(_MULTI_TENANT_HOSTS) and re.search(r"careers?|jobs|talent|recruit|work(?:for|with|at)|join", host):
        root = f"{p.scheme or 'https'}://{host}"
    if root:
        return {"label": f"{company or 'Employer'} careers page", "link": root}
    kind = employer_kind(company, str(job.get("source") or ""), "", url)
    if kind == "school":
        return {"label": f"Find {company or 'the school'}'s website", "link": _search_link(f'"{company}" school')}
    q = f'"{company}" recruitment team' if kind == "nhs" else f'"{company}" careers recruitment team'
    return {"label": f"Find {company or 'the employer'}'s recruitment team", "link": _search_link(q)}


def contact_titles(kind: str, role: str = "", company: str = "") -> list[tuple[str, str]]:
    """-> [(button label, LinkedIn keywords after the company)], most useful first."""
    role = str(role or "")
    if kind == "nhs":
        second = ("Practice managers", "practice manager") if re.search(
            r"practice|surgery|medical centre|health centre", company, re.I) else (
            ("Ward managers", "ward manager") if _NURSE_ROLE_RE.search(role) else ("Service managers", "manager"))
        return [("Recruitment team", "recruitment"), second]
    if kind == "school":
        return [("Headteachers", "headteacher"), ("School business managers", "school business manager")]
    if kind == "care":
        return [("Registered managers", "registered manager"), ("Recruitment team", "recruitment")]
    if kind == "retail":
        return [("Talent acquisition", "talent acquisition"), ("Store managers", "store manager")]
    if kind == "hospitality":
        hm = ("Head chefs", "head chef") if re.search(r"chef|cook|kitchen", role, re.I) else (
            "General managers", "general manager")
        return [("Talent acquisition", "talent acquisition"), hm]
    if kind == "tech":
        hm = hiring_manager_titles(role)[0] if role else "Hiring Manager"
        rec = "technical recruiter" if _TECH_RE.search(role) else "recruiter"
        return [("Recruiters", rec), (_plural(hm), hm)]
    hm = hiring_manager_titles(role)[0] if role else "Hiring Manager"
    return [("Recruiters & talent team", "recruiter OR talent"), (_plural(hm), hm.lower())]


def _plural(title: str) -> str:
    """'Head of Design' -> 'Heads of Design'; 'Engineering Manager' -> 'Engineering Managers'; 'CTO' -> 'CTOs'."""
    words = title.split()
    if " of " in f" {title} ":
        words[0] += "s"
    elif words:
        words[-1] += "s"
    return " ".join(words)


_TITLE_NOISE_RE = re.compile(r"\s*\((?:[mwfdx]\s*/\s*){1,3}[mwfdx]\)|\s*\[[^\]]*\]|\s*[-–|:]?\s*\bID\s*[:#]?\s*\d+\b|"
                             r"\s*\((?:all genders|f/m/d|m/f/d|w/m/d|m/w/d|h/f)\)", re.I)


def clean_title(title: str) -> str:
    """'UX/UI Designer (m/w/d) – E-Commerce & CRO' -> 'UX/UI Designer'; 'Teacher-ID:1078504' -> 'Teacher'."""
    t = _TITLE_NOISE_RE.sub("", str(title or ""))
    if len(t) > 40:
        # 'New Store Opening - Customer Assistant - Speke': keep the part that names a job, not the first part
        parts = [p for p in re.split(r"\s+[–|]\s+|\s+-\s+(?=[A-Z])", t) if p.strip()] or [t]
        from matcher import _looks_like_role
        t = next((p for p in parts if _looks_like_role(re.sub(r"[^\w\s]", " ", p))), parts[0])
    # 'Junior Brand Designer, UK', 'Brand Designer, Web': a short qualifier after a complete job title
    m = re.match(r"^(.*\b[A-Za-z]+)\s*,\s*([A-Za-z&/ ]{1,20})$", t.strip())
    if m and len(m.group(2).split()) <= 2:
        import places
        q = m.group(2).strip()
        if re.fullmatch(r"(?i)uk|us|usa|eu|emea|apac|europe|remote|hybrid|web|online|digital|global|international|"
                        r"north|south|east|west|midlands", q) or places.is_country(q) or places.coords(q):
            t = m.group(1)
    return re.sub(r"\s+", " ", t).strip(" -–|,")


def _clip(s: str, n: int) -> str:
    """Cut at a word boundary (no ellipsis: the note must read as a normal sentence)."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if len(s) > n and "," in s and len(s.split(",")[0]) <= n:
        return s.split(",")[0].strip()  # "Eden Boys' Academy, Birmingham East" -> "Eden Boys' Academy"
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(" ,-–·&(")


_NOTE_LEVEL_WORDS = {"junior", "senior", "graduate", "entry", "level", "lead", "trainee", "newly", "qualified",
                     "experienced"}  # 'junior graphic designer' matches a 'Graphic Designer' ad


def outreach_message(job_title: str, company: str, skill: str | None = None, role: str | None = None,
                     kind: str = "general", limit: int = 300, *, user_skill: str | None = None,
                     level: str | None = None) -> str:
    """A short, warm, professional note (<= limit chars, fits a LinkedIn connection note). No flattery.
    skill: one the ad asks for and the user has; user_skill: the user's own top skill (said softly, as it isn't
    confirmed in the ad); level 'entry': never claims experience in the role (graduates, career changers)."""
    title = _clip(clean_title(job_title or role or "") or str(role or "this"), 60) or "this"
    company = _clip(company or "your team", 45)
    if skill:
        bring = f"I bring hands-on {_clip(skill, 30)} experience"
    elif user_skill:
        bring = f"I work with {_clip(user_skill, 30)} and I'd like to put it to use in your team"
    elif level == "entry" and role:
        bring = "I'm early in my career, keen to learn, and this role is exactly what I'm looking for"
    elif role:
        r = _clip(role, 35)
        r = r[:1].lower() + r[1:] if not r[:2].isupper() else r  # 'Graphic designer' -> 'graphic designer', keep 'UX'
        words = [w for w in re.findall(r"[a-z]{3,}", r.lower()) if w not in _NOTE_LEVEL_WORDS]
        from matcher import _looks_like_role
        person = _looks_like_role(r.split()[-1]) if r.split() else False  # 'chef' is a person, 'retail' a field
        if not person:
            bring = f"I'm interested in {r} work and this role stands out to me"
        elif all(re.search(rf"\b{w}", str(job_title or "").lower()) for w in words):
            bring = f"I have experience as {'an' if r[:1].lower() in 'aeio' else 'a'} {r}"
        else:  # 'Teacher of Music' for a primary teacher: never claim experience in a job they didn't name
            bring = f"I'm looking for {r} roles and this one stands out to me"
    else:
        bring = "I'd like to bring my experience to the team"
    ask = {
        "nhs": "Would you be open to a short informal chat about the team?",
        "school": "Would it be possible to arrange a short call or a visit to the school?",
        "care": "Could you tell me the best way to arrange a chat about the role?",
        "retail": "Could you tell me the best way to follow up on my application?",
        "hospitality": "Could you tell me the best way to follow up on my application?",
    }.get(kind, "Could you point me to the right person to speak with about it?")
    msg = f"Hi, I'm applying for the {title} role at {company}. {bring}. {ask} Thank you, [Your name]"
    if len(msg) > limit:
        msg = f"Hi, I'm applying for the {title} role at {company}. {bring}. Could we have a short chat? Thanks, [Your name]"
    if len(msg) > limit:
        msg = f"Hi, I'm applying for the {_clip(title, 40)} role at {_clip(company, 30)}. Could we have a short chat? Thanks, [Your name]"
    return msg[:limit]


def top_skill(job: dict[str, Any], skills: list[str] | None = None) -> str | None:
    """The user's best skill FOR THIS JOB: the job's matched_skills first, else a user skill the advert mentions.
    Never a skill the job doesn't ask for (no 'hands-on SQL' in a note to a school)."""
    matched = [str(s).strip() for s in (job.get("matched_skills") or []) if str(s or "").strip()]
    if matched:
        return matched[0]
    hay = f"{job.get('title') or ''} {job.get('description') or ''}"
    for s in skills or []:
        s = str(s or "").strip()
        if s and re.search(rf"(?<![\w+#]){re.escape(s)}(?![\w+#])", hay, re.I):
            return s
    return None


def contacts_for_jobs(jobs: list[dict[str, Any]] | None, *, role: str | None = None,
                      skills: list[str] | None = None, limit: int = 3, level: str | None = None) -> list[dict[str, Any]]:
    """Who to contact at each of the user's top jobs, and how. Links only: nothing is fetched or stored.

    jobs: ranked job dicts (title, company, url, source, optional matched_skills / employer_url / contact flags).
    -> [{company, job_title, job_url, kind, advert_contact: {label, link} | None, careers: {label, link},
         linkedin: [{label, link}], message}]"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for job in jobs or []:
        if not isinstance(job, dict):
            continue
        company = re.sub(r"\s+", " ", str(job.get("company") or "")).strip()
        title = re.sub(r"\s+", " ", str(job.get("title") or role or "")).strip()
        if not company or company.lower() in seen:
            continue
        seen.add(company.lower())
        url = str(job.get("url") or "")
        source = str(job.get("source") or "")
        kind = employer_kind(company, source, f"{role or ''} {title}", url)
        skill = top_skill(job, skills)
        advert = None
        if url.startswith("http") and (kind in ("nhs", "school") or job.get("contact") or job.get("has_contact")
                                       or _EMAILISH_RE.search(str(job.get("description") or ""))):
            why = {"nhs": "NHS adverts name a person for informal enquiries",
                   "school": "School adverts say who to contact about visits"}.get(
                kind, "The advert lists a contact")
            advert = {"label": "Contact named in the advert", "link": url, "note": why}
        linkedin = [{"label": f"{label} at {company}", "link": linkedin_people_url(f'"{company}" {kw}')}
                    for label, kw in contact_titles(kind, f"{role or ''} {title}", company)]
        out.append({"company": company, "job_title": title, "job_url": url, "kind": kind,
                    "advert_contact": advert, "careers": careers_link(job), "linkedin": linkedin,
                    "message": outreach_message(title, company, skill, role, kind, level=level,
                                                # a desk skill only to a desk job: never 'SQL' to a school
                                                # and never a skill the ad text I hold doesn't mention
                                                user_skill=None if skill or kind not in ("tech", "general")
                                                or len(str(job.get("description") or "")) >= 200 else next(
                                                    (str(x) for x in (skills or []) if str(x or "").strip()), None))})
        if len(out) >= limit:
            break
    return out


def contact_markdown(contacts: list[dict[str, Any]]) -> str:
    """Markdown block for the contacts from contacts_for_jobs (one short section per job)."""
    lines: list[str] = []
    for i, c in enumerate(contacts, 1):
        lines.append(f"**{i}. {c['job_title']} · {c['company']}**")
        if c.get("advert_contact"):
            a = c["advert_contact"]
            lines.append(f"- [{a['label']}]({a['link']}): {a['note']}")
        lines.append(f"- [{c['careers']['label']}]({c['careers']['link']})")
        lines.append("- LinkedIn: " + " · ".join(f"[{l['label']}]({l['link']})" for l in c["linkedin"]))
        lines.append(f"- Message to copy: `{c['message']}`")
        lines.append("")
    return "\n".join(lines).rstrip()


def people_reply(jobs: list[dict[str, Any]] | None, *, role: str | None = None, skills: list[str] | None = None,
                 city: str | None = None, level: str | None = None) -> dict[str, Any]:
    """'Who should I contact?' for the user's top jobs. Falls back to recruiters_reply with no jobs."""
    contacts = contacts_for_jobs(jobs, role=role, skills=skills, level=level)
    if not contacts:
        out = recruiters_reply("", default_role=role, default_city=city)
        out["contacts"] = []
        return out
    title = "Job Elf · Who to contact for your top jobs"
    by_role = role_recruiters(role or contacts[0].get("job_title"), city)
    lines = [f"## {title}", "", by_role["markdown"], "",
             "### At the employers on your list",
             "For each job: who to message, where, and a short note you can copy (edit it to sound like you).", "",
             contact_markdown(contacts), "",
             "Tip: apply first, then send one note per job. Follow up once after a week.", "",
             "_Links only: Job Elf never scrapes LinkedIn or adverts and stores no personal data._"]
    return {"title": title, "markdown": "\n".join(lines), "items": contacts, "contacts": contacts,
            "role_recruiters": by_role}
