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
from jobs import AdzunaConfigError, adzuna_search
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
_JUNIOR_TITLE_RE = re.compile(r"\b(junior|jr|graduate|grad|entry[- ]level|trainee|intern|internship|apprentice|werkstudent\w*)\b", re.IGNORECASE)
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
    "analyst", "engineer", "developer", "designer", "nurse", "nursing", "manager", "assistant",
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
}

_ROLE_STOPWORDS = {
    "help", "me", "find", "a", "an", "the", "some", "any", "i", "want", "need", "show", "get",
    "search", "for", "looking", "look", "please", "can", "you", "new", "good", "my", "im", "i'm",
    "am", "give", "latest", "best", "top", "3", "three", "live", "uk", "remote", "hybrid", "job",
    "jobs", "role", "roles", "hi", "hello", "hey", "elf",
    # filler around a changed mind: "actually customer success", "maybe a nurse instead"
    "actually", "instead", "maybe", "rather", "just", "ok", "okay", "um", "erm", "oh", "perhaps", "ideally",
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
    return len(tokens) > 1 and all(_boundary_search(hay, t) for t in tokens)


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


def _find_location(text: str) -> str | None:
    lower = text.lower()
    import places

    if re.search(r"\bremote(?:ly)?\b|\bwork from home\b|\bwfh\b", lower):
        country = _named_country(text)
        if country and country != "united kingdom":  # 'remote USA' -> 'Remote US'; no country -> UK
            return "Remote " + re.sub(r"^the\s+", "", places.country_display(country))
        return "Remote UK"
    folded = places.fold(text)
    for name, display in _known_city_names():  # longest first: "New York" wins over "York"
        m = re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", folded)
        if m:
            if display:
                return display
            return text[m.start():m.end()] if len(folded) == len(text) else name.title()
    m = re.search(r"\b(?:in|near|around)\s+(?:the\s+)?([^\W\d_][\w'-]+(?:\s+[^\W\d_][\w'-]+)?)", text)
    if m and places.is_country(m.group(1)):  # 'in the UK', 'in the United Kingdom'
        return places.country_display(m.group(1))
    if m and not m.group(1)[0].isupper():
        m = None
    if m is None:
        country = _named_country(text, after_in=True)
        if country:
            return places.country_display(country)
    if m and not _vocab_skills(m.group(1)):  # "experience in SQL" is a skill, not a place
        return m.group(1).strip()
    return None


def _level_from(text: str, years: int | None) -> str | None:
    for word in re.findall(r"[a-z-]+", text.lower()):
        if word in _LEVEL_WORDS:
            return _LEVEL_WORDS[word]
    if years is not None:
        return "junior" if years < 2 else ("mid" if years < 5 else "senior")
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


def _clean_role(raw: str, location: str | None) -> str:
    words = re.findall(r"[A-Za-z][A-Za-z+#/&'-]*", raw)
    loc_words = set((location or "").lower().split())
    kept = [
        w for w in words
        if w.lower() not in _ROLE_STOPWORDS and w.lower() not in _LEVEL_WORDS and w.lower() not in loc_words
    ]
    return " ".join(kept).strip()


def _looks_like_role(role: str) -> bool:
    return any(w.lower().rstrip("s") in _JOB_NOUNS or w.lower() in _JOB_NOUNS for w in role.split())


def _split_skills(tail: str, location: str | None) -> list[str]:
    import places

    parts = re.split(r",|;|\band\b|&|\+(?!\+)|/|\bwith\b|\busing\b|\.\s|:|\n", tail, flags=re.IGNORECASE)
    skills: list[str] = []
    for part in parts:
        item = part.strip(" .!?-:")
        item = re.sub(r"^(?:skills?(?:\s+in)?|experience\s+(?:in|with)|know|knows|i\s+know)\s+", "", item, flags=re.I)
        if not item or _YEARS_RE.search(item):
            continue
        low = item.lower()
        if low in _LEVEL_WORDS or low in {"experience", "please", "thanks", "uk", "remote", "remotely", "hybrid", "onsite", "wfh"}:
            continue
        if location and location.lower() in low:
            continue
        if re.match(r"^(?:looking|based|seeking|want|wanting)\b", low):
            continue
        if re.match(r"^(?:in|near|around)\s+", low) or len(item) > 40:
            continue
        place = re.sub(r"^(?:(?:remote(?:ly)?|only|open to|based)\s+)*(?:in\s+)?(?:the\s+)?", "", low).strip()
        if places.is_country(place) or (place != low and not place):  # 'USA', 'remote US', 'remote in the US'
            continue
        if re.match(r"^skills?$", low):
            continue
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
    text = re.sub(r"\b(entry|mid|senior|junior)[\s-]+level\b", r"\1-level", text, flags=re.I)  # one level word
    years_m = _YEARS_RE.search(text)
    years = int(years_m.group(1)) if years_m else None
    location = _find_location(text)
    level = _level_from(text, years)

    role = ""
    tail = ""
    m = _ROLE_RE.search(text)
    if m:
        role = _clean_role(m.group("role"), location)
        tail = text[m.end():]
    if not role:
        m2 = _IAM_RE.search(text)
        if m2:
            candidate = _clean_role(m2.group("role"), location)
            if _looks_like_role(candidate):
                role = candidate
                tail = text[m2.end():]
    if not role:
        head = re.split(r"[,;]| in | near ", text, maxsplit=1, flags=re.IGNORECASE)[0]
        candidate = _clean_role(head, location)
        if candidate and len(candidate.split()) <= 5 and _looks_like_role(candidate):
            role = candidate
            tail = text[len(head):]

    # "data analyst London SQL Python": words after the last job noun are skills, not part of the role.
    words = role.split()
    noun_idx = [i for i, w in enumerate(words) if w.lower().rstrip("s") in _JOB_NOUNS or w.lower() in _JOB_NOUNS]
    if noun_idx and noun_idx[-1] < len(words) - 1:
        trailing = " ".join(words[noun_idx[-1] + 1:])
        role = " ".join(words[:noun_idx[-1] + 1])
        if all(t.lower() in SKILL_VOCAB for t in trailing.split()):
            trailing = ", ".join(trailing.split())  # "React TypeScript" -> two skills
        tail = trailing + (", " + tail if tail.strip() else "")
        tail = re.sub(r"\b(?:" + "|".join(re.escape(c) for c in WORLD_CITIES) + r")\b", " ", tail, flags=re.I)

    # Tail skills: drop the leading "in <city>" fragment, keep comma lists.
    tail = re.sub(r"^\s*(?:in|near|around)\s+[\w' -]+?(?=,|;|\bwith\b|\busing\b|$)", "", tail, flags=re.I)
    skills = _merge_skills(_split_skills(tail, location) if role else [], _vocab_skills(text))
    skills = [s for s in skills if not _boundary_search(role, s)]

    return {"role": role or None, "location": location, "skills": skills, "level": level, "years": years}


def _role_hit(role: str, title: str) -> float:
    """Share of the role named in the title. Same word, plural or -er/-ing form only ('account' is not
    'accountant'), all in one part of the title with the head noun ('Product designer' is not 'Director,
    Product Management - Design Systems'), synonyms count ('UX researcher' = 'User Researcher')."""
    words = [w for w in re.findall(r"[a-z0-9+#]+", role.lower()) if w not in _ROLE_STOPWORDS]
    if not words:
        return 0.0
    return sources.role_fit(" ".join(words), title)


def _gap_skills(profile_skills: list[str], hay: str, role: str = "") -> list[str]:
    have = [s.lower() for s in profile_skills]
    tech_role = bool(_TECH_ROLE_RE.search(role or ""))
    gaps = []
    for label in _vocab_skills(hay, strict=True):
        if any(label.lower() in h or h in label.lower() for h in have):
            continue
        if role and not tech_role and label.lower() in _DEV_STACK:
            continue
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


_EXEC_TITLE_RE = re.compile(r"\b(principal|head|director|vp|vice president|chief)\b", re.IGNORECASE)
_MID_TOO_HIGH_RE = re.compile(r"\b(lead|staff)\b", re.IGNORECASE)
_PLAIN_SENIOR_RE = re.compile(r"\b(senior|sr|snr)\b", re.IGNORECASE)
_ABOVE_JUNIOR_RE = re.compile(r"\b(manager|architect)\b", re.IGNORECASE)


def _level_title(title: str) -> str:
    return re.sub(r"\bstaff\s+nurse", "nurse", str(title or ""), flags=re.I)


def level_ok(level: str | None, title: str, role: str = "") -> bool:
    """Hard seniority filter for the top list: a junior never sees Senior/Lead/Manager roles, a mid-level
    (2-4 years) user never sees Head/Director/Principal roles, unless their own role names that level."""
    t, r = _level_title(title), str(role or "")
    if level in {"entry", "junior"}:
        bad = [m.group(0).lower() for rx in (_SENIOR_TITLE_RE, _ABOVE_JUNIOR_RE) for m in rx.finditer(t)]
    elif level == "mid":
        bad = [m.group(0).lower() for m in _EXEC_TITLE_RE.finditer(t)]
    else:
        return True
    return all(re.search(rf"\b{re.escape(b)}\b", r, re.I) for b in bad)


def level_fit(level: str | None, title: str) -> tuple[int, str]:
    """Penalty for a seniority mismatch between the query level and the job title."""
    title = _level_title(title)
    if level in {"entry", "junior"}:
        if _SENIOR_TITLE_RE.search(title) or _ABOVE_JUNIOR_RE.search(title):
            return -20, ""
        if _JUNIOR_TITLE_RE.search(title):
            return 5, "junior-friendly" if level == "junior" else "entry level"
    if level == "mid":
        if _EXEC_TITLE_RE.search(title) or _MID_TOO_HIGH_RE.search(title):
            return -15, ""
        if _JUNIOR_TITLE_RE.search(title):
            return -10, ""
        if _PLAIN_SENIOR_RE.search(title):
            return -6, ""
        if re.search(r"\b(mid|mid-level|midweight|intermediate)\b", title, re.I):
            return 3, "mid level"
    if level == "senior":
        if _JUNIOR_TITLE_RE.search(title):
            return -15, ""
        if _SENIOR_TITLE_RE.search(title):
            return 4, "senior level"
    return 0, ""


def _recency_adj(created: str) -> int:
    """+3 for postings from the last week, -3 for ones older than a month (unknown dates: 0)."""
    try:
        posted = datetime.date.fromisoformat(str(created or "")[:10])
    except ValueError:
        return 0
    age = (datetime.date.today() - posted).days
    return 3 if age <= 7 else (-3 if age > 30 else 0)


def keyword_score(profile: dict[str, Any], job: dict[str, str]) -> dict[str, Any]:
    """Calibrated quick-match fit: strong ~80-92, partial ~55-75, weak <50. Never 99 on title alone."""
    title = job.get("title", "")
    hay = f"{title} {job.get('description', '')}"
    skills = list(profile.get("skills") or [])
    role = str(profile.get("role") or "")
    role_hit = _role_hit(role, title)
    matched = [s for s in skills if text_has_skill(hay, s)]
    # A title match alone sits in the 70s. Your skills (typed or from a CV) lift a job: a full match of a short
    # list or 3+ matches from a long CV list reach the top of the band, so a job that uses your skills always
    # outranks one with the same title fit that uses none of them.
    ratio = 25 * len(matched) / len(skills) if skills else 0
    skill_part = max(ratio, min(25, 8 * len(matched)))
    score = 20 + 50 * role_hit + skill_part
    level_adj, level_note = level_fit(profile.get("level"), title)
    loc_adj, loc_note = location_fit(profile.get("location"), job.get("location", ""))
    score += level_adj + loc_adj + _recency_adj(job.get("created", ""))
    if _GENERIC_TITLE_RE.search(title) or len(re.findall(r"[a-z]{3,}", title.lower())) <= 1:
        score -= 10
    score = min(92, score)

    parts = []
    if matched:
        parts.append("Uses your " + ", ".join(matched[:3]))
    if role_hit >= 0.99:
        parts.append(f"title fits {role}")
    elif role_hit > 0:
        parts.append(f"partly fits {role}")
    parts += [n for n in (level_note, loc_note) if n]
    why = " · ".join(parts) if parts else "Related role from your search"
    why = why[:1].upper() + why[1:]
    return {
        "score": int(max(5, round(score))),
        "why": _short_why(why, 20),
        "missing_skills": _gap_skills(skills + [role], hay, role),  # never "gap: UX" for a UX designer,
        "matched_skills": matched,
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
    return labels[counter.most_common(1)[0][0]]


def next_unseen(ranked: list[dict[str, Any]], seen_ids: Iterable[str], k: int = TOP_K) -> list[dict[str, Any]]:
    """Next k unseen jobs, at most one per company stem per page ('Whalar' == 'Whalar Group'). A company's
    other jobs wait for the next page, so a page is shorter rather than repeating a company."""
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
            break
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


def _gather_all_sources(role: str, location: Any, result: dict[str, Any], t0: float) -> list[dict[str, Any]]:
    """Adzuna + live sources run concurrently (~3.5-4s cap); the background index is an in-memory filter.
    Empty list = stop with result['error'] set. A failing source is skipped silently."""
    adz_future = _EXECUTOR.submit(adzuna_search, role, location, 20, ADZUNA_TIMEOUT_SECONDS)
    live_jobs, live_ok = sources.live_search(role, location)
    index_hits = sources.search_index(role, location)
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
        found = _gather_all_sources(role, location, result, t0)
        if not found:
            return _finish()
    else:
        found = _gather_adzuna_only(role, location, result, t0, deadline)
        if found is None:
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


def results_markdown(result: dict[str, Any], *, heading: str | None = None) -> str:
    """Full plain-text version of a result (also the card narration fallback)."""
    matches = result.get("matches") or []
    lines = [
        heading
        or (f"Your best **{result.get('role')}** match {_where_words(result.get('location'))} ({result.get('mode')}):"
            if len(matches) == 1 else
            f"Your top {len(matches)} **{jobs_phrase(result.get('role'), result.get('location'))}** "
            f"({result.get('mode')}):")
    ]
    if result.get("widened"):
        lines.append(f"_No live results {where_phrase(result.get('requested_location'))}, so I searched more widely._")
    any_visa = False
    for idx, job in enumerate(matches, start=1):
        lines.append("")
        meta = " · ".join(x for x in [job.get("company"), job.get("location")] if x)
        lines.append(f"**{idx}. {job.get('title')}**" + (f" · {meta}" if meta else ""))
        bits = [f"{score_badge(int(job.get('score', 0)))} **{job.get('score', 0)}% fit**"]
        if job.get("salary"):
            bits.append(salary_label(job["salary"], result.get("requested_location") or result.get("location")))
        visa_badge = visa.badge_for(job, result.get("requested_location") or result.get("location"))
        if visa_badge:
            any_visa = True
            bits.append(visa_badge)
        if job.get("why"):
            bits.append(f"_{job['why']}_")
        if job.get("url"):
            bits.append(f"[Apply ↗]({job['url']})")
        if job.get("source"):
            bits.append("via " + re.sub(r"^via\s+", "", str(job["source"]), flags=re.I))
        lines.append(" · ".join(bits))
    if result.get("biggest_gap"):
        lines.append("")
        lines.append(f"💡 **Biggest gap:** {result['biggest_gap']} (comes up in these roles)")
    if any_visa:
        lines.append("")
        lines.append(visa.FOOTNOTE)
    lines.append("")
    lines.append(scanned_line(result))
    return "\n".join(lines)


def scanned_line(result: dict[str, Any]) -> str:
    n = int(result.get("n_scanned") or result.get("n_jobs") or 0)
    k = int(result.get("n_sources") or (1 if n else 0))
    return f"_Scanned {n:,} live jobs from {k} source{'' if k == 1 else 's'}._"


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
