"""
Extra free, legal, no-key job sources for Job Elf (stdlib only). Official public APIs/feeds only.

Background index (refreshed in a daemon thread, queries never touch the network for these):
  - Greenhouse / Lever / Ashby / SmartRecruiters / Workable / Recruitee public job-board APIs for the
    companies in data/companies.json (SmartRecruiters entries may carry a `country` filter, e.g. "gb")
  - Hacker News "Ask HN: Who is hiring?" (official Algolia API)
  - Remotive (their terms ask for <= 4 calls/day, so it refreshes every 6h) and Arbeitnow (no search param)
  - Remote feeds: Himalayas, Jobicy, Remote OK (their terms: link back to Remote OK and credit it as source)
  - UK non-tech sources from sources_uk.py: NHS Jobs, Teaching Vacancies, SmartRecruiters keyword pulls
    (Greene King, Aramark), Teamtailor/Pinpoint boards, and (behind one flag) the M&S / Morrisons /
    Sainsbury's / Next / Asda / John Lewis / Amazon careers-site endpoints
Live at query time (concurrent, short timeout, failures skipped):
  - The Muse public jobs API (Adzuna is called from matcher.find_matches alongside this)
  - NHS Jobs, only for health/care roles (sources_uk.nhs_live_search; other roles make no call)

Every job has the jobs.py shape plus a `source` label, e.g. "Greenhouse · Monzo".
Logs only source names and error types, never user text.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import functools
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from jobs import _clean_text, dedupe_jobs

LOGGER = logging.getLogger("job_elf.sources")

ROOT = Path(__file__).resolve().parent
COMPANIES_PATH = ROOT / "data" / "companies.json"
INDEX_CACHE_PATH = ROOT / "data" / "index_cache.json"

BOARD_TIMEOUT_SECONDS = 10.0
FAST_TIMEOUT_SECONDS = 5.0  # newer sources: per-request timeout
BOARD_WORKERS = 24
REFRESH_SECONDS = 1800.0
SLOW_FEED_REFRESH_SECONDS = 6 * 3600.0  # Remotive asks for max ~4 calls/day
LIVE_TIMEOUT_SECONDS = 3.5
INDEX_HITS_LIMIT = 80
DESC_MAX = 1500  # long enough for skills lists, so CV skills can match
USER_AGENT = "job-elf/1.0 (+https://agentverse.ai)"

_LOCK = threading.Lock()
_FEEDS: dict[str, dict[str, Any]] = {}  # feed key -> {"label", "jobs", "fetched"}
_STATE = {"enabled": False, "started": False}
_BOARD_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=BOARD_WORKERS, thread_name_prefix="job-elf-index")
_LIVE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="job-elf-live")

_CURRENCY = {"GBP": "£", "USD": "$", "EUR": "€", "CAD": "C$", "AUD": "A$"}
UK_WORDS = ("uk", "u.k.", "united kingdom", "england", "scotland", "wales", "northern ireland", "great britain", "gb")
REMOTE_OK_WORDS = ("uk", "united kingdom", "europe", "emea", "worldwide", "anywhere", "global", "gmt", "cet")


# ---------------------------------------------------------------------------
# HTTP + small helpers
# ---------------------------------------------------------------------------

def fetch_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _desc(value: Any) -> str:
    text = _clean_text(_clean_text(value))  # Greenhouse content is HTML-escaped HTML: unescape twice
    return text if len(text) <= DESC_MAX else text[: DESC_MAX - 3].rstrip() + "..."


def _k(value: float, symbol: str) -> str:
    return f"{symbol}{round(value / 1000):d}k" if value >= 1000 else f"{symbol}{value:,.0f}"


def salary_range(lo: Any, hi: Any, currency: str = "GBP", interval: str = "") -> str:
    def _num(v: Any) -> float | None:
        try:
            n = float(v)
            return n if n > 0 else None
        except (TypeError, ValueError):
            return None

    a, b = _num(lo), _num(hi)
    if a is None and b is None:
        return ""
    sym = _CURRENCY.get(str(currency or "").upper(), f"{currency} " if currency else "")
    if a is None or b is None or _k(a, sym) == _k(b, sym):
        label = _k(a if a is not None else b, sym)  # type: ignore[arg-type]
    else:
        label = f"{_k(min(a, b), sym)}–{_k(max(a, b), sym)}"
    if interval and "year" not in str(interval).lower():
        label += f" {str(interval).lower().replace('per-', '/').replace('-', ' ')}"
    return label


def _job(**fields: Any) -> dict[str, str]:
    keys = ("id", "title", "company", "location", "salary", "url", "description", "created", "source")
    job = {k: str(fields.get(k) or "") for k in keys}
    job["title"] = _clean_text(job["title"])
    job["company"] = _clean_text(job["company"])
    job["location"] = _clean_text(job["location"])
    if fields.get("match_text"):
        job["match_text"] = str(fields["match_text"])
    return job


# ---------------------------------------------------------------------------
# Parsers (pure functions: raw API JSON -> normalised jobs)
# ---------------------------------------------------------------------------

def parse_greenhouse(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict):
            continue
        out.append(_job(
            id=f"gh-{slug}-{raw.get('id')}", title=raw.get("title"), company=company,
            location=(raw.get("location") or {}).get("name"), url=raw.get("absolute_url"),
            description=_desc(raw.get("content")), created=raw.get("first_published") or raw.get("updated_at"),
            source=f"Greenhouse · {company}",
        ))
    return out


def parse_lever(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict):
            continue
        cats = raw.get("categories") or {}
        location = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        if str(raw.get("workplaceType", "")).lower() == "remote" and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        sal = raw.get("salaryRange") or {}
        created = raw.get("createdAt")
        out.append(_job(
            id=f"lv-{slug}-{raw.get('id')}", title=raw.get("text"), company=company, location=location,
            salary=salary_range(sal.get("min"), sal.get("max"), sal.get("currency", ""), sal.get("interval", "")),
            url=raw.get("hostedUrl"),
            description=_desc(raw.get("descriptionPlain") or raw.get("descriptionBodyPlain") or raw.get("description")),
            created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created / 1000)) if isinstance(created, (int, float)) else "",
            source=f"Lever · {company}",
        ))
    return out


def parse_ashby(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict) or raw.get("isListed") is False:
            continue
        location = str(raw.get("location") or "")
        extra = [s.get("location") for s in raw.get("secondaryLocations") or [] if isinstance(s, dict) and s.get("location")]
        if extra:  # '; ' between places: 'Dublin, Spain' would read as a Dublin in Spain
            location = "; ".join([location] + extra[:3])
        if (raw.get("workplaceType") == "Remote" or (raw.get("isRemote") and not raw.get("workplaceType"))) \
                and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        comp = raw.get("compensation") or {}
        salary = comp.get("scrapeableCompensationSalarySummary") or comp.get("compensationTierSummary") or ""
        out.append(_job(
            id=f"ab-{slug}-{raw.get('id')}", title=raw.get("title"), company=company, location=location,
            salary=str(salary).split("•")[0].strip(), url=raw.get("jobUrl") or raw.get("applyUrl"),
            description=_desc(raw.get("descriptionPlain") or raw.get("descriptionHtml")),
            created=raw.get("publishedAt"), source=f"Ashby · {company}",
        ))
    return out


_HN_LOC_RE = re.compile(r"\b(remote|onsite|on-site|hybrid|in[- ]office)\b", re.I)
_HN_SALARY_RE = re.compile(r"[$£€]\s?\d|\b\d{2,3}\s?k\b|\bequity\b", re.I)
_HN_JUNK_RE = re.compile(r"\b(full[- ]?time|part[- ]?time|contract|intern(ship)?s?|visa|series [a-e]|seed|yc [swf]\d+|https?://)\b", re.I)
_HN_ROLE_RE = re.compile(
    r"\b(engineer|developer|designer|scientist|analyst|manager|lead|head|director|architect|researcher|"
    r"devops|sre|marketing|sales|recruiter|writer|product|founding|staff|roles?|positions?|cto|vp)\b",
    re.I,
)


def parse_hn_first_line(text: str) -> dict[str, str]:
    """Best-effort parse of 'Company | Role | Location | REMOTE/ONSITE | salary'."""
    first = re.split(r"<p>|\n", str(text or ""), maxsplit=1)[0]
    first = _clean_text(first)
    parts = [p.strip() for p in re.split(r"\s+\|\s+|\s*\|\s*", first) if p.strip()]
    result = {"company": "", "role": "", "location": "", "salary": "", "first_line": first}
    if not parts:
        return result
    result["company"] = re.sub(r"\s*\([^)]*\)\s*$", "", parts[0]).strip()
    locs, roles = [], []
    from matcher import UK_CITIES  # lazy: matcher imports this module

    cities = [c.lower() for c in UK_CITIES] + ["new york", "san francisco", "nyc", "sf", "berlin", "paris",
                                               "amsterdam", "toronto", "us", "usa", "eu", "europe", "canada"]
    for part in parts[1:]:
        low = part.lower()
        if not result["salary"] and _HN_SALARY_RE.search(part) and not _HN_ROLE_RE.search(part):
            result["salary"] = part
        elif _HN_LOC_RE.search(part) or any(re.search(rf"\b{re.escape(c)}\b", low) for c in cities) or "," in part and not _HN_ROLE_RE.search(part):
            locs.append(part)
        elif _HN_ROLE_RE.search(part) and not _HN_JUNK_RE.fullmatch(part):
            roles.append(part)
    result["role"] = ", ".join(roles[:2])
    result["location"] = " · ".join(locs[:2])
    return result


def parse_hn_comments(item: Any) -> list[dict[str, str]]:
    out = []
    for child in (item or {}).get("children") or []:
        if not isinstance(child, dict) or not child.get("text"):
            continue
        p = parse_hn_first_line(child["text"])
        if not p["company"] or len(p["company"]) > 60:
            continue
        cid = child.get("id")
        title = p["role"] or "Multiple roles"
        if len(title) > 80:
            title = title[:80].rsplit(",", 1)[0].rstrip(" ,") if "," in title[:80] else title[:77].rstrip() + "..."
            if title.count("(") > title.count(")"):
                title = title.rsplit("(", 1)[0].strip()
        out.append(_job(
            id=f"hn-{cid}", title=title, company=p["company"], location=p["location"],
            salary=p["salary"][:40], url=f"https://news.ycombinator.com/item?id={cid}",
            description=_desc(child["text"]), created=child.get("created_at"), source="Hacker News",
            match_text=p["first_line"],
        ))
    return out


def parse_remotive(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict):
            continue
        region = str(raw.get("candidate_required_location") or "Worldwide")
        out.append(_job(
            id=f"rm-{raw.get('id')}", title=raw.get("title"), company=raw.get("company_name"),
            location=f"Remote ({region})", salary=str(raw.get("salary") or "")[:40], url=raw.get("url"),
            description=_desc(raw.get("description")), created=raw.get("publication_date"), source="Remotive",
        ))
    return out


def parse_arbeitnow(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("data") or []:
        if not isinstance(raw, dict):
            continue
        location = str(raw.get("location") or "")
        if raw.get("remote") is True and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        created = raw.get("created_at")
        out.append(_job(
            id=f"an-{raw.get('slug')}", title=raw.get("title"), company=raw.get("company_name"), location=location,
            url=raw.get("url"), description=_desc(raw.get("description")),
            created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)) if isinstance(created, (int, float)) else "",
            source="Arbeitnow",
        ))
    return out


def parse_muse(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("results") or []:
        if not isinstance(raw, dict):
            continue
        locs = [loc.get("name") for loc in raw.get("locations") or [] if isinstance(loc, dict) and loc.get("name")]
        out.append(_job(
            id=f"mu-{raw.get('id')}", title=raw.get("name"), company=(raw.get("company") or {}).get("name"),
            location=", ".join(locs[:3]), url=(raw.get("refs") or {}).get("landing_page"),
            description=_desc(raw.get("contents")), created=raw.get("publication_date"), source="The Muse",
        ))
    return out


def _epoch_iso(value: Any) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(value)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _remote_loc(region: Any) -> str:
    if isinstance(region, list):
        region = ", ".join(str(r) for r in region[:4] if r)
    return f"Remote ({str(region or '').strip() or 'Worldwide'})"


def parse_smartrecruiters(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("content") or []:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        loc = raw.get("location") or {}
        location = str(loc.get("fullLocation") or ", ".join(
            str(loc.get(k)) for k in ("city", "region", "country") if loc.get(k)))
        location = ", ".join(part.strip() for part in location.split(",") if part.strip())
        if loc.get("remote") and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        func = (raw.get("function") or {}).get("label") or ""
        dept = func if func and func != "Other" else (raw.get("industry") or {}).get("label") or ""
        kind = (raw.get("typeOfEmployment") or {}).get("label") or ""
        out.append(_job(
            id=f"sr-{slug}-{raw.get('id')}", title=raw.get("name"), company=company, location=location,
            url=f"https://jobs.smartrecruiters.com/{urllib.parse.quote(slug)}/{urllib.parse.quote(str(raw.get('id')))}",
            description=_desc(" · ".join(x for x in (kind, dept) if x and x != "Other")),
            created=raw.get("releasedDate"), source=f"SmartRecruiters · {company}",
        ))
    return out


def parse_workable(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict) or not raw.get("title"):
            continue
        location = ", ".join(str(raw.get(k)) for k in ("city", "country") if raw.get(k))
        if raw.get("telecommuting") and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        out.append(_job(
            id=f"wk-{slug}-{raw.get('shortcode') or raw.get('url')}", title=raw.get("title"), company=company,
            location=location, url=raw.get("url") or raw.get("shortlink"),
            description=_desc(" · ".join(str(raw.get(k)) for k in ("employment_type", "department") if raw.get(k))),
            created=raw.get("published_on") or raw.get("created_at"), source=f"Workable · {company}",
        ))
    return out


def parse_recruitee(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("offers") or []:
        if not isinstance(raw, dict) or raw.get("status", "published") != "published":
            continue
        location = str(raw.get("location") or ", ".join(str(raw.get(k)) for k in ("city", "country") if raw.get(k)))
        if raw.get("remote") is True and "remote" not in location.lower():
            location = f"{location} (Remote)".strip()
        sal = raw.get("salary") if isinstance(raw.get("salary"), dict) else {}
        out.append(_job(
            id=f"rc-{slug}-{raw.get('id')}", title=raw.get("title"), company=raw.get("company_name") or company,
            location=location, salary=salary_range(sal.get("min"), sal.get("max"), sal.get("currency") or "", sal.get("period") or ""),
            url=raw.get("careers_url"), description=_desc(raw.get("description")),
            created=str(raw.get("published_at") or raw.get("created_at") or "").replace(" UTC", ""),
            source=f"Recruitee · {company}",
        ))
    return out


def parse_himalayas(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict) or not raw.get("title"):
            continue
        out.append(_job(
            id=f"hi-{raw.get('guid') or raw.get('applicationLink')}", title=raw.get("title"), company=raw.get("companyName"),
            location=_remote_loc(raw.get("locationRestrictions")),
            salary=salary_range(raw.get("minSalary"), raw.get("maxSalary"), raw.get("currency") or "",
                                "" if str(raw.get("salaryPeriod") or "").lower() in ("annual", "annually", "yearly") else raw.get("salaryPeriod") or ""),
            url=raw.get("applicationLink") or raw.get("guid"), description=_desc(raw.get("excerpt") or raw.get("description")),
            created=_epoch_iso(raw.get("pubDate")), source="Himalayas",
        ))
    return out


def parse_jobicy(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict) or not raw.get("jobTitle"):
            continue
        out.append(_job(
            id=f"jc-{raw.get('id')}", title=raw.get("jobTitle"), company=raw.get("companyName"),
            location=_remote_loc(raw.get("jobGeo")),
            salary=salary_range(raw.get("annualSalaryMin") or raw.get("salaryMin"), raw.get("annualSalaryMax") or raw.get("salaryMax"),
                                raw.get("salaryCurrency") or ""),
            url=raw.get("url"), description=_desc(raw.get("jobExcerpt") or raw.get("jobDescription")),
            created=raw.get("pubDate"), source="Jobicy",
        ))
    return out


def parse_remoteok(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or raw.get("legal") or not raw.get("id") or not raw.get("position"):
            continue
        out.append(_job(
            id=f"ro-{raw.get('id')}", title=raw.get("position"), company=raw.get("company"),
            location=_remote_loc(raw.get("location")),
            salary=salary_range(raw.get("salary_min"), raw.get("salary_max"), "USD"),
            # Remote OK terms: link back to the Remote OK job page and credit Remote OK as the source.
            url=raw.get("url") or f"https://remoteok.com/remote-jobs/{raw.get('id')}",
            description=_desc(raw.get("description")), created=raw.get("date"), source="via Remote OK",
        ))
    return out


# ---------------------------------------------------------------------------
# Fetchers
# ---------------------------------------------------------------------------

_ATS = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", parse_greenhouse),
    "lever": ("https://api.lever.co/v0/postings/{slug}?mode=json", parse_lever),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", parse_ashby),
    "smartrecruiters": ("https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100", parse_smartrecruiters),
    "workable": ("https://apply.workable.com/api/v1/widget/accounts/{slug}", parse_workable),
    "recruitee": ("https://{slug}.recruitee.com/api/offers/", parse_recruitee),
}
_ATS_LABEL = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "smartrecruiters": "SmartRecruiters",
              "workable": "Workable", "recruitee": "Recruitee"}
_FAST_ATS = {"smartrecruiters", "workable", "recruitee"}
SR_MAX_PAGES = 2
SR_MAX_PAGES_COUNTRY = 8  # a country-filtered (UK) board: up to 800 jobs (Home Instead, City & County, BaxterStorey have 500+)


def load_companies(path: Path = COMPANIES_PATH) -> list[dict[str, str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [c for c in data if isinstance(c, dict) and c.get("ats") in _ATS and c.get("slug") and c.get("name")]
    except (OSError, ValueError):
        return []


def fetch_board(company: dict[str, str], timeout: float = BOARD_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    template, parser = _ATS[company["ats"]]
    url = template.format(slug=urllib.parse.quote(company["slug"], safe=".-_"))
    if company["ats"] != "smartrecruiters":
        return parser(fetch_json(url, timeout), company["name"], company["slug"])
    if company.get("country"):
        url += "&country=" + urllib.parse.quote(str(company["country"]))
    out: list[dict[str, str]] = []
    for page in range(SR_MAX_PAGES_COUNTRY if company.get("country") else SR_MAX_PAGES):
        data = fetch_json(f"{url}&offset={page * 100}", timeout)
        out.extend(parser(data, company["name"], company["slug"]))
        if (page + 1) * 100 >= int((data or {}).get("totalFound") or 0):
            break
    return out


def fetch_hn(timeout: float = BOARD_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    stories = fetch_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10", timeout)
    for hit in stories.get("hits") or []:
        if str(hit.get("title", "")).lower().startswith("ask hn: who is hiring"):
            return parse_hn_comments(fetch_json(f"https://hn.algolia.com/api/v1/items/{hit['objectID']}", timeout))
    return []


def fetch_remotive(timeout: float = BOARD_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    return parse_remotive(fetch_json("https://remotive.com/api/remote-jobs", timeout))


def fetch_himalayas(timeout: float = FAST_TIMEOUT_SECONDS, pages: int = 3) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    cursor = ""
    for _ in range(pages):  # 20 jobs per page, cursor pagination
        url = "https://himalayas.app/jobs/api?limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        data = fetch_json(url, timeout)
        out.extend(parse_himalayas(data))
        cursor = str((data or {}).get("nextCursor") or "")
        if not cursor:
            break
    return out


def fetch_jobicy(timeout: float = FAST_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    return parse_jobicy(fetch_json("https://jobicy.com/api/v2/remote-jobs?count=50", timeout))


def fetch_remoteok(timeout: float = FAST_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    return parse_remoteok(fetch_json("https://remoteok.com/api", timeout))


def fetch_arbeitnow(timeout: float = BOARD_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for page in (1, 2):
        out.extend(parse_arbeitnow(fetch_json(f"https://www.arbeitnow.com/api/job-board-api?page={page}", timeout)))
    return out


_MUSE_CATEGORIES = [
    (("data", "analyst", "analytics", "scientist"), "Data and Analytics"),
    (("software", "developer", "engineer", "devops", "frontend", "backend"), "Software Engineering"),
    (("design", "designer", "ux", "ui"), "Design and UX"),
    (("nurse", "nursing", "health", "care", "medical", "pharmac"), "Healthcare"),
    (("marketing", "seo", "content", "social"), "Marketing"),
    (("sales", "account executive", "business development"), "Sales"),
    (("product",), "Product Management"),
    (("account", "finance", "bookkeep"), "Accounting"),
]


def muse_search(role: str, location: str | None, timeout: float = LIVE_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    params: list[tuple[str, str]] = [("page", "0")]
    low = (role or "").lower()
    for words, category in _MUSE_CATEGORIES:
        if any(w in low for w in words):
            params.append(("category", category))
            break
    loc = (location or "").strip()
    if loc and "remote" in loc.lower():
        params.append(("location", "Flexible / Remote"))
    elif loc:
        from matcher import UK_CITIES

        is_uk = any(loc.lower() == c.lower() for c in UK_CITIES)
        params.append(("location", f"{loc}, United Kingdom" if is_uk else loc))
    url = "https://www.themuse.com/api/public/jobs?" + urllib.parse.urlencode(params)
    return parse_muse(fetch_json(url, timeout))


class SkipSource(Exception):
    """A live source that doesn't apply to this search (e.g. NHS Jobs for a developer role): no call made,
    not counted as a source that answered, nothing logged."""


def nhs_search(role: str, location: str | None, timeout: float = LIVE_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    import sources_uk  # lazy: sources_uk imports this module

    if not sources_uk.is_health_role(role) or not (location or "").strip():
        raise SkipSource("NHS Jobs")
    return sources_uk.nhs_live_search(role, location, timeout)


# Live (query-time) sources other than Adzuna: name -> fn(role, location, timeout).
LIVE_SOURCES: dict[str, Callable[..., list[dict[str, str]]]] = {"The Muse": muse_search, "NHS Jobs": nhs_search}


# ---------------------------------------------------------------------------
# Background index
# ---------------------------------------------------------------------------

def _index_tasks() -> list[tuple[str, str, Callable[[], list[dict[str, str]]], float]]:
    """(feed key, label, fn, min refresh interval)."""
    tasks = [
        (f"{c['ats']}:{c['slug']}", f"{_ATS_LABEL[c['ats']]} · {c['name']}",
         (lambda c=c: fetch_board(c, FAST_TIMEOUT_SECONDS if c["ats"] in _FAST_ATS else BOARD_TIMEOUT_SECONDS)),
         REFRESH_SECONDS)
        for c in load_companies()
    ]
    tasks.append(("hn", "Hacker News", fetch_hn, REFRESH_SECONDS))
    tasks.append(("himalayas", "Himalayas", fetch_himalayas, REFRESH_SECONDS))
    tasks.append(("jobicy", "Jobicy", fetch_jobicy, REFRESH_SECONDS))
    tasks.append(("remoteok", "Remote OK", fetch_remoteok, REFRESH_SECONDS))
    tasks.append(("arbeitnow", "Arbeitnow", fetch_arbeitnow, REFRESH_SECONDS))
    tasks.append(("remotive", "Remotive", fetch_remotive, SLOW_FEED_REFRESH_SECONDS))
    try:
        import sources_uk  # lazy: sources_uk imports this module

        tasks.extend(sources_uk.index_tasks())
    except Exception as exc:  # noqa: BLE001 - the UK feeds must never break the rest of the index
        LOGGER.warning("uk sources unavailable: %s", type(exc).__name__)
    try:
        import sources_us  # lazy: sources_us imports this module

        tasks.extend(sources_us.index_tasks())
    except Exception as exc:  # noqa: BLE001 - the US feeds must never break the rest of the index
        LOGGER.warning("us sources unavailable: %s", type(exc).__name__)
    try:
        import sources_remote  # lazy: sources_remote imports this module

        tasks.extend(sources_remote.index_tasks())
    except Exception as exc:  # noqa: BLE001 - the extra remote feeds must never break the rest of the index
        LOGGER.warning("remote sources unavailable: %s", type(exc).__name__)
    try:
        import sources_more  # lazy: Workable XML, more ATS boards, JSON-LD careers sites

        tasks.extend(sources_more.index_tasks())
    except Exception as exc:  # noqa: BLE001 - the extra feeds must never break the rest of the index
        LOGGER.warning("more sources unavailable: %s", type(exc).__name__)
    return tasks


def source_name(label: str) -> str:
    """The site a job came from, for 'via {source}' on cards: 'via Remote OK' -> 'Remote OK', 'Greenhouse · Monzo' ->
    'Greenhouse', 'City of Seattle (governmentjobs.com)' -> 'governmentjobs.com', 'NHS Jobs' -> 'NHS Jobs'."""
    label = re.sub(r"^via\s+", "", str(label or "").strip())
    paren = re.search(r"\(([^)]*\.[a-z]{2,}[^)]*)\)$", label)
    return paren.group(1) if paren else label.split(" · ", 1)[0].strip()


def add_source_fields(jobs: list[dict[str, str]]) -> list[dict[str, str]]:
    """Every job keeps `source_name` and `source_url` (its page on that site), so a card can say 'via {source}'
    (Remotive, Remote OK, Jobicy, Himalayas and WWR require it)."""
    for j in jobs:
        if isinstance(j, dict) and "source_name" not in j:
            j["source_name"] = source_name(j.get("source", ""))
            j["source_url"] = str(j.get("url") or "")
    return jobs


_UK_FEEDS = ("nhs", "teaching", "uni", "smartrecruiters-uk", "pinpoint", "teamtailor")
_US_FEEDS = ("nyc-jobs", "neogov", "greenhouse-us", "lever-us", "ashby-us", "smartrecruiters-us", "workday-us")


@functools.lru_cache(maxsize=1)
def _company_countries() -> dict:
    try:
        return {f"{c['ats']}:{c['slug']}": str(c["country"]).upper() for c in load_companies() if c.get("country")}
    except Exception:  # noqa: BLE001
        return {}


def feed_country(key: str) -> str | None:
    """The country (ISO2) a feed's jobs are in when the feed itself says so: UK-only boards, the -uk/-us pulls,
    companies.json 'country'. geo reads 'Newcastle' on a UK board as Newcastle upon Tyne, not Australia's."""
    kind = str(key or "").split(":", 1)[0]
    if kind in _UK_FEEDS:
        return "GB"
    if kind in _US_FEEDS:
        return "US"
    return _company_countries().get(":".join(str(key or "").split(":")[:2]))


def add_geo(key: str, jobs: list) -> None:
    """Read every job's location once at ingest (geo.normalize is memoised per string and hint, so searches and
    distances reuse it). The job keeps only its feed's country (`geo_hint`): job dicts are saved as JSON."""
    import geo

    hint = feed_country(key)
    seen: dict = {}  # country -> jobs of this feed placed there (feeds with no country of their own)
    import places

    for j in jobs:
        if isinstance(j, dict):
            if j.get("location"):  # a carer's '(Remote)' is a feed mistake: on-site at the place listed
                j["location"] = places.on_site_location(j.get("title"), j["location"])
            if hint:
                j["geo_hint"] = hint
            g = geo.normalize(str(j.get("location") or ""), j.get("geo_hint"))
            if not hint:
                for c in {loc["country"] for loc in g["locs"] if loc.get("country") and not loc.get("remote")}:
                    seen[c] = seen.get(c, 0) + 1
    main = [c for c, n in sorted(seen.items(), key=lambda kv: -kv[1]) if n >= 3][:4]
    if hint or not main:
        return
    # a town name that is also a town elsewhere is read in a country the company hires in: Doctolib's 'Orléans' is
    # France's, not the Ottawa suburb, when its other jobs are in France and Germany and none are in Canada
    for j in jobs:
        if not isinstance(j, dict) or j.get("geo_hint"):
            continue
        loc = str(j.get("location") or "")
        cs = {x["country"] for x in geo.normalize(loc)["locs"] if x.get("country") and not x.get("remote")}
        if not cs or any(seen.get(c, 0) > 1 for c in cs):
            continue
        pops = [(x.get("country"), x.get("pop") or 0) for x in geo.parse_place(loc).get("candidates") or []]
        top = max((n for _, n in pops), default=0)
        for c in main:
            # only between towns of a similar size: Asana's 'Paris' stays Paris, France (never Paris, Texas)
            if not top or max((n for cc, n in pops if cc == c), default=0) < top / 2:
                continue
            got = [x for x in geo.normalize(loc, c)["locs"] if not x.get("remote")]
            if got and all(x.get("country") == c for x in got):
                j["geo_hint"] = c
                break


def _store(key: str, label: str, jobs: list[dict[str, str]]) -> None:
    add_source_fields(jobs)
    add_geo(key, jobs)
    with _LOCK:
        _FEEDS[key] = {"label": label, "jobs": jobs, "fetched": time.time()}


def refresh_index(wait_seconds: float | None = None) -> int:
    """Fetch all due feeds concurrently. Waits up to wait_seconds (None = until done); stragglers still
    land in the index when they finish. Returns the number of feeds that succeeded within the wait."""
    now = time.time()
    with _LOCK:
        fetched = {k: v["fetched"] for k, v in _FEEDS.items()}
    ok = 0
    started = time.time()
    futures = {}
    for key, label, fn, interval in _index_tasks():
        if now - fetched.get(key, 0) < interval - 60:
            continue

        def _run(key=key, label=label, fn=fn) -> bool:
            try:
                _store(key, label, fn())
                return True
            except Exception as exc:  # noqa: BLE001 - one bad feed must never break the index
                LOGGER.warning("index feed failed: %s %s", label, type(exc).__name__)
                return False

        futures[_BOARD_EXECUTOR.submit(_run)] = key
    try:
        for fut in concurrent.futures.as_completed(futures, timeout=wait_seconds):
            ok += 1 if fut.result() else 0
    except concurrent.futures.TimeoutError:
        # Save again once the stragglers land (daemon: dies with a --local-test process, that's fine).
        threading.Thread(target=lambda: (concurrent.futures.wait(futures), save_snapshot()), daemon=True).start()
    save_snapshot()
    if futures:
        log_source_counts(time.time() - started, ok, len(futures))
    return ok


def source_counts() -> dict[str, int]:
    """Jobs in the index per source type (feed key prefix, e.g. greenhouse, smartrecruiters, remoteok)."""
    counts: dict[str, int] = {}
    with _LOCK:
        for key, feed in _FEEDS.items():
            kind = key.split(":", 1)[0]
            counts[kind] = counts.get(kind, 0) + len(feed.get("jobs") or [])
    return counts


def log_source_counts(elapsed: float, ok: int, due: int) -> None:
    counts = source_counts()
    LOGGER.info("index refresh: %d/%d feeds ok in %.1fs, %d jobs | %s", ok, due, elapsed, sum(counts.values()),
                ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


SNAPSHOT_KEEP_SECONDS = 3 * 24 * 3600  # a feed from another process is kept in the snapshot for up to 3 days


_SNAPSHOT_HEAD = '"feeds": {'


def _snapshot_feeds(path: Path, line_format_only: bool = False):
    """(key, read_feed) pairs from a snapshot. save_snapshot writes one feed per line, so only one feed is ever parsed
    at a time (a 60 MB json.loads peaked at ~540 MB on a 1 GB server, rc1 review). Older one-line snapshots are parsed
    whole, unless line_format_only."""
    with path.open(encoding="utf-8") as fh:
        head = fh.readline(200)
        if not head.rstrip("\n").endswith(_SNAPSHOT_HEAD):
            if line_format_only:
                return
            fh.seek(0)
            for key, feed in (json.load(fh).get("feeds") or {}).items():
                yield key, (lambda feed=feed: feed)
            return
        decoder = json.JSONDecoder()
        for line in fh:
            line = line.rstrip().rstrip(",")
            if line.startswith('"'):
                key, end = decoder.raw_decode(line)
                yield key, (lambda rest=line[end:].lstrip()[1:]: json.loads(rest))


def save_snapshot(path: Path = INDEX_CACHE_PATH) -> None:
    """Write the index one feed per line (no whole-index JSON string in memory, and the old file is never parsed
    whole: feeds another process wrote are copied over one at a time)."""
    try:
        with _LOCK:
            feeds = dict(_FEEDS)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        now = time.time()
        with tmp.open("w", encoding="utf-8") as out:
            out.write('{"saved": %s, %s\n' % (json.dumps(now), _SNAPSHOT_HEAD))
            sep = ""
            for key, feed in feeds.items():
                out.write(sep + json.dumps(key) + ": " + json.dumps(feed))
                sep = ",\n"
            try:  # keep feeds another process wrote that this one doesn't know (an older copy must never drop UK feeds)
                for key, read_feed in _snapshot_feeds(path, line_format_only=True):
                    if key in feeds:
                        continue
                    feed = read_feed()
                    if isinstance(feed, dict) and isinstance(feed.get("jobs"), list) \
                            and now - float(feed.get("fetched") or 0) < SNAPSHOT_KEEP_SECONDS:
                        out.write(sep + json.dumps(key) + ": " + json.dumps(feed))
                        sep = ",\n"
            except (OSError, ValueError, AttributeError, TypeError):
                pass
            out.write("\n}}\n")
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("index snapshot save failed: %s", type(exc).__name__)


def load_snapshot(path: Path = INDEX_CACHE_PATH) -> int:
    try:
        import sources_more  # lazy: grey feeds are not loaded while JOB_ELF_UNPUBLISHED_SOURCES is off

        skip = sources_more.skip_feed
    except Exception:  # noqa: BLE001
        skip = lambda key: False  # noqa: E731
    seen = 0
    try:
        for key, read_feed in _snapshot_feeds(path):
            seen += 1
            with _LOCK:
                if key in _FEEDS or skip(key):
                    continue
            feed = read_feed()
            if isinstance(feed, dict) and isinstance(feed.get("jobs"), list):
                add_source_fields(feed["jobs"])
                add_geo(key, feed["jobs"])
                with _LOCK:
                    _FEEDS.setdefault(key, feed)
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return seen


def _refresh_loop() -> None:
    while True:
        try:
            refresh_index()
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("index refresh failed: %s", type(exc).__name__)
        time.sleep(REFRESH_SECONDS)


def start_background_index() -> None:
    """Enable extra sources, load the snapshot, refresh now and every 30 min in a daemon thread."""
    _STATE["enabled"] = True
    if _STATE["started"]:
        return
    _STATE["started"] = True
    load_snapshot()
    threading.Thread(target=_refresh_loop, name="job-elf-index", daemon=True).start()


def warm_up(cap_seconds: float = 8.0) -> None:
    """For --local-test: enable sources, load the snapshot, refresh synchronously (capped) if stale."""
    _STATE["enabled"] = True
    load_snapshot()
    refresh_index(wait_seconds=cap_seconds)  # only feeds older than their refresh interval are fetched


def enabled() -> bool:
    return _STATE["enabled"]


def network_enabled() -> bool:
    """Query-time network calls outside a job search (NHS Jobs for a town, live events) are allowed: the real
    switch, not the enabled() function tests patch to fake an index (so offline tests never go online)."""
    return bool(_STATE["enabled"])


def set_enabled(value: bool) -> None:
    _STATE["enabled"] = bool(value)


def clear_index() -> None:
    with _LOCK:
        _FEEDS.clear()


def index_stats() -> tuple[int, int]:
    """(jobs in index, feeds with at least one job)."""
    with _LOCK:
        feeds = [f for f in _FEEDS.values() if f.get("jobs")]
        return sum(len(f["jobs"]) for f in feeds), len(feeds)


# ---------------------------------------------------------------------------
# Query-time filtering + merge
# ---------------------------------------------------------------------------

_STOP = {"and", "the", "for", "of", "in", "a", "an", "to", "with", "jobs", "job", "role", "roles"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9+#]+", (text or "").lower()) if t not in _STOP]


# Short forms and word families that should count as the same title word.
_WORD_FAMILIES = [
    {"admin", "administrator", "administrative", "administration"},
    {"physio", "physiotherapist", "physiotherapy"},
    {"accountant", "accounting", "accountancy"},
    {"nurse", "nursing"},
    {"dev", "developer"},
    {"exec", "executive"},
    {"mgr", "manager"},
    {"carer", "caring"},
    {"finance", "financial"},
]
_FAMILY_OF = {w: i for i, fam in enumerate(_WORD_FAMILIES) for w in fam}
# -er words whose bare stem is a different thing: 'officer' is not 'office', 'marketer' is not 'market'.
_EXACT_BASES = {"market", "account", "engine", "office", "corn", "count", "labour", "labor"}
# Verbs ads use for anything ('Join our team', 'Joining bonus'): their -er job ('joiner') never matches them
_VERB_ONLY_BASES = {"join"}


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("es") and w[:-2].endswith(("ss", "x", "ch", "sh")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _stems(base: str) -> set:
    return {base, base + "e"} | ({base[:-1]} if base[-1] == base[-2] else set())


@functools.lru_cache(maxsize=65536)
def _word_forms(w: str) -> frozenset:
    """Forms a title word can match on. Plurals; -er and -ing share a stem (teacher ~ teaching, planner ~
    planning); an -er word matches its bare verb (designer ~ design); -ing matches the -er noun it names
    (engineering ~ engineer). A bare word never matches an -ing word ('market' is not 'marketing', 'shop'
    is not 'shopping') and there are no loose prefixes ('team' is not 'teacher', 'development' is not
    'developer', 'softwaretester' is not 'software')."""
    w = _singular(w)
    forms = {w}
    if w in _FAMILY_OF:
        forms.add(f"#fam{_FAMILY_OF[w]}")
    if w.endswith("er") and not w.endswith("eer") and len(w) >= 6:
        stems = set() if w[:-2] in _VERB_ONLY_BASES else _stems(w[:-2])
        forms |= {"#" + c for c in stems} | {c for c in stems if c not in _EXACT_BASES}
    elif w.endswith("ing") and len(w) >= 7:
        base = w[:-3]
        forms |= set() if base in _VERB_ONLY_BASES else {"#" + c for c in _stems(base)}
        if base.endswith("er"):
            forms.add(base)
    return frozenset(forms)


@functools.lru_cache(maxsize=262144)
def word_match(a: str, b: str) -> bool:
    """Do two lowercase title words mean the same thing (plural, -er/-ing, short form)?"""
    if a == b:
        return True
    return not _word_forms(a).isdisjoint(_word_forms(b))


def _tok_match(a: str, b: str) -> bool:
    return word_match(a, b)


# Phrases that name the same job: 'UX researcher' = 'User researcher', 'UI designer' = 'User interface designer'.
# UK frontline titles differ by employer: supermarkets say 'Customer Assistant' for a retail/shop assistant,
# Amazon says 'Warehouse Associate', care homes say 'Care Worker' or 'Carer' for a care assistant.
_ROLE_SYNONYMS = [
    ("user researcher", "ux researcher"), ("user research", "ux research"),
    ("user experience", "ux"), ("user interface", "ui"), ("business intelligence", "bi"),
    ("retail assistant", "customer assistant"), ("retail assistant", "sales assistant"),
    ("retail assistant", "shop assistant"), ("retail assistant", "store assistant"),
    ("retail assistant", "sales associate"), ("retail assistant", "customer advisor"),
    ("retail assistant", "retail colleague"), ("retail assistant", "store colleague"),
    # US shop-floor titles: 'Store Associate', 'Retail Sales Floor Support', 'Stylist (Retail)'
    ("retail assistant", "retail associate"), ("retail assistant", "store associate"),
    ("retail assistant", "sales floor"), ("retail assistant", "retail stylist"),
    ("retail assistant", "retail sales advisor"), ("retail assistant", "retail advisor"),
    ("warehouse operative", "warehouse associate"), ("warehouse operative", "warehouse worker"),
    ("warehouse operative", "warehouse assistant"), ("warehouse operative", "warehouse colleague"),
    ("warehouse operative", "warehouse team member"),
    ("care assistant", "care worker"), ("care assistant", "carer"), ("care assistant", "healthcare assistant"),
    ("care assistant", "care support worker"), ("security officer", "security guard"),
    ("hca", "healthcare assistant"), ("rgn", "registered nurse"), ("ta", "teaching assistant"),
    ("chef", "cook"),
    # warehouse, security, nursing and school wording people actually type
    ("picker packer", "warehouse operative"), ("order picker", "warehouse operative"),
    ("door supervisor", "security officer"), ("newly qualified nurse", "staff nurse"),
    ("primary school teacher", "primary teacher"), ("secondary school teacher", "secondary teacher"),
    ("kitchen porter", "kitchen assistant"),
]
# A title splits into parts that each name one thing: 'Executive Assistant, Marketing',
# 'Software Engineer II – Platform Observability & Analytics', 'Company | Role | Location'.
_SEGMENT_RE = re.compile(r"[,;|()\[\]:–—]|\s-\s|\s-(?=\S)|(?<=\S)-\s")


def role_variants(role: str) -> list[str]:
    """The role plus same-meaning spellings ('UX researcher' -> 'user researcher')."""
    return list(_role_variants(role))


@functools.lru_cache(maxsize=4096)
def _role_variants(role: str) -> tuple:
    base = " ".join(_tokens(role))
    out = [base]
    for _ in range(3):  # a few passes so chains work both ways ('carer' -> 'care assistant' -> 'care worker')
        size = len(out)
        for a, b in _ROLE_SYNONYMS:
            for src, dst in ((a, b), (b, a)):
                for v in list(out):
                    new = re.sub(rf"(?<![a-z0-9]){re.escape(src)}(?![a-z0-9])", dst, v)
                    if new != v and new not in out:
                        out.append(new)
        if len(out) == size:
            break
    return tuple(v for v in out if v)


def _segment_hits(want: list[str], title: str) -> list[list[bool]]:
    """For each part of the title: which role words it has."""
    return [[any(_tok_match(w, h) for h in _tokens(seg)) for w in want]
            for seg in _SEGMENT_RE.split((title or "").lower()) if seg.strip()]


def role_fit(role: str, title: str) -> float:
    """0-1: how much of the role names this title. The words must sit in ONE part of the title, and the head
    noun (last role word) must be there too: 'Product designer' is not 'Accounting Product Specialist;
    designers', 'Marketing assistant' is not 'Executive Assistant, Marketing'."""
    best = 0.0
    for variant in role_variants(role):
        want = variant.split()
        for hits in _segment_hits(want, title):
            frac = sum(hits) / len(want)
            if len(want) > 1 and not hits[-1]:
                frac = min(frac, 0.5)
            best = max(best, frac)
    return best


@functools.lru_cache(maxsize=131072)
def _title_forms(title: str) -> frozenset:
    """Every form any word of this title can match on (see _word_forms): w matches the title's words iff
    _word_forms(w) meets this set. Cached, so a search over the whole index stays fast with many synonyms."""
    forms: set = set()
    for h in _tokens(title):
        forms |= _word_forms(h)
    return frozenset(forms)


def role_matches(role: str, title: str) -> bool:
    have = _title_forms(title or "")
    for i, variant in enumerate(_role_variants(role)):
        want = variant.split()
        slack = 1 if len(want) >= 3 and i == 0 else 0  # 3+ word roles may miss one word (never via a synonym)
        if sum(1 for w in want if not _word_forms(w).isdisjoint(have)) < len(want) - slack:
            continue  # quick bag-of-words check first
        for hits in _segment_hits(want, title):
            n = sum(hits)
            if n >= len(want) - slack and hits[-1]:
                return True
    return False


def _has_word(hay: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", hay) is not None


def _is_uk(loc: str) -> bool:
    import places

    return places.in_country(loc or "", "united kingdom")


def location_filter(jobs: list[dict[str, str]], location: str | None, min_hits: int = 3) -> list[dict[str, str]]:
    """Prefer the city; top up with UK (for UK cities) and remote-friendly roles. Worldwide cities work too."""
    from matcher import UK_CITIES

    def remote(j: dict[str, str]) -> bool:
        return "remote" in j.get("location", "").lower()

    loc = (location or "").strip().lower()
    if not loc:
        return list(jobs)  # no location given: anywhere + remote, no UK bias
    import places

    home = places.country_of(loc)

    def remote_ok(j: dict[str, str]) -> bool:
        # a remote top-up must be open to the searcher's country ('Remote (North America)' is not, for Cardiff)
        if home:
            return places.remote_open_to(j.get("location", ""), home, j.get("geo_hint"))
        low = j.get("location", "").lower()
        return remote(j) and (any(_has_word(low, w) for w in REMOTE_OK_WORDS) or not re.search(r"\b(us|usa|united states|canada|americas|latam|apac|asia|australia|india|japan)\b", low))

    if "remote" in loc:  # "Remote UK" / "Remote Germany" / "Remote": only remote jobs open to that country
        country = places.remote_country(loc)
        return [j for j in jobs if places.remote_open_to(j.get("location", ""), country, j.get("geo_hint"))]

    if places.is_country(loc):
        city = [j for j in jobs if places.in_country(j.get("location", ""), loc, j.get("geo_hint"))]
    else:
        city = [j for j in jobs if places.in_place(j.get("location", ""), loc, hint=j.get("geo_hint"))
                or places.uk_board_city(j, loc)]
    if len(city) >= min_hits:
        return city
    uk_city = any(loc == c.lower() for c in UK_CITIES)
    extra = [j for j in jobs if j not in city and ((uk_city and _is_uk(j.get("location", ""))) or remote_ok(j))]
    if extra and places.has_coords(location):
        # the top-up goes nearest first (newest first within the same distance band), so 100 newer jobs in London
        # never push a Barnsley job out of a Sheffield search before the hit limit
        def band(j: dict) -> int:
            miles = places.miles_between(j.get("location", ""), location, j.get("geo_hint"))
            return int(miles // 25) if miles is not None else 9999

        extra.sort(key=band)
    return city + extra


_PHASE_RE = re.compile(r"\b(primary|infants?|junior school|first school|nursery|secondary|high school|sixth form|"
                       r"special school)\b", re.I)
_PHASE_WORD = {"infant": "primary", "infants": "primary", "junior school": "primary", "first school": "primary",
               "high school": "secondary", "sixth form": "secondary", "special school": "special"}


@functools.lru_cache(maxsize=65536)
def _school_company(company: str) -> bool:
    """Cached: this runs for every job on every index scan, and company names repeat."""
    return bool(re.search(r"\b(school|academy|college)\b", company, re.I))


def school_phase(job: dict[str, Any]) -> str:
    """'primary' / 'secondary' / 'nursery' / 'special' for a school job whose title leaves the phase out ('Class Teacher'
    at 'Blenheim Primary School'), read from the school's name and then the ad's opening words; '' when unknown."""
    if "teaching" not in str(job.get("source") or "").lower() and not _school_company(str(job.get("company") or "")):
        return ""
    for hay in (str(job.get("company") or ""), str(job.get("description") or "")[:300]):
        m = _PHASE_RE.search(hay)
        if m:
            word = m.group(1).lower()
            return _PHASE_WORD.get(word, word)
    if re.search(r"\b(ks1|ks2|key stage [12]|eyfs|reception class|year [1-6])\b",
                 str(job.get("description") or "")[:600], re.I):
        return "primary"
    return ""


def match_title(job: dict[str, Any]) -> str:
    """The text a role is matched against: the title (or a forum post's first line), with a school's phase in front
    when the title leaves it out, so 'Primary teacher' finds 'Class Teacher' at a primary school."""
    base = str(job.get("match_text") or job.get("title") or "")
    # 'Seasonal Stylist (Retail) (Part-time)': the field in brackets belongs to the job name ('Retail ... Stylist')
    if "(" in base and re.search(r"\((?:retail|store)\)", base, re.I):  # cheap check first: this runs per job per scan
        base = re.sub(r"^([^()]*?)\s*\((retail|store)\)", r"\2 \1", base, flags=re.I)
    phase = school_phase(job)
    if phase and not re.search(rf"\b{phase}\b", base, re.I):
        return f"{phase.title()} {base}"
    return base


NEAR_FIRST_MILES = 50  # a search near a city (agent.NEAR_MILES): jobs this close come first, before the limit


_SCAN = threading.local()  # per message: role -> the index jobs matching it (see role_scan_cache)


@contextlib.contextmanager
def role_scan_cache():
    """While a message is handled, each role's scan of the index is done once and reused for every place and ring
    (the city, the nearby towns, the nation, the country) and by every later search_index call in that message."""
    _SCAN.hits = {}
    try:
        yield
    finally:
        _SCAN.hits = None


def _role_pool(roles: list[str]) -> dict[str, list]:
    """Index jobs per role, newest first, in ONE pass over the index for all the roles not scanned yet."""
    cache = getattr(_SCAN, "hits", None)
    out = {r: cache[r] for r in roles if cache is not None and r in cache}
    todo = [r for r in dict.fromkeys(roles) if r not in out]
    if todo:
        with _LOCK:
            pool = [j for f in _FEEDS.values() for j in f.get("jobs") or []]
        found: dict[str, list] = {r: [] for r in todo}
        seen: dict[str, set] = {r: set() for r in todo}
        for j in pool:
            title = match_title(j)
            for r in todo:
                if not role_matches(r, title):
                    continue
                # the same job can sit in two feeds (a company board and a keyword pull, or one university on two
                # job-site hosts): same id or same apply link is the same job
                url, jid, sn = str(j.get("url") or ""), j.get("id"), seen[r]
                if jid in sn or (url and url in sn):
                    continue
                sn.add(jid or "")
                if url:
                    sn.add(url)
                found[r].append(j)
        for r, hits in found.items():
            hits.sort(key=lambda j: j.get("created", ""), reverse=True)
            out[r] = hits
            if cache is not None:
                cache[r] = hits
    return out


def prefetch_roles(roles: list[str]) -> None:
    """Scan the index once for all these roles (only while a role_scan_cache is open)."""
    if getattr(_SCAN, "hits", None) is not None:
        _role_pool(list(roles))


def search_index(role: str, location: str | None, limit: int = INDEX_HITS_LIMIT,
                 near: str | None = None) -> list[dict[str, str]]:
    hits = list(_role_pool([role])[role])
    # newest first, but the place's own jobs always come before the country/remote top-up, so a local job is never
    # cut off by the limit behind 80 newer jobs elsewhere
    hits = location_filter(hits, location)
    if near and len(hits) > limit:
        # a country search around the user's city: jobs within NEAR_FIRST_MILES come first (newest first within each
        # group), so a Dunfermline job is never cut off by the limit behind 80 newer jobs across England
        import places
        hits.sort(key=lambda j: (places.miles_between(j.get("location", ""), near, j.get("geo_hint")) or 9999)
                  > NEAR_FIRST_MILES)
    return [dict(j) for j in hits[:limit]]


LIVE_FAIL_TTL = 1800  # a live source that errors is paused this long (seconds): never hit a failing site per search
_LIVE_PAUSED: dict[str, float] = {}


def live_search(role: str, location: str | None, timeout: float = LIVE_TIMEOUT_SECONDS) -> tuple[list[dict[str, str]], list[str]]:
    """Run LIVE_SOURCES concurrently. Returns (role-matching jobs, names of sources that answered)."""
    now = time.time()
    futures = {_LIVE_EXECUTOR.submit(fn, role, location, timeout): name for name, fn in LIVE_SOURCES.items()
               if _LIVE_PAUSED.get(name, 0) <= now}
    jobs: list[dict[str, str]] = []
    ok: list[str] = []
    done, not_done = concurrent.futures.wait(futures, timeout=timeout + 0.3)
    for fut in done:
        name = futures[fut]
        try:
            found = fut.result()
            ok.append(name)
            jobs.extend(add_source_fields([j for j in found if role_matches(role, j.get("title", ""))]))
        except SkipSource:
            continue
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("live source failed: %s %s (paused %ds)", name, type(exc).__name__, LIVE_FAIL_TTL)
            _LIVE_PAUSED[name] = now + LIVE_FAIL_TTL
    for fut in not_done:
        fut.cancel()
        name = futures[fut]
        LOGGER.warning("live source failed: %s TimeoutError (paused %ds)", name, LIVE_FAIL_TTL)
        _LIVE_PAUSED[name] = now + LIVE_FAIL_TTL  # a slow site is paused too, never waited on per search
    return location_filter(jobs, location) if jobs else jobs, ok


AGGREGATOR_SOURCES = ("Arbeitnow", "Remotive", "Himalayas", "Jobicy", "via Remote OK", "We Work Remotely",
                      "Working Nomads", "Hacker News", "The Muse", "Adzuna")


def is_aggregator(job: dict[str, str]) -> bool:
    return str(job.get("source") or "").startswith(AGGREGATOR_SOURCES)


def merge_jobs(*lists: list[dict[str, str]]) -> list[dict[str, str]]:
    """Concatenate in priority order, dedupe on (title, company), keep ids unique. When the same job comes from an
    aggregator (Arbeitnow, Remotive...) and from the employer's own board, the employer's posting is kept."""
    flat = [j for lst in lists for j in lst]
    # stable: employer postings go first so dedupe keeps them, then the original order is restored
    order = {id(j): i for i, j in enumerate(flat)}
    merged = sorted(dedupe_jobs(sorted(flat, key=is_aggregator)), key=lambda j: order[id(j)])
    seen: set[str] = set()
    out = []
    for job in merged:
        if job.get("id") in seen:
            continue
        seen.add(job.get("id", ""))
        out.append(job)
    return out


# ---------------------------------------------------------------------------
# "Who to message" link (opened by the user; the agent never calls LinkedIn)
# ---------------------------------------------------------------------------

_MANAGER_TITLES = [
    (("data", "analyst", "analytics", "bi", "machine learning", "ml", "scientist"), "Head of Data"),
    (("design", "designer", "ux", "ui", "creative", "graphic"), "Head of Design"),
    (("software", "engineer", "developer", "devops", "sre", "frontend", "backend", "platform"), "Engineering Manager"),
    (("product manager", "product owner", "product"), "Head of Product"),
    (("marketing", "seo", "content", "brand", "social"), "Head of Marketing"),
    (("sales", "account executive", "business development", "account manager"), "Head of Sales"),
    (("nurse", "nursing", "midwife", "clinical", "care"), "Nurse Manager"),
    (("teacher", "teaching", "tutor", "lecturer"), "Head Teacher"),
    (("finance", "accountant", "accounting", "bookkeeper"), "Finance Director"),
    (("people", "hr", "recruiter", "talent"), "Head of People"),
]


def hiring_title(job_title: str) -> str:
    # The head noun of a job title is usually the last keyword before any "(" or ",": "Product Designer" -> design.
    low = re.split(r"[(,]", (job_title or "").lower(), maxsplit=1)[0]
    best, best_pos = "Recruiter", -1
    for words, title in _MANAGER_TITLES:
        for w in words:
            for m in re.finditer(rf"(?<![a-z]){re.escape(w)}s?(?![a-z])", low):
                if m.start() > best_pos:
                    best, best_pos = title, m.start()
    return best
