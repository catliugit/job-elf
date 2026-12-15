"""
Job Elf matcher: parse a one-line request, fetch live jobs, rank them.

Pipeline (hard internal deadline, default 11s, so the agent's 15s SLA never cancels us):
  parse_request (regex only, no LLM) -> adzuna_search (4s, UK-wide retry if empty)
  -> keyword rank all jobs -> ONE LLM call scoring the top 8 (timeout <= 7s)
  -> on any LLM failure/timeout: keep the keyword ("quick match") ranking.

Never logs user text or CV text.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import logging
import os
import re
import time
from collections import Counter
from typing import Any, Iterable

import sources
import visa
from jobs import AdzunaConfigError, adzuna_configured, adzuna_search
from llm_client import complete_sync, resolve_llm_config

LOGGER = logging.getLogger("job_elf.matcher")

DEFAULT_DEADLINE_SECONDS = 11.0
ADZUNA_TIMEOUT_SECONDS = 4.0
LLM_MAX_SECONDS = 7.0
LLM_SAFETY_MARGIN_SECONDS = 2.0
LLM_TOP_N = 8
TOP_K = 3

_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="job-elf")

UK_CITIES = [
    "Milton Keynes", "Canary Wharf", "Stoke-on-Trent",
    "London", "Manchester", "Birmingham", "Leeds", "Bristol", "Edinburgh", "Glasgow",
    "Liverpool", "Sheffield", "Newcastle", "Nottingham", "Leicester", "Cardiff", "Belfast",
    "Southampton", "Brighton", "Cambridge", "Oxford", "Reading", "Coventry", "York", "Bath",
    "Aberdeen", "Dundee", "Norwich", "Exeter", "Plymouth", "Portsmouth", "Hull", "Bradford",
    "Derby", "Swansea", "Sunderland", "Wolverhampton", "Preston", "Luton", "Watford",
    "Guildford", "Salford", "Bournemouth", "Middlesbrough", "Ipswich", "Chester", "Inverness",
]

# Non-UK cities recognised without "in" (Adzuna/sources pick the country from these).
WORLD_CITIES = {
    "Berlin": "germany", "Munich": "germany", "Hamburg": "germany", "Paris": "france", "Amsterdam": "netherlands",
    "Dublin": "ireland", "Madrid": "spain", "Barcelona": "spain", "Lisbon": "portugal", "Milan": "italy",
    "Stockholm": "sweden", "Copenhagen": "denmark", "Zurich": "switzerland", "New York": "united states",
    "San Francisco": "united states", "Toronto": "canada", "Sydney": "australia", "Singapore": "singapore",
}
_UK_TOKENS = ("united kingdom", "uk", "england", "scotland", "wales", "northern ireland", "gb")
_REMOTE_JOB_RE = re.compile(r"\b(remote|anywhere|worldwide|work from home|wfh)\b", re.IGNORECASE)
_SENIOR_TITLE_RE = re.compile(r"\b(senior|sr|snr|lead|principal|head|staff|director|vp)\b", re.IGNORECASE)
_JUNIOR_TITLE_RE = re.compile(r"\b(junior|jr|graduate|grad|entry[- ]level|trainee|intern|internship|apprentice|apprenticeship|werkstudent\w*)\b", re.IGNORECASE)
_GENERIC_TITLE_RE = re.compile(r"\b(general application|open application|talent (?:pool|community)|various (?:roles|positions)|future opportunities|speculative)\b", re.IGNORECASE)
_LEGAL_SUFFIX_RE = re.compile(r"\b(ltd|limited|group|inc|plc|llc|uk|gmbh|ag|co|company|holdings|the)\b")

# Lowercase pattern -> display label. Used for skill extraction and gap detection.
SKILL_VOCAB = {
    "sql": "SQL", "python": "Python", "excel": "Excel", "power bi": "Power BI", "tableau": "Tableau",
    "looker": "Looker", "java": "Java", "javascript": "JavaScript", "typescript": "TypeScript",
    "react": "React", "node.js": "Node.js", "aws": "AWS", "azure": "Azure", "gcp": "GCP",
    "docker": "Docker", "kubernetes": "Kubernetes", "figma": "Figma", "adobe": "Adobe",
    "photoshop": "Photoshop", "illustrator": "Illustrator", "indesign": "InDesign",
    "after effects": "After Effects", "sketch": "Sketch", "html": "HTML", "css": "CSS", "git": "Git",
    "linux": "Linux", "c#": "C#", "c++": "C++", "spark": "Spark", "airflow": "Airflow", "dbt": "dbt",
    "snowflake": "Snowflake", "machine learning": "Machine learning", "statistics": "Statistics",
    "salesforce": "Salesforce", "hubspot": "HubSpot", "seo": "SEO", "google analytics": "Google Analytics",
    "copywriting": "Copywriting", "crm": "CRM", "sap": "SAP", "xero": "Xero", "sage": "Sage",
    "bookkeeping": "Bookkeeping", "nhs": "NHS", "nmc": "NMC", "safeguarding": "Safeguarding",
    "patient care": "Patient care", "phlebotomy": "Phlebotomy", "autocad": "AutoCAD",
    "project management": "Project management", "agile": "Agile", "scrum": "Scrum", "jira": "Jira",
    "customer service": "Customer service", "qts": "QTS", "ux": "UX", "ui": "UI", "r": None,
}

_JOB_NOUNS = {
    "analyst", "engineer", "trainer", "controller", "developer", "designer", "nurse", "nursing", "manager", "assistant",
    "teacher", "teaching", "accountant", "scientist", "consultant", "officer", "executive",
    "coordinator", "administrator", "admin", "technician", "specialist", "writer", "marketer",
    "marketing", "sales", "architect", "researcher", "lawyer", "solicitor", "paralegal",
    "receptionist", "chef", "driver", "carer", "advisor", "adviser", "programmer", "tester",
    "recruiter", "editor", "producer", "pharmacist", "doctor", "physiotherapist", "therapist",
    "electrician", "plumber", "mechanic", "operative", "cleaner", "barista", "lecturer", "tutor",
    "buyer", "planner", "surveyor", "director", "associate", "clerk", "bookkeeper", "copywriter",
    "photographer", "animator", "statistician", "economist", "intern", "apprentice", "midwife",
    "paramedic", "dentist", "veterinary", "pilot", "translator", "journalist", "strategist",
    "success", "representative",
    # trades, care, hospitality and other everyday jobs (so 'Carpenter London' parses without 'jobs in')
    "carpenter", "joiner", "welder", "builder", "bricklayer", "roofer", "painter", "decorator", "plasterer",
    "gardener", "landscaper", "labourer", "laborer", "caretaker", "porter", "cook", "baker", "butcher", "waiter",
    "waitress", "bartender", "housekeeper", "nanny", "childminder", "cashier", "attendant", "firefighter",
    "hairdresser", "stylist", "beautician", "counsellor", "counselor", "psychologist", "optometrist", "optician",
    "radiographer", "sonographer", "dietitian", "nutritionist", "surgeon", "physician", "hygienist", "librarian",
    "actuary", "auditor", "underwriter", "broker", "banker", "trader", "estimator", "inspector", "machinist",
    "fitter", "installer", "biologist", "chemist", "physicist", "ecologist", "geologist", "receptionist",
    "courier", "guard", "steward",
    # warehouse, retail and early-years titles people type in one line ('warehouse picker in Coventry')
    "picker", "packer", "supervisor", "practitioner", "operator", "sorter", "loader", "handler",
    # 'support worker in Essex', 'legal secretary in Dublin' parsed as no job at all
    "worker", "secretary", "merchandiser",
}

_ROLE_STOPWORDS = {
    "help", "me", "find", "a", "an", "the", "some", "any", "i", "want", "need", "show", "get",
    "search", "for", "looking", "look", "please", "can", "you", "new", "good", "my", "im", "i'm",
    "am", "give", "latest", "best", "top", "3", "three", "live", "uk", "remote", "hybrid", "job",
    "jobs", "role", "roles", "hi", "hello", "hey", "elf",
    # filler around a changed mind: "actually customer success", "maybe a nurse instead"
    "actually", "instead", "maybe", "rather", "just", "ok", "okay", "um", "erm", "oh", "perhaps", "ideally", "so",
    "fully", "in", "at", "try",  # "fully remote it support", "jobs in work from home", "try X instead"
    "like", "would", "i'd", "love", "pls", "plz", "pleeease", "thx",
    # left over from 'I don't want to work weekends': never a job title
    "to", "do", "not", "don't", "dont", "never",
}

_LEVEL_WORDS = {
    "graduate": "entry", "grad": "entry", "entry": "entry", "entry-level": "entry", "trainee": "entry",
    "intern": "entry", "internship": "entry", "apprentice": "entry", "junior": "junior", "jr": "junior",
    "mid": "mid", "mid-level": "mid", "senior": "senior", "sr": "senior", "lead": "senior",
    "principal": "senior", "head": "senior", "senior-level": "senior", "junior-level": "junior",
}

_ROLE_RE = re.compile(
    r"^(?P<role>.+?)\s+(?:jobs?|roles?|positions?|vacanc(?:y|ies)|openings?|opportunit(?:y|ies)|work)\b",
    re.IGNORECASE,
)
_YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.IGNORECASE)
_IAM_RE = re.compile(r"\bi(?:'m| am)\s+(?:an?\s+)?(?P<role>[a-z][a-z /&-]{2,60}?)(?=\s+(?:in|looking|based|with)\b|[,.;]|$)", re.IGNORECASE)


def _boundary_search(hay: str, phrase: str) -> bool:
    if not phrase:
        return False
    pattern = r"(?<![a-z0-9+#])" + re.escape(phrase.lower()) + r"(?![a-z0-9+#])"
    return re.search(pattern, hay.lower()) is not None


def text_has_skill(hay: str, skill: str) -> bool:
    """True if the skill phrase (or all its significant tokens) appears in hay."""
    if _boundary_search(hay, skill):
        return True
    tokens = [t for t in re.findall(r"[a-z0-9+#]+", skill.lower()) if len(t) > 2 or t.isdigit()]
    if len(tokens) < 2:
        return False
    # every word close together ('user research' -> 'user ... research' within ~60 chars), never words
    # scattered across a whole job ad
    low = str(hay or "").lower()
    first = [m.start() for m in re.finditer(r"(?<![a-z0-9+#])" + re.escape(tokens[0]), low)]
    return any(all(re.search(r"(?<![a-z0-9+#])" + re.escape(t), low[max(0, i - 60): i + 60]) for t in tokens[1:])
               for i in first)


def _known_city_names() -> list[tuple[str, str]]:
    """(folded name, display or '') for every city and alias we recognise without 'in', longest first."""
    global _KNOWN_CITY_NAMES
    if _KNOWN_CITY_NAMES is None:
        import places

        names: dict[str, str] = {}
        for c in list(UK_CITIES) + list(WORLD_CITIES):
            names[places.fold(c)] = c
        for n in list(places.CITY_COUNTRY) + [a for al in places.CITY_ALIASES.values() for a in al]:
            if len(n) > 2:
                names.setdefault(n, "")
        _KNOWN_CITY_NAMES = sorted(names.items(), key=lambda kv: len(kv[0]), reverse=True)
    return _KNOWN_CITY_NAMES


_KNOWN_CITY_NAMES: list[tuple[str, str]] | None = None


def _named_country(text: str, after_in: bool = False) -> str | None:
    """A country written in the text ('in the UK', 'remote USA', 'jobs in Canada') -> canonical name.
    after_in=True: only 'in/near/across ... <country>' counts ('the capital of France' is not a place ask)."""
    import places

    folded = places.fold(text)
    names = sorted(set(places.COUNTRY_WORDS) | set(places.COUNTRY_ALIASES), key=len, reverse=True)
    for name in names:
        if len(name) < 2:
            continue
        m = re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", folded)
        if not m:
            continue
        if after_in and not re.search(r"\b(?:in|near|around|across|within|throughout)\s+(?:the\s+)?$", folded[:m.start()]):
            continue
        if len(name) <= 3 and not (text[m.start():m.end()].isupper()
                                   or re.search(r"\b(?:in|the|remote|across|from)\s+$", folded[:m.start()])):
            continue  # 'us' / 'uk' in lower case only after 'in/the/remote' ('help us' is not the US)
        return places.canonical_country(name)
    return None


# UK towns I have coordinates for that are also everyday words or names: only after 'in/near'
_AMBIGUOUS_TOWNS = {"rugby", "burton", "dudley", "stafford", "lancaster", "bath", "barrow", "reading", "chester",
                    "heathrow", "gatwick", "leeming", "catterick", "durham", "lincoln", "marlow", "ashford", "hatfield",
                    "darlington", "kettering", "telford", "redditch", "wigan", "bolton", "crewe", "worthing", "erith"}


def _uk_town_in(folded: str) -> str | None:
    """A UK town from my coordinates list ('Smethwick nurse jobs', 'care jobs in walsall'), said first, last or after
    'in/near' in a short message (a town that is also a word or a name only counts after 'in/near')."""
    import places

    towns = places.UK_COORDS
    m = re.search(r"\b(?:in|near|around|nr)\s+([a-z][a-z' -]{2,30}?)\s*(?:[,.!?;]|$|\s+(?:area|please|pls|and|or)\b)",
                  folded)
    if m:
        cand = m.group(1).strip()
        for n in (3, 2, 1):
            head = " ".join(cand.split()[:n])
            if head in towns:
                return head.title()
    words = re.findall(r"[a-z][a-z'-]*", folded)
    if not words or len(words) > 7:
        return None
    for n in (3, 2, 1):
        for cand in (" ".join(words[:n]), " ".join(words[-n:])):
            if cand in towns and cand not in _AMBIGUOUS_TOWNS:
                return cand.title()
    return None


_REGION_WORD_RE = re.compile(r"\b(north america|south america|latin america|europe|asia pacific|asia|africa|middle east|"
                             r"oceania|apac|emea)\b")


def _region_display(word: str) -> str:
    return word.upper() if word in ("apac", "emea") else word.title()


def _find_location(text: str) -> str | None:
    lower = text.lower()
    import places

    if re.search(r"\bremote(?:ly)?\b|\bwork from home\b|\bwfh\b", lower) and not (
            re.search(r"\bor\s+(?:fully\s+)?remote(?:ly)?\b", lower) and _find_location(
                re.sub(r"\bor\s+(?:fully\s+)?remote(?:ly)?\b", " ", text, flags=re.I))):
        # 'in Leeds or remote': the named city is the search (remote is a 'nice to have')
        region = _REGION_WORD_RE.search(places.fold(text))
        country = None if region else _named_country(text)
        if region:  # 'Remote Europe' -> remote jobs open to European countries
            return "Remote " + _region_display(region.group(1))
        if country and country != "united kingdom":  # 'remote USA' -> 'Remote US'; no country -> UK
            return "Remote " + re.sub(r"^the\s+", "", places.country_display(country))
        return "Remote UK"
    code = _postcode_place(text, trailing=False)
    if code:
        return code
    folded = places.fold(text)
    alone = _place_alone(text)
    if alone:
        return alone
    region = re.search(r"\b(?:in|across|around|throughout|within)\s+(?:the\s+)?" + _REGION_WORD_RE.pattern, folded)
    if region:  # 'jobs in North America' is the whole region (never 'America' = the US, never a city called Europe)
        return _region_display(region.group(1))
    for name, display in _known_city_names():  # longest first: "New York" wins over "York"
        m = re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", folded)
        if m and re.search(r"\bgreater\s+$", folded[:m.start()]):
            import geo  # 'Greater Manchester' is the whole county, never just the city in it

            span = re.search(r"\bgreater\s+" + re.escape(name) + r"\b", folded)
            if geo.parse_place(folded[span.start():span.end()]).get("kind") == "admin2":
                return "Greater " + (display or name.title())
        if m:
            found = display or (text[m.start():m.end()] if len(folded) == len(text) else name.title())
            # 'London, Ontario', 'Perth, Scotland': a state, province or country after the city names which one
            after = re.match(r"\s*,?\s*([A-Za-z][A-Za-z .]{1,30}?)\s*(?=[,.!?;]|$|\s+(?:and|or|please|for|with)\b)",
                             text[m.end():] if len(folded) == len(text) else folded[m.end():])
            comma = bool(re.match(r"\s*,", text[m.end():] if len(folded) == len(text) else folded[m.end():]))
            if after and comma and not places._countries_named(after.group(1)):
                import geo  # 'London, Onario': a misspelt province after the comma still picks the town

                fixed = geo.parse_place(after.group(1).strip()).get("corrected")
                if fixed and geo.parse_place(fixed).get("kind") in ("admin1", "country"):
                    return f"{found}, {fixed}"
            if after:
                named = places._countries_named(after.group(1))
                home = places.country_of(found)
                if len(named) == 1 and home not in named and (comma or after.group(1).strip().isupper()
                                                              or after.group(1)[0].isupper()):
                    return f"{found}, {after.group(1).strip()}"
                if places.fold(after.group(1)).strip() in places.UK_NATIONS:
                    return f"{found}, {after.group(1).strip()}"  # 'Newport, Wales', never the Isle of Wight's
                import geo  # 'Portland, Maine': a state that picks another town of that name in the same country

                both = geo.parse_place(f"{found}, {after.group(1).strip()}")
                alone = geo.parse_place(found)
                if both.get("kind") == "city" and alone.get("kind") == "city" and (
                        both.get("country"), both.get("admin1")) != (alone.get("country"), alone.get("admin1")):
                    return f"{found}, {after.group(1).strip()}"
            return found
    town = _uk_town_in(folded)
    if town:
        return _with_nation(text, town)
    m = re.search(r"\b(?:in|near|around)\s+(?:the\s+)?([^\W\d_][\w'-]+(?:\s+[^\W\d_][\w'-]+)?)", text)
    longer = re.search(r"\b(?:in|near|around)\s+(?:the\s+)?([^\W\d_][\w'.-]+(?:\s+[^\W\d_][\w'.-]+){1,3})", text)
    if m and longer and longer.start() == m.start() and longer.group(1)[0].isupper():
        # 'in New South Wales', 'in St. Louis': a place name longer than two words or with a dot, when the
        # gazetteer knows the longer phrase
        import geo

        words = longer.group(1).split()
        for n in range(len(words), 0, -1):
            phrase = " ".join(words[:n]).rstrip(".,")
            if (n > 2 or "." in phrase) and geo.parse_place(phrase).get("kind") not in (None, "unknown"):
                return phrase
    if m and places.is_country(m.group(1)):  # 'in the UK', 'in the United Kingdom'
        return places.country_display(m.group(1))
    if m and not m.group(1)[0].isupper():
        m = None
    pair = re.search(r"(?<![\w,])([A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)?)\s*,\s*([A-Z][A-Za-z .]{1,30}?)\s*(?=[,.!?;]|$)", text)
    if pair:
        import geo  # 'ml engineer jobs Newport, Wales', 'jobs Georgia, USA': a town or state with its qualifier, no 'in'

        town, qual = pair.group(1), pair.group(2).strip()
        both = geo.parse_place(f"{town}, {qual}")
        if both.get("kind") in ("city", "admin1") and geo.parse_place(qual).get("kind") in ("admin1", "country") \
                and not _looks_like_role(town) and places.fold(town) not in _NOT_PLACE_WORDS:
            return f"{town}, {qual}"
    tail = re.findall(r"[^\W\d_][\w'-]*", text)[-2:]
    if len(tail) == 2 and tail[0][0].isupper():
        import geo  # 'radiographer jobs Nortehrn Ireland': a misspelt two-word region, never plain 'Ireland'

        fixed = geo.parse_place(" ".join(tail)).get("corrected")
        if fixed and places.fold(fixed.split()[-1]) == places.fold(tail[1]) and len(fixed.split()) == 2 \
                and geo.parse_place(fixed).get("kind") in ("admin1", "admin2", "country"):
            return fixed
    if m is None:
        country = _named_country(text, after_in=True)
        if country:
            return places.country_display(country)
    if m and not _vocab_skills(m.group(1)):  # "experience in SQL" is a skill, not a place
        import geo

        fixed = geo.parse_place(m.group(1).strip()).get("corrected")  # 'in Las Veegas' -> Las Vegas
        if not fixed and len(m.group(1).split()) == 2:
            fixed = geo.parse_place(m.group(1).split()[0]).get("corrected")  # 'in Manchster please'
        return fixed or m.group(1).strip()
    # a bare number at the end is a ZIP only when nothing else names a place and it isn't pay ('nurse jobs in
    # Leeds 30000' is Leeds and a salary, never Roswell, Georgia)
    return _place_at_end(text) or _postcode_place(text, trailing=True)


# Words that are country names but far more often something else in a job search ('Jordan', 'Chad', 'Turkey').
_NOT_PLACE_WORDS = {"jordan", "chad", "turkey", "guinea", "niger", "georgia country", "china", "japan", "panama",
                    "cuba", "mali", "oman", "peru", "malta", "jersey", "guernsey", "man", "wales"}


def _with_nation(text: str, town: str) -> str:
    """'Newport, Wales': a UK nation said after the town stays with it (Newport on the Isle of Wight is not it)."""
    m = re.search(re.escape(town) + r"\s*,\s*(Scotland|Wales|England|Northern Ireland)\b", text, re.I)
    return f"{town}, {m.group(1).title()}" if m else town


_PAY_RE = re.compile(r"[£$€]|\d\s*k\b|\b(?:salary|pay|paid|per|annum|a year|p\.?a\.?|wage|band|grade|earn\w*|"
                     r"gbp|usd|ote|hourly|an hour)\b", re.I)


def _postcode_place(text: str, trailing: bool = False) -> str | None:
    """'jobs in 10001' -> 'New York'; 'retail jobs in SW1A 1AA' / 'near M1 1AE' -> the postcode's town.
    trailing=True: a bare ZIP said last ('barista 10001'), never a salary ('30000', '£45000', 'band 5 ... 28407')."""
    if trailing:
        m = re.search(r"(?<![\w£$€.,-])(\d{5}(?:-\d{4})?)\s*[.!?]?\s*$", text)
        if not m or _PAY_RE.search(text) or int(m.group(1)[:5]) % 500 == 0:
            return None
    else:
        m = re.search(r"\b(?:in|near|around|nr)\s+(\d{5}(?:-\d{4})?|[A-Z]{1,2}\d[A-Z\d]?(?:\s*\d[A-Z]{2})?)\b",
                      text) or re.search(r"(?<![\w-])([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", text)  # 'ux designer L1 8JQ'
    if not m:
        return None
    import geo

    p = geo.parse_place(m.group(1))
    if p.get("kind") != "city" or not p.get("postcode"):
        return None
    if p.get("country") == "GB" and p.get("lat") is not None:
        # the town the postcode is in ('SW1A' -> London, 'M1' -> Manchester), never a landmark the district is named by
        towns = geo.nearest_towns(p["lat"], p["lon"], 25, 10000, 15, "GB")
        inside = [t for t in towns if t["miles"] <= geo.city_radius(t["pop"])]
        pick = max(inside, key=lambda t: t["pop"]) if inside else (towns[0] if towns else None)
        if pick:
            return pick["city"]
    return p.get("city") or None


def _place_alone(text: str) -> str | None:
    """A message that is only a place ('Europe', 'Pennsylvania', 'jobs Llanelli', 'jobs in Yorkshire', 'Hamilton'):
    the place, as the gazetteer names it. A job word, a chat word or a typo is never a place here."""
    import geo
    import places

    bare = re.sub(r"^\s*(?:(?:any|all)\s+)?(?:jobs?|vacanc(?:y|ies)|roles?|work|openings?|positions?)"
                  r"(?:\s+(?:in|near|around|across))?\s+(?:the\s+)?", "", str(text or ""), flags=re.I)
    bare = re.sub(r"^\s*(?:(?:i\s+want\s+to\s+work|looking\s+for\s+work|work)\s+)?(?:in|near|around)\s+(?:the\s+)?", "",
                  bare, flags=re.I).strip(" .!?")
    if not bare or len(bare.split()) > 3 or re.search(r"[\d,;:/]", bare):
        return None
    key = places.fold(bare).strip()
    if key in _NOT_PLACE_WORDS or key in _COMMON_END_WORDS or _looks_like_role(bare) or _vocab_skills(bare):
        return None
    region = places.PLACE_REGIONS.get(key)
    if region:
        return _region_display(region)
    p = geo.parse_place(bare)
    kind = p.get("kind")
    if kind in (None, "unknown", "region") or p.get("corrected"):
        return None
    if kind == "country":
        return places.country_display(bare)
    if kind in ("admin1", "admin2"):
        name = p.get("name") or bare
        return bare if " / " in name else name  # 'Yorkshire' (all four of its counties) keeps its own name
    # a town: written as a name, or a big one ('reading' is still Reading)
    cands = [c for c in p.get("candidates") or [] if c.get("kind") == "city"]
    if bare[0].isupper() or max((c.get("pop") or 0) for c in cands or [{}]) >= 50000:
        return bare.title() if bare.islower() else bare
    return None


# Everyday words that end a chat message and sit one letter from a big place ('later' Latur, 'thank' Thane).
_COMMON_END_WORDS = {"later", "thank", "thanks", "hungry", "today", "tonight", "tomorrow", "soon", "please", "again",
                     "maybe", "sure", "okay", "anyway", "though", "there", "here", "now", "then", "too", "also",
                     "first", "next", "more", "less", "else", "home", "away", "online", "abroad", "nearby", "locally"}
_JOB_ASK_RE = re.compile(r"\b(?:jobs?|work|roles?|vacanc\w*|positions?|openings?|hiring)\b", re.I)


def _place_at_end(text: str) -> str | None:
    """A place said last with no 'in': 'jobs texas', 'nurse California', 'teacher Edinbrugh' (a misspelt big
    place), 'barista 10001'. Only states/provinces, countries, ZIPs and misspelt places of 50k+ people: plain
    city names are found by the known-city list, and a word that is only a small town is not taken."""
    import geo
    import places

    words = re.findall(r"[^\W\d_][\w.'-]*", str(text or ""))
    for n in (3, 2, 1):
        if len(words) <= n:  # a role or 'jobs' must come first: a bare place is answered elsewhere
            continue
        phrase = " ".join(words[-n:]).rstrip(".")
        if places.fold(phrase) in _NOT_PLACE_WORDS or _vocab_skills(phrase) or _looks_like_role(phrase):
            continue  # 'kitchen porter' never ends in a town called Portel
        p = geo.parse_place(phrase)
        if p.get("corrected") and n == 1 and (phrase[0].isupper() or (
                places.fold(phrase) not in _COMMON_END_WORDS and (_JOB_ASK_RE.search(" ".join(words[:-1]))
                                                                  or _looks_like_role(" ".join(words[:-1]))))):
            # 'teacher Edinbrugh', 'nurse jobs manchster'; never 'maybe later' (Latur), 'ok thank' (Thane)
            return p["corrected"]
        if p.get("kind") == "region" and not p.get("corrected") and places.PLACE_REGIONS.get(places.fold(phrase)):
            return _region_display(places.PLACE_REGIONS[places.fold(phrase)])  # 'designer jobs Oceania'
        if p.get("kind") == "admin2" and not p.get("corrected") and (
                n >= 2 or places.fold(p.get("name") or "") == places.fold(phrase)):
            return p["name"]  # 'civil engineer jobs West Yorkshire', 'Veterinary nurse Lancashire'
        if p.get("kind") in ("admin1", "country") and not p.get("corrected") and (
                places.fold(p.get("name") or "") == places.fold(phrase) or n == 1
                or re.search(r"\s(?:state|province)$", phrase, re.I)):
            if p["kind"] == "country":
                return places.country_display(phrase)
            # 'nurse new york state': the state, never New York City
            return p["name"] + (" state" if re.search(r"\sstate$", phrase, re.I) else "")
    return None


def _level_from(text: str, years: int | None) -> str | None:
    for word in re.findall(r"[a-z-]+", text.lower()):
        if word in _LEVEL_WORDS:
            return _LEVEL_WORDS[word]
    if years is not None:
        return "junior" if years < 2 else ("mid" if years < 5 else "senior")
    if re.search(r"\b(?:no|without|zero)\s+(?:previous\s+|prior\s+)?experience\b|\bnewly qualified\b|\bfirst job\b",
                 text, re.I):
        return "entry"
    return None


# Skill names that are also everyday words in job ads ("add a spark", "excel at", "a quick sketch").
# In ad text they only count written as the product name (capitalised) and not after "a/an/the".
_EVERYDAY_SKILLS = {"spark", "sketch", "sage", "excel", "react", "looker"}
# Developer/data stack: never a "gap" for a barista, carer or designer just because an ad mentions it.
_DEV_STACK = {"sql", "python", "java", "javascript", "typescript", "node.js", "aws", "azure", "gcp", "docker",
              "kubernetes", "git", "linux", "c#", "c++", "spark", "airflow", "dbt", "snowflake", "machine learning"}
_TECH_ROLE_RE = re.compile(r"\b(data|engineer\w*|developer|software|devops|cloud|security|ml|ai|analyst|analytics|"
                           r"scientist|frontend|backend|full ?stack|sre|qa|tester|programmer|it|technical|bi)\b", re.I)


def _vocab_skills(text: str, strict: bool = False) -> list[str]:
    """Known skills in text. strict=True (job ads): everyday words like 'spark' need the product spelling."""
    found = []
    for pattern, label in SKILL_VOCAB.items():
        if not label or not _boundary_search(text, pattern):
            continue
        if strict and pattern in _EVERYDAY_SKILLS and not re.search(
                rf"(?<![A-Za-z])(?<!\ba )(?<!\ban )(?<!\bthe ){re.escape(label)}(?![A-Za-z])", text):
            continue
        found.append(label)
    return found


# 'I have no experience, teaching assistant', "I'm a retail supervisor with 3 years in Glasgow, looking for store
# manager": the job wanted is the LAST clause that names a job, never the whole sentence.
_CLAUSE_SPLIT_RE = re.compile(r"[,;:.!?]\s*|\s+(?:looking|searching|hoping|aiming|wanting)\s+(?:for|to\s+(?:find|get|be|become)"
                              r"(?:\s+an?)?)\s+|\s+(?:seeking|want(?:ing)?\s+(?:to\s+(?:be|become)\s+)?(?:an?\s+)?|"
                              r"interested\s+in)\s+", re.I)
_ROLE_FILLER_RE = re.compile(r"\b(?:i\s+(?:have|had|got|am|was|do|work(?:ed)?(?:\s+as)?)|i'?m|i'?ve|have|has|had|got|"
                             r"currently|recently|newly\s+graduated|with\s+\d+\s*\+?\s*(?:years?|yrs?).*$|"
                             r"(?:key\s+stage|ks)\s*[1-5]\b)", re.I)


def _last_role_clause(raw: str) -> str:
    parts = [p for p in _CLAUSE_SPLIT_RE.split(str(raw or "")) if p and p.strip()]
    if len(parts) <= 1:
        return raw
    for part in reversed(parts):
        if _looks_like_role(" ".join(re.findall(r"[A-Za-z]+", part))):
            return part
    return raw


_NEGATION_RE = re.compile(r"\b(?:don'?t|doesn'?t|didn'?t|won'?t|can'?t|isn'?t|wouldn'?t|do\s+not|does\s+not|"
                          r"never)\b", re.I)
# hours and shift words are about the job's pattern, never part of its title ('Night shift warehouse picker')
_SHIFT_WORDS_RE = re.compile(r"\b(?:(?:night|day|late|early|evening|weekend|twilight|morning)s?\s+shifts?|"
                             r"part[- ]?time|full[- ]?time|zero[- ]hours?|temporary|temp|permanent|seasonal|"
                             r"weekends?|nights)\b", re.I)


# A move word in front of the job, never part of its title: 'get into marketing', 'back to data analyst'
_MOVE_LEAD_RE = re.compile(r"\b(?:(?:get(?:ting)?|mov(?:e|ing)|go(?:ing)?|switch(?:ing)?|break(?:ing)?|"
                           r"transition(?:ing)?|com(?:e|ing)|head(?:ing)?)\s+(?:back\s+)?in(?:to)?|back\s+(?:in)?to|into)\b",
                           re.I)
# Story words that are never a job title: 'from Nigeria', 'studying an MSc'
_STORY_BITS_RE = re.compile(r"\b(?:from\s+[A-Za-z]+|studying(?:\s+(?:an?|my|for\s+an?))?(?:\s+[A-Za-z]+)?|"
                            r"doing\s+(?:an?|my)\s+[A-Za-z]+)\b", re.I)


def _clean_role(raw: str, location: str | None) -> str:
    raw = _last_role_clause(raw)
    raw = _MOVE_LEAD_RE.sub(" ", raw)
    raw = re.sub(r"\b(?:a|as)[\s-]+levels?\b|\bgcses?\b", " ", raw, flags=re.I)  # 'A level physics teacher' -> 'physics teacher'
    raw = _NEGATION_RE.sub(" ", raw)
    raw = _SHIFT_WORDS_RE.sub(" ", raw)
    # 'KS2 teacher' is a primary teacher, 'KS4 teacher' a secondary one (how school ads say it)
    raw = re.sub(r"\b(?:key\s+stage|ks)\s*[12]\b(?:\s*(?:/|and|&)\s*(?:ks)?\s*[12]\b)?", "primary", raw, flags=re.I)
    raw = re.sub(r"\b(?:key\s+stage|ks)\s*[345]\b(?:\s*(?:/|and|&)\s*(?:ks)?\s*[345]\b)?", "secondary", raw, flags=re.I)
    raw = _ROLE_FILLER_RE.sub(" ", raw)
    raw = re.sub(r"\b(primary|secondary|nursery|infant|junior)\s+school\s+(teachers?|teaching assistants?)\b",
                 r"\1 \2", raw, flags=re.I)  # 'primary school teacher' -> 'primary teacher' (how ads say it)
    raw = re.sub(r"\b(\w+)(?:\s+\1\b)+", r"\1", raw, flags=re.I)  # 'KS2 primary teacher' -> never 'primary primary'

    raw = re.sub(r"\bnewly\s+qualified\s+nurse", "staff nurse", raw, flags=re.I)  # a band 5 / staff nurse job
    raw = re.sub(r"\b(?:no|without|little|zero)\s+(?:previous\s+|prior\s+)?experience(?:\s+(?:needed|required))?\b",
                 " ", raw, flags=re.I)  # 'No experience nurse jobs': a level, never part of the title
    words = re.findall(r"[A-Za-z][A-Za-z+#/&'-]*", raw)
    loc_words = set((location or "").lower().split())
    kept = [
        w for i, w in enumerate(words)
        if w.lower() not in _ROLE_STOPWORDS and w.lower() not in loc_words
        and (w.lower() not in _LEVEL_WORDS or _FIELD_TRAINEE(words, i))
    ]
    return " ".join(kept).strip()


def _FIELD_TRAINEE(words: list[str], i: int) -> bool:
    """'management trainee', 'accountancy trainee': a trainee job in a field, never just the level word."""
    return (words[i].lower().rstrip("s") == "trainee" and i > 0 and words[i - 1].lower() not in _LEVEL_WORDS
            and words[i - 1].lower() not in _ROLE_STOPWORDS and words[i - 1].isalpha())


# 'IT support', 'customer support', 'technical support': a job, though 'support' alone ('visa support') is not
_SUPPORT_ROLE_RE = re.compile(r"\b(?:it|ict|tech(?:nical)?|desktop|customer|service\s+desk|help\s*desk|"
                              r"application|1st\s+line|2nd\s+line|first\s+line|second\s+line)\s+support\b", re.I)


def _looks_like_role(role: str) -> bool:
    words = role.split()
    if len(words) == 1 and words[0].lower().rstrip("s") == "worker":
        return False  # 'worker' alone names no job ('support worker', 'care worker' do)
    return (any(w.lower().rstrip("s") in _JOB_NOUNS or w.lower() in _JOB_NOUNS for w in words)
            or bool(_SUPPORT_ROLE_RE.search(role))
            or any(_FIELD_TRAINEE(words, i) for i in range(len(words))))


def _split_skills(tail: str, location: str | None) -> list[str]:
    import places

    # 'City & Guilds', 'Procter & Gamble': one name, never two skills ('SQL & Python', both known skills, still split)
    vocab = {k.lower() for k in SKILL_VOCAB}
    tail = re.sub(r"\b([A-Z][a-z]+)\s*&\s*([A-Z][a-z]+)\b",
                  lambda m: m.group(0) if {m.group(1).lower(), m.group(2).lower()} & vocab
                  else f"{m.group(1)} \x00 {m.group(2)}", tail)
    parts = re.split(r",|;|\band\b|&|\+(?!\+)|/|\bwith\b|\busing\b|\.\s|:|\n", tail, flags=re.IGNORECASE)
    skills: list[str] = []
    for part in parts:
        item = part.replace("\x00", "&").strip(" .!?-:")
        item = re.sub(r"^(?:skills?(?:\s+in)?|experience\s+(?:in|with)|know|knows|i\s+know)\s+", "", item, flags=re.I)
        if not item or _YEARS_RE.search(item) or re.fullmatch(r"\d+(?:\.\d+)?\s*(?:yrs?|years?)?", item, re.I):
            continue  # '5+ years' splits on '+' into '5' and 'years': never a skill
        low = item.lower()
        if low in _LEVEL_WORDS or low in {"experience", "please", "thanks", "uk", "remote", "remotely", "hybrid", "onsite", "wfh"}:
            continue
        if location and (location.lower() in low or low in {w.strip() for w in location.lower().split(",")}):
            continue  # 'London, Ontario': the province is part of the place, never a skill
        if re.match(r"^(?:looking|based|seeking|want|wanting)\b", low):
            continue
        if re.match(r"^(?:in|near|around)\s+", low) or len(item) > 40:
            continue
        place = re.sub(r"^(?:(?:remote(?:ly)?|only|open to|based)\s+)*(?:in\s+)?(?:the\s+)?", "", low).strip()
        if places.is_country(place) or (place != low and not place):  # 'USA', 'remote US', 'remote in the US'
            continue
        if re.match(r"^skills?$", low) or re.match(r"^(?:band|grade|level|key stage|ks|year)\s*\d*[a-z]?$", low):
            continue  # 'band 5', 'grade 3', 'KS2': a pay band or school stage, never a skill
        if _NOT_SKILL_RE.search(item) or _named_country(item) or not re.search(r"[a-z0-9]", low):
            continue  # 'need visa sponsorship', 'United Kingdom asap', 'remote in the US 🙏'
        item = re.sub(r"[^\w\s+#./&'-]", "", item).strip()
        if not item or (len(item.split()) > 3 and not _vocab_skills(item)):
            continue  # free text, not a skill
        skills.append(item)
    return skills


def _merge_skills(primary: Iterable[str], extra: Iterable[str]) -> list[str]:
    out: list[str] = []
    for s in list(primary) + list(extra):
        s = s.strip()
        if not s:
            continue
        if any(s.lower() == o.lower() or (s.lower() in o.lower() and len(s) < len(o)) for o in out):
            continue
        out.append(s)
    return out[:8]


def _level_from_form(value: str) -> str | None:
    low = (value or "").lower()
    if not low:
        return None
    if low.startswith(("entry", "junior", "grad")):
        return "junior"
    if low.startswith("mid"):
        return "mid"
    if low.startswith("senior"):
        return "senior"
    return _level_from(low, None)


_GREETING_PREFIX_RE = re.compile(
    r"^\s*(?:(?:hi|hello|hey|hiya|yo|howdy|good (?:morning|afternoon|evening))\b[\s,!.:-]*)?"
    r"(?:@?job[\s-]?elf\b[\s,!.:-]*)?(?=\S)", re.IGNORECASE)
# A change of mind in front of the real answer: 'I meant teacher', 'actually make it Manchester', 'wait, barista'
CORRECTION_PREFIX_RE = re.compile(
    r"^\s*(?:(?:no+|nope|nah|sorry|oops|wait|hold on|hmm+|oh|ah|ok|okay)\s*[,!.:;-]+\s*|"  # 'no, london'
    r"(?:actually|i meant|i mean|meant|rather|instead|make (?:it|that)|change (?:it|that)(?: to)?|"
    r"switch (?:it )?to|let'?s (?:do|try)|scratch that)\b[\s,!.:;-]*)+(?=\S)", re.IGNORECASE)
# Not skills: visa asks, filler and urgency words left over after the role and place
_NOT_SKILL_RE = re.compile(r"\b(?:visas?|sponsor\w*|tier\s*2|skilled worker|asap|urgent(?:ly)?|immediately|"
                           r"right now|thanks?|thank you|cheers|please|pls|"
                           # hours and contract words are about the job's pattern, never a skill to match
                           r"part[- ]?time|full[- ]?time|shifts?|nights?|weekends?|evenings?|days|daytime|flexible|"
                           r"temp|temporary|permanent|perm|contract|seasonal|zero[- ]hours?|hours|overtime|"
                           r"no experience|experience (?:needed|required)|immediate start|start (?:now|asap)|"
                           r"near me|local|nearby|walking distance|well paid|good pay)\b", re.IGNORECASE)


# The job someone WANTS in a long self-description: 'I'm looking for my first job as a nurse near Leeds',
# 'looking for a supervisor job in Manchester', 'I want to become a teaching assistant'. It wins over the first
# job word in the sentence ('I just finished my nursing degree...', "I'm a retail worker...").
_WANTED_ROLE_RE = re.compile(
    r"\b(?:(?:job|work|position|role|career|post|placement|employment)\s+as\s+(?:an?\s+)?|"
    r"(?:want|like|love|hope|hoping|looking|plan|planning)\s+to\s+(?:work|start|train|retrain)\s+as\s+(?:an?\s+)?|"
    r"(?<!used to )(?<!used\sto\s)(?:become|be)\s+an?\s+|"
    r"(?:looking|searching|hoping|applying)\s+for\s+(?:an?\s+|my\s+first\s+|some\s+|a\s+new\s+|new\s+|any\s+)?"
    r"(?=(?:[\w'-]+\s+){1,3}?(?:jobs?|roles?|positions?|vacanc\w*|posts?)\b))"
    r"(?!(?:an?\s+|my\s+)?(?:first\s+|new\s+)?(?:jobs?|work|roles?|positions?|posts?)\b)"
    r"(?P<role>[a-z][a-z /&'-]{1,50}?)"
    r"(?=\s+(?:jobs?|roles?|positions?|vacanc\w*|posts?|work|in|near|around|somewhere|anywhere|based|with|please|"
    r"at|for|from|ideally|preferably|or|and|but|who|that)\b|\s*[,.;!?]|\s*$)", re.I)
# Generic heads that take their field from what the person does now: "I'm a retail worker ... a supervisor job"
_FIELDLESS_HEADS = {"supervisor", "manager", "assistant", "team leader", "leader", "lead", "assistant manager",
                    "deputy manager", "shift supervisor", "shift leader", "trainee", "apprentice"}
# Where someone worked -> the everyday job there ("I used to work in a shop" -> retail assistant)
_WORKPLACE_ROLES = [
    (r"shops?|stores?|supermarkets?|retail", "retail assistant"),
    (r"caf[eé]s?|coffee\s+shops?", "barista"),
    (r"pubs?|bars?", "bar staff"),
    (r"restaurants?", "waiter"),
    (r"kitchens?", "kitchen assistant"),
    (r"warehouses?", "warehouse operative"),
    (r"(?:care|nursing|residential)\s+homes?|care", "care assistant"),
    (r"offices?", "administrator"),
    (r"schools?|classrooms?", "teaching assistant"),
    (r"nurser(?:y|ies)", "nursery practitioner"),
    (r"call\s+cent(?:re|er)s?|contact\s+cent(?:re|er)s?", "customer service advisor"),
    (r"factor(?:y|ies)", "production operative"),
    (r"hotels?", "hotel receptionist"),
    (r"(?:hair\s+)?salons?", "hairdresser"),
    (r"hospitals?", "healthcare assistant"),
]
_WORKPLACE_RE = re.compile(
    r"\b(?:work(?:ed|ing|s)?|jobs?|experience|shifts?|employed)\s+(?:in|at)\s+(?:an?\s+|the\s+)?"
    r"(?:local\s+|big\s+|busy\s+|small\s+|little\s+)?(?P<place>" +
    "|".join(f"(?:{p})" for p, _ in _WORKPLACE_ROLES) + r")\b", re.I)


def _wanted_role(text: str, location: str | None) -> str | None:
    """The job named after 'job as a' / 'looking for a ... job' in a longer sentence (None if there isn't one)."""
    best = None
    for m in _WANTED_ROLE_RE.finditer(text):
        cand = _clean_role(m.group("role"), location)
        if cand and len(cand.split()) <= 4 and _looks_like_role(cand):
            best = cand
    if not best:
        return None
    if best.lower() in _FIELDLESS_HEADS:  # 'supervisor' from a retail worker -> 'retail supervisor'
        m = _IAM_RE.search(text)
        field = (m.group("role").split() or [""])[0].lower() if m else ""
        if field and field.isalpha() and field not in _JOB_NOUNS and field not in _ROLE_STOPWORDS \
                and field not in _LEVEL_WORDS and len(field) >= 3 and field not in best.lower():
            best = f"{field} {best}"
    return best


# A long self-description ("I've been a waitress for three years and now I'd like to move into a receptionist job
# in Bristol"): the job wanted follows a 'target' phrase. The words before it are the story, never the title.
_TARGET_CUE_RE = re.compile(
    r"\b(?:mov(?:e|ing)\s+(?:in)?to|switch(?:ing)?\s+(?:in)?to|get(?:ting)?\s+into|chang(?:e|ing)\s+to|"
    r"retrain(?:ing)?\s+as|go(?:ing)?\s+into|(?:look|search|hop|apply)(?:ing)?\s+for|"
    r"want(?:s|ed)?(?:\s+to\s+(?:get\s+paid\s+(?:for\s+)?doing|do|find|get|be|become|work\s+(?:in|as)))?|"
    r"(?:would|'d)\s+(?:like|love)(?:\s+to\s+(?:get\s+paid\s+(?:for\s+)?doing|do|find|get|be|become|work\s+(?:in|as)))?|"
    r"(?:a\s+)?(?:job|career|role|work)\s+in|interested\s+in|"
    # 'something in an office', 'something less physical ... like admin or receptionist'
    r"(?:something|anything)(?:\s+(?!in\b|like\b|as\b)[\w'-]+){0,6}?\s+(?:in|like|such\s+as|as)(?:\s+an?)?)\b\s*", re.I)
# Where the wanted job's words stop: the place, a comma, hours, an 'if possible'
_TARGET_STOP_RE = re.compile(
    r"\s+(?:in|near|around|close\s+to|somewhere|anywhere|based|across|within|ideally|preferably|if|so|because|"
    r"as\s+soon|asap|next|this|starting|from|that|which|where|but|please|now|maybe|like|for)\b|\s*[,.;!?(]|\s+-\s|\s*$",
    re.I)
# A field with no job noun -> the everyday job title in it ('care work' -> care assistant)
_FIELD_ROLES = [
    (r"(?:mental\s+health)(?:\s+support)?", "mental health support worker"),
    (r"(?:social\s+)?care(?:\s+work)?|caring", "care assistant"),
    (r"support\s+work", "support worker"),
    (r"school\s+(?:office|admin(?:istration)?|reception)", "school administrator"),
    (r"admin(?:istration)?|office(?:\s+work)?|clerical", "administrator"),
    (r"retail|shop(?:\s+work)?|tills?", "retail assistant"),
    (r"reception", "receptionist"),
    (r"customer\s+service(?:s)?", "customer service advisor"),
    (r"childcare|early\s+years|nursery(?:\s+work)?", "nursery practitioner"),
    (r"warehouse(?:\s+work)?", "warehouse operative"),
    (r"cleaning", "cleaner"),
    (r"hospitality", "hospitality team member"),
    (r"kitchen(?:\s+work)?", "kitchen assistant"),
    (r"security", "security officer"),
    (r"(?:band\s*5|staff)\s+nurs\w*", "staff nurse"),
    (r"ux(?:\s*/\s*ui)?\s+design|user\s+experience(?:\s+design)?", "UX designer"),
    (r"software\s+(?:engineering|development)|coding|programming", "software engineer"),
    (r"web\s+development", "web developer"),
    (r"product\s+management", "product manager"),
    (r"project\s+management", "project manager"),
    (r"data\s+science", "data scientist"),
    (r"data\s+(?:analysis|analytics)", "data analyst"),
    (r"graphic\s+design", "graphic designer"),
    (r"it\s+(?:support|help\s*desk)|help\s*desk", "IT support"),
]
# A career change: 'career change to marketing', 'move into UX design', 'teacher to data analyst' -> the job wanted.
_CAREER_MOVE_RE = re.compile(
    r"\b(?:career\s+change|chang(?:e|ing)\s+careers?|switch(?:ing)?(?:\s+careers?)?|mov(?:e|ing)|"
    r"transition(?:ing)?|pivot(?:ing)?|retrain(?:ing)?|get(?:ting)?)\s+(?:from\s+[a-z][a-z &/'-]{1,40}?\s+)?"
    r"(?:in\s*to|into|to)\s+(?:be(?:coming)?\s+)?(?P<dst>[^,.;!?]+)", re.I)
_SWITCH_RE = re.compile(r"^(?:from\s+)?(?:an?\s+)?(?P<src>[a-z][a-z &/'-]{1,40}?)\s+to\s+(?:an?\s+)?(?P<dst>[a-z][^,.;!?]*)",
                        re.I)


def _career_move_role(text: str, location: str | None) -> str | None:
    """The job wanted in a career change ('Teacher to data analyst in Manchester' -> 'data analyst'), else None."""
    def target(dst: str) -> str | None:
        dst = re.split(r"\s+(?:in|near|around|based\s+in|jobs?|roles?|please)\b", dst, maxsplit=1, flags=re.I)[0]
        return _target_phrase_role(dst, location) if dst.strip() else None

    text = re.sub(r"\b(retrain(?:ing)?|re-train(?:ing)?)\s+as\b", "retrain into", text, flags=re.I)
    for m in _CAREER_MOVE_RE.finditer(text):
        role = target(m.group("dst"))
        if role:
            return role
    m = _SWITCH_RE.match(text)
    if m and _looks_like_role(m.group("src")) and not re.search(
            r"\b(?:assistant|secretary|pa|ea|pas)\s*$", m.group("src"), re.I):  # 'Assistant to the CEO' is one job
        return target(m.group("dst"))
    return None
# The job someone does now / did: 'I've been (working as) a waitress', "I'm a nurse", 'I qualified as a nurse'
_PAST_ROLE_RE = re.compile(
    r"\b(?:i'?ve\s+been(?:\s+(?:working|employed))?(?:\s+as)?|i\s+have\s+been(?:\s+working)?(?:\s+as)?|"
    r"i\s+(?:work|worked)\s+as|i(?:'m|\s+am)(?:\s+(?:currently|now|working\s+as))?|i\s+was|"
    r"(?:newly\s+)?qualified\s+as|trained\s+as)\s+(?:an?\s+)?(?P<role>[a-z][a-z /&'-]{2,40}?)"
    r"(?=\s+(?:for|in|at|with|since|and|but|looking|based|who|so|now)\b|\s*[,.;!?]|\s*$)", re.I)
_FIRST_PERSON_RE = re.compile(r"\b(?:i'?m|i\s+am|i'?ve|i\s+have|i\s+want|i'?d|i\s+would|i\s+worked|i\s+work|"
                              r"i\s+qualified|i\s+live|my)\b", re.I)


def _field_role(phrase: str) -> str | None:
    p = re.sub(r"\s+", " ", phrase.strip().lower())
    for pat, role in _FIELD_ROLES:
        if re.fullmatch(r"(?:(?:a|an|some|the)\s+)?(?:" + pat + r")(?:\s+(?:jobs?|roles?|work|positions?))?", p):
            return role
    return None


def _target_phrase_role(phrase: str, location: str | None) -> str | None:
    """'a receptionist job' -> 'receptionist'; 'part time school office or admin work' -> 'school administrator'."""
    phrase = _SHIFT_WORDS_RE.sub(" ", phrase)
    phrase = re.sub(r"^\s*(?:(?:a|an|some|my|first|new|the|something|anything|job|jobs|work|into|in\s+to)\s+)*", "",
                    phrase, flags=re.I)
    for part in re.split(r"\s+(?:or|and|/)\s+|/", phrase):
        part = re.sub(r"\s+(?:jobs?|roles?|work|positions?|posts?|vacanc\w*)\s*$", "", part.strip(), flags=re.I)
        if not part:
            continue
        mapped = _field_role(part)
        if mapped:
            return mapped
        cand = _clean_role(part, location)
        words = cand.split()
        idx = [i for i, w in enumerate(words) if w.lower().rstrip("s") in _JOB_NOUNS or w.lower() in _JOB_NOUNS]
        if cand and idx and len(words) <= 5:
            if idx[-1] < len(words) - 1 and words[idx[-1] + 1].lower() not in {"de", "du", "of"}:
                words = words[:idx[-1] + 1]
            return " ".join(words)
    return None


def _story_target(text: str, location: str | None) -> str | None:
    """Only the job WANTED in a long first-person message ('... but I really want to get into marketing')."""
    if len(text.split()) < 9 or not _FIRST_PERSON_RE.search(text):
        return None
    best = None
    for m in _TARGET_CUE_RE.finditer(text):
        rest = text[m.end():]
        stop = _TARGET_STOP_RE.search(rest)
        phrase = rest[:stop.start()] if stop else rest
        if not phrase.strip() or len(phrase.split()) > 8:
            continue
        cand = _target_phrase_role(phrase, location)
        if cand:
            best = cand
    return best


def _story_role(text: str, location: str | None) -> str | None:
    """The job wanted in a long first-person message, or the job they do now when no target is said."""
    if len(text.split()) < 9 or not _FIRST_PERSON_RE.search(text):
        return None
    best = None
    for m in _TARGET_CUE_RE.finditer(text):
        rest = text[m.end():]
        stop = _TARGET_STOP_RE.search(rest)
        phrase = rest[:stop.start()] if stop else rest
        if not phrase.strip() or len(phrase.split()) > 8:
            continue
        cand = _target_phrase_role(phrase, location)
        if cand:
            best = cand  # the LAST target wins ('I want to leave retail ... and I'd like a receptionist job')
    if best:
        return best
    for m in _PAST_ROLE_RE.finditer(text):
        raw = m.group("role")
        if re.search(r"\bnurse\b", raw, re.I) and re.search(r"\bqualified\b", m.group(0), re.I):
            return "staff nurse"  # a newly qualified nurse wants a band 5 / staff nurse job
        cand = _target_phrase_role(raw, location)
        if cand:
            return cand
    return None


def _workplace_role(text: str) -> str | None:
    m = _WORKPLACE_RE.search(text)
    if not m:
        return None
    place = m.group("place")
    return next((r for p, r in _WORKPLACE_ROLES if re.fullmatch(p, place, re.I)), None)


_GRAD_WORDS_RE = re.compile(r"\b(?:i\s+(?:have\s+|'ve\s+)?)?(?:just|recently|newly)\s+graduated\b|"
                            r"\b(?:(?:looking\s+for\s+)?(?:my|a)\s+)?first\s+job\b(?!\s+as\b)|"
                            r"\b(?:a\s+)?(?:recent|new|fresh)\s+grad(?:uate)?s?\b|"
                            r"\b(?:on\s+a\s+|for\s+a\s+)?grad(?:uate)?\s+(?:schemes?|programmes?|programs?)\b|"
                            r"\bgrad\b(?!\s+school)", re.I)


def parse_request(inp: Any) -> dict[str, Any]:
    """Regex/heuristics only (no LLM). Returns {role, location, skills, level, years}."""
    if isinstance(inp, dict):
        raw_skills = inp.get("skills") or []
        if isinstance(raw_skills, str):
            raw_skills = _split_skills(raw_skills, None)
        location = str(inp.get("city") or inp.get("location") or "").strip() or None
        if location and location.lower() in {"uk", "anywhere", "any"}:
            location = None
        role = str(inp.get("role") or "").strip()
        return {
            "role": role or None,
            "location": location,
            "skills": _merge_skills([str(s) for s in raw_skills], []),
            "level": _level_from_form(str(inp.get("level") or "")),
            "years": None,
        }

    text = re.sub(r"\s+", " ", str(inp or "")).strip()
    text = _GREETING_PREFIX_RE.sub("", text, count=1).strip()  # 'hey Job Elf, data analyst jobs in Leeds'
    # 'intern in United Kingdom', 'apprentice near Leeds': the level word is the search, as in 'intern jobs in ...'
    text = re.sub(r"^(interns?|apprentices?|trainees?)\s+(?=(?:in|near|around)\b)", r"\1 jobs ", text, flags=re.I)
    text = CORRECTION_PREFIX_RE.sub("", text, count=1).strip() or text  # 'I meant teacher', 'wait, barista'
    grad_level = False
    grad = _GRAD_WORDS_RE.search(text)
    if grad:  # 'grad scheme marketing London', 'just graduated, data analyst in Leeds': a level, not the job
        rest = re.sub(r"^[\s,.;:-]+|[\s,;:-]+$", "", re.sub(r"\s+", " ", _GRAD_WORDS_RE.sub(" ", text)))
        rest = re.sub(r"\s+([,.;])", r"\1", rest)
        rest = re.sub(r"^(?:(?:and|but|so|now|i|i'm|im|i\s+am|want|wanting|looking\s+for|need)\b[\s,]*)+", "", rest,
                      flags=re.I)
        out = parse_request(rest) if rest else {}
        if out.get("role") and _looks_like_role(str(out["role"])):
            return {**out, "level": out.get("level") or "entry"}
        # no other job named: 'grad scheme jobs in London' is a graduate-scheme search; 'I just graduated, need a
        # job in Leeds' has no job yet (ask which, at entry level)
        scheme = r"\bgrad(?:uate)?\s+(?:schemes?|programmes?|programs?)(?:\s+jobs?)?\b|\bgrad\b(?!\s+school)"
        if re.search(scheme, text, re.I):
            text = re.sub(scheme, "graduate jobs", text, flags=re.I).replace("jobs jobs", "jobs")
        else:
            grad_level = True  # parse the rest as usual; 'graduated' or 'first job' is never the job
            text = re.sub(r"\s+", " ", _GRAD_WORDS_RE.sub(" ", text)).strip(" ,.;:") or text
            # 'first job: apprentice in Leeds': the level word is the search, as in 'apprentice jobs in Leeds'
            text = re.sub(r"^(apprentice(?:ship)?s?|intern(?:ship)?s?|trainees?)\b(?!\s+jobs?\b)", r"\1 jobs", text,
                          flags=re.I)
    # 'receptionist (dental)', 'nurse (mental health)': the bracket says which kind of the job
    text = re.sub(r"\b([a-z]+)\s*\(([a-z]+(?:\s[a-z]+)?)\)",
                  lambda mm: f"{mm.group(2)} {mm.group(1)}" if mm.group(1).lower() in _JOB_NOUNS
                  and mm.group(2).lower() not in {s.lower() for s in SKILL_VOCAB} | set(_LEVEL_WORDS) else mm.group(0),
                  text, flags=re.I)
    text = re.sub(r"\b(entry|mid|senior|junior)[\s-]+level\b", r"\1-level", text, flags=re.I)  # one level word
    # 'three years' counts like '3 years'
    _nums = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
             "nine": "9", "ten": "10", "a couple of": "2", "a few": "3"}
    text = re.sub(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|a couple of|a few)(?=\s+(?:years?|yrs?)\b)",
                  lambda mm: _nums[mm.group(1).lower()], text, flags=re.I)
    # 'returning to work after 5 years', 'a 3 year break': time away is not experience
    years_m = next((y for y in _YEARS_RE.finditer(text) if not re.search(
        r"\b(?:after|break\s+of|gap\s+of|off\s+(?:work\s+)?for|out\s+of\s+work\s+for|away\s+for|out\s+for)\s*(?:about\s+|"
        r"almost\s+|nearly\s+|over\s+)?$", text[:y.start()], re.I)
        and not re.match(r"\s*(?:break|gap|off|out)\b", text[y.end():], re.I)), None)
    years = int(years_m.group(1)) if years_m else None
    location = _find_location(text)
    level = _level_from(text, years)

    role = ""
    tail = ""
    m = _ROLE_RE.search(text)
    from_story = False
    moved = _career_move_role(text, location)
    if moved:
        role, m, from_story = moved, None, True
        if years is not None and not any(w in _LEVEL_WORDS for w in re.findall(r"[a-z-]+", text.lower())):
            level = None  # 5 years in retail is not 5 years in admin
    elif len(text.split()) >= 7:  # a sentence about yourself: the job you WANT, not the first job word in it
        wanted = _wanted_role(text, location)
        target = None if wanted else _story_target(text, location)
        from_story = bool(wanted or target)
        if wanted:
            role, m = wanted, None
        elif target:
            # 'I used to be a chef ... something in an office like admin': the job they want, not the one they did
            role, m = target, None
            if years is not None and not any(w in _LEVEL_WORDS for w in re.findall(r"[a-z-]+", text.lower())):
                level = None  # 10 years in retail is not 10 years in admin
        elif not (m and _looks_like_role(_clean_role(m.group("role"), location))
                  and len(_clean_role(m.group("role"), location).split()) <= 4):
            story = _story_role(text, location)  # 'I've been a waitress ... move into a receptionist job in Bristol'
            if story:
                role, m, from_story = story, None, True
    if m:
        role = _clean_role(m.group("role"), location)
        tail = text[m.end():]
    if not role and m and re.search(r"\b(graduate|grad|apprentice(?:ship)?|internship|intern|trainee)s?\b",
                                    m.group("role"), re.I):
        # 'Graduate jobs in Edinburgh': the level word IS the search (graduate schemes, apprenticeships)
        role = re.search(r"\b(graduate|apprentice|intern|trainee)", m.group("role").lower()
                         .replace("grad ", "graduate ").replace("internship", "intern")).group(1)
        tail = text[m.end():]
    if not role:
        m2 = _IAM_RE.search(text)
        if m2:
            candidate = _clean_role(m2.group("role"), location)
            if _looks_like_role(candidate):
                role = candidate
                tail = text[m2.end():]
    if not role:
        # the first clause: 'Senior plumber New York. I know Gas Safe' -> 'Senior plumber New York'
        head = re.split(r"[,;:]|\.\s| [-–—] | in | near ", text, maxsplit=1, flags=re.IGNORECASE)[0]
        candidate = _clean_role(head, location)
        if candidate and len(candidate.split()) <= 5 and _looks_like_role(candidate):
            role = candidate
            tail = text[len(head):]
    if role and not from_story and len(text.split()) >= 7 and not _looks_like_role(role) and (
            _STORY_BITS_RE.search(role) or (_FIRST_PERSON_RE.search(text) and len(role.split()) >= 4)):
        role, tail = "", ""  # 'from nigeria studying msc in and': a life story, not a job title (ask which job)
    if not role or not _looks_like_role(role):
        # "I used to work in a shop and I'm looking for something part time": the everyday job at that workplace
        at_work = _workplace_role(text) if len(text.split()) >= 6 else None
        if at_work:
            role, tail = at_work, ""

    # "data analyst London SQL Python": words after the last job noun are skills, not part of the role.
    words = role.split()
    noun_idx = [i for i, w in enumerate(words) if w.lower().rstrip("s") in _JOB_NOUNS or w.lower() in _JOB_NOUNS]
    if noun_idx and noun_idx[-1] < len(words) - 1 and words[noun_idx[-1] + 1].lower() in {"de", "du", "of", "la", "le"}:
        noun_idx = []  # 'Chef de partie', 'Head of operations': one title, nothing after it is a skill
    if noun_idx and noun_idx[-1] < len(words) - 1:
        trailing = " ".join(words[noun_idx[-1] + 1:])
        role = " ".join(words[:noun_idx[-1] + 1])
        if all(t.lower() in SKILL_VOCAB for t in trailing.split()):
            trailing = ", ".join(trailing.split())  # "React TypeScript" -> two skills
        tail = trailing + (", " + tail if tail.strip() else "")
        tail = re.sub(r"\b(?:" + "|".join(re.escape(c) for c in WORLD_CITIES) + r")\b", " ", tail, flags=re.I)

    # Tail skills: drop the leading "in <city>" fragment, keep comma lists.
    tail = re.sub(r"^\s*(?:in|near|around)\s+[\w' -]+?(?=,|;|\bwith\b|\busing\b|$)", "", tail, flags=re.I)
    if location is None and role:  # 'Junior frontend developer UK', 'graphic designer United Kingdom asap'
        country = _named_country(text)
        if country:
            import places
            location = places.country_display(country)
    skills = _merge_skills(_split_skills(tail, location) if role else [], _vocab_skills(text))
    skills = [s for s in skills if not _boundary_search(role, s)]

    if grad_level:
        role = "" if re.match(r"graduat", role or "", re.I) else role
        level = level or "entry"
    return {"role": role or None, "location": location, "skills": skills, "level": level, "years": years}


# Words that turn the same job noun into a different job (and a different registration)
_OTHER_KIND = {"nurse": {"nursery", "dental", "veterinary", "vet"}}


# Qualifiers in a title that name experience wanted, not the job: '(Accounting Experience)', 'with retail background'.
_QUALIFIER_RE = re.compile(r"\s*\((?=[^)]*\b(?:experience|background|speaking|knowledge|exposure)\b)[^)]*\)|"
                           r"\s+(?:with|w/)\s+[^,()|]*\b(?:experience|background)\b[^,()|]*", re.I)
_ASSISTANT_TO_RE = re.compile(r"\bassistant\s+(?!to\b)(?:[a-z&]+\s+){0,2}(?:manager|director|head|buyer|merchandiser|editor|"
                              r"producer|principal|controller)\b", re.I)
_B2B_SALES_RE = re.compile(r"\b(?:institutional|enterprise|b2b|inside sales|corporate|wholesale|crypto|account "
                           r"executive|business development|saas|fx|foreign exchange|trading)\b", re.I)
# Office jobs that share words with shop-floor titles: 'Customer Success Advisor', 'Retail Partnerships Manager'.
_NOT_SHOP_FLOOR_RE = re.compile(r"\bcustomer\s+(?:success|support|experience)\b|\bpartnerships?\b|\bselection\b|"
                               r"\bintelligence\b|\barchitect\b|\bstrateg\w*|\baccount\s+manag\w*|\banalyst\b", re.I)
# A shop-floor job ('Retail assistant', 'Sales assistant'): office customer service is a different job
_SHOP_ROLE_RE = re.compile(r"\b(?:retail|shop|store)\b|^\s*(?:sales|customer)\s+(?:assistant|associate)\s*$", re.I)
# Not a vacancy: a 'register your interest' form, a talent pool or a 'send us your CV' page.
_NOT_A_VACANCY_RE = re.compile(r"\bregister\s+(?:your\s+)?interest\b|\bexpressions?\s+of\s+interest\b|"
                               r"(?<!recruiter, )(?<!recruiter )(?<!partner, )(?<!manager, )"
                               r"\btalent\s+(?:pool|community|network)\b(?!\s+(?:manager|lead|coordinator|co-ordinator|"
                               r"recruiter|partner|specialist|director|associate|advisor|executive|officer))|"
                               r"\bsubmit\s+your\s+(?:resume|cv)\b|"
                               r"\bfuture\s+opportunit(?:y|ies)\b|\bspeculative\s+application\b|"
                               r"\bgeneral\s+application\b(?!\s+(?:developer|engineer|programmer|architect|analyst|"
                               r"support|specialist|administrator|consultant))|"
                               # placeholder postings: 'AMER Template - Sales Associate', 'Sales Associate (Evergreen)';
                               # never a real employer or field ('Nurse - Evergreen Health', 'Data Engineer (Pipeline)')
                               r"\btemplate\s*[-–:|]|[-–:|(]\s*template\b|"
                               r"\(\s*evergreen\s*\)|\bevergreen\s+(?:posting|requisition|req|role)\b|"
                               r"\b(?:talent|candidate)\s+pipeline\b", re.I)


def not_a_vacancy(title: str) -> bool:
    """True for an ad that isn't a live job ('Register your interest - New Store Opening', 'Talent Pool')."""
    return bool(_NOT_A_VACANCY_RE.search(str(title or "")))


# A building architect is the default 'architect'; these words in a title make it an IT, chip or solutions architect
_TECH_ARCH_RE = re.compile(
    r"\b(?:soc|solutions?|software|cloud|data|enterprise|it|chip|mcu|silicon|cpu|gpu|asic|fpga|hardware|security|"
    r"technical|technology|systems?|services?|network(?:ing)?|platform|salesforce|aws|azure|gcp|integrations?|applications?|"
    r"infrastructure|ai|ml|devops|java|sap|oracle|servicenow|microsoft|identity|api|front[- ]?end|back[- ]?end|"
    r"full[- ]?stack|mobile|database|storage|digital|product|ux|ui|information|crm|erp|dynamics|automation|qa|"
    r"embedded|firmware|kubernetes|llm|iot|telecoms?|5g|wireless|cyber|threat|devsecops|middleware|mainframe)\b", re.I)
# Online tutoring gigs: an ESL / online English tutor is not a school teacher job
_ONLINE_TUTOR_RE = re.compile(r"\b(?:online|esl|tefl|tesol|efl|virtual|remote)\b", re.I)
_HOME_SALES_RE = re.compile(r"\b(?:work(?:ing)?\s+from\s+home|wfh|remote|virtual|home[- ]based)\b", re.I)
# A field word inside the role phrase makes it another job: 'Financial Crime Data Analyst' is not a financial
# analyst, 'Digital Marketing Sales Executive' not a digital marketing executive
_FIELD_INFIX = {"data", "sales", "crime", "fraud", "people", "security", "legal", "clinical", "research", "nursing",
                "talent", "hr", "recruitment", "compliance", "risk", "operations", "engineering", "based", "abm",
                "prescribing", "link", "physician", "practitioner", "doctor"}
# Words anywhere in a title that turn the user's job into another one (key: the role phrase or its head noun)
_OTHER_JOB_WORDS = {
    "developer": {"content", "learning", "elearning", "relations", "devrel", "property", "land", "instructional",
                  "courseware"},
    "data engineer": {"centre", "center"},
    "tutor": {"clinical", "nursing", "midwifery", "practice"},
    "teaching assistant": {"operations", "acquisition", "recruitment", "talent"},
    "chef": {"helper"}, "cook": {"helper"},
    "analyst": {"laboratory", "lab", "microbiology", "chemistry", "chemical"},
    "researcher": {"operations", "ops", "nurse", "nursing"},
    "operations manager": {"people", "talent", "hr", "trainer"},
}
_RECRUIT_TITLE_RE = re.compile(r"\brecruit(?:er|ers|ing|ment)\b|talent acquisition|\bsourcer\b|headhunter", re.I)
_TUTORING_RE = re.compile(r"\btutor(?:ing|s)?\b|private lessons", re.I)
# Shop-floor and kitchen jobs are done on site: a 'remote' or 'work from home' listing is phone or online sales
_SHOP_FLOOR_ROLE_RE = re.compile(r"\b(?:shop|retail|store|cashier|barista|waiter|waitress|chef|cook|kitchen|"
                                 r"bartender|housekeep\w*|merchandis\w*)\b|^\s*sales\s+(?:assistant|associate)\s*$",
                                 re.I)
_REMOTE_JOB_RE = re.compile(r"\bremote\b|work(?:ing)?\s+from\s+home|\bwfh\b|\banywhere\b|home[- ]based", re.I)
# A field word just before a generic role word narrows it to another job: 'People Operations Manager' is HR,
# 'Atlassian Cloud Engineer' is one vendor's tools
_NARROW_PREFIX = {
    "operations": {"people", "product", "engineering", "revenue", "sales", "marketing", "business", "it", "tech",
                   "technology", "data", "security", "hr", "talent", "legal", "finance", "financial", "payments",
                   "payment", "trust", "fraud", "clinical", "network", "cloud", "platform", "dev", "ml", "ai",
                   "partner", "program", "programme", "gtm", "deal", "credit", "lending", "loan", "loans"},
    "support": {"biomedical", "laboratory", "lab", "cell", "technical", "it", "pathology", "science", "sterile",
                "decontamination"},
    "cloud": {"atlassian", "salesforce", "oracle", "sap", "servicenow", "workday", "netsuite", "dynamics", "adobe",
              "marketing", "commerce", "hubspot", "zendesk"},
}


# Words shared by many unrelated jobs: one of these alone, without the job noun, never makes a title match
_GENERIC_ROLE_WORDS = {"management", "operations", "operational", "research", "cloud", "business", "service",
                       "services", "support", "customer", "general", "project", "office", "team", "development",
                       "digital", "technical", "graduate", "trainee", "senior", "junior", "lead", "administrative"}


# Job nouns whose specialism is a different job: an SEN teacher is not a music teacher, a care assistant not a
# physician assistant. (Analysts are left out: a reporting analyst stays a close match for a data analyst.)
_SPECIALISM_HEADS = {"teacher", "tutor", "assistant", "worker", "nurse", "architect", "technician", "officer",
                     "engineer", "therapist", "practitioner", "lecturer", "surveyor", "inspector", "designer"}


# Words before a job noun that describe the contract or the person, never a specialism: 'Qualified Teacher'
_NOT_SPECIALISM = {"qualified", "supply", "cover", "experienced", "permanent", "temporary", "temp", "nqt", "ect", "ects",
                   "newly", "registered", "locum", "relief", "bank", "agency", "fixed", "term", "full", "part", "time",
                   "maternity", "flexible", "contract", "interim", "deputy", "new"}


def _is_level_word(w: str) -> bool:
    return bool(_SENIOR_TITLE_RE.fullmatch(w) or _JUNIOR_TITLE_RE.fullmatch(w)) or w in _ROLE_STOPWORDS \
        or w.isdigit() or w in _NOT_SPECIALISM


def _role_hit(role: str, title: str) -> float:
    """_role_hit_words, then the precision rules: a shared generic word (management, operations, assistant,
    architect, research, analyst, cloud) is never enough; the head noun and its modifiers must agree."""
    words = [w for w in re.findall(r"[a-z0-9+#]+", role.lower()) if w not in _ROLE_STOPWORDS]
    title = re.sub(r"\bco-ordinat", "coordinat", str(title or ""), flags=re.I)  # 'Co-ordinator' = 'Coordinator'
    fit = _role_hit_words(role, title)
    if not words or fit <= 0:
        return fit
    toks = re.findall(r"[a-z0-9+#]+", _QUALIFIER_RE.sub(" ", str(title or "")).lower())
    head, mods = words[-1], words[:-1]
    head_at = [i for i, t in enumerate(toks) if sources.word_match(head, t)]
    role_low = set(words)
    if not re.search(r"recruit|talent|sourc|headhunt", role, re.I) and _RECRUIT_TITLE_RE.search(title):
        return min(fit, 0.25)  # 'Recruitment Consultant - Doctors Division' is a recruiter's job, not a doctor's
    if not re.search(r"tutor|teach|lesson|instruct", role, re.I) and _TUTORING_RE.search(title):
        return min(fit, 0.25)  # 'UX / UI Designer - Private Lessons' is a tutoring gig
    other = _OTHER_JOB_WORDS.get(" ".join(words), set()) | _OTHER_JOB_WORDS.get(head.rstrip("s"), set())
    if other & (set(toks) - role_low) or (head.rstrip("s") == "developer" and "business" not in role_low
                                           and re.search(r"\bbusiness\s+developers?\b", " ".join(toks))):
        return min(fit, 0.25)  # 'E-Learning Developer', 'VIP Business Developer', 'Data Centre Engineer', 'Cook Helper'
    if head.rstrip("s") in ("teacher", "lecturer") and mods:
        m = re.search(rf"\b{head.rstrip('s')}s?\s+of\s+([a-z]+)", " ".join(toks))
        if m and m.group(1) not in role_low | {"the", "a", "an"}:
            return min(fit, 0.25)  # 'Teacher of Music' for a primary teacher: a subject teacher job
    if fit < 0.99:
        if not mods:
            return fit
        matched = sum(1 for w in words if any(sources.word_match(w, t) for t in toks))
        if not head_at and matched <= 1 and any(w in _GENERIC_ROLE_WORDS for w in mods
                                                 if any(sources.word_match(w, t) for t in toks)):
            return min(fit, 0.25)  # 'Medicines Management Administrator' for a management trainee: another job
        if head_at and head.rstrip("s") in _SPECIALISM_HEADS \
                and not any(any(sources.word_match(w, t) for t in toks) for w in mods):
            i = head_at[0]
            j = i - 1
            while j >= 0 and _is_level_word(toks[j]):
                j -= 1
            if j >= 0 and toks[j].isalpha() and toks[j] not in ("and", "or", "for", "with", "the", "a", "an"):
                return min(fit, 0.25)  # 'Music Teacher' for an SEN teacher, 'Physician Assistant' for a carer
        return fit
    if head in ("architect", "architects") and not any(_TECH_ARCH_RE.search(w) for w in mods) \
            and _TECH_ARCH_RE.search(" ".join(toks)):
        return 0.25  # 'Staff SoC Architect', 'Solutions Architect': not a building architect
    if head in ("teacher", "teachers", "tutor", "tutors") and not any(_ONLINE_TUTOR_RE.search(w) for w in mods) \
            and _ONLINE_TUTOR_RE.search(" ".join(toks)):
        return 0.25  # 'Online English Teacher', 'ESL Teachers': online tutoring gigs, not a school teacher job
    if _SHOP_ROLE_RE.search(role) and _HOME_SALES_RE.search(str(title or "")):
        return 0.5  # 'Sales Associate - Work From Home': phone sales, not a shop floor job
    verdicts = []
    for variant in sources.role_variants(" ".join(words)):  # 'healthcare assistant' is also 'care assistant'
        vw = variant.split()
        if len(vw) < 2:
            continue
        v_heads = [i for i, t in enumerate(toks) if sources.word_match(vw[-1], t)]
        first = next((i for i, t in enumerate(toks) if sources.word_match(vw[0], t)), None)
        if first is None or not v_heads or first >= v_heads[-1]:
            continue
        v_low = role_low | set(vw)
        between = set(toks[first + 1:v_heads[-1]]) - v_low
        narrow = _NARROW_PREFIX.get(vw[0], set())
        if between & (_OTHER_HEADS | _FIELD_INFIX):
            verdicts.append(0.25)  # 'Financial Crime Data Analyst', 'Care Nurse Practitioner or Physician Assistant'
        elif first > 0 and toks[first - 1] in narrow - v_low:
            verdicts.append(0.25)  # 'People Operations Manager', 'Atlassian Cloud Engineer', 'Biomedical Support Worker'
        else:
            return fit  # the role phrase sits in the title as one job
    if verdicts:
        return min(fit, min(verdicts))
    return fit


def _role_hit_words(role: str, title: str) -> float:
    """Share of the role named in the title. Same word, plural or -er/-ing form only ('account' is not
    'accountant'), all in one part of the title with the head noun ('Product designer' is not 'Director,
    Product Management - Design Systems'), synonyms count ('UX researcher' = 'User Researcher')."""
    words = [w for w in re.findall(r"[a-z0-9+#]+", role.lower()) if w not in _ROLE_STOPWORDS]
    if not words:
        return 0.0
    # 'Business Development Representative (Audit/Accounting Experience)': the experience asked for is not the job
    title = _QUALIFIER_RE.sub(" ", str(title or "")).strip() or str(title or "")
    fit = sources.role_fit(" ".join(words), title)
    if fit >= 0.99 and words[-1] == "assistant" and _ASSISTANT_TO_RE.search(title):
        return 0.5  # 'Assistant Sales Manager', 'Assistant Store Manager': a manager's job, not a shop-floor assistant
    other_field = re.search(rf"\b{re.escape(words[0])}\s+(support|marketing|sales|success|operations|ops|design|care)\s+"
                            rf"{re.escape(words[-1])}", title, re.I) if len(words) >= 2 else None
    if fit >= 0.99 and other_field and other_field.group(1).lower() not in words and not re.search(
            rf"\b{re.escape(' '.join(words))}", title, re.I):
        return 0.5  # 'Product Support Manager', 'Product Marketing Manager' are other jobs than a product manager
    if fit >= 0.99 and _SHOP_ROLE_RE.search(role) and (
            _B2B_SALES_RE.search(title) or _NOT_SHOP_FLOOR_RE.search(title) or (
                re.search(r"\bcustomer\s+(?:care|service)\b", title, re.I)
                and not re.search(r"\b(?:retail|store|shop)\b", title, re.I))
            or (not re.search(r"\b(?:manager|supervisor|lead|head)\b", role, re.I)
                and re.search(r"\b(?:manager|supervisor|director|head|lead)\b", title, re.I))):
        # 'Institutional Sales Associate, Crypto', 'Customer Care Assistant': office jobs, not a shop floor job;
        # 'Sales Floor Manager' runs the shop floor ('Retail Customer Care Assistant' is on it)
        return 0.5
    quals = _OTHER_KIND.get(words[-1].rstrip("s"), set())
    if fit >= 0.99 and quals & (set(re.findall(r"[a-z]+", str(title or "").lower())) - set(words)):
        return 0.5  # 'Nursery Nurse' or 'Dental Nurse' for a nurse: a different job with the same noun
    if fit >= 0.99 and _other_job_head(" ".join(words), title):
        return 0.5  # 'Teaching Assistant' for a teacher, 'Nursing Administrator' for a nurse: a different job
    if fit >= 0.99:
        # the field only after 'in'/'of': 'Apprenticeship Skills Co-ordinator in Plumbing', 'Head of Nursing' are
        # other jobs in that field, unless the part before names the job too ('Nurse in Charge')
        m = re.search(r"^(?P<head>.+?)\s+(?:in|of)\s+(?P<tail>.+)$", str(title or ""), re.I)
        if m and sources.role_fit(" ".join(words), m.group("head")) < 0.99 \
                and sources.role_fit(" ".join(words), m.group("tail")) >= 0.99:
            return 0.5
    return fit


# Job nouns that make a title a different job when the user's own job noun is only there as '-ing'/'-y' form:
# 'Teaching Assistant' is not a teacher, 'Nursing Administrator' is not a nurse, 'Pharmacy Technician' not a
# pharmacist. (When the title has the user's own noun too, e.g. 'Teacher and Assistant Head', it still counts.)
_OTHER_HEADS = {"assistant", "assistants", "administrator", "admin", "technician", "coordinator", "co-ordinator",
                "receptionist", "secretary", "clerk", "officer", "manager", "director", "supervisor",
                "apprentice", "trainer", "educator", "lecturer", "recruiter", "consultant", "advisor", "adviser",
                "porter", "cleaner", "driver", "scientist", "researcher", "engineer", "developer", "designer",
                "analyst", "practitioner", "associate", "worker", "operative", "planner", "nurse", "nurses",
                "inspector", "inspectors",  # 'Plumbing Inspector' is not a plumber job
                # teaching a trade is a different job: 'Programme Tutor in Plumbing' is not a plumber job
                "tutor", "tutors", "teacher", "instructor", "assessor", "mentor", "verifier", "lecturers", "programme",
                "curriculum"}


def _other_job_head(role: str, title: str) -> bool:
    toks = set(re.findall(r"[a-z]+", str(title or "").lower()))
    heads = {v.split()[-1] for v in sources.role_variants(role) if v.split()}
    if any(h in toks or h + "s" in toks or h + "es" in toks for h in heads):
        return False  # the user's own job noun is in the title
    return bool((toks & _OTHER_HEADS) - set(re.findall(r"[a-z]+", role.lower())))


# Skills that only make sense as a gap for one family of roles ('NHS' is never a software engineer's gap,
# 'Figma' never a marketer's): skill set -> role pattern that may be told about it.
_GAP_FAMILIES = [
    ({"nhs", "nmc", "safeguarding", "patient care", "phlebotomy", "qts"},
     re.compile(r"nurs|care|health|teach|tutor|pharm|doctor|clinic|medic|midwi|physio|therap|social|support worker|"
                r"paramedic|dent|school|lectur", re.I)),
    ({"figma", "adobe", "photoshop", "illustrator", "indesign", "after effects", "sketch", "ui", "ux"},
     re.compile(r"design|\bux\b|\bui\b|front ?end|web|creative|animat|artist|illustrat|video|graphic", re.I)),
    ({"crm", "salesforce", "hubspot", "seo", "google analytics", "copywriting"},
     re.compile(r"market|sales|account (?:exec|manag)|business development|customer|growth|seo|content|copy|crm|"
                r"social media|e-?commerce|brand|communications|\bpr\b", re.I)),
]


def _gap_skills(profile_skills: list[str], hay: str, role: str = "") -> list[str]:
    have = [s.lower() for s in profile_skills]
    tech_role = bool(_TECH_ROLE_RE.search(role or ""))
    gaps = []
    for label in _vocab_skills(hay, strict=True):
        low = label.lower()
        if any(low in h or h in low for h in have):
            continue
        if role and not tech_role and low in _DEV_STACK:
            continue
        if role and any(low in fam and not rx.search(role) for fam, rx in _GAP_FAMILIES):
            continue
        if low in {"ux", "ui"} and re.search(r"\b(?:ux|ui)\b", " ".join(have), re.I):
            continue  # never 'gap: UI' for a UX designer
        gaps.append(label)
    return gaps[:3]


def _short_why(text: str, max_words: int = 15) -> str:
    words = str(text or "").replace("\n", " ").split()
    return " ".join(words[:max_words]).strip()


def company_stem(name: str) -> str:
    """'Whalar Group Ltd' -> 'whalar': lowercase, legal suffixes and punctuation removed."""
    return re.sub(r"[^a-z0-9]+", "", _LEGAL_SUFFIX_RE.sub(" ", str(name or "").lower()))


def location_fit(want: str | None, job_location: str) -> tuple[int, str]:
    """Score adjustment + short note for how the job's location matches the requested one."""
    if not want:
        return 0, ""
    loc = str(job_location or "").lower()
    is_remote = bool(_REMOTE_JOB_RE.search(loc))
    if "remote" in want.lower():
        return (5, "remote") if is_remote else (-12, "")
    import places

    if places.in_place(str(job_location or ""), want):
        return 6, f"in {want}"
    if is_remote:
        return 0, "remote"
    country = WORLD_CITIES.get(want)
    tokens = (country,) if country else (_UK_TOKENS if want in UK_CITIES else ())
    if any(t and _boundary_search(loc, t) for t in tokens):
        return -6, ""
    return -15, ""


# Jobs done on site (shifts, patients, customers, a building): 'ask about hybrid' is never a useful tip for these.
ONSITE_ROLE_RE = re.compile(
    r"\b(nurs\w*|carer|care|chef|cook|commis|barista|waiter|waitress|waiting|bar|kitchen|retail|shop|store|sales assistant|"
    r"customer assistant|cashier|warehouse|picker|packer|driver|delivery|security officer|security guard|door supervisor|cleaner|cleaning|"
    r"teach\w*|porter|hospitality|front of house|housekeep\w*|midwi\w*|paramedic|pharmac\w*|healthcare|support worker|"
    r"receptionist|electrician|plumber|mechanic|labourer|construction|operative|forklift|caretaker|nanny|childcare|"
    r"nursery|hairdress\w*|beauty|physio\w*|dental|vet\w*|lifeguard|steward|crew|team member)\b", re.I)


def distance_adj(miles: Any) -> int:
    """Fit penalty for a job outside the user's city: a short commute costs little, a move costs a lot."""
    if not isinstance(miles, (int, float)) or miles <= 10:
        return 0
    return -3 if miles <= 25 else -6 if miles <= 50 else -10 if miles <= 100 else -14


def apply_distance(job: dict[str, Any]) -> None:
    """Take the commute off a scored job's fit % once (its 'Why this %' place line shows the same number)."""
    adj = distance_adj(job.get("miles"))
    if not adj or job.get("dist_adj") is not None or job.get("score") is None:
        return
    job["dist_adj"] = adj
    try:
        job["score"] = max(5, int(job["score"]) + adj)
    except (TypeError, ValueError):
        return
    parts = job.get("fit_parts")
    if isinstance(parts, dict):
        job["fit_parts"] = {**parts, "place": int(parts.get("place") or 0) + adj,
                            "raw": int(parts.get("raw") or 0) + adj}


def apply_wide_place(job: dict[str, Any], home_city: str) -> None:
    """A search widened past the user's city: remember the city, so 'Why this %' says how far the job is (or that I
    can't tell) instead of a tick for 'in the UK'."""
    if not job.get("wide_from"):
        job["wide_from"] = home_city
    parts = job.get("fit_parts")
    if job.get("miles") is not None or job.get("wide_adj") is not None or not isinstance(parts, dict):
        return
    # I can't tell how far it is ('United Kingdom', a county): being somewhere in the country earns no place points
    pts = int(parts.get("place") or 0)
    if pts <= 0 or job.get("score") is None:
        return
    job["wide_adj"] = -pts
    raw = int(parts.get("raw") or 0) - pts
    try:
        job["score"] = max(5, min(int(job["score"]), raw))
    except (TypeError, ValueError):
        return
    job["fit_parts"] = {**parts, "place": 0, "raw": raw}


_EXEC_TITLE_RE = re.compile(r"\b(principal|head|headteacher|deputy|director|vp|vice president|chief)\b",
                            re.IGNORECASE)
_MID_TOO_HIGH_RE = re.compile(r"\b(lead|staff)\b", re.IGNORECASE)
_PLAIN_SENIOR_RE = re.compile(r"\b(senior|sr|snr)\b", re.IGNORECASE)
_ABOVE_JUNIOR_RE = re.compile(r"\b(manager|architect|higher level|hlta|deputy|team leader|specialist nurse|"
                              r"band\s*[6-9]|ward sister|sister|charge nurse|"
                              r"advanced practitioner|sous chef|head chef|chef de partie|junior sous chef)\b",
                              re.IGNORECASE)
# Starter titles a senior user (5+ years) is above: 'Assistant Cook' for a senior chef
_BELOW_SENIOR_RE = re.compile(r"\b(assistant cook|assistant chef|commis(?: chef)?|kitchen assistant|kitchen porter|"
                              r"trainee|apprentice\w*)\b", re.IGNORECASE)
_MIDWEIGHT_RE = re.compile(r"\b(midweight|mid-weight|intermediate|ii|iii)\b", re.IGNORECASE)
_OFFICER_RE = re.compile(r"\b(officer|supervisor)\b", re.IGNORECASE)  # above an entry-level start ('Training Officer')
# Titles a junior or 2-4 years user should never see as a 70%+ 'good match' (they wait behind 'Show weaker matches')
_ABOVE_MID_RE = re.compile(r"\b(senior|sr|snr|lead|principal|head|headteacher|deputy|staff|director|vp|chief)\b",
                           re.IGNORECASE)


# NHS-style grades in a title: Band 6+ / Sister / Charge Nurse is a senior post; preceptorship or 'newly qualified'
# is a first post (so a 10-year nurse and a new graduate don't get the same list)
_SENIOR_BAND_RE = re.compile(r"\b(band\s*[6-9]|ward sister|sister|charge nurse|clinical lead|team leader)\b", re.I)
_ENTRY_BAND_RE = re.compile(r"\b(preceptorship|newly qualified|nqn|nqt|ect|early career|band\s*[2-4]|"
                            r"no experience (?:needed|required))\b", re.I)


def _not_in_role(words: list[str], role: str) -> list[str]:
    """Level words in a title that the user's own role doesn't name ('manager' is fine for 'Marketing manager')."""
    return [w for w in words if not re.search(rf"\b{re.escape(w)}\b", role or "", re.I)]


# 'Staff' is a level only in front of a specialist title ('Staff Engineer', 'Staff Data Scientist'). In 'Bar & Waiting
# Staff', 'Kitchen Staff', 'Staff Nurse' or 'Retail Staff' it just means crew or employee.
_STAFF_LEVEL_NEXT = (r"(?:software|engineer\w*|data|product|machine|ml|ai|research\w*|backend|back-end|frontend|front-end|"
                     r"full[- ]?stack|platform|site|security|designer|ux|ui|scientist|developer|infrastructure|"
                     r"technical|analytics|mobile|ios|android|cloud|devops|sre|systems?|applied|quantitative|"
                     r"solutions?|frontend|web|database|network\w*|firmware|hardware|game|graphics)")


# ...and never in front of these everyday jobs: a Staff Accountant / Auditor is a classic entry-level job, a Staff
# Nurse / Pharmacist / Writer / Attorney a regular one ('Staff Accountant Data Analytics' is no tech level either)
_STAFF_PLAIN_NEXT_RE = re.compile(r"\bstaff\s+(?=(?:accountant|accounting|auditor|audit|nurse|pharmacist|writer|"
                                  r"attorney|physician|therapist|psychologist|chaplain|tax|bookkeeper)\b)", re.I)


def _level_title(title: str) -> str:
    t = re.sub(r"\bstaff\s+nurse", "nurse", str(title or ""), flags=re.I)
    t = _STAFF_PLAIN_NEXT_RE.sub("", t)
    # 'Staff+ Engineer', 'Member of Technical Staff (Software Engineer)' stay a level; 'Kitchen Staff' doesn't
    # 'Staff Brand Designer', 'Staff Forward Deployed Product Manager' (one or two words between) are a level too
    return re.sub(rf"(?<!technical )\bstaff\b(?![+])(?![\s(,:–-]+(?:[A-Za-z&]+\s+){{0,2}}{_STAFF_LEVEL_NEXT}\b)", " ", t,
                  flags=re.I)


def level_ok(level: str | None, title: str, role: str = "") -> bool:
    """Hard seniority filter for the top list: a junior never sees Senior/Lead/Manager roles, a mid-level
    (2-4 years) user never sees Head/Director/Principal roles, unless their own role names that level."""
    t, r = _level_title(title), str(role or "")
    if level in {"entry", "junior"}:
        bad = [m.group(0).lower() for rx in (_SENIOR_TITLE_RE, _ABOVE_JUNIOR_RE, _MIDWEIGHT_RE, _OFFICER_RE)
               for m in rx.finditer(t)]
    elif level == "mid":
        bad = [m.group(0).lower() for m in _ABOVE_MID_RE.finditer(t)]
    elif level == "senior":  # a senior user never sees internships, graduate or junior roles
        bad = [m.group(0).lower() for m in _JUNIOR_TITLE_RE.finditer(t)]
    else:
        return True
    return all(re.search(rf"\b{re.escape(b)}\b", r, re.I) for b in bad)


def level_fit(level: str | None, title: str, role: str = "") -> tuple[int, str]:
    """Penalty for a seniority mismatch between the query level and the job title. A level word the user's own
    role names ('manager' in 'Marketing manager', 'lead' in 'Team lead') is never a mismatch."""
    title = _level_title(title)

    def hits(*rxs) -> list[str]:
        return _not_in_role([m.group(0).lower() for rx in rxs for m in rx.finditer(title)], role)

    if level in {"entry", "junior"}:
        if hits(_SENIOR_TITLE_RE, _ABOVE_JUNIOR_RE, _MIDWEIGHT_RE, _OFFICER_RE):
            return -20, ""
        if _JUNIOR_TITLE_RE.search(title) or _ENTRY_BAND_RE.search(title):
            return 5, "junior-friendly" if level == "junior" else "entry level"
    if level == "mid":
        if hits(_EXEC_TITLE_RE, _MID_TOO_HIGH_RE):
            return -15, ""
        if hits(_JUNIOR_TITLE_RE):
            return -10, ""
        if _PLAIN_SENIOR_RE.search(title):
            return -6, ""
        if re.search(r"\b(mid|mid-level|midweight|intermediate)\b", title, re.I):
            return 3, "mid level"
    if level == "senior":
        if _JUNIOR_TITLE_RE.search(title):
            return -15, ""
        if hits(_BELOW_SENIOR_RE):
            return -10, ""
        if _SENIOR_TITLE_RE.search(title) or _SENIOR_BAND_RE.search(title):
            return 4, "senior level"
        if _ENTRY_BAND_RE.search(title):
            return -6, ""  # a preceptorship or newly-qualified post for someone with 5+ years
    if not level and hits(_EXEC_TITLE_RE):  # level unknown: a Director / Head of role never leads a plain search
        # school leadership (Deputy Head, Headteacher) is a different post from the class teacher searched for
        return (-10 if re.search(r"\b(?:deputy|head\s*teacher|headteacher|assistant head)\b", title, re.I) else -6), ""
    return 0, ""


def is_step_up(title: str, role: str = "") -> bool:
    """A step-up post for the job searched for ('Higher Level Teaching Assistant', 'Sous Chef', 'Senior Carer')."""
    t = _level_title(title)
    return bool(_not_in_role([m.group(0).lower() for rx in (_PLAIN_SENIOR_RE, _ABOVE_JUNIOR_RE)
                              for m in rx.finditer(t)], role))


def age_days(created: Any) -> int | None:
    """Days since a job was posted ('2026-12-11T09:00:00Z', 'Fri, 11 Dec 2026 09:00:00 GMT', epoch seconds), or None
    when the date is missing or unreadable. A date in the future counts as today."""
    if created in (None, ""):
        return None
    posted = None
    if isinstance(created, (int, float)) and created > 0:
        ts = created / 1000 if created > 10 ** 11 else created
        posted = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date()
    else:
        raw = str(created).strip()
        try:
            posted = datetime.date.fromisoformat(raw[:10])
        except ValueError:
            try:
                from email.utils import parsedate_to_datetime
                posted = parsedate_to_datetime(raw).date()
            except (TypeError, ValueError, IndexError):
                return None
    return max(0, (datetime.date.today() - posted).days)


FRESH_MAX_DAYS = 30  # older ads are hidden from the top list (unless that leaves fewer than 3 jobs)
CLOSING_SOON_DAYS = 3
STALE_MAX_DAYS = 120  # older ads never reach the top list, even when nothing fresher is live


def days_to_close(closes: Any) -> int | None:
    """Days until a job's closing date (0 = closes today, negative = already closed), or None when not listed."""
    raw = str(closes or "").strip()
    if not raw:
        return None
    try:
        return (datetime.date.fromisoformat(raw[:10]) - datetime.date.today()).days
    except ValueError:
        return None


def is_closed(job: dict[str, Any]) -> bool:
    """The ad's closing date has passed (jobs with no closing date are never 'closed')."""
    left = days_to_close(job.get("closes"))
    return left is not None and left < 0


def closes_text(closes: Any) -> str:
    """'Closes today' / 'Closes tomorrow' / 'Closes in 5 days' / 'Closes 12 Jan' / '' (no date or already closed)."""
    left = days_to_close(closes)
    if left is None or left < 0:
        return ""
    if left == 0:
        return "Closes today"
    if left == 1:
        return "Closes tomorrow"
    if left <= 14:
        return f"Closes in {left} days"
    d = datetime.date.fromisoformat(str(closes).strip()[:10])
    return f"Closes {d.day} {d.strftime('%b')}"


def dates_text(job: dict[str, Any]) -> str:
    """'Posted 3 days ago · Closes in 5 days' (the closing part only when the ad gives one)."""
    close = closes_text(job.get("closes"))
    return posted_text(job.get("created")) + (f" · {close}" if close else "")


def posted_text(created: Any) -> str:
    """'Posted today' / 'Posted yesterday' / 'Posted 3 days ago' / 'Posted 2 weeks ago' / 'Posted 3 months ago' /
    'Date not listed'."""
    age = age_days(created)
    if age is None:
        return "Date not listed"
    if age == 0:
        return "Posted today"
    if age == 1:
        return "Posted yesterday"
    if age < 14:
        return f"Posted {age} days ago"
    if age < 60:
        return f"Posted {age // 7} weeks ago"
    return f"Posted {age // 30} months ago"


def fresh_variant(created: Any) -> str:
    """Badge colour: green for this week, blue up to a month, amber for older (or no date: blue)."""
    age = age_days(created)
    if age is None:
        return "info"
    return "success" if age <= 7 else ("info" if age <= FRESH_MAX_DAYS else "warning")


def _recency_adj(created: str) -> int:
    """+4 for postings from the last 2 days, +3 for the last week, -3 for ones older than a month, -8 past 3 months
    (unknown: 0)."""
    age = age_days(created)
    if age is None:
        return 0
    return 4 if age <= 2 else (3 if age <= 7 else (-8 if age > 90 else (-3 if age > FRESH_MAX_DAYS else 0)))


def fresh_first(jobs: list[dict[str, Any]], keep_min: int = TOP_K) -> tuple[list[dict[str, Any]], int]:
    """Hide ads older than FRESH_MAX_DAYS (a job with no date is kept) unless that leaves fewer than `keep_min`.
    Returns (jobs, n_old_kept): n_old_kept > 0 means old ads were kept and the user should be told."""
    jobs = [j for j in jobs if not is_closed(j)]  # past its closing date: never shown, however good the fit
    # an 'evergreen' ad posted months ago is almost always filled or a talent pool: never a top match
    jobs = [j for j in jobs if (age_days(j.get("created")) or 0) <= STALE_MAX_DAYS]
    old = [j for j in jobs if (age_days(j.get("created")) or 0) > FRESH_MAX_DAYS]
    if not old:
        return jobs, 0
    fresh = [j for j in jobs if (age_days(j.get("created")) or 0) <= FRESH_MAX_DAYS]
    if len(fresh) >= keep_min:
        return fresh, 0
    return jobs, len(old)


TITLE_ONLY_MAX = 74  # fit cap when the user gave skills and the ad matches none of them
DESC_CLIPPED_AT = 590  # the shortest description cap a source uses (UK feeds keep 600 chars, others 1,500)
DESC_MIN_FULL = 800  # a summary feed's description shorter than this is a summary or stub, never the whole ad
# Feeds that only carry a type/department stub or a short summary, never the full advert text
_SUMMARY_SOURCE_RE = re.compile(r"^(?:smartrecruiters|workable|nhs jobs|amazon jobs)\b|\bcareers$", re.I)
_JOB_TYPE_RE = re.compile(r"^(?:full[- ]?time|part[- ]?time|permanent|temporary|contract|fixed[- ]term|on-?site|"
                          r"hybrid|remote|internship|seasonal|casual|bank)$", re.I)


def _is_stub(desc: str, source: str) -> bool:
    """'Full-time · Analyst', 'Part-time · Hospitality', 'On-site': a feed's type/department label, not ad text."""
    if _SUMMARY_SOURCE_RE.search(source.strip()) and len(desc) < DESC_MIN_FULL:
        return True
    segs = [x.strip() for x in desc.split("·") if x.strip()]
    if any(_JOB_TYPE_RE.match(x) for x in segs) and all(len(x.split()) <= 5 for x in segs):
        return True
    return False


def desc_complete(job: dict[str, Any]) -> bool:
    """Do I have the whole ad text? A description cut short by a source ends in '...' at its cap, and a job with no
    description at all tells me nothing, so neither can prove a skill is missing."""
    desc = str(job.get("description") or "").rstrip()
    if not desc or job.get("desc_clipped") or _is_stub(desc, str(job.get("source") or "")):
        return False
    return not (len(desc) >= DESC_CLIPPED_AT and desc.endswith(("...", "…")))


def keyword_score(profile: dict[str, Any], job: dict[str, str]) -> dict[str, Any]:
    """Calibrated quick-match fit: strong ~80-92, partial ~55-75, weak <50. Never 99 on title alone."""
    title = job.get("title", "")
    hay = f"{title} {job.get('description', '')}"
    skills = list(profile.get("skills") or [])
    role = str(profile.get("role") or "")
    role_hit = _role_hit(role, title)
    if role_hit < 0.99 and role:  # 'Primary teacher' vs 'Class Teacher' at a primary school: the phase counts
        phased = sources.match_title({**job, "match_text": ""})
        if phased != title:
            role_hit = max(role_hit, _role_hit(role, phased))
    if _SHOP_FLOOR_ROLE_RE.search(role) and _REMOTE_JOB_RE.search(f"{title} {job.get('location', '')}"):
        role_hit = min(role_hit, 0.25)  # a 'remote' Sales Associate is phone sales, never a shop floor job
    matched = [s for s in skills if text_has_skill(hay, s)]
    # A title match alone sits in the 70s. Your skills (typed or from a CV) lift a job: a full match of a short
    # list or 3+ matches from a long CV list reach the top of the band, so a job that uses your skills always
    # outranks one with the same title fit that uses none of them.
    ratio = 25 * len(matched) / len(skills) if skills else 0
    skill_part = max(ratio, min(25, 8 * len(matched)))
    score = 20 + 50 * role_hit + skill_part
    level_adj, level_note = level_fit(profile.get("level"), title, role)
    loc_adj, loc_note = location_fit(profile.get("location"), job.get("location", ""))
    if loc_adj < 0 and profile.get("location"):
        import places

        if places.uk_board_city(job, str(profile["location"])):  # 'Perth' on NHS Jobs is in 'Perth, Scotland'
            loc_adj, loc_note = 6, f"in {profile['location']}"
    fresh_adj = _recency_adj(job.get("created", ""))
    score += level_adj + loc_adj + fresh_adj
    # a vague title ('General application', or a lone word like 'Analyst' for 'Data analyst'); a one-word title that IS
    # the user's whole role ('Physiotherapist' for 'physiotherapist') is exact, never vague
    generic = bool(_GENERIC_TITLE_RE.search(title)) or (len(re.findall(r"[a-z]{3,}", title.lower())) <= 1
                                                        and role_hit < 0.99)
    if generic:
        score -= 10
    caps = []
    if score > 92:
        caps.append("92")
    score = min(92, score)
    title_only = bool(skills) and not matched
    if title_only:  # you told me your skills and the ad lists none of them: a title match is 'worth a look' at most
        if score > TITLE_ONLY_MAX:
            caps.append("title_only")
        score = min(score, TITLE_ONLY_MAX)
    if not profile.get("level") and _SENIOR_TITLE_RE.search(_level_title(title)) and not _SENIOR_TITLE_RE.search(role):
        if score > TOP_PICK_FIT - 1:  # I don't know your level: a senior job is never your Top pick
            caps.append("level_unknown")
        score = min(score, TOP_PICK_FIT - 1)
    if not level_ok(profile.get("level"), title, role):  # a junior / 2-4 years user: never a 70%+ 'good match'
        if score > 69:
            caps.append("level")
        score = min(score, 69)

    # The why line explains the match (what's there and what isn't); it never just repeats the search back.
    parts = []
    if matched:
        shown = matched[:3]
        parts.append(f"Ad asks for {_join_and(shown)} (you have {'it' if len(shown) == 1 else 'them'})")
    missing = [x for x in skills if x not in matched and len(x) <= 25][:2]
    if missing and len(skills) <= 6:  # typed skills (a long CV list would make this line a wall of gaps)
        # only claim 'doesn't list' when I've read the whole ad; a clipped preview might mention them further down
        parts.append(("The ad doesn't list " if desc_complete(job) else "I couldn't see ")
                     + " or ".join(missing) + ("" if desc_complete(job) else " in the part of the ad I have"))
    if title_only:
        parts.append("Title match only: check the skills in the ad")
    if profile.get("level") != "senior" and _SENIOR_TITLE_RE.search(_level_title(title)) \
            and not _SENIOR_TITLE_RE.search(role):
        parts.append("⚠ Senior role (usually 5+ yrs)")
    elif 0 < role_hit < 0.99:
        parts.append(f"partly fits {role}")
    parts += [n for n in (level_note, loc_note) if n and not n.startswith("in ")]  # 'in London' just echoes the search
    if not parts:
        parts.append("Job title matches your search" if role_hit >= 0.99 else "Related role from your search")
    why = " · ".join(parts)
    why = why[:1].upper() + why[1:]
    return {
        "score": int(max(5, round(score))),
        "why": _short_why(why, 28),
        "missing_skills": _gap_skills(skills + [role], hay, role),  # never "gap: UX" for a UX designer,
        "matched_skills": matched,
        # the same numbers the score was built from, so 'Why this %' can show how it adds up
        "fit_parts": {"base": 20, "role": round(50 * role_hit), "role_hit": round(role_hit, 2),
                      "skills": round(skill_part), "level": level_adj, "place": loc_adj, "fresh": fresh_adj,
                      "generic": -10 if generic else 0, "caps": caps,
                      "raw": round(20 + 50 * role_hit + skill_part + level_adj + loc_adj + fresh_adj
                                   - (10 if generic else 0))},
    }


def extract_json_list(text: str) -> list[Any]:
    """Robustly pull the first JSON array out of an LLM reply."""
    if not text:
        raise ValueError("empty LLM reply")
    cleaned = re.sub(r"```(?:json)?", "", text, flags=re.IGNORECASE).strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
    # Truncated / messy: salvage individual flat objects.
    objs = []
    for chunk in re.findall(r"\{[^{}]*\}", cleaned):
        try:
            objs.append(json.loads(chunk))
        except json.JSONDecodeError:
            continue
    if not objs:
        raise ValueError("no JSON list in LLM reply")
    return objs


def _validate_why(why: str, matched: list[str], profile_skills: list[str]) -> str:
    """Drop LLM 'why' text that cites skills not present in BOTH user input and job text."""
    allowed = {m.lower() for m in matched}
    cited = {s.lower() for s in profile_skills if _boundary_search(why, s)}
    cited |= {label.lower() for label in _vocab_skills(why)}
    invented = {c for c in cited if not any(c == a or c in a or a in c for a in allowed)}
    if invented or not why.strip():
        return ""
    return _short_why(why)


SCORING_SYSTEM_PROMPT = (
    "You rank UK job adverts for a candidate. Reply with ONLY a compact JSON array, no prose, no code fences."
)


def _build_scoring_prompt(profile: dict[str, Any], jobs: list[dict[str, Any]]) -> str:
    lines = [
        f"Candidate role: {profile.get('role')}",
        f"Level: {profile.get('level') or 'unspecified'}",
        f"Skills: {', '.join(profile.get('skills') or []) or 'none given'}",
        "Jobs:",
    ]
    for job in jobs:
        lines.append(f"- id={job['id']} | {job['title']} | {job.get('company', '')} | {job.get('description', '')[:260]}")
    lines.append(
        'Return [{"id":"...","score":0-100,"why":"<=15 words, cite only candidate skills that appear in the job text",'
        '"missing":["up to 3 skills the job asks for that the candidate lacks"]}] for every job.'
    )
    return "\n".join(lines)


def llm_score(profile: dict[str, Any], jobs: list[dict[str, Any]], timeout: float) -> tuple[dict[str, dict], str]:
    """ONE LLM call scoring all given jobs. Returns ({id: {score, why, missing_skills}}, model)."""
    reply = complete_sync(
        _build_scoring_prompt(profile, jobs),
        system_prompt=SCORING_SYSTEM_PROMPT,
        timeout_seconds=timeout,
        max_tokens=500,
    )
    if reply.get("provider") == "local-stub":
        raise RuntimeError("LLM not configured")
    items = extract_json_list(str(reply.get("text", "")))
    by_id = {j["id"]: j for j in jobs}
    skills = list(profile.get("skills") or [])
    scored: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        jid = str(item.get("id", ""))
        job = by_id.get(jid)
        if job is None:
            continue
        try:
            score = int(round(float(item.get("score", 0))))
        except (TypeError, ValueError):
            continue
        hay = f"{job['title']} {job.get('description', '')}"
        matched = [s for s in skills if text_has_skill(hay, s)]
        why = _validate_why(str(item.get("why", "")), matched, skills) or job["why"]
        missing_raw = item.get("missing") or item.get("missing_skills") or []
        if not isinstance(missing_raw, list):
            missing_raw = []
        missing = [
            str(m).strip() for m in missing_raw
            if str(m).strip() and text_has_skill(hay, str(m)) and not any(text_has_skill(str(m), s) for s in skills)
        ][:3]
        scored[jid] = {"score": max(0, min(100, score)), "why": why, "missing_skills": missing or job["missing_skills"]}
    if not scored:
        raise ValueError("LLM returned no usable scores")
    return scored, str(reply.get("model") or "")


def _run_with_timeout(fn, timeout: float, *args, **kwargs):
    future = _EXECUTOR.submit(fn, *args, **kwargs)
    try:
        return future.result(timeout=max(0.05, timeout))
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise TimeoutError(f"exceeded {timeout:.1f}s") from None


def _llm_timeout_cap() -> float:
    raw = os.getenv("LLM_TIMEOUT_SECONDS", "").strip()
    try:
        val = float(raw) if raw else 12.0
    except ValueError:
        val = 12.0
    return min(val if val > 0 else 12.0, LLM_MAX_SECONDS)


def _biggest_gap(matches: list[dict[str, Any]]) -> str | None:
    counter: Counter[str] = Counter()
    labels: dict[str, str] = {}
    for m in matches:
        for skill in m.get("missing_skills") or []:
            key = skill.lower()
            counter[key] += 1
            labels.setdefault(key, skill)
    if not counter:
        return None
    key, n = counter.most_common(1)[0]
    return labels[key] if n >= 2 else None  # one job asking for it is not a pattern worth telling you about


def gap_count(matches: list[dict[str, Any]], gap: str | None) -> int:
    """How many of these jobs ask for `gap` (a skill the user hasn't listed)."""
    g = str(gap or "").lower()
    return sum(1 for m in matches if g and g in [s.lower() for s in m.get("missing_skills") or []])


def next_unseen(ranked: list[dict[str, Any]], seen_ids: Iterable[str], k: int = TOP_K,
                backfill: bool = False) -> list[dict[str, Any]]:
    """Next k unseen jobs, at most one per company stem per page ('Whalar' == 'Whalar Group'). A company's
    other jobs wait for the next page, so a page is shorter rather than repeating a company.
    backfill=True: when fewer than k different companies are left, a company's next job fills the gap (after the
    one-per-company picks), so a page is never short while good matches are waiting."""
    seen = set(seen_ids)
    picked: list[dict[str, Any]] = []
    stems: set[str] = set()
    for job in ranked:
        if job["id"] in seen:
            continue
        stem = company_stem(job.get("company", ""))
        if stem and stem in stems:
            continue
        stems.add(stem)
        picked.append(job)
        if len(picked) == k:
            return picked
    if backfill:
        ids = {j["id"] for j in picked}
        for job in ranked:
            if len(picked) == k:
                break
            if job["id"] not in seen and job["id"] not in ids:
                picked.append(job)
                ids.add(job["id"])
    return picked


def _gather_adzuna_only(role: str, location: Any, result: dict[str, Any], t0: float, deadline: float):
    """Original Adzuna-only path (used when the extra sources are not enabled). None = stop with result['error']."""
    try:
        found = _run_with_timeout(adzuna_search, ADZUNA_TIMEOUT_SECONDS + 0.5, role, location, 20, ADZUNA_TIMEOUT_SECONDS)
        if not found and location and deadline - time.monotonic() > 6.0:
            found = _run_with_timeout(adzuna_search, ADZUNA_TIMEOUT_SECONDS + 0.5, role, None, 20, ADZUNA_TIMEOUT_SECONDS)
            if found:
                result["widened"] = True
                result["location"] = "UK-wide"
    except AdzunaConfigError:
        result["error"] = "missing_keys"
        result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
        return None
    except Exception as exc:  # network, timeout, HTTP
        LOGGER.warning("job source failed: %s", type(exc).__name__)
        result["error"] = "source_error"
        result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
        return None
    result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
    result["n_jobs"] = len(found)
    if not found:
        result["error"] = "no_results"
        return None
    result["n_scanned"] = len(found)
    result["n_sources"] = 1
    return [{**j, "source": j.get("source") or "Adzuna"} for j in found]


def _gather_all_sources(role: str, location: Any, result: dict[str, Any], t0: float,
                        near: str | None = None) -> list[dict[str, Any]]:
    """Adzuna + live sources run concurrently (~3.5-4s cap); the background index is an in-memory filter.
    Empty list = stop with result['error'] set. A failing source is skipped silently."""
    adz_future = _EXECUTOR.submit(adzuna_search, role, location, 20, ADZUNA_TIMEOUT_SECONDS)
    live_jobs, live_ok = sources.live_search(role, location)
    index_hits = sources.search_index(role, location, near=near) if near else sources.search_index(role, location)
    adz: list[dict[str, Any]] = []
    adz_state = "ok"
    try:
        adz = adz_future.result(timeout=max(0.05, ADZUNA_TIMEOUT_SECONDS + 0.5 - (time.monotonic() - t0)))
    except AdzunaConfigError:
        adz_state = "missing"
    except Exception as exc:  # network, timeout, HTTP
        adz_future.cancel()
        adz_state = "failed"
        LOGGER.warning("job source failed: Adzuna %s", type(exc).__name__)
    result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
    adz = [{**j, "source": j.get("source") or "Adzuna"} for j in adz]
    found = sources.merge_jobs(adz, index_hits, live_jobs)
    if not found and location:
        found = sources.search_index(role, None)
        if found and location in UK_CITIES:  # UK city with no hits: retry UK-wide + remote
            uk = [j for j in found if sources._is_uk(j.get("location", "")) or "remote" in j.get("location", "").lower()]
            found = uk or found
            result["location"] = "UK-wide + remote" if uk else "anywhere + remote"
        elif found:
            result["location"] = "anywhere + remote"
        if found:
            result["widened"] = True
    idx_jobs, idx_feeds = sources.index_stats()
    result["n_jobs"] = len(found)
    result["n_scanned"] = idx_jobs + len(adz) + len(live_jobs)
    result["n_sources"] = idx_feeds + (1 if adz_state == "ok" else 0) + len(live_ok)
    if not found:
        if adz_state == "missing" and idx_feeds == 0 and not live_ok:
            result["error"] = "missing_keys"
        elif adz_state == "failed" and idx_feeds == 0 and not live_ok:
            result["error"] = "source_error"
        else:
            result["error"] = "no_results"
    return found


def find_matches(
    request: Any,
    seen_ids: Iterable[str] = (),
    *,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> dict[str, Any]:
    started = time.monotonic()
    deadline = started + deadline_seconds
    profile = request if isinstance(request, dict) and "years" in request else parse_request(request)

    result: dict[str, Any] = {
        "role": profile.get("role"),
        "location": profile.get("location") or "anywhere + remote",
        "requested_location": profile.get("location"),
        "skills": list(profile.get("skills") or []),
        "level": profile.get("level"),
        "matches": [],
        "ranked": [],
        "all_ranked": [],
        "biggest_gap": None,
        "mode": "quick match",
        "path": "quick",
        "model": "",
        "n_jobs": 0,
        "n_scanned": 0,
        "n_sources": 0,
        "adzuna_ms": 0,
        "llm_ms": 0,
        "widened": False,
        "error": None,
        "latency_ms": 0,
    }

    def _finish() -> dict[str, Any]:
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        LOGGER.info(
            "job_elf search adzuna_ms=%d llm_ms=%d path=%s n_jobs=%d latency_ms=%d error=%s",
            result["adzuna_ms"], result["llm_ms"], result["path"], result["n_jobs"],
            result["latency_ms"], result["error"] or "none",
        )
        return result

    if not profile.get("role"):
        result["error"] = "no_role"
        return _finish()

    role = str(profile["role"])
    location = profile.get("location")
    t0 = time.monotonic()
    if sources.enabled():
        # a country search around the user's city (the nearby-towns ring, or the country-wide fallback): the index
        # puts the jobs near that city first, so its hit limit never drops them behind newer jobs far away
        near = profile.get("near_city") or profile.get("home_city") or None
        found = _gather_all_sources(role, location, result, t0, near=near if near != location else None)
        if not found:
            return _finish()
    else:
        found = _gather_adzuna_only(role, location, result, t0, deadline)
        if found is None:
            return _finish()

    found = [j for j in found if not not_a_vacancy(j.get("title", ""))]  # interest forms and talent pools
    if not found:
        result["error"] = result.get("error") or "no_results"
        return _finish()
    # 1) Keyword rank everything (always available as the quick-match fallback).
    ranked = []
    for job in found:
        ranked.append({**job, **keyword_score(profile, job)})
    ranked.sort(key=lambda j: j["score"], reverse=True)

    # 2) One LLM call on the top N, inside the remaining budget.
    cfg = resolve_llm_config()
    llm_timeout = min(_llm_timeout_cap(), deadline - time.monotonic() - LLM_SAFETY_MARGIN_SECONDS)
    if cfg.get("api_key") and cfg.get("model_id") and llm_timeout >= 1.0:
        top = ranked[:LLM_TOP_N]
        t1 = time.monotonic()
        try:
            scored, model = _run_with_timeout(llm_score, llm_timeout, profile, top, llm_timeout)
            for job in top:
                if job["id"] in scored:
                    keyword = job["score"]
                    job.update(scored[job["id"]])
                    job["llm_scored"] = True
                    if profile.get("skills"):  # a job that uses your skills never ranks under one that uses none
                        job["score"] = (max(job["score"], keyword) if job.get("matched_skills")
                                        else min(job["score"], keyword, 79))  # keeps the level penalty too
            ranked.sort(key=lambda j: (j["score"], bool(j.get("llm_scored"))), reverse=True)
            result["mode"] = "AI match"
            result["path"] = "llm"
            result["model"] = model or cfg["model_id"]
        except Exception as exc:
            LOGGER.warning("LLM scoring fell back to quick match: %s", type(exc).__name__)
        result["llm_ms"] = int((time.monotonic() - t1) * 1000)

    result["ranked"] = ranked
    result["all_ranked"] = [j["id"] for j in ranked]
    result["matches"] = next_unseen(ranked, seen_ids)
    result["biggest_gap"] = _biggest_gap(result["matches"])
    return _finish()


def salary_label(salary: str, search_location: str | None = None) -> str:
    """Salary with the right currency icon; a US-dollar range on a search outside the US is labelled as such
    (it's usually the posting's US pay band, not what the UK/EU role pays)."""
    import places

    sal = str(salary or "").strip()
    if not sal:
        return ""
    if sal.startswith("£"):
        return f"💷 {sal}"
    if sal.startswith("€"):
        return f"💶 {sal}"
    if sal.startswith("$"):
        loc = str(search_location or "")
        country = places.remote_country(loc) if places.is_remote(loc) else places.country_of(loc)
        if not country and loc and loc.lower() not in {"anywhere + remote"}:
            country = "united kingdom" if loc.lower().startswith("uk") else None
        return f"💵 {sal}" + ("" if country in (None, "united states") else " (US pay range)")
    return f"💰 {sal}"


def score_badge(score: int) -> str:
    return "🟢" if score >= 80 else "🟡"


def where_phrase(location: str | None) -> str:
    """Readable place words: 'in Berlin', 'anywhere (incl. remote)', 'remote, open to Germany', 'remote, worldwide'."""
    import places

    loc = str(location or "").strip()
    if not loc or loc.lower() == "anywhere + remote":
        return "anywhere (incl. remote)"
    if loc.lower() == "uk-wide + remote":
        return "UK-wide (incl. remote)"
    if loc.lower().startswith("near "):  # the nearby-towns ring around the user's city
        return loc
    if places.is_remote(loc):
        country = places.remote_country(loc)
        return f"remote, open to {places.country_display(country)}" if country else "remote, worldwide"
    if places.is_country(loc):  # 'United Kingdom' (button) reads like 'the UK' (typed)
        return f"in {places.country_display(loc)}"
    return f"in {loc}"


def _where_words(location: str | None) -> str:
    """where_phrase, bracketed when it doesn't start with a preposition: '(remote, open to the US)'."""
    w = where_phrase(location)
    return f"({w})" if w.startswith("remote") else w


def jobs_phrase(role: Any, location: str | None, n: int | None = None) -> str:
    """'Data analyst jobs in Berlin' / 'remote Data analyst jobs open to Germany' / 'Data analyst job anywhere (incl. remote)'."""
    import places

    noun = "job" if n == 1 else "jobs"
    loc = str(location or "").strip()
    if loc and places.is_remote(loc) and loc.lower() not in {"anywhere + remote", "uk-wide + remote"}:
        country = places.remote_country(loc)
        return f"remote {role} {noun} " + (f"open to {places.country_display(country)}" if country else "open worldwide")
    return f"{role} {noun} {where_phrase(loc)}"


TOP_PICK_FIT = 80  # 'Top pick' at 80%+; 'Good fit' 70-79%; 'Long shot' under 70% or a related role
RELOCATION_MILES = 60  # a good job further than this from the user's city means moving: 'Relocation'


def fit_tier(job: dict[str, Any]) -> str:
    """One word for how good a match is, like a recruiter's shortlist: '🌟 Top pick' (80%+), '✅ Good fit' (70-79%),
    '🧳 Relocation' (a good job that means moving), '🎯 Long shot' (under 70% or a related role)."""
    score = int(job.get("score", 0) or 0)
    if job.get("related") or score < 70:
        return "🎯 Long shot"
    miles = job.get("miles")
    if isinstance(miles, (int, float)) and miles >= RELOCATION_MILES:
        return "🧳 Relocation"
    return "🌟 Top pick" if score >= TOP_PICK_FIT else "✅ Good fit"


def tier_line(job: dict[str, Any]) -> str:
    """'🌟 Top pick · Ad asks for SQL and Python (you have them)': the tier and its one-line reason."""
    why = str(job.get("why") or "").strip()
    return f"{fit_tier(job)} · {why}" if why else fit_tier(job)


def fit_label(job: dict[str, Any]) -> str:
    """One unit everywhere (card badge and text): '84% fit'; a related (not exact) role says so."""
    score = int(job.get("score", 0) or 0)
    if job.get("related"):
        return f"{score}% fit · Related role"
    return f"{score}% fit · {job['parent_label']}" if job.get("parent_label") else f"{score}% fit"


def is_forum_post(job: dict[str, Any]) -> bool:
    """A Hacker News 'Who is hiring' comment, not an ad the company posted itself."""
    return bool(re.search(r"hacker ?news|\bhn\b", str(job.get("source") or ""), re.I)
                or "ycombinator.com" in str(job.get("url") or ""))


def apply_label(job: dict[str, Any]) -> str:
    """'Apply at Motorway', the whole company name (a screen reader can tell three Apply buttons apart); no company
    -> 'Apply: Senior Data Analyst'; forum posts say 'Read post (Hacker News)'."""
    if is_forum_post(job):
        return "Read post (Hacker News)"
    company = " ".join(str(job.get("company") or "").split())
    if company:
        return f"Apply at {company}"
    words = re.findall(r"[^\s,|/()–-]+", str(job.get("title") or ""))[:3]
    return "Apply: " + " ".join(words) if words else "Apply for this job"


def _loc_match_words(prefer: Any) -> list[str]:
    """Words that make a location part 'the one the user searched for': the city/country (and their aliases)."""
    import places

    p = re.sub(r"^the\s+", "", str(prefer or "").strip(), flags=re.I)
    if not p or p.lower() in {"anywhere + remote", "uk-wide + remote"}:
        return []
    words: list[str] = []
    if places.is_remote(p):
        words.append("remote")
        p = places.remote_country(p) or ""
    if p:
        canon = places.canonical_country(p)
        if canon:
            words += [canon] + [a for a, c in places.COUNTRY_ALIASES.items() if c == canon]
            if canon == "united kingdom":
                words += ["england", "scotland", "wales", "northern ireland", "uk"]
            elif canon == "united states":
                words += ["usa", "us", "united states"]
        else:
            words += [places.fold(v) for v in places.city_variants(p)] + [places.fold(p)]
    return [w for w in dict.fromkeys(words) if w]


def short_location(loc: Any, n: int = 40, prefer: Any = None) -> str:
    """'Zilch UK, Zilch UK' -> 'Zilch UK'; a 400-character location blob is cut to ~n characters, keeping the part that
    matches the search (`prefer`: 'New York', 'Remote UK', 'United Kingdom') and any 'Remote' visible."""
    import places

    raw = str(loc or "")
    parts = [p.strip() for p in re.split(r"\s*[;|]\s*|,\s+(?=[A-Z])", raw) if p.strip()]
    parts = list(dict.fromkeys(parts))
    if len(parts) > 1 and not re.search(r"[;|]", raw) and len(places.job_geo(raw)["locs"]) <= 1:
        parts = [", ".join(parts)]  # 'Sydney, New South Wales, Australia' is one place, never 'NSW +2 more'
    s = " ".join((", ".join(parts) if parts else raw.strip()).split())
    if len(s) <= n and not (prefer and len(parts) > 1):
        return s
    words = _loc_match_words(prefer)
    if places.is_remote(raw) and "remote" not in words:
        words.append("remote")

    want_country = places.canonical_country(re.sub(r"^the\s+", "", str(prefer or ""))) or (
        places.remote_country(str(prefer or "")) if places.is_remote(str(prefer or "")) else None)

    def hit(part: str) -> bool:
        low = places.fold(part)
        if want_country and places.country_of(part.strip()) == want_country:  # 'London' on a UK search
            return True
        return any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in words)

    keep = [p for p in parts if hit(p)]
    if len(s) <= n:  # short enough: only reorder so the searched city comes first ('New York +2 more', not 'San Francisco…')
        if not keep or hit(parts[0]) or all(places.is_country(k) for k in keep):
            return s
        code = re.compile(r"^[A-Z]{2,3}$")  # 'NY', 'TX', 'UK': part of the place before it, never a place of its own
        shown = []
        for i, p in enumerate(parts):
            if p in keep:
                shown.append(p + (", " + parts[i + 1] if i + 1 < len(parts) and code.match(parts[i + 1]) else ""))
        rest = sum(1 for p in parts if p not in keep and not code.match(p))
        return ", ".join(shown) + (f" +{rest} more" if rest else "")
    if keep and all(places.is_country(k) for k in keep):
        keep = []  # 'United Kingdom +2 more' hides the town on a UK-wide search: show the town parts first
    if keep:
        rest = len(parts) - len(keep)
        head = ", ".join(keep)
        more = f" +{rest} more" if rest else ""
        if len(head) + len(more) <= n + 12:
            return head + more
        return _whole_parts(keep, n, rest)
    return _whole_parts(parts or [s], n, 0)


def _whole_parts(parts: list[str], n: int, extra: int) -> str:
    """Whole place names up to ~n characters, then '+N more' (never 'United K…' cut mid-word)."""
    out: list[str] = []
    for p in parts:
        if out and len(", ".join(out + [p])) > n:
            break
        out.append(p)
    rest = len(parts) - len(out) + extra
    head = ", ".join(out)
    if len(head) > n + 12:  # one very long name: cut at a word boundary
        head = head[:n].rsplit(" ", 1)[0].rstrip(" ,;-") + "…"
    return head + (f" +{rest} more" if rest else "")


def distance_text(job: dict[str, Any]) -> str:
    """'~38 miles away' for a job outside the user's own city (set when a search was widened), else ''."""
    miles = job.get("miles")
    return f"~{int(miles)} miles away" if isinstance(miles, (int, float)) and miles >= 5 else ""


def salary_text(job: dict[str, Any], search_location: str | None = None) -> str:
    """'£50K-£60K' with its currency icon (first pay band only), or 'Salary not listed'."""
    sal = str(job.get("salary") or "").strip()
    if not sal:
        return "Salary not listed"
    first = re.split(r"\s*/\s*(?=[£$€])|\s*;\s*", sal)[0]
    return salary_label(first, search_location)


def gap_line(result: dict[str, Any]) -> str:
    """'💡 2 of these 3 jobs ask for Tableau. If you've used it, add it to your CV.' (or '' when no pattern)."""
    gap = result.get("biggest_gap")
    matches = result.get("matches") or []
    n = gap_count(matches, gap)
    if not gap or n < 2:
        return ""
    return f"💡 {n} of these {len(matches)} jobs ask for {gap}. If you've used it, add it to your CV."


FIT_EXPLAINER = ("🌟 Top pick = 80%+ fit · ✅ Good fit = 70-79% · 🎯 Long shot = under 70%. Fit % = how well the job "
                 "title and skills match what you told me. Add your CV for a sharper score.")


SEEN_BEFORE = "👀 Seen before"


def results_markdown(result: dict[str, Any], *, heading: str | None = None) -> str:
    """Full plain-text version of a result (used when no card can be shown)."""
    matches = result.get("matches") or []
    where = result.get("requested_location") or result.get("location")
    lines = [
        heading
        or (f"Your best **{result.get('role')}** match {_where_words(result.get('location'))}:"
            if len(matches) == 1 else
            f"Your top {len(matches)} **{jobs_phrase(result.get('role'), result.get('location'))}**:")
    ]
    if result.get("widened"):
        lines.append(f"_No live results {where_phrase(result.get('requested_location'))}, so I searched more widely._")
    any_visa = False
    for idx, job in enumerate(matches, start=int(result.get("start") or 1)):
        lines.append("")
        meta = " · ".join(x for x in [job.get("company"), short_location(job.get("location"), prefer=where),
                                      distance_text(job)] if x)
        lines.append(f"**{idx}. {job.get('title')}**" + (f" · {meta}" if meta else ""))
        bits = [f"{fit_tier(job)} · **{fit_label(job)}**", salary_text(job, where), dates_text(job)]
        if job.get("seen_before"):
            bits.append(SEEN_BEFORE)
        visa_badge = visa.badge_for(job, where) if result.get("show_visa") else None
        if visa_badge:
            any_visa = True
            bits.append(visa_badge)
        if job.get("why"):
            bits.append(f"_{job['why']}_")
        if job.get("url"):
            bits.append(f"[{apply_label(job)} ↗]({job['url']})")
        lines.append(" · ".join(bits))
    pay = result.get("typical_pay") or ""
    if pay:
        lines.append("")
        lines.append(pay)
    gap = gap_line(result)
    if gap:
        lines.append("")
        lines.append(gap)
    if matches and result.get("profile"):
        lines.append("")
        lines.append("_Type **why 1** to see how a fit % adds up, **prep 1** for interview questions, "
                     "or **not for me 1** to hide a job._")
    if any_visa:
        badges = {visa.badge_for(j, where) for j in matches}
        lines.append("")
        lines.append(" ".join(x for x in (visa.FOOTNOTE if visa.BADGES["licensed"] in badges else "",
                                          visa.POSSIBLE_NOTE if visa.BADGES["possible"] in badges else "") if x))
    lines.append("")
    lines.append(scanned_line(result))
    return "\n".join(lines)


def scanned_line(result: dict[str, Any]) -> str:
    n = int(result.get("n_scanned") or result.get("n_jobs") or 0)
    return f"_Checked {n:,} live jobs today._"


# ---------------------------------------------------------------------------
# Simple one-line API: parse_query / keyword_rank / skill_gap / find_jobs.
# Additive layer over the helpers above; does not change find_matches().
# ---------------------------------------------------------------------------

FIT_MIN, FIT_MAX = 35, 97
ROLE_WEIGHT, SKILL_WEIGHT = 60, 40
FIND_LIMIT = 30

# Display label -> lowercase patterns that count as that skill.
QUERY_SKILLS: dict[str, list[str]] = {
    # Data / tech
    "SQL": ["sql"], "Python": ["python"], "Excel": ["excel"], "Tableau": ["tableau"],
    "Power BI": ["power bi", "powerbi"], "Looker": ["looker"], "R programming": ["r programming"],
    "Statistics": ["statistics"], "Machine learning": ["machine learning"], "Data visualisation": ["data visualisation", "data visualization"],
    "Google Analytics": ["google analytics"], "Snowflake": ["snowflake"], "dbt": ["dbt"], "Spark": ["spark"],
    "Airflow": ["airflow"], "Java": ["java"], "JavaScript": ["javascript"], "TypeScript": ["typescript"],
    "React": ["react"], "Node.js": ["node.js", "nodejs"], "HTML": ["html"], "CSS": ["css"], "Git": ["git"],
    "AWS": ["aws"], "Azure": ["azure"], "GCP": ["gcp", "google cloud"], "Docker": ["docker"],
    "Kubernetes": ["kubernetes"], "Linux": ["linux"], "C#": ["c#"], "C++": ["c++"], "Salesforce": ["salesforce"],
    "SAP": ["sap"], "Jira": ["jira"], "Agile": ["agile"], "Scrum": ["scrum"],
    # Design / creative
    "Figma": ["figma"], "Adobe Photoshop": ["adobe photoshop", "photoshop"],
    "Adobe Illustrator": ["adobe illustrator", "illustrator"], "Adobe InDesign": ["adobe indesign", "indesign"],
    "Adobe Creative Suite": ["adobe creative suite", "creative suite", "creative cloud"],
    "After Effects": ["after effects"], "Premiere Pro": ["premiere pro"], "Sketch": ["sketch"],
    "Typography": ["typography"], "Branding": ["branding"], "UX": ["ux"], "UI": ["ui"],
    "Copywriting": ["copywriting"], "Photography": ["photography"], "Video editing": ["video editing"],
    "CAD": ["cad"], "AutoCAD": ["autocad"], "Revit": ["revit"], "SolidWorks": ["solidworks"],
    # Marketing / business / finance
    "SEO": ["seo"], "Social media": ["social media"], "Content marketing": ["content marketing"],
    "HubSpot": ["hubspot"], "CRM": ["crm"], "Project management": ["project management"],
    "Stakeholder management": ["stakeholder management"], "Budgeting": ["budgeting"],
    "Bookkeeping": ["bookkeeping"], "Xero": ["xero"], "Sage": ["sage"], "Payroll": ["payroll"],
    "Customer service": ["customer service"], "Sales": ["sales"], "Negotiation": ["negotiation"],
    "Microsoft Office": ["microsoft office", "ms office"], "Data entry": ["data entry"],
    # Health / care / education / trades
    "NMC registration": ["nmc registration", "nmc pin", "nmc"], "Patient care": ["patient care"],
    "Safeguarding": ["safeguarding"], "Phlebotomy": ["phlebotomy"], "Medication administration": ["medication administration"],
    "First aid": ["first aid"], "Wound care": ["wound care"], "Dementia care": ["dementia care", "dementia"],
    "NHS": ["nhs"], "QTS": ["qts"], "SEN": ["sen", "send"], "DBS check": ["dbs"],
    "Driving licence": ["driving licence", "full uk driving licence"], "Forklift": ["forklift"],
    "Health and safety": ["health and safety"], "Food hygiene": ["food hygiene"],
}
_QUERY_PATTERN_TO_LABEL = {p: label for label, pats in QUERY_SKILLS.items() for p in pats}

_LEAD_RE = re.compile(
    r"^(?:(?:hi|hey|hello|please|elf)[,!]?\s+)*(?:"
    r"i\s+(?:want|need|would\s+like|am\s+looking\s+for|'m\s+looking\s+for)|i'm\s+looking\s+for|"
    r"looking\s+for|find\s+me|find|show\s+me|show|get\s+me|search\s+for|search|give\s+me|any|some"
    r")\s+(?:(?:a|an|some|any|the)\s+)?",
    re.IGNORECASE,
)
_JOB_WORD_RE = re.compile(r"\b(?:jobs?|roles?|positions?|vacanc(?:y|ies)|openings?|opportunit(?:y|ies))\b", re.IGNORECASE)
_LOC_RE = re.compile(
    r"\b(?:in|near|around)\s+(?P<loc>[A-Za-z][A-Za-z'.-]*(?:\s+[A-Za-z][A-Za-z'.-]*){0,2}?)"
    r"(?=\s*(?:,|;|\.|!|\?|$)|\s+(?:with|using|and|&|knowing)\b)",
    re.IGNORECASE,
)


def _label_for(item: str) -> str | None:
    return _QUERY_PATTERN_TO_LABEL.get(item.strip().lower())


def _has_label(hay: str, label: str) -> bool:
    """True if any pattern for a known label appears in hay; otherwise phrase match."""
    pats = QUERY_SKILLS.get(label)
    if pats:
        return any(_boundary_search(hay, p) for p in pats)
    return text_has_skill(hay, label)


def _display(item: str) -> str:
    label = _label_for(item)
    if label:
        return label
    return item[:1].upper() + item[1:] if item.islower() else item


def _city_in(text: str) -> str | None:
    for city in UK_CITIES:
        if _boundary_search(text, city.lower()):
            return city
    return None


def parse_query(text: str) -> dict:
    """One-liner -> {"role": str, "location": str|None, "skills": list[str]} (regex only, no LLM)."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".!?")
    body = _LEAD_RE.sub("", clean)

    location: str | None = None
    tail = ""
    loc_start = len(body)
    remote = re.search(r"\b(?:remote(?:ly)?|work\s+from\s+home|wfh)\b", body, re.IGNORECASE)
    m = _LOC_RE.search(body)
    if m:
        raw_loc = m.group("loc").strip()
        location = _city_in(raw_loc) or raw_loc.title()
        loc_start, tail = m.start(), body[m.end():]
    else:
        city = _city_in(body)
        if city:
            cm = re.search(r"(?<![a-z])" + re.escape(city.lower()) + r"(?![a-z])", body.lower())
            location = city
            loc_start, tail = cm.start(), body[cm.end():]  # type: ignore[union-attr]
    if remote and (location is None or location.lower() in {"remote", "remote uk"}):
        location = "Remote UK"

    head = body[:loc_start]
    jw = _JOB_WORD_RE.search(head)
    if jw:  # "X jobs, A and B" / "X jobs with A in Y": words after the job noun are skills.
        tail = head[jw.end():] + " " + tail
        head = head[:jw.start()]
    parts = re.split(r",|;|\s+with\s+|\s+using\s+", head, maxsplit=1, flags=re.IGNORECASE)
    head = parts[0]
    if len(parts) == 2:
        tail = parts[1] + " " + tail
    role = re.sub(r"\b(?:remote(?:ly)?|work\s+from\s+home|wfh|uk)\b", "", head, flags=re.IGNORECASE)
    role = _JOB_WORD_RE.sub("", role)
    role = re.sub(r"\s+", " ", role).strip(" ,;:-")
    role = role[:1].upper() + role[1:]
    if role.lower() in {"hi", "hey", "hello", "help", "thanks", "thank you", "elf", "job elf"}:
        role = ""

    skills: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        disp = _display(item)
        key = disp.lower()
        if key in seen or (role and _boundary_search(role, disp)):
            return
        seen.add(key)
        skills.append(disp)

    tail = re.sub(r"^\s*(?:with|using|knowing|skills?:?)\s+", "", tail.strip(" ,;"), flags=re.IGNORECASE)
    for part in re.split(r",|;|\band\b|&|\bwith\b|\busing\b|/", tail, flags=re.IGNORECASE):
        item = re.sub(r"^(?:experience\s+(?:in|with)|skills?\s+in|i\s+know|know)\s+", "", part.strip(" .!?:-"), flags=re.I)
        if not item or len(item) > 30 or _YEARS_RE.search(item):
            continue
        if location and item.lower() in {location.lower(), "remote", "uk"}:
            continue
        _add(item)
    for pattern, label in _QUERY_PATTERN_TO_LABEL.items():
        if label.lower() not in seen and _boundary_search(clean, pattern):
            _add(label)
    return {"role": role, "location": location, "skills": skills}


def _role_overlap(role: str, title: str) -> float:
    words = [w for w in re.findall(r"[a-z]+", role.lower()) if len(w) > 2 and w not in _ROLE_STOPWORDS]
    if not words:
        return 0.0
    title_words = [t for t in re.findall(r"[a-z]+", title.lower()) if len(t) > 2]

    def _hit(w: str) -> bool:
        return any(sources.word_match(w, t) for t in title_words)

    return sum(1 for w in words if _hit(w)) / len(words)


def _join_and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def keyword_rank(jobs: list[dict], query: dict) -> list[dict]:
    """Copy each job, add fit (35-97) and a factual one-line why; sort by fit desc."""
    role = str(query.get("role") or "")
    skills = list(query.get("skills") or [])
    ranked = []
    for job in jobs:
        title = str(job.get("title", ""))
        hay = f"{title} {job.get('description', '')}"
        overlap = _role_overlap(role, title)
        shared = [s for s in skills if _has_label(hay, s)]
        raw = ROLE_WEIGHT * overlap + SKILL_WEIGHT * (len(shared) / len(skills)) if skills else 100 * overlap
        fit = int(max(FIT_MIN, min(FIT_MAX, round(raw))))
        lead = "Title match" if overlap >= 0.99 else ("Partial title match" if overlap > 0 else "Related to your search")
        why = lead + (f"; mentions {_join_and(shared[:3])}" if shared else "")
        ranked.append({**job, "fit": fit, "why": why})
    ranked.sort(key=lambda j: j["fit"], reverse=True)
    return ranked


def skill_gap(jobs: list[dict], skills: list[str]) -> str:
    """Most common known skill across these jobs that the user did not list ("" if none)."""
    have = {(_label_for(s) or s).lower() for s in skills}
    counts: Counter[str] = Counter()
    for job in jobs:
        hay = f"{job.get('title', '')} {job.get('description', '')}"
        for label in QUERY_SKILLS:
            if label.lower() not in have and _has_label(hay, label):
                counts[label] += 1
    return counts.most_common(1)[0][0] if counts else ""


RERANK_SYSTEM_PROMPT = (
    "You score UK job adverts against a candidate. Reply with ONLY a JSON array, no prose, no code fences. "
    "Never invent skills: the 'why' may only mention skills that appear in BOTH the candidate's skills and "
    "that job's text. If none overlap, describe the title fit instead."
)


def _rerank_prompt(query: dict, top: list[dict]) -> str:
    lines = [
        f"Candidate role: {query.get('role')}",
        f"Candidate skills: {', '.join(query.get('skills') or []) or 'none given'}",
        "Jobs:",
    ]
    for job in top:
        lines.append(f"- id={job['id']} | {job.get('title', '')} | {job.get('company', '')} | {str(job.get('description', ''))[:200]}")
    lines.append('Return STRICT JSON: [{"id":"<id>","fit":<int 0-100>,"why":"<=12 words"}] with one item per job.')
    return "\n".join(lines)


def _llm_rerank(query: dict, top: list[dict], timeout: float) -> tuple[list[dict], str]:
    reply = complete_sync(_rerank_prompt(query, top), system_prompt=RERANK_SYSTEM_PROMPT, timeout_seconds=timeout, max_tokens=500)
    if reply.get("provider") == "local-stub":
        raise RuntimeError("LLM not configured")
    text = str(reply.get("text", ""))
    start, end = text.find("["), text.find("]", text.find("[") + 1)
    if start == -1 or end == -1:
        raise ValueError("no JSON array in LLM reply")
    items = json.loads(text[start:end + 1])
    if not isinstance(items, list):
        raise ValueError("LLM reply is not a list")
    by_id = {str(j["id"]): j for j in top}
    skills = list(query.get("skills") or [])
    scored: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict) or str(item.get("id", "")) not in by_id:
            continue
        job = by_id[str(item["id"])]
        try:
            fit = int(max(FIT_MIN, min(FIT_MAX, round(float(item.get("fit"))))))
        except (TypeError, ValueError):
            continue
        hay = f"{job.get('title', '')} {job.get('description', '')}"
        shared = [s for s in skills if _has_label(hay, s)]
        why = str(item.get("why", "")).strip()
        cited = [lab for lab in QUERY_SKILLS if _has_label(why, lab)] + [s for s in skills if _has_label(why, s)]
        # Capitalised words (after the first) must come from shared skills, the title, company or role.
        allowed = set(re.findall(r"[a-z0-9+#.]+", " ".join(shared + [hay[:len(job.get("title", ""))], str(job.get("company", "")), str(query.get("role") or "")]).lower()))
        proper = [w for w in re.findall(r"[A-Za-z0-9+#.]+", why)[1:] if w[:1].isupper()]
        if not why or any(c.lower() not in {s.lower() for s in shared} for c in cited) or any(w.lower().strip(".") not in allowed for w in proper):
            why = job["why"]  # LLM cited something not in both input and job text: keep the factual line.
        scored[str(item["id"])] = {**job, "fit": fit, "why": " ".join(why.split()[:12])}
    if not scored:
        raise ValueError("LLM returned no usable scores")
    rescored = sorted(scored.values(), key=lambda j: j["fit"], reverse=True)
    rest = [j for j in top if str(j["id"]) not in scored]
    return rescored + rest, str(reply.get("model") or "")


def find_jobs(text: str, deadline_s: float = 11.0) -> dict:
    """Parse -> Adzuna (UK-wide retry) -> keyword rank -> optional LLM rerank of top 8. Raises AdzunaConfigError."""
    started = time.monotonic()
    deadline = started + deadline_s
    query = parse_query(text)
    result: dict[str, Any] = {"query": query, "jobs": [], "gap": "", "scanned": 0, "model": "keyword", "latency_ms": 0, "note": ""}
    adzuna_ms = llm_ms = 0

    def _done() -> dict:
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        LOGGER.info(
            "find_jobs adzuna_ms=%d llm_ms=%d scanned=%d model=%s latency_ms=%d",
            adzuna_ms, llm_ms, result["scanned"], result["model"], result["latency_ms"],
        )
        return result

    if not query["role"]:
        result["note"] = "Tell me a job title, e.g. 'Data analyst jobs in Manchester'."
        return _done()

    t0 = time.monotonic()
    try:
        found = _run_with_timeout(adzuna_search, ADZUNA_TIMEOUT_SECONDS + 0.5, query["role"], query["location"], FIND_LIMIT, ADZUNA_TIMEOUT_SECONDS)
        if not found and query["location"] and deadline - time.monotonic() > ADZUNA_TIMEOUT_SECONDS + 1:
            found = _run_with_timeout(adzuna_search, ADZUNA_TIMEOUT_SECONDS + 0.5, query["role"], None, FIND_LIMIT, ADZUNA_TIMEOUT_SECONDS)
            if found:
                result["note"] = f"No jobs in {query['location']}, showing UK-wide"
    except AdzunaConfigError:
        raise
    except Exception as exc:  # network / HTTP / timeout
        LOGGER.warning("find_jobs source failed: %s", type(exc).__name__)
        adzuna_ms = int((time.monotonic() - t0) * 1000)
        result["note"] = "The live job search didn't respond, please try again in a moment."
        return _done()
    adzuna_ms = int((time.monotonic() - t0) * 1000)
    result["scanned"] = len(found)
    if not found:
        return _done()

    ranked = keyword_rank(found, query)
    remaining = deadline - time.monotonic()
    llm_timeout = min(LLM_MAX_SECONDS, remaining - LLM_SAFETY_MARGIN_SECONDS)
    if resolve_llm_config().get("provider") != "local-stub" and llm_timeout >= 1.0:
        t1 = time.monotonic()
        try:
            top, model = _run_with_timeout(_llm_rerank, llm_timeout, query, ranked[:LLM_TOP_N], llm_timeout)
            ranked = top + ranked[LLM_TOP_N:]
            result["model"] = model or "llm"
        except Exception as exc:
            LOGGER.warning("find_jobs LLM rerank fell back to keyword: %s", type(exc).__name__)
        llm_ms = int((time.monotonic() - t1) * 1000)

    result["jobs"] = ranked
    result["gap"] = skill_gap(ranked[:10], query["skills"])
    return _done()


# ---------------------------------------------------------------------------
# Pay, 'what you want more of', and the 'Why this %' breakdown (all offline, no network).
# ---------------------------------------------------------------------------

_PAY_NUM_RE = re.compile(r"([£$€])\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*([kK])?")
_HOURLY_RE = re.compile(r"\b(?:per hour|an hour|/\s*h(?:ou)?r|p/?h|hourly)\b", re.I)
_DAILY_RE = re.compile(r"\b(?:per day|a day|/\s*day|daily|p/?d)\b", re.I)


def parse_pay(salary: Any) -> tuple[str, float, float, str] | None:
    """'£30,000 - £40,000' -> ('£', 30000, 40000, 'year'); '£12.50 per hour' -> ('£', 12.5, 12.5, 'hour');
    '$120K-$150K' -> ('$', 120000, 150000, 'year'). The first pay band only; None when there's no number."""
    sal = str(salary or "")
    first = re.split(r"\s*/\s*(?=[£$€])|\s*;\s*", sal)[0]
    nums = []
    cur = ""
    for m in _PAY_NUM_RE.finditer(first):
        cur = cur or m.group(1)
        if m.group(1) != cur:
            break
        n = float(m.group(2).replace(",", ""))
        if m.group(3):
            n *= 1000
        nums.append(n)
    if not nums:
        return None
    lo, hi = min(nums[:2]), max(nums[:2])
    if _HOURLY_RE.search(first) or hi < 200:
        period = "hour"
    elif _DAILY_RE.search(first) or hi < 2000:
        period = "day"
    else:
        period = "year"
    return cur, lo, hi, period


def _money(cur: str, n: float, period: str) -> str:
    if period == "year":
        return f"{cur}{round(n / 1000):,}K"
    return f"{cur}{n:,.2f}".replace(".00", "")


def typical_pay(jobs: list[dict[str, Any]]) -> tuple[str, int] | None:
    """('£32K-£45K a year', 6) from the listings that show pay (the most common currency + period, at least 2
    listings); None when too few jobs list pay."""
    groups: dict[tuple[str, str], list[float]] = {}
    for j in jobs:
        if re.search(r"part-time pay", str(j.get("salary") or ""), re.I):
            continue  # a term-time / part-time actual salary is not the going rate for the job
        p = parse_pay(j.get("salary"))
        if p:
            groups.setdefault((p[0], p[3]), []).append((p[1] + p[2]) / 2)
    if not groups:
        return None
    (cur, period), vals = max(groups.items(), key=lambda kv: len(kv[1]))
    if len(vals) < 2:
        return None
    vals.sort()
    n = len(vals)
    lo, hi = (vals[int(0.25 * (n - 1))], vals[int(round(0.75 * (n - 1)))]) if n >= 4 else (vals[0], vals[-1])
    unit = {"year": "a year", "day": "a day", "hour": "an hour"}[period]
    if _money(cur, lo, period) == _money(cur, hi, period):
        return f"about {_money(cur, lo, period)} {unit}", n
    return f"{_money(cur, lo, period)}-{_money(cur, hi, period)} {unit}", n


def typical_pay_line(jobs: list[dict[str, Any]]) -> str:
    """'💷 Typical pay here: £32K-£45K a year (from 6 live listings)' or ''."""
    tp = typical_pay(jobs)
    if not tp:
        return ""
    icon = {"£": "💷", "€": "💶", "$": "💵"}.get(tp[0].replace("about ", "")[:1], "💰")
    return f"{icon} Typical pay here: {tp[0]} (from {tp[1]} live listings)"


# The optional 'What do you want more of in your next job?' answer: label -> words in an ad that point to it.
WANT_MORE = {
    # people the job serves, not the 'team' or 'support' every ad mentions
    "Working with people": re.compile(r"\b(?:customer[- ]facing|customers?|clients?|patients?|communit(?:y|ies)|"
                                      r"members of the public|the public|students?|pupils?|children|guests?|"
                                      r"residents?|service users?|families|front of house|face[- ]to[- ]face)\b",
                                      re.I),
    "Building things": re.compile(r"\b(?:build\w*|develop\w*|create|creating|design\w*|craft\w*|launch\w*|"
                                  r"make|making|prototyp\w+|ship\w*)\b", re.I),
    "Stability": re.compile(r"\b(?:permanent|pension|established|public sector|nhs|government|council|"
                            r"long[- ]term|secure|job security|local authority|civil service|"
                            r"(?:primary |secondary |infant |junior |special )?school|academy|academies|university|"
                            r"hospital|teachers'? pension|lgps)\b", re.I),
    "Higher pay": None,  # judged from the listed salary, not words
    "Learning": re.compile(r"\b(?:training|mentor\w*|learn\w*|coaching|career development|apprentice\w*|"
                           r"graduate scheme|progression|certification|study)\b", re.I),
    "Flexibility": re.compile(r"\b(?:flexib\w+|remote|hybrid|part[- ]time|4[- ]day|four[- ]day|"
                              r"work from home|compressed hours)\b", re.I),
}
WANT_MORE_WORDS = {"Working with people": "more time with people", "Building things": "building things",
                   "Stability": "stability", "Higher pay": "higher pay", "Learning": "learning on the job",
                   "Flexibility": "flexibility"}


def want_more_hit(job: dict[str, Any], want: str | None, pay_floor: float | None = None) -> bool:
    """Does this ad offer what the user wants more of? 'Higher pay' = the pay is listed and in the top half of the
    listings (pay_floor = the median of the listings' pay)."""
    if not want or want not in WANT_MORE:
        return False
    if want == "Higher pay":
        p = parse_pay(job.get("salary"))
        return bool(p and p[3] == "year" and (pay_floor is None or (p[1] + p[2]) / 2 >= pay_floor))
    hay = f"{job.get('title', '')} {job.get('company', '')} {job.get('location', '')} {job.get('description', '')}"
    return bool(WANT_MORE[want].search(hay))


def pay_median(jobs: list[dict[str, Any]]) -> float | None:
    vals = sorted((p[1] + p[2]) / 2 for p in (parse_pay(j.get("salary")) for j in jobs) if p and p[3] == "year")
    return vals[len(vals) // 2] if vals else None


_LEVEL_NAMES = {"entry": "entry level", "junior": "junior, 0-1 years", "mid": "mid level, 2-4 years",
                "senior": "senior, 5+ years"}


def fit_breakdown(job: dict[str, Any], profile: dict[str, Any], *, sponsors: bool = False,
                  search_location: str | None = None) -> dict[str, Any]:
    """'Why this %': one tick line per criterion, how the fit % adds up, the ONE biggest gap and one tip.
    rows = [(mark, text)] with mark ✅ (good), ⚠️ (a gap), ➖ (unknown / not used)."""
    import places

    role = str(profile.get("role") or "")
    title = str(job.get("title") or "")
    score = int(job.get("score") or 0)
    parts = job.get("fit_parts") or keyword_score(profile, job).get("fit_parts") or {}
    role_hit = float(parts.get("role_hit", _role_hit(role, title) if role else 0))
    skills = list(profile.get("skills") or [])
    matched = list(job.get("matched_skills") or [])
    gaps = [g for g in job.get("missing_skills") or [] if g.lower() != role.lower()]
    rows: list[tuple[str, str]] = []
    gap_list: list[tuple[int, str, str]] = []  # (priority, gap, tip)

    # role
    if job.get("related"):
        rows.append(("⚠️", f"Role: a related job to {profile.get('user_role') or role}"))
        gap_list.append((1, "it's a related role to the one you asked for",
                         "Read the duties: if most of them are things you've done, apply and say so in line one."))
    elif job.get("parent_qual"):  # 'physics teacher' searched as 'teacher': the specialism isn't in the title
        rows.append(("⚠️", f"Role: a {role} job; {job['parent_qual']} isn't in the title"))
        gap_list.append((1, f"the title doesn't say {job['parent_qual']}",
                         "Check the ad's duties for your specialism before you apply."))
    elif role_hit >= 0.99:
        rows.append(("✅", f"Role: the title matches {role}"))
    elif role_hit > 0:
        rows.append(("⚠️", f"Role: partly matches {role}"))
        gap_list.append((2, "the title only partly matches your role",
                         f"Use the ad's own job title words in your CV summary if they're true for you."))
    else:
        rows.append(("⚠️", "Role: a related title"))
    # skills
    if matched:
        rows.append(("✅", f"Skills: the ad asks for {_join_and(matched[:4])}, and you have them"))
    elif skills and not desc_complete(job):  # a clipped preview can't prove a skill is missing
        rows.append(("⚠️", f"Skills: I couldn't see {_join_and(skills[:3])} in the part of the ad I have"))
        gap_list.append((3, "I couldn't see your skills in the ad preview",
                         "Open the full ad: if it uses them, put them in your first 3 CV lines."))
    elif skills:
        rows.append(("⚠️", f"Skills: the ad doesn't mention {_join_and(skills[:3])}"))
        gap_list.append((3, "the ad doesn't mention your skills",
                         "Check the full ad: if it does use them, put them in your first 3 CV lines."))
    else:
        rows.append(("➖", "Skills: you haven't shared any yet (add your CV for a sharper score)"))
    if gaps:
        rows.append(("⚠️", f"Missing: the ad also asks for {_join_and(gaps[:3])}"))
        gap_list.append((2, f"{gaps[0]} (the ad asks for it, you haven't listed it)",
                         f"If you've used {gaps[0]} at all (a course, a project, volunteering), add it to your CV. "
                         f"If not, a free beginner course this week gives you something honest to say."))
    # level
    level = profile.get("level")
    if not level and int(parts.get("level") or 0) < 0:
        rows.append(("⚠️", "Level: a very senior title, and you haven't told me your experience"))
    elif not level:
        rows.append(("➖", "Level: you haven't told me your experience"))
    elif not level_ok(level, title, role) or int(parts.get("level") or 0) < 0:
        senior_title = bool(_SENIOR_TITLE_RE.search(_level_title(title)) or _EXEC_TITLE_RE.search(title))
        side = "above" if senior_title or level in {"entry", "junior", "mid"} and not _JUNIOR_TITLE_RE.search(title) \
            else "below"
        rows.append(("⚠️", f"Level: looks {side} yours ({_LEVEL_NAMES.get(level, level)})"))
        gap_list.append((0, f"the level looks {side} yours",
                         "Apply only if you meet most of the must-haves; otherwise look for the same title "
                         + ("without 'Senior' or 'Lead'." if side == "above" else "at a more senior level.")))
    else:
        rows.append(("✅", f"Level: fits you ({_LEVEL_NAMES.get(level, level)})"))
    # location
    loc = str(job.get("location") or "")
    want = str(profile.get("location") or search_location or "")
    if places.is_remote(loc):
        rows.append(("✅", "Place: remote" + ("" if places.remote_open_to(loc) else ", for some countries only")))
    elif job.get("wide_from") and not isinstance(job.get("miles"), (int, float)):
        rows.append(("➖", f"Place: {short_location(loc, 30) or 'not clear'} (I can't tell how far that is from "
                           f"{job['wide_from']})"))
    elif job.get("wide_from") and job["miles"] < 5:
        rows.append(("✅", f"Place: in {job['wide_from']}"))
    elif isinstance(job.get("miles"), (int, float)) and job["miles"] >= 5:
        miles = int(job["miles"])
        rows.append(("⚠️", f"Place: ~{miles} miles from your city"))
        if miles > 60:
            gap_list.append((1, f"it's ~{miles} miles away, a move rather than a commute",
                             "Apply only if you'd move there, and say so in your first line."))
        elif ONSITE_ROLE_RE.search(f"{role} {title}"):
            gap_list.append((4, "it's a commute from your city",
                             "Check the journey time and cost for the shift times before you apply."))
        else:
            gap_list.append((4, "it's a commute from your city", "Check the commute or ask if hybrid work is possible."))
    elif want and not places.is_remote(want) and places.in_place(loc, re.sub(r"^the\s+", "", want)):
        rows.append(("✅", f"Place: in {re.sub(r'^the ', '', want)}"))
    elif loc:
        rows.append(("➖", f"Place: {short_location(loc, 30)}"))
    # visa
    if sponsors:
        badge = visa.badge_for(job, search_location)
        if badge == visa.BADGES["licensed"]:
            rows.append(("✅", "Visa: this company is licensed to sponsor UK visas"))
        elif badge:
            rows.append(("⚠️", "Visa: possibly a sponsor (a similar name is on the register)"))
        else:
            rows.append(("⚠️", "Visa: not on the UK sponsor register"))
            gap_list.append((0, "the company isn't on the UK visa sponsor register",
                             "Ask the recruiter if they sponsor before you spend time on the application."))
    # freshness
    age = age_days(job.get("created"))
    if age is None:
        rows.append(("➖", "Freshness: date not listed"))
    elif age <= 14:
        rows.append(("✅", f"Freshness: {posted_text(job.get('created')).lower()}"))
    else:
        rows.append(("⚠️", f"Freshness: {posted_text(job.get('created')).lower()}"))
        gap_list.append((5, "the ad is a few weeks old", "Apply soon, or check on the company site that it's still open."))
    left = days_to_close(job.get("closes"))
    if left is not None and left >= 0:
        soon = left <= CLOSING_SOON_DAYS
        rows.append(("⚠️" if soon else "✅", f"Deadline: {closes_text(job.get('closes')).lower()}"))
        if soon:
            gap_list.append((1, f"applications {closes_text(job.get('closes')).lower()}",
                             "Apply today: a short, tailored application beats a perfect late one."))
    # salary
    if str(job.get("salary") or "").strip():
        rows.append(("✅", f"Salary: listed ({salary_text(job, search_location).split(' ', 1)[-1]})"))
    else:
        rows.append(("➖", "Salary: not listed"))  # a fact about the ad, never a gap in the user: a tip only

    # how the % adds up (only the keyword score's own numbers; an AI-adjusted score says so)
    if parts and not job.get("llm_scored"):
        adj = {k: int(parts.get(k) or 0) for k in ("level", "place", "fresh", "generic")}
        raw = int(parts.get("raw", sum(int(parts.get(k) or 0) for k in ("base", "role", "skills")) + sum(adj.values())))
        skill_pts = raw - int(parts.get("base", 20)) - int(parts.get("role") or 0) - sum(adj.values())  # rounding
        how = f"How {score}% adds up: title {parts.get('role', 0)} + skills {skill_pts} + base {parts.get('base', 20)}"
        for key, word in (("level", "level"), ("place", "place"), ("fresh", "freshness"), ("generic", "vague title")):
            if adj[key]:
                how += f" {'+' if adj[key] > 0 else '-'} {word} {abs(adj[key])}"
        if raw > score:
            why_cap = {"title_only": ("the ad lists none of your skills" if desc_complete(job) else
                                      "I couldn't confirm your skills in the part of the ad I have"),
                       "level": "the level is above yours",
                       "92": "no ad scores above 92% on words alone",
                       "level_unknown": "a senior title, and you haven't told me your level"}
            caps = [why_cap[c] for c in parts.get("caps") or [] if c in why_cap]
            how += f" = {raw}, capped at {score}%" + (f" ({caps[-1]})" if caps else "")
        elif raw != score:
            how += f" = {raw}, adjusted to {score}%"
    else:
        how = f"{score}% fit: scored by AI, checked against the same signals."
    gap_list.sort(key=lambda g: g[0])
    no_salary = not str(job.get("salary") or "").strip()
    has_cv = bool(profile.get("has_cv"))
    gap, tip = (gap_list[0][1], gap_list[0][2]) if gap_list else (
        "", "Ask for the salary range before the first interview." if no_salary else
        "This one ticks your boxes: apply soon, and mirror two phrases from the ad in your CV summary." if has_cv else
        "Apply soon, and mirror two phrases from the ad in your CV summary.")
    # with no CV I can't see your gaps, so I never say there are none: what matched, and how to see more
    title_lead = "Title match" if role_hit >= 0.99 and not job.get("related") and not job.get("parent_qual") else (
        "Partial title match" if role_hit > 0 else "Related title")
    return {"rows": rows, "how": how, "gap": gap, "tip": tip, "score": score, "has_cv": has_cv,
            "title_lead": title_lead}


def breakdown_lines(bd: dict[str, Any]) -> list[str]:
    """Plain lines for a card or a text reply."""
    lines = [f"{m} {t}" for m, t in bd["rows"]]
    lines.append(bd["how"])
    lines.append(f"Biggest gap: {bd['gap']}." if bd.get("gap") else
                 "Biggest gap: none I can see from your CV." if bd.get("has_cv") else
                 f"{bd.get('title_lead') or 'Title match'}. Add your CV to see your gaps.")
    lines.append(f"Tip: {bd['tip']}")
    return lines
