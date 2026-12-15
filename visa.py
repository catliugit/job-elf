"""UK visa-sponsor flag from the GOV.UK "Register of licensed sponsors: workers".

Contains public sector information licensed under the Open Government Licence v3.0.

Stdlib only. The register CSV is downloaded in a background thread (daily) and cached to
data/visa_sponsors.csv; if no index is loaded, sponsor_status() returns None (feature off).
"""

from __future__ import annotations

import csv
import json
import logging
import os
import re
import threading
import time
import urllib.request
from typing import Iterable

log = logging.getLogger(__name__)

CONTENT_API = "https://www.gov.uk/api/content/government/publications/register-of-licensed-sponsors-workers"
CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "visa_sponsors.csv")
REFRESH_SECONDS = 24 * 3600
TIMEOUT = 30
KEEP_ROUTES = ("skilled worker", "global business mobility", "scale-up")
FOOTNOTE = "🛂 = this company is licensed to sponsor UK visas. Check the job ad to confirm this role does."
SALARY_NOTE = ("Sponsorship usually also needs a salary of at least £41,700 (check gov.uk), so ask the employer "
               "before you apply.")
BADGES = {"licensed": "🛂 Sponsors UK visas", "possible": "🛂 Possibly a sponsor: check the ad"}
POSSIBLE_NOTE = ("'Possibly a sponsor' = a company with a very similar name is on the register, so check the ad "
                 "says it sponsors visas.")
BADGE_VARIANTS = {BADGES["licensed"]: "success", BADGES["possible"]: "warning"}

_SUFFIXES = {
    "ltd", "limited", "plc", "llp", "lp", "uk", "group", "holdings", "holding", "inc", "incorporated",
    "co", "company", "corp", "corporation", "llc", "gmbh", "the", "services", "international",
}
_GENERIC = {
    "london", "british", "united", "global", "first", "best", "care", "data", "tech", "digital", "smart",
    "home", "health", "solutions", "consulting", "software", "systems", "management", "people", "recruitment",
    "royal", "national", "city", "north", "south", "east", "west", "new", "great", "green", "blue", "star",
}
# Words a company adds to its brand name in its legal name ('Monzo Bank', 'Wise Payments', 'Notion Labs').
_BRAND_TAILS = {
    "technologies", "technology", "tech", "labs", "lab", "ai", "software", "digital", "payments", "pay", "bank",
    "app", "apps", "io", "com", "hq", "platform", "platforms", "online", "cloud", "fintech", "computing",
    "europe", "emea", "uk", "london", "and", "co",
}
_TA_RE = re.compile(r"\s+(?:t/a|ta|trading as|t\.a\.)\s+", re.I)

_index: dict[str, set[str]] = {}
_prefix: dict[str, set[str]] = {}  # first token / first two tokens -> full normalised names
_lock = threading.Lock()


def normalise(name: str) -> str:
    s = (name or "").lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    tokens = s.split()
    while tokens and tokens[-1] in _SUFFIXES:
        tokens.pop()
    while tokens and tokens[0] == "the":
        tokens.pop(0)
    return " ".join(tokens)


def _names(org: str) -> list[str]:
    parts = _TA_RE.split(org or "")
    return [n for n in (normalise(p) for p in parts) if n]


def build_index(rows: Iterable[dict[str, str]]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    index: dict[str, set[str]] = {}
    prefix: dict[str, set[str]] = {}
    for row in rows:
        route = (row.get("Route") or "").strip()
        if not any(k in route.lower() for k in KEEP_ROUTES):
            continue
        for name in _names(row.get("Organisation Name") or ""):
            index.setdefault(name, set()).add(route)
            toks = name.split()
            for n in (1, 2):
                if len(toks) >= n:
                    prefix.setdefault(" ".join(toks[:n]), set()).add(name)
    return index, prefix


def load_csv(path: str = CACHE_PATH) -> int:
    """Load the cached register into the in-memory index. Returns the number of names indexed."""
    global _index, _prefix
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        index, prefix = build_index(csv.DictReader(fh))
    with _lock:
        _index, _prefix = index, prefix
    return len(index)


def set_index(index: dict[str, set[str]], prefix: dict[str, set[str]]) -> None:
    global _index, _prefix
    with _lock:
        _index, _prefix = index, prefix


def is_loaded() -> bool:
    return bool(_index)


def sponsor_status(company: str) -> str | None:
    """'licensed' (exact normalised match), 'possible' (conservative prefix match) or None."""
    if not _index or not company:
        return None
    names = _names(company)
    if any(n in _index for n in names):
        return "licensed"
    for stem in names:
        if len(stem) < 4 or stem in _GENERIC:
            continue
        toks = stem.split()
        if len(toks) > 2:
            continue
        # stem equals the first 1-2 tokens of a register name, and the rest of that name reads like the same
        # company ('Monzo Bank', 'Notion Labs'), not another business ('Notion Capital Managers', 'Dojo Construction')
        for full in _prefix.get(stem) or ():
            rest = full.split()[len(toks):]
            if all(t in _BRAND_TAILS for t in rest):
                return "possible"
    return None


def find_csv_url(timeout: int = TIMEOUT) -> str | None:
    req = urllib.request.Request(CONTENT_API, headers={"User-Agent": "job-elf/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    details = data.get("details") or {}
    for att in details.get("attachments") or []:
        url = str(att.get("url") or "")
        if url.lower().endswith(".csv") or "csv" in str(att.get("content_type") or ""):
            return url
    m = re.search(r'href="([^"]+\.csv)"', json.dumps(details.get("documents") or []).replace('\\"', '"'))
    return m.group(1) if m else None


def download(path: str = CACHE_PATH, timeout: int = TIMEOUT) -> bool:
    url = find_csv_url(timeout)
    if not url:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    req = urllib.request.Request(url, headers={"User-Agent": "job-elf/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
        while chunk := resp.read(1 << 16):
            fh.write(chunk)
    os.replace(tmp, path)
    return True


def _refresh_loop() -> None:
    while True:
        try:
            if download():
                log.info("visa sponsor register: %d names", load_csv())
        except Exception as exc:  # network/CSV issues: keep the cached index
            log.warning("visa sponsor register refresh failed: %s", exc)
        time.sleep(REFRESH_SECONDS)


def start_background() -> None:
    """Load the cached CSV now (instant restart), then refresh daily in a daemon thread."""
    if os.path.exists(CACHE_PATH):
        try:
            load_csv()
        except Exception as exc:
            log.warning("visa sponsor cache unreadable: %s", exc)
    threading.Thread(target=_refresh_loop, name="visa-sponsors", daemon=True).start()


def is_uk(location: str | None) -> bool:
    """UK-located job? Country-aware: 'New York City, NY' and 'Cambridge, MA' are not UK."""
    if not location:
        return False
    import places

    return places.in_country(str(location), "united kingdom")


def search_is_uk(where: str | None) -> bool:
    """Does the UK sponsor register apply to a search for this place? (UK place, remote/anywhere, or none.)"""
    w = str(where or "").strip()
    import places

    if not w or re.search(r"\b(?:anywhere|worldwide|global)\b", w, re.I):
        return True
    if re.search(r"\bremote\b", w, re.I):  # "Remote UK" / "Remote" -> yes; "Remote India" -> no
        country = places.remote_country(w)
        return country is None or country == "united kingdom"

    country = places.country_of(w)
    return country is None or country == "united kingdom"


def badge_for(job: dict, search_location: str | None = None) -> str | None:
    """Badge label for a UK job whose company is on the register, else None.
    No badge at all when the search itself is for a non-UK place (Berlin, New York...)."""
    if not search_is_uk(search_location) or not is_uk(job.get("location")):
        return None
    status = sponsor_status(str(job.get("company") or ""))
    return BADGES.get(status) if status else None


def filter_sponsors(jobs: list[dict]) -> list[dict]:
    """UK jobs at licensed or possible sponsors, in the order given (the fit order: a 88% job is never shown
    after a 73% one just because its sponsor match is the 'possible' kind)."""
    return [j for j in jobs if is_uk(j.get("location"))
            and sponsor_status(str(j.get("company") or "")) in ("licensed", "possible")]


def count_licensed(jobs: list[dict]) -> int:
    """How many of these jobs are at a confirmed (licensed) sponsor; 'possible' name matches never count."""
    return sum(1 for j in jobs if sponsor_status(str(j.get("company") or "")) == "licensed")


SPONSOR_CMD_RE = re.compile(
    r"^\s*(?:show\s+)?(?:only\s+)?(?:visa\s+)?sponsors?(?:\s+only)?\s*[.!]?\s*$|"
    r"^\s*(?:only\s+)?visa\s+sponsors?(?:\s+only)?\s*$|^\s*(?:show\s+)?jobs\s+that\s+sponsor\s+visas?\s*[.!]?\s*$",
    re.I,
)
SPONSOR_QUERY_RE = re.compile(
    r"[,\s]*\b(?:(?:that|which|who)\s+)?(?:offer(?:s|ing)?\s+|with\s+)?"
    r"(?:visa\s+sponsorship|sponsor(?:s|ing)?\s+(?:a\s+)?visas?|visa\s+sponsors?|sponsorship|sponsors?)\b",
    re.I,
)
