"""
More free job sources for Job Elf (stdlib only, no key, no sign-up). Registered from sources._index_tasks; all of
them run in the background index only, so a search never waits on them.

  1. Workable's public jobs XML (https://www.workable.com/boards/workable.xml): every job on every Workable board,
     ~145 MB gzip / ~890 MB XML (Dec 2026). Downloaded at most once a day. This ONE background job is allowed a
     long time: a 60s socket timeout per read and a 10-minute deadline for the whole download + parse (about 40s on
     a fast line). It is stream-parsed (iterparse, each <job> cleared after reading), so memory stays flat; only jobs
     posted in the last 45 days in the countries in WORKABLE_COUNTRIES are kept (newest first, capped per country
     and in total), with a short description. A failed attempt is not retried for 6 hours.
  2. More employer boards on open ATS feeds we already read: Teamtailor RSS and Pinpoint JSON (fetchers in
     sources_uk); Greenhouse / Lever / Ashby / SmartRecruiters / Workable / Recruitee boards go in
     data/companies.json.
  3. Personio's published XML feed ({slug}.jobs.personio.de/xml). Personio answers 429 to bursts, so its boards
     refresh every 12h, one call each.
  GREY (legal audit 14 Dec 2026: unpublished endpoints / page reading). Behind the one switch
  sources_uk.UNPUBLISHED_SOURCES (env JOB_ELF_UNPUBLISHED_SOURCES=off), which the owner set OFF:
  - BambooHR ({slug}.bamboohr.com/careers/list) and Breezy HR ({slug}.breezy.hr/json): the JSON behind their
    careers pages, not a documented API.
  - schema.org JobPosting JSON-LD on employer careers sites: the site's job sitemap lists the adverts, each advert
    page carries the JobPosting. robots.txt is read and obeyed (401/403/5xx on robots.txt = stay away), at most
    JSONLD_MAX_PAGES new pages per site per day with a JSONLD_GAP_SECONDS pause, adverts already read are carried
    forward (never fetched twice) while they stay in the sitemap.
  With the switch off their feeds are not registered and old copies are not loaded from the snapshot (skip_feed).
  SOURCE_TERMS records the terms URL and verdict per source.

Politeness: User-Agent "JobElf/1.0 (job search agent)", the shared 6h pause after a 429/403 (sources_uk), only
fixed URLs (never user or CV data). Logs only source names and error types.
"""

from __future__ import annotations

import datetime
import email.utils
import gzip
import heapq
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from typing import IO, Any, Callable

import sources
import sources_uk

LOGGER = logging.getLogger("job_elf.sources_more")

USER_AGENT = sources_uk.USER_AGENT  # "JobElf/1.0 (job search agent)"
DESC_MAX = 400  # short excerpts: tens of thousands of jobs here

# --- 1. Workable XML -------------------------------------------------------------------------------------------
WORKABLE_XML_URL = "https://www.workable.com/boards/workable.xml"
WORKABLE_XML_REFRESH_SECONDS = 24 * 3600.0
WORKABLE_XML_RETRY_SECONDS = 6 * 3600.0  # after a failed download
WORKABLE_XML_READ_TIMEOUT = 60.0  # per socket read (this background job only)
WORKABLE_XML_DEADLINE_SECONDS = 600.0  # whole download + parse
WORKABLE_XML_MAX_AGE_DAYS = 45
# ISO country -> (name used in locations, max jobs kept, newest first). Counts posted in the last 45 days (Dec 2026):
# GB 4.8k, US 30.9k, CA 2.6k, AU 1.2k, IE 0.4k, GR 3.8k, ES 1.0k, IT 0.9k, DE 0.8k, PT 0.8k, FR 0.6k, PL 0.6k.
# Caps sum to WORKABLE_TOTAL_CAP so the UK always keeps its full share (memory on a 1 GB server: each job is ~1 KB in
# the snapshot and several KB in RAM; the caps were 25,000 jobs before the rc1 review).
WORKABLE_COUNTRIES: dict[str, tuple[str, int]] = {
    "GB": ("United Kingdom", 5000), "IE": ("Ireland", 400), "US": ("United States", 1200),
    "CA": ("Canada", 400), "AU": ("Australia", 300), "NZ": ("New Zealand", 100),
    "DE": ("Germany", 80), "FR": ("France", 80), "NL": ("Netherlands", 80), "ES": ("Spain", 80),
    "IT": ("Italy", 80), "PT": ("Portugal", 40), "BE": ("Belgium", 40), "PL": ("Poland", 30),
    "GR": ("Greece", 30), "AT": ("Austria", 20), "SE": ("Sweden", 20), "DK": ("Denmark", 20),
}
WORKABLE_TOTAL_CAP = 8000
_WKX_STATE = {"last_attempt": 0.0, "last_stats": {}}

# --- 2. More boards on ATS feeds we already read (checked live 14 Dec 2026: total jobs / UK jobs) -----------------
# Probed ~280 UK employers x 11 feeds; most big chains (Greggs, Mitie, Compass, HC-One, Costa, Whitbread...) use
# Workday / SuccessFactors / own sites with no open feed, so they are not here. Pinpoint serves demo boards for
# unknown slugs (Argos, Matalan, Screwfix, Joe & The Juice: skipped); citizenM's Pinpoint locations carry no
# country (Leiden, Paris read as UK): skipped.
MORE_TEAMTAILOR_BOARDS: tuple[tuple[str, str], ...] = (
    ("theworks", "The Works"),  # 65 / 63 (stores)
    ("coltencare", "Colten Care"),  # 42 / 42 (care homes)
    ("moto", "Moto Hospitality"),  # 75 / 75 (motorway services: Costa, Greggs, WHSmith, BP counters)
    ("carebrook", "Carebrook (Pret A Manger franchise)"),  # 16 / 16
    ("hopscotchdaynurseries", "Hopscotch Day Nurseries"),  # 11 / 11
    ("stgeorgesnursery", "St George's Nursery"),  # 25 / 25
    ("sixsenseslondon", "Six Senses London"),  # 15 / 15 (hotel)
    ("thehospitalityclub-1720688400", "The Hospitality Club"),  # 12 / 12 (events bars: York, Liverpool...)
    ("flagshipgroup", "Bromford Flagship Livewest"),  # 10 / 10 (housing association: plumbers, electricians)
    ("cubicworks", "CubicWorks"),  # 9 / 9 (building services, Salford)
    ("ashridgehomecare-1649672509", "Ashridge Home Care"),  # 9 / 9 (home care, Bucks / Oxford)
    ("rightathomeoxford", "Right at Home Oxford"),  # 4 / 4 (home care)
    ("carebase-ashbrook-court-care-home", "Ashbrook Court Care Home"),  # 3 / 3
)
MORE_PINPOINT_BOARDS: tuple[tuple[str, str], ...] = (
    ("butlins", "Butlin's"),  # 63 / 63 (resorts: hospitality, lifeguards, trades)
    ("together-uk", "Together for Mental Wellbeing"),  # 11 / 11 (charity, support workers)
    ("peverelcourtcare", "Peverel Court Care"),  # 13 / 13 (care homes)
    ("lovehoney", "Lovehoney"),  # 3 / 3
    ("harpercollins", "HarperCollins"),  # 2 / 2
    ("dnata", "dnata"),  # 27 / 27 (airport catering + logistics: warehouse, HGV drivers, Glasgow)
    ("wfs", "WFS (Worldwide Flight Services)"),  # 5 / 5 (air cargo, Heathrow / Edinburgh)
    ("menzies", "Menzies LLP"),  # 82 / 82 (accountancy firm: accounts, tax, admin)
)

# --- 3. New open ATS feeds: (slug, company[, default country]) ----------------------------------------------------
BAMBOOHR_BOARDS: tuple[tuple[str, str], ...] = (
    ("bluebirdcare", "Bluebird Care"),  # 4 / 4 (home care, Poole)
    ("ymcauk", "YMCA"),  # 5 / 5 (supported housing)
)
BREEZY_BOARDS: tuple[tuple[str, str], ...] = (
    ("the-care-bureau", "The Care Bureau"),  # 21 / 21 (home care, Warwickshire / Devon)
    ("kare", "Kare"),  # 436 / 0 (US assisted-living caregivers, CNAs)
)
# Personio: fetcher ready, no UK board found (20 UK names tried, all 404; Personio answers 429 to bursts, so its
# boards share one block key and refresh every 12h).
PERSONIO_BOARDS: tuple[tuple[str, str, str], ...] = ()  # (slug, company, country); host {slug}.jobs.personio.de
ATS_REFRESH_SECONDS = 6 * 3600.0
PERSONIO_REFRESH_SECONDS = 12 * 3600.0

# --- 4. JSON-LD careers sites: (key, employer, job sitemap URL, town for adverts without an address) ---------------
# (key, employer, job sitemap, town for adverts without an address, regex an advert URL must match).
# All list their adverts in a sitemap and allow crawling in robots.txt (checked 14 Dec 2026; live adverts).
_EPLOY = r"/vacancies/\d+/"
JSONLD_SITES: tuple[tuple[str, str, str, str, str], ...] = (
    ("boots", "Boots", "https://www.boots.jobs/sitemap.xml", "", r"/job/\d+"),  # ~1,000 (stores, pharmacy)
    ("bupa", "Bupa UK", "https://careers.bupa.co.uk/sitemap.xml", "", r"/search-jobs/.+/R\d+"),  # ~630 (care, dental)
    ("careuk", "Care UK", "https://www.careuk.com/sitemap1.xml", "", r"/careers/vacancies/sys-\d+"),  # ~800 care homes
    ("manchester-cc", "Manchester City Council", "https://jobs.manchester.gov.uk/live-jobs.xml", "Manchester", _EPLOY),
    ("belfast-cc", "Belfast City Council", "https://jobs.belfastcity.gov.uk/live-jobs.xml", "Belfast", _EPLOY),
    ("cardiff-uni", "Cardiff University", "https://cardiffuniweb.eploy.net/live-jobs.xml", "Cardiff", _EPLOY),
    ("leicester-uni", "University of Leicester", "https://jobs.le.ac.uk/live-jobs.xml", "Leicester", _EPLOY),
)
JSONLD_REFRESH_SECONDS = 24 * 3600.0
JSONLD_MAX_PAGES = 200  # new advert pages read per site per run (~3.5 min at 1 page/s; big sites fill over days)
JSONLD_GAP_SECONDS = 1.0


# Terms checked per source (feed key prefix -> (terms / docs URL, verdict)). GREY_PREFIXES run only with the switch on.
SOURCE_TERMS: dict[str, tuple[str, str]] = {
    "workable-xml": ("https://www.workable.com/boards/workable.xml (published job-board feed; robots.txt allows it, "
                     "disallows only /j/, /admin, /auth); https://www.workable.com/terms", "OK (legal audit)"),
    "personio": ("https://developer.personio.de/docs/retrieving-open-job-positions (published XML feed)",
                 "OK (legal audit)"),
    "teamtailor": ("https://docs.teamtailor.com (public jobs RSS on every career site)", "OK (published feed)"),
    "pinpoint": ("https://developers.pinpointhq.com (public postings.json)", "OK (published API)"),
    "bamboohr": ("https://www.bamboohr.com/legal/terms-of-service; careers/list is the JSON behind the careers "
                 "page, not a documented API", "GREY: behind JOB_ELF_UNPUBLISHED_SOURCES (off)"),
    "breezy": ("https://breezy.hr/terms (answers 403 to us); /json is the careers page's position list, not a "
               "documented API", "GREY: behind JOB_ELF_UNPUBLISHED_SOURCES (off)"),
    "jsonld": ("each site's own terms; robots.txt read before every crawl; page reading",
               "GREY: behind JOB_ELF_UNPUBLISHED_SOURCES (off)"),
}
# Every grey feed in the index (UK + US + this module). With the switch off none is registered or loaded.
GREY_PREFIXES = ("oracle", "workday", "workday-us", "amazon", "neogov", "bamboohr", "breezy", "jsonld")


def skip_feed(key: str) -> bool:
    """True for a grey feed while JOB_ELF_UNPUBLISHED_SOURCES is off (sources.load_snapshot drops old copies)."""
    return not sources_uk.UNPUBLISHED_SOURCES and str(key).split(":", 1)[0] in GREY_PREFIXES


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _short(value: Any, limit: int = DESC_MAX) -> str:
    text = sources._clean_text(sources._clean_text(value))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _iso(dt: datetime.datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _rfc822(value: str) -> datetime.datetime | None:
    s = (value or "").strip().replace(" UTC", " +0000")
    if not s:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)


def place(city: Any, region: Any, country: str, postcode: Any = "", remote: bool = False) -> str:
    """One location string that ends with the country, like the other feeds ('Leeds, United Kingdom',
    'Austin, TX, United States', 'United Kingdom (Remote)')."""
    city, region = str(city or "").strip(), str(region or "").strip()
    if country == "United Kingdom":
        if region.lower() in ("england", "scotland", "wales", "northern ireland", "uk", "united kingdom", "gb"):
            region = ""
        loc = sources_uk.uk_location(city, region, str(postcode or "").strip())
    else:
        loc = ", ".join(dict.fromkeys(x for x in (city, region, country) if x))
    if remote and "remote" not in loc.lower():
        loc = f"{loc} (Remote)"
    return loc


# ---------------------------------------------------------------------------
# 1. Workable XML (stream parse)
# ---------------------------------------------------------------------------

def _text(el: ET.Element, tag: str) -> str:
    return (el.findtext(tag) or "").strip()


def parse_workable_xml(stream: IO[bytes] | str, now: datetime.datetime | None = None,
                       countries: dict[str, tuple[str, int]] | None = None, total_cap: int = WORKABLE_TOTAL_CAP,
                       max_age_days: int = WORKABLE_XML_MAX_AGE_DAYS, skip_companies: frozenset = frozenset(),
                       deadline: float | None = None, stats: dict | None = None) -> list[dict[str, str]]:
    """Workable's whole-network XML -> jobs. Streams: each <job> is read then cleared, so memory holds only the kept
    jobs (newest `cap` per country, then newest `total_cap` overall)."""
    countries = WORKABLE_COUNTRIES if countries is None else countries
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=max_age_days)
    heaps: dict[str, list] = {cc: [] for cc in countries}
    seen = kept_seen = 0
    root = None
    for event, el in ET.iterparse(stream, events=("start", "end")):
        if root is None:
            root = el
            continue
        if event != "end" or el.tag != "job":
            continue
        seen += 1
        if deadline is not None and not seen % 2000 and time.time() > deadline:
            raise TimeoutError("workable xml deadline")
        cc = _text(el, "country").upper()
        if cc in countries:
            dt = _rfc822(_text(el, "date"))
            company = _text(el, "company")
            if dt is not None and dt >= cutoff and company.lower() not in skip_companies:
                kept_seen += 1
                name, cap = countries[cc]
                ts = dt.timestamp()
                heap = heaps[cc]
                if len(heap) < cap or ts > heap[0][0]:
                    title, url = _text(el, "title"), _text(el, "url")
                    if title and url:
                        ref = _text(el, "referencenumber") or url.rstrip("/").rsplit("/", 1)[-1]
                        kind = " · ".join(x for x in (_text(el, "jobtype"), _text(el, "category")) if x and x != "Other")
                        body = (el.findtext("description") or "")[:1500]  # enough for the 400-char excerpt; skip the rest
                        job = sources._job(
                            id=f"wkx-{ref}", title=title, company=company,
                            location=place(_text(el, "city"), _text(el, "state"), name, _text(el, "postalcode"),
                                           _text(el, "remote").lower() == "true"),
                            url=url, description=_short(" · ".join(x for x in (kind, sources._clean_text(body)) if x)),
                            created=_iso(dt), source=f"Workable · {company}",
                        )
                        item = (ts, seen, job)
                        if len(heap) < cap:
                            heapq.heappush(heap, item)
                        else:
                            heapq.heapreplace(heap, item)
        root.clear()  # drop the finished <job> (and anything before it)
    allj = [item for heap in heaps.values() for item in heap]
    allj.sort(key=lambda t: t[0], reverse=True)
    out = [job for _, _, job in allj[:total_cap]]
    if stats is not None:
        stats.update({"jobs_in_feed": seen, "recent_in_countries": kept_seen, "kept": len(out),
                      "per_country": {cc: sum(1 for j in out if j["location"].endswith(name) or
                                              j["location"].endswith(f"{name} (Remote)"))
                                      for cc, (name, _) in countries.items()}})
    return out


def _workable_board_names() -> frozenset:
    """Companies already read from their own Workable account board (data/companies.json): skipped in the XML."""
    return frozenset(c["name"].lower() for c in sources.load_companies() if c.get("ats") == "workable")


def _require_network(name: str) -> None:
    """The two long jobs (a 145 MB download, a multi-minute crawl) run only when the agent really enabled the network
    (sources.network_enabled), so an offline test that refreshes the index never starts them."""
    if not sources.network_enabled():
        raise sources.SkipSource(name)


def fetch_workable_xml(url: str = WORKABLE_XML_URL) -> list[dict[str, str]]:
    _require_network("workable-xml")
    now = time.time()
    if now - _WKX_STATE["last_attempt"] < WORKABLE_XML_RETRY_SECONDS:
        raise sources_uk.SourceBlocked("workable-xml (tried recently)")
    _WKX_STATE["last_attempt"] = now
    sources_uk._check_block("workable-xml")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/xml",
                                               "Accept-Encoding": "gzip"})
    stats: dict = {}
    try:
        with urllib.request.urlopen(req, timeout=WORKABLE_XML_READ_TIMEOUT) as resp:
            gz = "gzip" in str(resp.headers.get("Content-Encoding", "")).lower()
            stream = gzip.GzipFile(fileobj=resp) if gz else resp
            jobs = parse_workable_xml(stream, skip_companies=_workable_board_names(),
                                      deadline=now + WORKABLE_XML_DEADLINE_SECONDS, stats=stats)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            with sources_uk._BLOCK_LOCK:
                sources_uk._BLOCKED_UNTIL["workable-xml"] = time.time() + sources_uk.BLOCK_SECONDS
        raise
    _WKX_STATE["last_stats"] = {**stats, "seconds": round(time.time() - now, 1)}
    LOGGER.info("workable xml: %d jobs read, %d kept in %.0fs", stats.get("jobs_in_feed", 0), len(jobs),
                time.time() - now)
    return jobs


# ---------------------------------------------------------------------------
# 3. New open ATS feeds
# ---------------------------------------------------------------------------

def parse_bamboohr(data: Any, company: str, slug: str, country: str = "United Kingdom") -> list[dict[str, str]]:
    """{slug}.bamboohr.com/careers/list. No posting dates in the list."""
    out = []
    for raw in (data or {}).get("result") or []:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("jobOpeningName"):
            continue
        loc = raw.get("location") if isinstance(raw.get("location"), dict) else {}
        ats = raw.get("atsLocation") if isinstance(raw.get("atsLocation"), dict) else {}
        city = loc.get("city") or ats.get("city")
        region = loc.get("state") or ats.get("state") or ats.get("province")
        ctry = str(ats.get("country") or "").strip() or country
        if ctry in ("GB", "UK", "United Kingdom of Great Britain and Northern Ireland"):
            ctry = "United Kingdom"
        remote = bool(raw.get("isRemote")) or str(raw.get("locationType") or "") == "1"
        kind = " · ".join(str(x) for x in (raw.get("employmentStatusLabel"), raw.get("departmentLabel")) if x)
        out.append(sources._job(
            id=f"bhr-{slug}-{raw['id']}", title=raw["jobOpeningName"], company=company,
            location=place(city, region, ctry, remote=remote),
            url=f"https://{slug}.bamboohr.com/careers/{urllib.parse.quote(str(raw['id']))}",
            description=_short(kind), created="", source=f"BambooHR · {company}",
        ))
    return out


def parse_breezy(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    """{slug}.breezy.hr/json: a list of published positions."""
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("name") or not raw.get("url"):
            continue
        loc = raw.get("location") if isinstance(raw.get("location"), dict) else {}
        ctry = (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else loc.get("country")
        region = (loc.get("state") or {}).get("name") if isinstance(loc.get("state"), dict) else loc.get("state")
        ctry = str(ctry or "").strip()
        if ctry in ("United Kingdom of Great Britain and Northern Ireland", "Great Britain"):
            ctry = "United Kingdom"
        location = place(loc.get("city"), region, ctry, remote=bool(loc.get("is_remote"))) if ctry else str(loc.get("name") or "")
        typ = (raw.get("type") or {}).get("name") if isinstance(raw.get("type"), dict) else ""
        kind = " · ".join(str(x) for x in (typ, raw.get("department")) if x and x != "Other")
        out.append(sources._job(
            id=f"bz-{slug}-{raw.get('id') or raw.get('friendly_id')}", title=raw["name"], company=company,
            location=location, salary=str(raw.get("salary") or ""), url=raw["url"], description=_short(kind),
            created=sources_uk._iso_date(raw.get("published_date")), source=f"Breezy · {company}",
        ))
    return out


def parse_personio(payload: bytes | str, company: str, slug: str, host: str = "",
                   country: str = "") -> list[dict[str, str]]:
    """{slug}.jobs.personio.de/xml (workzag-jobs/position). <office> is a bare town: `country` is added to it."""
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return []
    host = host or f"{slug}.jobs.personio.de"
    out = []
    for pos in root.iter("position"):
        pid, title = _text(pos, "id"), _text(pos, "name")
        if not pid or not title:
            continue
        office = _text(pos, "office")
        body = " ".join((d.findtext("value") or "") for d in pos.iter("jobDescription"))[:3000]
        kind = " · ".join(x for x in (_text(pos, "employmentType"), _text(pos, "schedule"), _text(pos, "department")) if x)
        out.append(sources._job(
            id=f"pz-{slug}-{pid}", title=title, company=_text(pos, "subcompany") or company,
            location=place(office, "", country) if country and office else office,
            url=_text(pos, "applyUrl") or f"https://{host}/job/{pid}", description=_short(" · ".join(x for x in (kind, sources._clean_text(body)) if x)),
            created=sources_uk._iso_date(_text(pos, "createdAt")), source=f"Personio · {company}",
        ))
    return out


def fetch_bamboohr(slug: str, company: str) -> list[dict[str, str]]:
    return parse_bamboohr(sources_uk._get_json(f"bhr:{slug}", f"https://{slug}.bamboohr.com/careers/list"), company, slug)


def fetch_breezy(slug: str, company: str) -> list[dict[str, str]]:
    return parse_breezy(sources_uk._get_json(f"bz:{slug}", f"https://{slug}.breezy.hr/json"), company, slug)


def fetch_personio(slug: str, company: str, country: str = "") -> list[dict[str, str]]:
    host = f"{slug}.jobs.personio.de"
    return parse_personio(sources_uk._get_xml("personio", f"https://{host}/xml"), company, slug, host, country)


# ---------------------------------------------------------------------------
# 4. JSON-LD JobPosting on careers sites
# ---------------------------------------------------------------------------

_LD_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def _ld_objects(html_text: str) -> list[dict]:
    out: list[dict] = []
    for block in _LD_RE.findall(html_text or ""):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                out.append(x)
                if isinstance(x.get("@graph"), list):
                    stack.extend(x["@graph"])
    return out


def _is_type(obj: dict, name: str) -> bool:
    t = obj.get("@type")
    return name in (t if isinstance(t, list) else [t])


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _ld_salary(base: Any) -> str:
    base = _first(base)
    if not isinstance(base, dict):
        return ""
    val = base.get("value")
    cur = base.get("currency") or "GBP"
    if isinstance(val, dict):
        unit = str(val.get("unitText") or "").lower()
        lo, hi = val.get("minValue"), val.get("maxValue")
        if lo is None and hi is None:
            lo = val.get("value")
        label = sources.salary_range(lo, hi, cur, "" if unit in ("", "year", "annum") else unit)
        if not label and str(cur).upper() == "GBP" and "£" in sources._clean_text(f"{lo or ''} {hi or ''}"):
            label = sources_uk.money_label(f"{lo or ''} to {hi or ''}")  # text amounts: 'Up to &#xA3;12.71'
        return label
    return sources.salary_range(val, None, cur) if val is not None else ""


def parse_jobposting_html(html_text: str, page_url: str, employer: str, town: str = "",
                          key: str = "", lastmod: str = "") -> list[dict[str, str]]:
    """schema.org JobPosting JSON-LD in an advert page -> jobs (usually one)."""
    out = []
    for obj in _ld_objects(html_text):
        if not _is_type(obj, "JobPosting") or not obj.get("title"):
            continue
        company = employer  # the site's own employer (Eploy sites fill hiringOrganization with portal names)
        loc = _first(obj.get("jobLocation"))
        addr = (loc or {}).get("address") if isinstance(loc, dict) else None
        addr = _first(addr)
        if isinstance(addr, dict):
            ctry = addr.get("addressCountry")
            ctry = ctry.get("name") if isinstance(ctry, dict) else ctry
            ctry = str(ctry or "").strip()
            uk = ctry.upper() in ("", "GB", "UK", "GBR", "UNITED KINGDOM", "ENGLAND", "SCOTLAND", "WALES",
                                  "NORTHERN IRELAND")
            postcode = str(addr.get("postalCode") or "").strip()
            if uk and not sources_uk._POSTCODE_RE.search(postcode.upper()):
                postcode = ""  # Care UK puts 'Tyne &amp; Wear ?? ''' here
            city = addr.get("addressLocality") or ("" if postcode else town)
            location = place(city, addr.get("addressRegion"), "United Kingdom" if uk else ctry, postcode)
        else:
            location = place(town, "", "United Kingdom")
        if str(obj.get("jobLocationType") or "").upper() == "TELECOMMUTE" and "remote" not in location.lower():
            location += " (Remote)"
        kind = obj.get("employmentType")
        kind = ", ".join(map(str, kind)) if isinstance(kind, list) else str(kind or "")
        url = page_url  # the advert page itself (some sites point `url` at the apply form)
        out.append(sources_uk._job(
            id=f"ld-{key or employer.lower()}-{_page_ref(page_url)}", title=re.sub(r"\s+", " ", str(obj["title"])), company=company,
            location=location, salary=_ld_salary(obj.get("baseSalary")), url=url,
            description=_short(" · ".join(x for x in (kind.replace("_", " ").lower(), sources._clean_text(
                str(obj.get("description") or "")[:3000])) if x)),
            created=sources_uk._iso_date(obj.get("datePosted")) or sources_uk._iso_date(lastmod),
            closes=sources_uk._iso_date(obj.get("validThrough")), source=f"{employer} (careers site)",
        ))
    return out


def _page_ref(url: str) -> str:
    """A short stable id from an advert URL: its last number of 4+ digits (or R-number), else the last path part."""
    path = urllib.parse.urlsplit(url).path.rstrip("/")
    nums = re.findall(r"[A-Za-z]?\d{3,}", path)
    return max(nums, key=len) if nums else re.sub(r"\W+", "-", path.rsplit("/", 1)[-1])[:60]


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)


def page_title_job(html_text: str, page_url: str, employer: str, town: str, key: str,
                   lastmod: str = "") -> list[dict[str, str]]:
    """Fallback for an advert page listed in the site's job sitemap that has no JobPosting JSON-LD (Belfast City
    Council): the page <title> as the job title, the employer's town, the sitemap date."""
    m = _TITLE_RE.search(html_text or "")
    title = sources._clean_text(m.group(1)) if m else ""
    title = re.sub(r"\s+in$", "", re.split(r"\s+[|\u2013\u2014-]\s+", title)[0].strip())
    if not title or len(title) > 120 or employer.lower() in title.lower():
        return []
    try:  # an advert untouched for months is a stale page, not a live job
        if lastmod and (datetime.date.today() - datetime.date.fromisoformat(lastmod[:10])).days > 60:
            return []
    except ValueError:
        pass
    return [sources_uk._job(id=f"ld-{key}-{_page_ref(page_url)}", title=title, company=employer,
                            location=place(town, "", "United Kingdom"), url=page_url, description="",
                            created=sources_uk._iso_date(lastmod), source=f"{employer} (careers site)")]


_URL_BLOCK_RE = re.compile(r"<url>(.*?)</url>", re.S)
_TAG_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_TAG_MOD_RE = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>")


def parse_sitemap(payload: bytes | str, pattern: str = "") -> list[tuple[str, str]]:
    """(url, lastmod) pairs from a urlset sitemap (only URLs matching `pattern`), newest first."""
    text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
    rx = re.compile(pattern) if pattern else None
    pairs = []
    for block in _URL_BLOCK_RE.findall(text):
        loc = _TAG_LOC_RE.search(block)
        if not loc:
            continue
        url = loc.group(1).replace("&amp;", "&")
        if rx and not rx.search(url):
            continue
        mod = _TAG_MOD_RE.search(block)
        pairs.append((url, mod.group(1) if mod else ""))
    return sorted(pairs, key=lambda p: p[1], reverse=True)


def _robots(base: str) -> urllib.robotparser.RobotFileParser:
    rp = urllib.robotparser.RobotFileParser()
    try:
        body = sources_uk._request(f"robots:{base}", f"{base}/robots.txt", sources_uk.TIMEOUT_SECONDS, "text/plain")
        rp.parse(body.decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as exc:
        rp.parse([] if exc.code in (404, 410) else ["User-agent: *", "Disallow: /"])  # 401/5xx: stay away
    return rp


def fetch_jsonld_site(key: str, employer: str, sitemap_url: str, town: str, pattern: str = "",
                      max_pages: int = JSONLD_MAX_PAGES, gap: float = JSONLD_GAP_SECONDS,
                      previous: list[dict[str, str]] | None = None) -> list[dict[str, str]]:
    _require_network(f"jsonld:{key}")
    parts = urllib.parse.urlsplit(sitemap_url)
    base = f"{parts.scheme}://{parts.netloc}"
    rp = _robots(base)
    if not rp.can_fetch(USER_AGENT, sitemap_url):
        return []
    pairs = parse_sitemap(sources_uk._request(f"ld:{key}", sitemap_url, sources_uk.TIMEOUT_SECONDS,
                                              "application/xml, text/xml"), pattern)
    live = {u for u, _ in pairs}
    prev = sources_uk._previous_jobs(f"jsonld:{key}") if previous is None else previous
    today = datetime.date.today().isoformat()
    kept = [j for j in prev if j.get("page") in live and not (j.get("closes") and j["closes"][:10] < today)]
    done = {j.get("page") for j in kept}
    out = list(kept)
    fetched = 0
    for url, lastmod in pairs:
        if fetched >= max_pages:
            break
        if url in done or not rp.can_fetch(USER_AGENT, url):
            continue
        if fetched:
            time.sleep(gap)
        fetched += 1
        try:
            page = sources_uk._request(f"ld:{key}", url, sources_uk.TIMEOUT_SECONDS, "text/html")
        except sources_uk.SourceBlocked:
            break
        except Exception as exc:  # noqa: BLE001 - one bad advert page never drops the rest
            LOGGER.debug("jsonld page failed: %s %s", key, type(exc).__name__)
            continue
        text = page.decode("utf-8", "replace")
        for job in parse_jobposting_html(text, url, employer, town, key, lastmod) or page_title_job(text, url, employer, town,
                                                                                          key, lastmod):
            if job.get("closes") and job["closes"][:10] < today:
                continue
            job["page"] = url  # the sitemap entry, so tomorrow's run carries it forward instead of re-reading it
            out.append(job)
    return sources_uk._unique(out)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def index_tasks() -> list[tuple[str, str, Callable[[], list[dict[str, str]]], float]]:
    """(feed key, label, fn, min refresh interval) for sources._index_tasks."""
    tasks: list[tuple[str, str, Callable[[], list[dict[str, str]]], float]] = [
        ("workable-xml", "Workable jobs feed", fetch_workable_xml, WORKABLE_XML_REFRESH_SECONDS),
    ]
    for slug, company in MORE_TEAMTAILOR_BOARDS:
        tasks.append((f"teamtailor:{slug}", f"Teamtailor · {company}",
                      (lambda s=slug, c=company: sources_uk.fetch_teamtailor(s, c)), ATS_REFRESH_SECONDS))
    for slug, company in MORE_PINPOINT_BOARDS:
        tasks.append((f"pinpoint:{slug}", f"Pinpoint · {company}",
                      (lambda s=slug, c=company: sources_uk.fetch_pinpoint(s, c)), ATS_REFRESH_SECONDS))
    for slug, company, country in PERSONIO_BOARDS:
        tasks.append((f"personio:{slug}", f"Personio · {company}",
                      (lambda s=slug, c=company, k=country: fetch_personio(s, c, k)), PERSONIO_REFRESH_SECONDS))
    if not sources_uk.UNPUBLISHED_SOURCES:  # grey sources (legal audit): off unless the owner switches them on
        return tasks
    for slug, company in BAMBOOHR_BOARDS:
        tasks.append((f"bamboohr:{slug}", f"BambooHR · {company}",
                      (lambda s=slug, c=company: fetch_bamboohr(s, c)), ATS_REFRESH_SECONDS))
    for slug, company in BREEZY_BOARDS:
        tasks.append((f"breezy:{slug}", f"Breezy · {company}",
                      (lambda s=slug, c=company: fetch_breezy(s, c)), ATS_REFRESH_SECONDS))
    for key, employer, sitemap, town, pattern in JSONLD_SITES:
        tasks.append((f"jsonld:{key}", f"{employer} (careers site)",
                      (lambda k=key, e=employer, u=sitemap, t=town, p=pattern: fetch_jsonld_site(k, e, u, t, p)),
                      JSONLD_REFRESH_SECONDS))
    return tasks
