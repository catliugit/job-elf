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
import json
import logging
import os
import re
import time
from collections import Counter
from typing import Any, Iterable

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
}

_ROLE_STOPWORDS = {
    "help", "me", "find", "a", "an", "the", "some", "any", "i", "want", "need", "show", "get",
    "search", "for", "looking", "look", "please", "can", "you", "new", "good", "my", "im", "i'm",
    "am", "give", "latest", "best", "top", "3", "three", "live", "uk", "remote", "hybrid", "job",
    "jobs", "role", "roles", "hi", "hello", "hey", "elf",
}

_LEVEL_WORDS = {
    "graduate": "entry", "grad": "entry", "entry": "entry", "entry-level": "entry", "trainee": "entry",
    "intern": "entry", "internship": "entry", "apprentice": "entry", "junior": "junior", "jr": "junior",
    "mid": "mid", "mid-level": "mid", "senior": "senior", "sr": "senior", "lead": "senior",
    "principal": "senior", "head": "senior",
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


def _find_location(text: str) -> str | None:
    lower = text.lower()
    if re.search(r"\bremote(?:ly)?\b|\bwork from home\b|\bwfh\b", lower):
        return "Remote UK"
    for city in UK_CITIES:
        if _boundary_search(lower, city.lower()):
            return city
    m = re.search(r"\b(?:in|near|around)\s+([A-Z][a-zA-Z'-]+(?:\s+[A-Z][a-zA-Z'-]+)?)", text)
    if m:
        return m.group(1).strip()
    return None


def _level_from(text: str, years: int | None) -> str | None:
    for word in re.findall(r"[a-z-]+", text.lower()):
        if word in _LEVEL_WORDS:
            return _LEVEL_WORDS[word]
    if years is not None:
        return "junior" if years < 2 else ("mid" if years < 5 else "senior")
    return None


def _vocab_skills(text: str) -> list[str]:
    found = []
    for pattern, label in SKILL_VOCAB.items():
        if label and _boundary_search(text, pattern):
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
    parts = re.split(r",|;|\band\b|&|\+(?!\+)|/|\bwith\b|\busing\b", tail, flags=re.IGNORECASE)
    skills: list[str] = []
    for part in parts:
        item = part.strip(" .!?-:")
        item = re.sub(r"^(?:skills?(?:\s+in)?|experience\s+(?:in|with)|know|knows|i\s+know)\s+", "", item, flags=re.I)
        if not item or _YEARS_RE.search(item):
            continue
        low = item.lower()
        if low in _LEVEL_WORDS or low in {"experience", "please", "thanks", "uk"}:
            continue
        if location and location.lower() in low:
            continue
        if re.match(r"^(?:looking|based|seeking|want|wanting)\b", low):
            continue
        if re.match(r"^(?:in|near|around)\s+", low) or len(item) > 40:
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

    # Tail skills: drop the leading "in <city>" fragment, keep comma lists.
    tail = re.sub(r"^\s*(?:in|near|around)\s+[A-Za-z' -]+?(?=,|;|\bwith\b|\busing\b|$)", "", tail, flags=re.I)
    skills = _merge_skills(_split_skills(tail, location) if role else [], _vocab_skills(text))
    skills = [s for s in skills if not _boundary_search(role, s)]

    return {"role": role or None, "location": location, "skills": skills, "level": level, "years": years}


def _role_hit(role: str, title: str) -> float:
    words = [w for w in re.findall(r"[a-z]+", role.lower()) if len(w) > 2 and w not in _ROLE_STOPWORDS]
    if not words:
        return 0.0
    title_words = re.findall(r"[a-z]+", title.lower())
    hits = sum(1 for w in words if any(t.startswith(w[:5]) or w.startswith(t[:5]) for t in title_words if len(t) > 2))
    return hits / len(words)


def _gap_skills(profile_skills: list[str], hay: str) -> list[str]:
    have = [s.lower() for s in profile_skills]
    gaps = []
    for label in _vocab_skills(hay):
        if any(label.lower() in h or h in label.lower() for h in have):
            continue
        gaps.append(label)
    return gaps[:3]


def _short_why(text: str, max_words: int = 15) -> str:
    words = str(text or "").replace("\n", " ").split()
    return " ".join(words[:max_words]).strip()


def keyword_score(profile: dict[str, Any], job: dict[str, str]) -> dict[str, Any]:
    title = job.get("title", "")
    hay = f"{title} {job.get('description', '')}"
    skills = list(profile.get("skills") or [])
    role = str(profile.get("role") or "")
    role_hit = _role_hit(role, title)
    matched = [s for s in skills if text_has_skill(hay, s)]
    skill_ratio = len(matched) / len(skills) if skills else role_hit
    score = 30 + 40 * role_hit + 30 * skill_ratio

    level = profile.get("level")
    tl = title.lower()
    if level in {"entry", "junior"} and re.search(r"\b(senior|lead|principal|head|director)\b", tl):
        score -= 15
    if level == "senior" and re.search(r"\b(junior|graduate|trainee|intern|apprentice)\b", tl):
        score -= 10
    if level and re.search(rf"\b{level}\b", tl):
        score += 5

    if matched:
        why = "Matches your " + ", ".join(matched[:3])
        if role_hit >= 0.5:
            why += f" · title fits {role}"
    elif role_hit >= 0.5:
        why = f"Title matches {role}"
    else:
        why = "Related role from your search"
    return {
        "score": int(max(0, min(99, round(score)))),
        "why": _short_why(why),
        "missing_skills": _gap_skills(skills, hay),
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
    seen = set(seen_ids)
    return [j for j in ranked if j["id"] not in seen][:k]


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
        "location": profile.get("location") or "UK-wide",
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
        return _finish()
    except Exception as exc:  # network, timeout, HTTP
        LOGGER.warning("job source failed: %s", type(exc).__name__)
        result["error"] = "source_error"
        result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
        return _finish()
    result["adzuna_ms"] = int((time.monotonic() - t0) * 1000)
    result["n_jobs"] = len(found)
    if not found:
        result["error"] = "no_results"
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
                    job.update(scored[job["id"]])
                    job["llm_scored"] = True
            ranked.sort(key=lambda j: (bool(j.get("llm_scored")), j["score"]), reverse=True)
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


def score_badge(score: int) -> str:
    return "🟢" if score >= 80 else "🟡"


def results_markdown(result: dict[str, Any], *, heading: str | None = None) -> str:
    """Full plain-text version of a result (also the card narration fallback)."""
    matches = result.get("matches") or []
    lines = [
        heading
        or f"Your top {len(matches)} **{result.get('role')}** jobs in **{result.get('location')}** "
        f"({result.get('mode')}, scanned {result.get('n_jobs', 0)} live jobs):"
    ]
    if result.get("widened"):
        lines.append(f"_No live results in {result.get('requested_location')}, so I searched UK-wide._")
    for idx, job in enumerate(matches, start=1):
        lines.append("")
        meta = " · ".join(x for x in [job.get("company"), job.get("location")] if x)
        lines.append(f"{idx}. **{job.get('title')}**" + (f" — {meta}" if meta else ""))
        detail = f"   {score_badge(int(job.get('score', 0)))} {job.get('score', 0)}/100"
        if job.get("salary"):
            detail += f" · {job['salary']}"
        lines.append(detail)
        if job.get("why"):
            lines.append(f"   Why: {job['why']}")
        if job.get("url"):
            lines.append(f"   [Apply ↗]({job['url']})")
    if result.get("biggest_gap"):
        lines.append("")
        lines.append(f"💡 Biggest gap: **{result['biggest_gap']}** (shows up in these roles; worth adding to your CV).")
    return "\n".join(lines)
