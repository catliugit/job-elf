"""Recruitment agencies for a kind of job in a place: a short list of real, named agencies that specialise in the
role's field and have an office in (or cover) the city, each with a direct link to that agency's jobs page for the
field and its public branch phone / page. Data: data/recruiters.json (curated, every link checked; re-check with
scripts/check_recruiter_links.py). Agencies' public pages only: no individuals, nothing fetched at run time.

    recruiters_for("Staff nurse", "Birmingham", "United Kingdom")
    -> [{agency, specialism, family, town, match: local|nearby|national, note, label, jobs_url, jobs_scope,
         office_url, phone, address, contact_url, verified}, ...]
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parent / "data" / "recruiters.json"
NEAR_MILES = 25.0   # an office this close covers the city ('Sunderland office, 11 miles from Newcastle')
LOCAL_MILES = 8.0   # this close counts as in the city

# (family, matcher) in order: the first that matches wins. Care before health ('healthcare assistant' is care
# work), education before health ('nursery nurse'), data before science ('data scientist'), tech before
# engineering ('software engineer'), retail before sales ('sales assistant'), trades before engineering
# ('maintenance engineer'), every desk family before admin ('legal secretary', 'HR administrator').
ROLE_FAMILIES: list[tuple[str, re.Pattern]] = [
    # words that would fall into the wrong family below: 'data entry' is office work (not data), 'health and
    # safety' / HSE is a site and construction desk (not health care)
    ("admin", re.compile(r"data (?:entry|input|clerk|administrator)", re.I)),
    ("trades", re.compile(r"health (?:and|&) safety|\bhse\b|\bsheq\b|\bhsqe\b", re.I)),
    ("social_care", re.compile(r"social work|carer|care (?:assistant|worker|giver|coordinator|manager)|caregiver|"
                               r"support worker|healthcare assistant|health care assistant|\bhca\b|domiciliary|"
                               r"care home|personal care|residential care|home care|\bcare\b$", re.I)),
    ("education", re.compile(r"teach|tutor|lectur|\bsenco\b|\bsen\b|school|classroom|cover supervisor|nursery|"
                             r"early years|childcare|child care|nanny|preschool|invigilat|head ?teacher|education",
                             re.I)),
    ("health", re.compile(r"nurs|midwi|doctor|\bgp\b|physician|surgeon|physio|paramedic|radiograph|pharmacist|"
                          r"pharmacy (?:assistant|technician)|occupational therap|dentist|dental|clinical (?:lead|"
                          r"nurse|practitioner)|phlebotom|sonograph|optometr|therapist|healthcare|\bnhs\b|health",
                          re.I)),
    ("data", re.compile(r"\bdata\b|analytics|\bbi\b|business intelligence|machine learning|\bml\b|insight analyst|"
                        r"statistic", re.I)),
    ("science", re.compile(r"scientist|\blab\b|laborator|chemist|biolog|pharmaceutical|\bpharma\b|biotech|"
                           r"life science|clinical research|clinical trial|\bqc\b|quality control analyst|"
                           r"formulation|regulatory affairs|science", re.I)),
    ("tech", re.compile(r"software|developer|devops|\bsre\b|front ?end|back ?end|full ?stack|cloud|cyber|"
                        r"\bit\b|helpdesk|service desk|tester|\bqa\b|programmer|network engineer|"
                        r"systems? (?:engineer|admin)|web dev|tech support|technical support|\bux\b|\bui\b", re.I)),
    ("legal", re.compile(r"legal|lawyer|solicitor|paralegal|barrister|attorney|conveyanc|litigat", re.I)),
    ("finance", re.compile(r"account(?:ant|ancy|ing|s (?:assistant|payable|receivable|clerk|manager|officer))|"
                           r"bookkeep|financ|payroll|audit|\btax\b|credit control|actuar|purchase ledger|"
                           r"sales ledger|treasury", re.I)),
    ("hr", re.compile(r"\bhr\b|human resources|people (?:partner|advisor|manager|officer)|talent acquisition|"
                      r"recruit|learning and development|\bl&d\b", re.I)),
    ("marketing", re.compile(r"marketing|\bseo\b|content|social media|\bbrand|\bpr\b|public relations|"
                             r"communications|copywrit|graphic design|designer|creative|art director|digital media",
                             re.I)),
    ("customer_service", re.compile(r"customer service|call cent(?:re|er)|contact cent(?:re|er)|customer success|"
                                    r"customer (?:support|advis|care)|client services", re.I)),
    ("retail", re.compile(r"retail|\bshop\b|store|cashier|sales (?:assistant|advisor|associate)|"
                          r"customer assistant|merchandis|checkout|shelf|stock (?:assistant|controller)", re.I)),
    ("sales", re.compile(r"\bsales\b|account (?:manager|executive)|business development|\bbdr\b|\bsdr\b|"
                         r"telesales|estate agent|lettings", re.I)),
    ("hospitality", re.compile(r"chef|\bcook\b|kitchen|waiter|waitress|waiting staff|barista|bartender|bar staff|"
                               r"\bbar\b|hotel|hospitality|housekeep|front of house|restaurant|catering|"
                               r"kitchen porter|sommelier|events staff", re.I)),
    ("logistics", re.compile(r"warehouse|picker|packer|forklift|driver|driving|courier|delivery|logistics|\bhgv\b|"
                             r"\blgv\b|supply chain|fulfil|transport|dispatch|despatch", re.I)),
    ("trades", re.compile(r"electrician|plumb|carpent|joiner|bricklay|plaster|labourer|construction|builder|"
                          r"site manager|roofer|welder|scaffold|decorator|gas engineer|heating engineer|hvac|"
                          r"maintenance|groundwork|tiler|glazier|quantity surveyor|trades?(?:man|person)?\b", re.I)),
    ("engineering", re.compile(r"engineer|technician|draughts|\bcad\b|mechanical|electrical|civil|manufactur|"
                               r"production manager|quality engineer", re.I)),
    ("admin", re.compile(r"admin|receptionist|secretar|office manager|personal assistant|\bpa\b|"
                         r"executive assistant|data entry|clerk|\boffice\b|coordinator", re.I)),
]

_COUNTRY = {"united kingdom": "uk", "uk": "uk", "great britain": "uk", "britain": "uk", "england": "uk",
            "scotland": "uk", "wales": "uk", "northern ireland": "uk", "ireland": "ie", "republic of ireland": "ie",
            "united states": "us", "usa": "us", "us": "us", "germany": "de", "canada": "ca", "australia": "au"}
_ABROAD_CITY = {"dublin": "ie", "new york": "us", "new york city": "us", "nyc": "us", "manhattan": "us",
                "brooklyn": "us", "seattle": "us", "bellevue": "us", "san francisco": "us", "sf": "us",
                "oakland": "us", "los angeles": "us", "la": "us", "chicago": "us", "austin": "us", "boston": "us",
                "berlin": "de", "toronto": "ca", "sydney": "au"}
_CITY_ALIAS = {"city of london": "london", "central london": "london", "greater london": "london",
               "newcastle upon tyne": "newcastle", "new york city": "new york", "nyc": "new york",
               "manhattan": "new york", "sf": "san francisco", "la": "los angeles", "hove": "brighton", "brighton and hove": "brighton"}
_COUNTRY_WIDE = {"uk": "UK-wide", "ie": "Ireland-wide", "us": "US-wide", "de": "Germany-wide", "ca": "Canada-wide",
                 "au": "Australia-wide"}


_SEARCH_HOSTS = re.compile(r"(?:^|\.)(?:linkedin|google|indeed|bing|duckduckgo|glassdoor|yahoo)\.", re.I)
_SEARCH_PATH = re.compile(r"search|jobsuche|/results\b", re.I)
_SEARCH_KEYS = {"q", "query", "keyword", "keywords", "kw", "location", "place", "loc", "s", "k", "l", "search",
                "what", "where", "_sectors", "sector", "specialism", "_specialism", "_job_specialism", "tags",
                "jobtype", "radius", "postcode", "team"}


def is_search_url(url: str | None) -> bool:
    """True for a search page (LinkedIn/Google/Indeed, any '/search' path, '?q=' / '?location=' style filters):
    the user wants a real agency page, never a search to run."""
    import urllib.parse
    u = urllib.parse.urlsplit(str(url or ""))
    if _SEARCH_HOSTS.search(u.netloc) or _SEARCH_PATH.search(u.path) or u.fragment.startswith("/"):
        return True
    return any(k.lower() in _SEARCH_KEYS for k in urllib.parse.parse_qs(u.query, keep_blank_values=True))


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(DATA.read_text())


def entries() -> list[dict[str, Any]]:
    """Every verified, working entry in the dataset."""
    return [e for e in _data()["entries"] if not e.get("broken")]


def role_family(role_text: str | None) -> str | None:
    """'Staff nurse' -> 'health', 'Sous chef' -> 'hospitality', 'Data analyst' -> 'data'; None if unclear.
    A family key itself ('finance', 'social care') is accepted too."""
    r = re.sub(r"\s+", " ", str(role_text or "")).strip()
    if not r:
        return None
    key = r.lower().replace(" ", "_").replace("-", "_")
    if key in _data()["families"]:
        return key
    for fam, pat in ROLE_FAMILIES:
        if pat.search(r):
            return fam
    return None


def _fold(s: str | None) -> str:
    s = re.sub(r"\s+", " ", str(s or "").strip().lower().replace("-", " "))
    s = re.sub(r"^the ", "", s)
    s = re.sub(r",.*$", "", s)  # 'Leeds, West Yorkshire' -> 'leeds'
    return _CITY_ALIAS.get(s, s)


def _country_key(country: str | None, city: str | None) -> str:
    c = _fold(country)
    if c in _COUNTRY:
        return _COUNTRY[c]
    if c:  # a country we hold no agencies for
        try:
            import places
            canon = places.canonical_country(c)
        except Exception:
            canon = None
        return _COUNTRY.get(canon or "", "other")
    return _ABROAD_CITY.get(_fold(city), "uk")


def _coords(city: str, ckey: str = "uk") -> tuple[float, float] | None:
    """(lat, lon) of the user's city: places.py for the UK, the dataset's own table for other countries."""
    key = _fold(city)
    if ckey == "uk":
        try:
            import places
            c = places.coords(city)
            if c:
                return c
        except Exception:
            pass
    c = _data().get("city_coords", {}).get(f"{ckey}:{key}")
    if c:
        return c[0], c[1]
    for e in _data()["entries"]:  # an office town the dataset knows
        if e.get("lat") is not None and e.get("country", "uk") == ckey and _fold(e.get("city")) == key:
            return e["lat"], e["lon"]
    return None


def _miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


@lru_cache(maxsize=1)
def _breadth() -> dict[str, int]:
    """How many families each agency covers: specialists (few) are listed before big generalists (many)."""
    fams: dict[str, set] = {}
    for e in entries():
        fams.setdefault(e["agency"], set()).add(e["family"])
    return {a: len(f) for a, f in fams.items()}


def _short(spec: str) -> str:
    """'Nurses (RGN/RMN), healthcare assistants' -> 'Nurses desk'; 'Retail' -> 'Retail desk'; never 'desk desk'."""
    s = re.split(r"\s*[(,:;]\s*", str(spec or "").strip())[0].strip() or "Specialist"
    return s if re.search(r"\b(?:desk|team)\b", s, re.I) else f"{s} desk"


def _item(e: dict[str, Any], match: str, why: str) -> dict[str, Any]:
    return {"agency": e["agency"], "specialism": e["specialism"], "family": e["family"],
            "town": e.get("town"), "match": match, "why": why,
            "label": f"Open {e['agency']} {e['specialism']}",
            "link": e["link"], "link_kind": e.get("link_kind", "desk"), "jobs_url": e.get("desk_url"),
            "office_url": e.get("office_url"), "phone": e.get("phone"), "address": e.get("address"),
            "contact_url": e.get("contact_url"), "verified": e.get("verified")}


def _covers(e: dict[str, Any], want: str) -> bool:
    return any(_fold(c) == want for c in e.get("covers") or [])


def recruiters_for(role_text: str | None, city: str | None = None, country: str | None = None,
                   limit: int = 8) -> list[dict[str, Any]]:
    """Agencies with a desk for this kind of job AND an office in the city, within 25 miles of it, or an explicit
    'covers <city>' in the data. Never padded: fewer (or none) when nothing verified matches.

    With no city: the field's country-wide desks, then branch agencies' national desk pages for the field."""
    fam = role_family(role_text)
    if not fam:
        return []
    ckey = _country_key(country, city)
    pool = [e for e in entries() if e["family"] == fam and e.get("country", "uk") == ckey and e.get("link")
            and not is_search_url(e["link"])]
    if not pool:
        return []
    want = _fold(city)
    place = (city or "").strip()
    place = place.title() if place.islower() else place
    breadth = _breadth()
    ranked: list[tuple] = []
    if want:
        here = _coords(city, ckey)
        for e in pool:
            spec = _short(e["specialism"])
            # a country-wide desk with its office in (or near) the city counts like any local branch
            if e.get("city") and _fold(e.get("city")) == want:
                ranked.append((0, breadth.get(e["agency"], 99), 0.0, e, "local", f"{spec}, {e.get('town')} office"))
            elif here and e.get("lat") is not None:
                d = _miles(here, (e["lat"], e["lon"]))
                if d <= LOCAL_MILES:
                    ranked.append((0, breadth.get(e["agency"], 99), d, e, "local", f"{spec}, {e.get('town')} office"))
                elif d <= NEAR_MILES:
                    ranked.append((1, d, breadth.get(e["agency"], 99), e, "nearby",
                                   f"{spec}, {e.get('town')} office ({round(d)} miles from {place})"))
            elif _covers(e, want):
                ranked.append((2, breadth.get(e["agency"], 99), 0.0, e, "covers",
                               f"{spec}, covers {place}" + (f" (team in {e['town']})" if e.get("town") else "")))
    else:
        for e in pool:
            spec = _short(e["specialism"])
            if e.get("national"):
                ranked.append((0, breadth.get(e["agency"], 99), 0.0, e, "national",
                               f"{spec}, {_COUNTRY_WIDE.get(ckey, 'nationwide')} team"))
            elif e.get("desk_url"):  # a branch agency: its national desk page, never one town's branch
                ranked.append((1, breadth.get(e["agency"], 99), 0.0, dict(e, link=e["desk_url"], link_kind="desk"),
                               "national", f"{spec}, branches across the country"))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for *_, e, match, why in sorted(ranked, key=lambda t: t[:3]):
        if e["agency"] not in seen:
            seen.add(e["agency"])
            out.append(_item(e, match, why))
    return out[:limit]


def recruiters_summary(role_text: str | None, city: str | None = None, country: str | None = None,
                       limit: int = 8) -> dict[str, Any]:
    """recruiters_for plus an honest one-line message for the card ('Only 2 verified agencies ...')."""
    fam = role_family(role_text)
    items = recruiters_for(role_text, city, country, limit) if fam else []
    field = _data()["families"].get(fam, "this kind of") if fam else "this kind of"
    field = field[:1].lower() + field[1:]  # 'health & nursing', 'tech & IT'
    where = f" in or near {city}" if city else ""
    if not fam:
        msg = "I couldn't tell which field this job is in, so I'm not guessing at agencies."
    elif not items:
        msg = f"I have no verified {field} agencies{where} yet, so none are shown."
    elif len(items) < 3:
        msg = f"Only {len(items)} verified {field} {'agency' if len(items) == 1 else 'agencies'}{where}."
    else:
        msg = f"{len(items)} {field} agencies{where}. Pick one and call or send your CV."
    return {"family": fam, "field": field, "items": items, "message": msg}

