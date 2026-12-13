"""Job Elf extras: tech events + people-to-contact links (stdlib only).

Events: conferences from the open confs.tech dataset (GitHub JSON, cached 24h)
plus pre-filled Luma / Meetup / Eventbrite search links the user opens.
Recruiters: one-tap LinkedIn people-search links. Job Elf never fetches or
scrapes LinkedIn and stores no personal data.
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
MAX_PEOPLE = 10

_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CACHE_LOCK = threading.Lock()

# ---------------------------------------------------------------- intent

_EVENT_WORD_RE = re.compile(
    r"\b(events?|meet-?ups?|networking|conferences?|confs?|hackathons?|workshops?|summits?|talks)\b", re.I)
# "Events manager", "events coordinator" ... = a job title, not an events request.
_EVENT_ROLE_RE = re.compile(
    r"\b(events?|conference|hackathon)\s+(manager|coordinator|co-ordinator|assistant|executive|planner|officer|"
    r"producer|director|lead|marketing|marketer|sales|specialist|organi[sz]er|associate|intern|operations|ops)\b", re.I)
_JOB_NOUN_RE = re.compile(r"\b(jobs?|roles?|positions?|vacanc(?:y|ies)|openings?|hiring|careers?|posts?)\b", re.I)
_WINDOW_RE = re.compile(r"\b(this|next)\s+(week|month)\b|\b(today|tonight|tomorrow|this weekend)\b", re.I)

_PEOPLE_RE = re.compile(
    r"\b(recruiters?|recruitment (?:agenc(?:y|ies)|consultants?)|hiring managers?|talent acquisition|headhunters?|"
    r"talent partners?)\b|\bwho\s+(?:should|do|can|could)\s+i\s+(?:contact|message|reach out to|reach|email|talk to|"
    r"speak to|connect with)\b|\bwho\s+to\s+(?:contact|message|reach out to|reach|email|connect with)\b|"
    r"\bpeople\s+to\s+(?:contact|message|reach out to)\b", re.I)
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
    r"on|in|at|near|around|the|a|an|to|of|tech|good|best|local)\b", re.I)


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


def find_conferences(role: str, city: str | None, start: dt.date, end: dt.date) -> tuple[list[dict[str, Any]], str]:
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
        if city:  # remote: online first
            return [item(r, "online") for r in online][:MAX_EVENTS], "online"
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

def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def search_links(topic: str, city: str | None, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """Luma / Meetup / Eventbrite search URLs (shapes checked live: HTTP 200 on plain GET, Dec 2026)."""
    topic = topic or "tech"
    remote = not city or city.lower() == "remote uk"
    country = country_for_city(city)
    dates = urllib.parse.urlencode({"start_date": start.isoformat(), "end_date": end.isoformat()})

    luma = "https://luma.com/discover" if remote else f"https://luma.com/{_slug(city or '')}"
    if not remote and country == "uk":
        mq = urllib.parse.urlencode({"keywords": topic, "location": f"gb--{city}", "source": "EVENTS"})
    else:
        mq = urllib.parse.urlencode({"keywords": f"{topic} {'' if remote else city}".strip(), "source": "EVENTS"})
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
        {"kind": "search", "name": f"Luma: events {'calendar' if not remote else 'discover'} ({where})", "link": luma},
        {"kind": "search", "name": f"Meetup: {topic} meetups ({where})", "link": meetup},
        {"kind": "search", "name": f"Eventbrite: {topic} events {start.isoformat()} to {end.isoformat()} ({where})",
         "link": eb},
    ]


# ---------------------------------------------------------------- replies

def events_reply(text: str, now_iso: str | None = None, *, default_role: str | None = None,
                 default_city: str | None = None) -> dict[str, Any]:
    """default_role/default_city (e.g. from the sender's last search) fill gaps in the text."""
    role, city = _parse(text)
    role, city = role or (default_role or ""), city or default_city
    start, end, label = parse_window(text, now_iso)
    topic = role or "tech"
    where = city or "anywhere"
    title = f"Job Elf · Events: {topic} · {where} · {label}"
    try:
        events, scope = find_conferences(role, city, start, end)
        failed = False
    except Exception:  # noqa: BLE001 - network down: links-only reply
        events, scope, failed = [], "none", True
    links = search_links(topic, city, start, end)

    lines = [f"## {title}", "",
             f"Conferences from the open confs.tech list + live search links for meetups "
             f"({start.isoformat()} to {end.isoformat()}).", ""]
    if events:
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
    return {"title": title, "markdown": "\n".join(lines), "items": events + links}


_TECH_RE = re.compile(r"\b(data|engineer|developer|software|devops|cloud|security|ml|ai|analyst|scientist|"
                      r"frontend|backend|full ?stack|sre|qa|python|java|javascript|it|technical|tech)\b", re.I)
_FINANCE_RE = re.compile(r"\b(finance|financial|fp&a|treasury|accountant|accounting|accounts|audit\w*|bookkeep\w*|"
                         r"tax|payroll|controller|actuar\w*)\b", re.I)
_HM_TITLES = [
    (_FINANCE_RE.pattern, ["Head of Finance", "Finance Manager"]),  # before data: a financial analyst is finance
    (r"\b(data|analyst|analytics|bi|scientist|machine learning|ml|ai)\b", ["Head of Data", "Analytics Manager"]),
    (r"\b(design|designer|ux|ui|research)\b", ["Head of Design", "Design Manager"]),
    (r"\b(engineer|developer|software|devops|sre|frontend|backend|full ?stack|platform|cloud)\b",
     ["Engineering Manager", "CTO"]),
    (r"\b(marketing|growth|seo|content|brand|social media)\b", ["Head of Marketing", "Marketing Manager"]),
    (r"\b(product)\b", ["Head of Product", "Product Director"]),
    (r"\b(sales|account|business development)\b", ["Head of Sales", "Sales Manager"]),
    (r"\b(security|cyber)\b", ["Head of Security", "CISO"]),
    (r"\b(hr|people|talent)\b", ["Head of People", "HR Director"]),
    (r"\b(operations|ops)\b", ["Head of Operations", "COO"]),
]


def hiring_manager_titles(role: str) -> list[str]:
    for pat, titles in _HM_TITLES:
        if re.search(pat, role or "", re.I):
            return titles
    return ["Hiring Manager", "Head of Department"]


def linkedin_people_url(keywords: str) -> str:
    return "https://www.linkedin.com/search/results/people/?" + urllib.parse.urlencode(
        {"keywords": keywords}, quote_via=urllib.parse.quote)


_FIELD_WORDS = {"data", "software", "marketing", "product", "sales", "finance", "hr", "it", "design", "engineering",
                "security", "cloud", "frontend", "backend", "devops", "ml", "ai", "customer", "operations", "content",
                "brand", "growth", "people", "talent", "legal", "compliance", "research", "web", "mobile", "platform"}


def recruiters_reply(text: str, companies: list[str] | None = None, *, default_role: str | None = None,
                     default_city: str | None = None) -> dict[str, Any]:
    """companies: from the sender's last results. default_role/default_city fill gaps in the text."""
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

    title = f"Job Elf · {len(items)} people to contact · {role}{' · ' + city if city else ''}"
    lines = [f"## {title}", ""]
    lines += [f"{i}. [{it['name']}]({it['link']})" for i, it in enumerate(items, 1)]
    lines += ["",
              "Tip: send a short, specific note (who you are, the role, one line on why them), "
              "and follow up once after a week. Don't mass-message.",
              "",
              "_Each link opens a LinkedIn people search in your own browser. Job Elf never scrapes LinkedIn "
              "and stores no personal data._"]
    return {"title": title, "markdown": "\n".join(lines), "items": items}
