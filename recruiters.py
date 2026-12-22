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
    # the front desk of a surgery is office work, never a doctor's or nurse's job
    ("admin", re.compile(r"\b(?:gp|doctors?'?|medical|dental|surgery|veterinary|clinic|hospital)\s+(?:receptionist|secretary|administrator)", re.I)),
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
                "berlin": "de", "toronto": "ca", "sydney": "au", "washington dc": "us", "washington d.c.": "us",
                "dc": "us", "atlanta": "us", "denver": "us", "miami": "us", "dallas": "us", "houston": "us",
                "philadelphia": "us", "philly": "us", "phoenix": "us", "san diego": "us", "portland": "us",
                "minneapolis": "us"}
_CITY_ALIAS = {"city of london": "london", "central london": "london", "greater london": "london",
               "newcastle upon tyne": "newcastle", "new york city": "new york", "nyc": "new york",
               "manhattan": "new york", "sf": "san francisco", "la": "los angeles", "hove": "brighton", "brighton and hove": "brighton",
               "washington dc": "washington", "washington d.c.": "washington", "dc": "washington", "philly": "philadelphia",
               "stoke": "stoke-on-trent", "stoke on trent": "stoke-on-trent"}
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


_FREE_MAIL = re.compile(r"@(?:g(?:oogle)?mail|yahoo|ymail|hotmail|outlook|live|msn|icloud|me|mac|aol|proton(?:mail)?|"
                        r"gmx|btinternet|sky|virginmedia|talktalk|mail)\.", re.I)
_INBOX_WORDS = re.compile(r"info|hello|hi|jobs?|enquir|inquir|careers?|recruit|admin|office|team|contact|temps?|perms?|"
                          r"care|nurs|health|educat|teach|school|support|desk|branch|staff|hire|hiring|apply|cv|talent|"
                          r"candidates?|clients?|sales|finance|account|legal|tech|it|industrial|driv|logistic|catering|"
                          r"hospitality|retail|office|professional|search|resourc|uk|us|gb|london|north|south|east|west|central|"
                          r"market|metro|region|area|cp|cad|cof|devon|cornwall|kent|surrey|essex|sussex|yorkshire|midlands|"
                          r"[a-z]{2}\d*|.*\d.*", re.I)


def is_personal_email(addr: str | None, names: tuple[str, ...] | list[str] = ()) -> bool:
    """True for an individual's inbox (jane.smith@agency, jsmith@agency when Jane Smith is listed, any free-mail
    address). Branch and desk inboxes the agency publishes (leeds@, info@, birmingham.care@, 3219-br@) are fine."""
    a = (addr or "").strip().lower()
    if "@" not in a:
        return False
    if _FREE_MAIL.search(a):
        return True
    local = a.split("@", 1)[0]
    for n in names:
        parts = [p for p in re.split(r"[^a-z]+", _fold(n)) if len(p) > 1]
        if len(parts) >= 2 and (local.startswith(parts[0]) or local.endswith(parts[-1]) or
                                local in (parts[0][0] + parts[-1], parts[0] + parts[-1][0])):
            return True
    bits = [b for b in re.split(r"[._-]+", local) if b]
    if len(bits) == 2 and all(re.fullmatch(r"[a-z]{2,}", b) for b in bits):
        try:
            import places
            known = any(places.coords(b) for b in bits + [" ".join(bits)])
        except Exception:
            known = False
        known = known or any(k.split(":", 1)[-1] in (bits[0], " ".join(bits)) for k in _data().get("city_coords", {}))
        return not (known or any(_INBOX_WORDS.fullmatch(b) for b in bits))
    return False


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
    if re.search(r"\b(?:veterinar\w*|vet)\b(?!.*(?:reception|secretar|admin))|\btree surgeon", r, re.I):
        return None  # no agency here hires vets or tree surgeons: say so, never a hospital's desk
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
            c = places.coords(city) or places.coords(key)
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


def _people(e: dict[str, Any]) -> list[dict[str, Any]]:
    """Consultants the agency's own site lists for this desk and office: name, desk, title, agency profile page."""
    desk = _short(e["specialism"])
    return [{"name": p["name"], "desk": desk, "title": p.get("title"), "profile_url": p.get("profile_url"),
             "source_url": p["source_url"], "checked": p.get("checked")}
            for p in e.get("people") or [] if p.get("name") and p.get("source_url")]


def _item(e: dict[str, Any], match: str, why: str) -> dict[str, Any]:
    return {"agency": e["agency"], "specialism": e["specialism"], "family": e["family"],
            "town": e.get("town"), "match": match, "why": why, "desk": _short(e["specialism"]),
            "email": e.get("email"), "team_url": e.get("team_url"), "people": _people(e),
            "label": f"Open {e['agency']} {e['specialism']}",
            "link": e["link"], "link_kind": e.get("link_kind", "desk"), "jobs_url": e.get("desk_url"),
            "office_url": e.get("office_url"), "phone": e.get("phone"), "address": e.get("address"),
            "contact_url": e.get("contact_url"), "verified": e.get("verified")}


# Designers: creative/digital desks first (also a marketing agency's design desk), then IT desks that hire UX.
_DESIGN_ROLE = re.compile(r"\b(?:ux|ui|user experience|user interface|interaction|product|visual|graphic|web|digital)\s*"
                          r"(?:/\s*ui\s*)?design", re.I)
_DESIGN_DESK = re.compile(r"design|creative|digital|\bux\b|\bui\b", re.I)
_CREATIVE_DESK = re.compile(r"design|creative|\bux\b|\bui\b", re.I)


# Three professions that a general 'health' or 'care' desk often doesn't place. (key, role, what the desk must say it
# hires, the button's word, the card's word for the agencies). An agency can also have its own page for the
# profession (data: profession_pages, each one opened and read): that page is then the link, never its nursing page.
_PROFESSIONS = [
    ("pharmacist", re.compile(r"pharmac(?:ist|y)|dispens(?:er|ing)", re.I), re.compile(r"pharmac(?:y|ist)", re.I), "Pharmacy", "pharmacy"),
    ("doctor", re.compile(r"^(?!.*(?:receptionist|nurse|dental|veterinar|\bvet\b|\btree\b|secretar|administrator|practice manager|\bassistant)).*(?:\bdoctor|\bgp\b|general practitioner|physician(?!\s+(?:assistant|associate))|\bsurgeon|psychiatrist|anaesthetist)", re.I),
     re.compile(r"\bdoctors?\b|physician|\bgps?\b", re.I), "Doctors", "doctor"),
    ("social_worker", re.compile(r"\bsocial work(?:er)?s?\b", re.I), re.compile(r"\bsocial work(?:ers?)?\b", re.I), "Social work", "social work"),
]
# A desk for care staff only: never for a qualified social worker ('social care workers' is a different job in Ireland)
_CARE_STAFF_DESK = re.compile(r"support workers?|care workers?|care staff|care at home|home care|caregiver|personal care|complex[ -]care|"
                              r"care & support", re.I)

# Qualified roles go only to desks for that profession: never a doctor or a social worker to a care-staff desk.
_DESK_NEEDS = [
    # a dentist, physiotherapist or paramedic never goes to a desk for nurses and care assistants only
    (re.compile(r"\bdentist|dental surgeon|physio|radiograph|occupational therap|paramedic|podiatr|dietiti|speech and language", re.I),
     re.compile(r"allied|\bahps?\b|\bhscp\b|dent|therap|healthcare(?! assistant)|medic|\bhealth\b(?! aide)|\bnhs\b", re.I)),
    # work on a building site goes to a construction or trades desk, never a general 'skilled technical' one
    (re.compile(r"bricklay|plaster|roofer|scaffold|labourer|laborer|groundwork|\btiler|carpent|joiner|decorator|builder|glazier|construction", re.I),
     re.compile(r"construct|trade|build|property|labour", re.I)),
    (re.compile(r"^(?!.*(?:nursery|early years|childcare)).*\b(?:teacher|teaching|lecturer|tutor)", re.I),
     re.compile(r"teach|educat|school|tutor|academ|supply|\bsen\b|lectur", re.I)),
    (re.compile(r"\bnurse|\bnursing|midwi", re.I), re.compile(r"nurs|health|medic|clinic|nhs|midwi|care", re.I)),
]


def _profession(role_text: str | None) -> tuple | None:
    return next((p for p in _PROFESSIONS if p[1].search(str(role_text or ""))), None)


def _profession_page(e: dict[str, Any], prof: tuple | None) -> str | None:
    """The agency's own page for this profession ('Pulse' + doctor -> its doctors page), if it has one."""
    return ((_data().get("profession_pages") or {}).get(prof[0]) or {}).get(e["agency"]) if prof else None


def _desk_fits(e: dict[str, Any], role_text: str) -> bool:
    spec = str(e.get("specialism") or "")
    prof = _profession(role_text)
    if prof:
        if _profession_page(e, prof) or prof[2].search(spec):
            return True
        # a general social care desk hires social workers too, but one for care staff doesn't
        return (prof[0] == "social_worker" and bool(re.search(r"social care", spec, re.I))
                and not _CARE_STAFF_DESK.search(f"{spec} {e.get('link')}"))
    return all(desk.search(spec) for role, desk in _DESK_NEEDS if role.search(role_text))


def _desk_pref(e: dict[str, Any], role_text: str) -> int:
    """0 when the desk's own label names this kind of job (a 'Payroll' desk for a payroll clerk, a 'Creative &
    design' desk for a UX designer), else 1."""
    spec = str(e.get("specialism") or "")
    prof = _profession(role_text)
    if prof:
        return 0 if _profession_page(e, prof) or prof[2].search(spec) else 1
    if _DESIGN_ROLE.search(role_text) and _DESIGN_DESK.search(spec):
        return 0
    words = {w[:6] for w in re.findall(r"[a-z]{5,}", role_text.lower())} - {"assis", "assist", "senio", "junio", "manag"}
    return 0 if any(w in spec.lower() for w in words) else 1


def _for_profession(e: dict[str, Any], prof: tuple, fam: str) -> dict[str, Any]:
    """The entry as this profession should see it: its own page as the link and its own word on the button. Named
    consultants and the desk inbox stay only when the desk's label names the profession."""
    page, names_it = _profession_page(e, prof), bool(prof[2].search(str(e.get("specialism") or "")))
    if not (page or names_it):
        return e
    out = dict(e, _desk=f"{prof[3]} desk", _word=prof[3], family=fam)
    if page:
        out.update(link=page, desk_url=page, link_kind="desk", people=[], specialism=prof[3])
    return out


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
    design = bool(_DESIGN_ROLE.search(role_text or ""))
    prof = _profession(role_text)
    # a UX/UI designer (a tech role) may also go to a marketing agency's creative & design desk
    pool = [e for e in entries() if (e["family"] == fam or design and fam == "tech" and e["family"] == "marketing"
            and _CREATIVE_DESK.search(str(e.get("specialism") or ""))) and e.get("country", "uk") == ckey
            and e.get("link") and not is_search_url(e["link"]) and _desk_fits(e, role_text or "")]
    if not pool:
        return []
    if prof:
        pool = [_for_profession(e, prof, fam) for e in pool]
    want = _fold(city)
    place = (city or "").strip()
    place = place.title() if place.islower() else place
    breadth = _breadth()
    ranked: list[tuple] = []
    if want:
        here = _coords(city, ckey)
        for e in pool:
            spec = e.get("_desk") or _short(e["specialism"])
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
            spec = e.get("_desk") or _short(e["specialism"])
            if e.get("national"):
                ranked.append((0, breadth.get(e["agency"], 99), 0.0, e, "national",
                               f"{spec}, {_COUNTRY_WIDE.get(ckey, 'nationwide')} team"))
            elif e.get("desk_url"):  # a branch agency: its national desk page, never one town's branch
                ranked.append((1, breadth.get(e["agency"], 99), 0.0, dict(e, link=e["desk_url"], link_kind="desk"),
                               "national", f"{spec}, branches across the country"))
    if design and len({t[3]["agency"] for t in ranked if _desk_pref(t[3], role_text or "") == 0}) >= 3:
        ranked = [t for t in ranked if _desk_pref(t[3], role_text or "") == 0]  # enough design desks: only those
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for *_, e, match, why in sorted(ranked, key=lambda t: (t[0], _desk_pref(t[3], role_text or ""), t[1], t[2])):
        if e["agency"] not in seen:
            seen.add(e["agency"])
            it = dict(_item(e, match, why), focus="design" if design else None)
            out.append(dict(it, desk=e["_desk"], desk_word=e["_word"]) if e.get("_desk") else it)
    return out[:limit]


def recruiters_summary(role_text: str | None, city: str | None = None, country: str | None = None,
                       limit: int = 8) -> dict[str, Any]:
    """recruiters_for plus an honest one-line message for the card ('Only 2 verified agencies ...')."""
    fam = role_family(role_text)
    items = recruiters_for(role_text, city, country, limit) if fam else []
    field = _data()["families"].get(fam, "this kind of") if fam else "this kind of"
    field = field[:1].lower() + field[1:]  # 'health & nursing', 'tech & IT'
    prof = _profession(role_text) if fam else None
    field = prof[4] if prof else field  # 'pharmacy agencies', never 'health & nursing agencies' for a pharmacist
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

