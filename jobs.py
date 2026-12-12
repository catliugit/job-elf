"""
Live job sources for Job Elf (stdlib only).

Every source returns the same Job shape:
    {id, title, company, location, salary, url, description, created}
so future sources (Greenhouse, Lever) can be merged without changing the matcher.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_ADZUNA_BASE_URL = "https://api.adzuna.com/v1/api/jobs"
CACHE_TTL_SECONDS = 1200.0  # 20 minutes
_CACHE_MAX_ENTRIES = 128
_CACHE: dict[tuple[str, str], tuple[float, list[dict[str, str]]]] = {}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class AdzunaConfigError(RuntimeError):
    """Raised when ADZUNA_APP_ID / ADZUNA_APP_KEY are not configured."""


def adzuna_configured() -> bool:
    return bool(os.getenv("ADZUNA_APP_ID", "").strip() and os.getenv("ADZUNA_APP_KEY", "").strip())


def clear_cache() -> None:
    _CACHE.clear()


def _clean_text(value: Any) -> str:
    text = html.unescape(_TAG_RE.sub(" ", str(value or "")))
    return _WS_RE.sub(" ", text).strip()


def _money(value: float) -> str:
    if value >= 1000:
        return f"£{round(value / 1000):d}k"
    return f"£{value:,.2f}".replace(".00", "")


def format_salary(salary_min: Any, salary_max: Any, predicted: Any = "0") -> str:
    """Format Adzuna salary fields as '£45k–£55k' ('est.' suffix when predicted)."""

    def _num(v: Any) -> float | None:
        try:
            n = float(v)
            return n if n > 0 else None
        except (TypeError, ValueError):
            return None

    lo, hi = _num(salary_min), _num(salary_max)
    if lo is None and hi is None:
        return ""
    if lo is None or hi is None or _money(lo) == _money(hi):
        label = _money(lo if lo is not None else hi)  # type: ignore[arg-type]
    else:
        label = f"{_money(min(lo, hi))}–{_money(max(lo, hi))}"
    if str(predicted) == "1":
        label += " est."
    return label


def normalize_adzuna_job(raw: dict[str, Any]) -> dict[str, str]:
    description = _clean_text(raw.get("description"))
    if len(description) > 400:
        description = description[:397].rstrip() + "..."
    return {
        "id": str(raw.get("id", "")),
        "title": _clean_text(raw.get("title")),
        "company": _clean_text((raw.get("company") or {}).get("display_name")),
        "location": _clean_text((raw.get("location") or {}).get("display_name")),
        "salary": format_salary(raw.get("salary_min"), raw.get("salary_max"), raw.get("salary_is_predicted")),
        "url": str(raw.get("redirect_url", "")),
        "description": description,
        "created": str(raw.get("created", "")),
        "source": "Adzuna",
    }


def _dedupe_key(job: dict[str, str]) -> tuple[str, str]:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()  # noqa: E731
    return norm(job.get("title", "")), norm(job.get("company", ""))


def dedupe_jobs(jobs: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for job in jobs:
        key = _dedupe_key(job)
        if key in seen:
            continue
        seen.add(key)
        out.append(job)
    return out


def _is_remote(location: str | None) -> bool:
    return bool(location) and "remote" in str(location).lower()


# Adzuna country endpoints (https://developer.adzuna.com/overview). Default: gb.
_ADZUNA_COUNTRIES: dict[str, tuple[str, ...]] = {
    "us": ("usa", "united states", "us", "america", "new york", "nyc", "san francisco", "sf", "los angeles", "chicago", "boston", "seattle", "austin", "washington"),
    "ca": ("canada", "toronto", "vancouver", "montreal", "ottawa", "calgary"),
    "au": ("australia", "sydney", "melbourne", "brisbane", "perth", "adelaide"),
    "nz": ("new zealand", "auckland", "wellington"),
    "in": ("india", "bangalore", "bengaluru", "mumbai", "delhi", "hyderabad", "pune", "chennai"),
    "sg": ("singapore",),
    "de": ("germany", "berlin", "munich", "hamburg", "frankfurt", "cologne"),
    "fr": ("france", "paris", "lyon", "marseille", "toulouse"),
    "nl": ("netherlands", "amsterdam", "rotterdam", "utrecht", "the hague"),
    "es": ("spain", "madrid", "barcelona", "valencia"),
    "it": ("italy", "milan", "rome", "turin"),
    "pl": ("poland", "warsaw", "krakow"),
    "at": ("austria", "vienna"),
    "be": ("belgium", "brussels", "antwerp"),
    "ch": ("switzerland", "zurich", "geneva", "basel"),
    "br": ("brazil", "sao paulo", "rio de janeiro"),
    "mx": ("mexico", "mexico city"),
    "za": ("south africa", "cape town", "johannesburg"),
}
_COUNTRY_WORDS = {words[0] for words in _ADZUNA_COUNTRIES.values()} | {"usa", "us", "america", "united states"}
_CURRENCY = {"us": "$", "ca": "C$", "au": "A$", "nz": "NZ$", "sg": "S$", "in": "₹", "br": "R$", "mx": "MX$", "za": "R",
             "ch": "CHF ", "pl": "zł ", "de": "€", "fr": "€", "nl": "€", "es": "€", "it": "€", "at": "€", "be": "€"}


def adzuna_country(location: str | None) -> tuple[str, str]:
    """Return (country_code, where) for Adzuna. Unknown places default to gb."""
    loc = (location or "").strip()
    low = re.sub(r"[^a-z ]+", " ", loc.lower())
    padded = f" {_WS_RE.sub(' ', low).strip()} "
    for code, words in _ADZUNA_COUNTRIES.items():
        for w in words:
            if f" {w} " in padded:
                # Pure country name -> search the whole country.
                where = "" if padded.strip() == w and w in _COUNTRY_WORDS else loc
                return code, where
    return "gb", loc


def adzuna_search(
    role: str,
    location: str | None,
    limit: int = 20,
    timeout: float = 4.0,
) -> list[dict[str, str]]:
    """Search Adzuna (country picked from the location, default GB). location None/'' searches UK-wide; 'Remote UK' adds 'remote' to the query."""
    app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    if not app_id or not app_key:
        raise AdzunaConfigError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set")

    role_clean = (role or "").strip()
    loc_clean = (location or "").strip()
    cache_key = (role_clean.lower(), loc_clean.lower())
    cached = _CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        return [dict(j) for j in cached[1]]

    what = role_clean
    params: dict[str, Any] = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": max(1, min(int(limit), 50)),
        "max_days_old": 21,
        "content-type": "application/json",
    }
    if _is_remote(loc_clean):
        what = f"{role_clean} remote"
    country, where = adzuna_country(loc_clean)
    if not _is_remote(loc_clean) and where:
        params["where"] = where
    params["what"] = what

    base_url = os.getenv("ADZUNA_BASE_URL", "").strip() or DEFAULT_ADZUNA_BASE_URL
    url = f"{base_url.rstrip('/')}/{country}/search/1?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never include the URL: it carries app_key.
        raise RuntimeError(f"Adzuna HTTP {exc.code}") from None

    jobs = dedupe_jobs([normalize_adzuna_job(r) for r in (data.get("results") or []) if isinstance(r, dict)])
    if country != "gb":
        for j in jobs:
            j["salary"] = j["salary"].replace("£", _CURRENCY.get(country, ""))
    _CACHE[cache_key] = (time.monotonic(), jobs)
    if len(_CACHE) > _CACHE_MAX_ENTRIES:
        oldest = min(_CACHE, key=lambda k: _CACHE[k][0])
        _CACHE.pop(oldest, None)
    return [dict(j) for j in jobs]
