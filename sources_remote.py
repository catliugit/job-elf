"""
More remote-job feeds for Job Elf (stdlib only, free, no key, no sign-up). All published feeds/APIs:

  - We Work Remotely category RSS feeds (sales & marketing, product, design, support, finance...). The feeds embed
    whole adverts (a category is up to ~6 MB), so only the first FEED_MAX_BYTES are read: the newest jobs.
  - Working Nomads public JSON (api/exposed_jobs).
  - Jobicy remote-jobs API v2, by region (geo=usa) and by industry (count=100), on top of the 50-job pull in
    sources.fetch_jobicy. Same `jc-<id>` ids, so a job in both pulls is one job in the index.
  - Himalayas search API (q + country), for remote jobs that are open to UK or US workers. Same `hi-<guid>` ids
    as sources.fetch_himalayas.

Registered from sources._index_tasks. Politeness: User-Agent "JobElf/1.0 (job search agent)", timeouts <= 8s,
one request at a time per source, refreshed every 6-12h, and the shared 6h pause after a 429/403. Only fixed
role words are sent (never user or CV data). Logs only source names and error types.
"""

from __future__ import annotations

import datetime
import email.utils
import json
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Callable

import sources
import sources_uk
import sources_us

LOGGER = logging.getLogger("job_elf.sources_remote")

FEED_MAX_BYTES = 2_500_000
WWR_REFRESH_SECONDS = 12 * 3600.0
NOMADS_REFRESH_SECONDS = 6 * 3600.0
JOBICY_REFRESH_SECONDS = 6 * 3600.0
HIMALAYAS_REFRESH_SECONDS = 6 * 3600.0
GAP_SECONDS = 1.0  # pause between calls to the same site inside one task

WWR_CATEGORIES = (  # checked live Dec 2026 (items per feed: 600, 240, 60, 190, 190, 430)
    "remote-sales-and-marketing-jobs", "remote-product-jobs", "remote-design-jobs", "remote-customer-support-jobs",
    "remote-management-and-finance-jobs", "all-other-remote-jobs",
)
JOBICY_PULLS = ("geo=usa", "industry=marketing", "industry=data-science", "industry=design-multimedia",
                "industry=accounting-finance", "industry=hr", "industry=copywriting", "industry=supporting")
HIMALAYAS_QUERIES = ("marketing", "product manager", "data analyst", "designer", "customer success", "sales",
                     "operations", "accountant", "recruiter", "content", "project manager", "software engineer")
HIMALAYAS_COUNTRIES = (("United Kingdom", 2), ("United States", 1))  # (country, pages of 20)

_ITEM_RE = re.compile(rb"<item\b.*?</item>", re.S)
_WWR_REGION = {"anywhere in the world": "Worldwide", "usa only": "USA", "uk only": "UK", "europe only": "Europe",
               "emea only": "EMEA", "canada only": "Canada", "americas only": "Americas"}


def _rfc822(value: Any) -> str:
    try:
        dt = email.utils.parsedate_to_datetime(str(value or "").strip())
    except (TypeError, ValueError, IndexError):
        return ""
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


# ---------------------------------------------------------------------------
# Parsers (pure)
# ---------------------------------------------------------------------------

def parse_wwr_rss(payload: bytes | str) -> list[dict[str, str]]:
    """We Work Remotely RSS. Titles are 'Company: Job title'. The payload may be cut short: whole <item>s only."""
    raw = payload.encode("utf-8") if isinstance(payload, str) else (payload or b"")
    out = []
    for chunk in _ITEM_RE.findall(raw):
        try:
            item = ET.fromstring(re.sub(rb"<media:content[^>]*/>", b"", chunk))
        except ET.ParseError:
            continue

        def get(tag: str) -> str:
            return (item.findtext(tag) or "").strip()

        head, link = get("title"), get("guid") or get("link")
        if not head or not link:
            continue
        company, _, title = head.partition(": ")
        if not title:
            company, title = "", head
        region = get("region")
        where = _WWR_REGION.get(region.lower(), region.replace(" Only", "")) or "Worldwide"
        country = re.sub(r"[^\w\s,&().'-]", "", get("country")).strip()  # '🇺🇸 United States' -> 'United States'
        if country and where in ("Worldwide", "") and len(country) < 40:
            where = country
        kind = get("type")
        body = sources_uk._short(get("description"))
        out.append(sources_uk._job(
            id=f"wwr-{link.rstrip('/').rsplit('/', 1)[-1]}", title=title, company=company,
            location=sources._remote_loc(where), url=link.split("?", 1)[0],
            description=sources_uk._short(" · ".join(x for x in (get("category"), kind, body) if x)),
            created=_rfc822(get("pubDate")), closes=_rfc822(get("expires_at"))[:10], source="We Work Remotely",
        ))
    return out


def parse_working_nomads(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("url"):
            continue
        where = re.sub(r"\s+", " ", str(raw.get("location") or "")).strip(" ,") or "Worldwide"
        if where.lower() == "global":
            where = "Worldwide"
        out.append(sources_uk._job(
            id=f"wn-{str(raw['url']).rstrip('/').rsplit('/', 1)[-1]}", title=raw.get("title"),
            company=raw.get("company_name"), location=sources._remote_loc(where[:120]), url=raw.get("url"),
            description=sources_uk._short(" · ".join(str(raw.get(k)) for k in ("category_name", "description")
                                                     if raw.get(k))),
            created=sources_uk._iso_date(raw.get("pub_date")), source="Working Nomads",
        ))
    return out


def _country_first(data: Any, country: str) -> Any:
    """Himalayas lists every allowed country (often 50+); sources.parse_himalayas shows the first four. For a
    country-filtered pull, put that country first so the job reads 'Remote (United Kingdom, ...)'."""
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return data
    jobs = []
    for raw in data["jobs"]:
        if isinstance(raw, dict) and isinstance(raw.get("locationRestrictions"), list) \
                and country in raw["locationRestrictions"]:
            rest = [c for c in raw["locationRestrictions"] if c != country]
            raw = {**raw, "locationRestrictions": [country] + rest}
        jobs.append(raw)
    return {**data, "jobs": jobs}


# ---------------------------------------------------------------------------
# Fetchers (one source per task, calls one after another)
# ---------------------------------------------------------------------------

def _get_json(key: str, url: str) -> Any:
    return json.loads(sources_us._request(key, url, "application/json").decode("utf-8"))


def _pulls(key: str, urls: list[str], parse: Callable[[Any], list[dict[str, str]]], gap: float | None) -> list[dict[str, str]]:
    """Fetch urls one at a time. A failed call is skipped; a 429/403 (or timeout) ends the run. Raises only if
    nothing at all came back, so the index keeps the last good pull."""
    out: list[dict[str, str]] = []
    errors = in_a_row = 0
    for i, url in enumerate(urls):
        if i:
            time.sleep(GAP_SECONDS if gap is None else gap)
        try:
            out.extend(parse(url))
            in_a_row = 0
        except sources_uk.SourceBlocked:
            errors += 1
            break
        except (OSError, ValueError) as exc:  # URLError and TimeoutError are OSErrors
            errors += 1
            in_a_row += 1
            LOGGER.warning("feed failed: %s %s", key, type(exc).__name__)
            if in_a_row >= 3 or isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                break  # the site is down or slow: leave it alone until the next refresh
    if not out and errors:
        raise sources_uk.SourceBlocked(key)
    return sources_uk._unique(out)


def fetch_wwr(categories: tuple = WWR_CATEGORIES, gap: float | None = None) -> list[dict[str, str]]:
    urls = [f"https://weworkremotely.com/categories/{c}.rss" for c in categories]
    return _pulls("wwr", urls, lambda u: parse_wwr_rss(sources_us._request(
        "wwr", u, "application/rss+xml, application/xml", max_bytes=FEED_MAX_BYTES)), gap)


def fetch_working_nomads() -> list[dict[str, str]]:
    return parse_working_nomads(_get_json("workingnomads", "https://www.workingnomads.com/api/exposed_jobs/"))


def fetch_jobicy_more(pulls: tuple = JOBICY_PULLS, gap: float | None = None) -> list[dict[str, str]]:
    urls = [f"https://jobicy.com/api/v2/remote-jobs?count=100&{p}" for p in pulls]
    return _pulls("jobicy", urls, lambda u: sources.parse_jobicy(_get_json("jobicy", u)), gap)


def fetch_himalayas_search(queries: tuple = HIMALAYAS_QUERIES, countries: tuple = HIMALAYAS_COUNTRIES,
                           gap: float | None = None) -> list[dict[str, str]]:
    urls, country_of = [], {}
    for country, pages in countries:
        for q in queries:
            for page in range(1, pages + 1):
                url = "https://himalayas.app/jobs/api/search?" + urllib.parse.urlencode(
                    {"q": q, "country": country, "page": page})
                urls.append(url)
                country_of[url] = country
    return _pulls("himalayas", urls, lambda u: sources.parse_himalayas(
        _country_first(_get_json("himalayas", u), country_of[u])), gap)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def index_tasks() -> list[tuple[str, str, Callable[[], list[dict[str, str]]], float]]:
    """(feed key, label, fn, min refresh interval) for sources._index_tasks."""
    return [
        ("wwr", "We Work Remotely", fetch_wwr, WWR_REFRESH_SECONDS),
        ("workingnomads", "Working Nomads", fetch_working_nomads, NOMADS_REFRESH_SECONDS),
        ("jobicy-more", "Jobicy", fetch_jobicy_more, JOBICY_REFRESH_SECONDS),
        ("himalayas-search", "Himalayas", fetch_himalayas_search, HIMALAYAS_REFRESH_SECONDS),
    ]
