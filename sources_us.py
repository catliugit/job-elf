"""
US (and other non-UK) non-tech job sources for Job Elf (stdlib only, free, no key, no sign-up).

The index was mostly tech-startup boards, so "admin in New York" found almost nothing local. These feeds add
government, health, education, retail, hospitality and office jobs in big US cities (plus two Canadian
cities). All feed the background index in sources.py (registered from sources._index_tasks). Every job has
the sources._job shape incl. `created` (posted date, ISO) and, where the source has it, `closes`.
Locations are normalised to 'City, ST, United States' (or 'City, AB, Canada') so the city/country filters work.

Published / documented sources:
  - NYC Jobs open data (data.cityofnewyork.us, Socrata dataset kpav-sd4t, no app token at this volume):
    the City of New York's current external postings, about 1,400, with pay. One trimmed call (~80 KB).
  - NEOGOV / governmentjobs.com public RSS job feeds (one per agency): US cities, counties, school
    districts and states. Its terms ban scraping, so it is behind JOB_ELF_UNPUBLISHED_SOURCES (owner: off). Feeds carry full adverts, so only the first FEED_MAX_BYTES are read. The site stops
    answering bursts, so the agencies are fetched one at a time in ONE task (fetch_neogov_all), every 12h.
  - Socrata open data job postings for Calgary and Edmonton (Canada).
  - Public job-board APIs (Greenhouse / Lever / Ashby) for US non-tech employers: clinics, schools,
    retail and hospitality chains, see US_BOARDS (a data-free list kept here, not in data/companies.json).
  - SmartRecruiters Posting API (country=us, optional city) for big US retail employers, see SR_US_PULLS.
Unpublished careers-site endpoints, behind the SAME single switch as the UK ones
(sources_uk.UNPUBLISHED_SOURCES, env JOB_ELF_UNPUBLISHED_SOURCES=off):
  - Workday CXS (POST /wday/cxs/<tenant>/<site>/jobs, limit 20) for US hospitals, universities and chains.
    One page per refresh; still-recent jobs from earlier pulls are kept so the index fills in over time.

Politeness: User-Agent "JobElf/1.0 (job search agent)", timeouts <= 8s, one small fetch per source per refresh,
long refresh intervals, 6h pause after a 429/403 (shared with sources_uk). No user/CV data is ever sent.
Logs only source names and error types.
"""

from __future__ import annotations

import datetime
import email.utils
import gzip
import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

import sources
import sources_uk
from jobs import _clean_text

LOGGER = logging.getLogger("job_elf.sources_us")

USER_AGENT = sources_uk.USER_AGENT  # "JobElf/1.0 (job search agent)"
TIMEOUT_SECONDS = 8.0
DESC_MAX = 600
FEED_MAX_BYTES = 2_500_000  # NEOGOV feeds embed whole adverts (LA County is ~11 MB): read the newest part only

NYC_REFRESH_SECONDS = 6 * 3600.0
GOV_REFRESH_SECONDS = 12 * 3600.0
NEOGOV_GAP_SECONDS = 1.5  # one agency feed at a time, with a pause: never a burst at governmentjobs.com
BOARD_REFRESH_SECONDS = 3 * 3600.0
CANADA_REFRESH_SECONDS = 12 * 3600.0
WORKDAY_REFRESH_SECONDS = 6 * 3600.0
WORKDAY_KEEP_DAYS = 30  # Workday gives 20 jobs a call: keep earlier pulls' recent jobs so the index fills in

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}
_STATE_BY_NAME = {v.lower(): k for k, v in US_STATES.items()}

# ---------------------------------------------------------------------------
# Source lists (data-free: slugs only, checked live Dec 2026)
# ---------------------------------------------------------------------------

NYC_JOBS_URL = "https://data.cityofnewyork.us/resource/kpav-sd4t.json"
NYC_JOBS_FIELDS = ("job_id,agency,business_title,civil_service_title,job_category,full_time_part_time_indicator,"
                   "career_level,salary_range_from,salary_range_to,salary_frequency,work_location,"
                   "division_work_unit,posting_date,post_until")
NYC_JOBS_LIMIT = 2000

# NEOGOV agency feeds: (agency slug, employer, default city, state, other towns its jobs are often in)
NEOGOV_AGENCIES = (
    ("seattle", "City of Seattle", "Seattle", "WA", ()),
    ("kingcounty", "King County", "Seattle", "WA", ("Renton", "Kent", "Bellevue", "Redmond", "Auburn", "Tukwila")),
    ("seattleschools", "Seattle Public Schools", "Seattle", "WA", ()),
    ("washington", "State of Washington", "", "WA", ("Seattle", "Olympia", "Tacoma", "Spokane", "Lacey",
                                                    "Tumwater", "Vancouver", "Everett", "Yakima", "Bellevue")),
    ("lacity", "City of Los Angeles", "Los Angeles", "CA", ()),
    ("lacounty", "Los Angeles County", "Los Angeles", "CA", ("Long Beach", "Pasadena", "Lancaster", "Palmdale",
                                                              "Alhambra", "Downey", "Torrance", "Santa Clarita")),
    ("sandiego", "City of San Diego", "San Diego", "CA", ()),
    ("longbeach", "City of Long Beach", "Long Beach", "CA", ()),
    ("pasadena", "City of Pasadena", "Pasadena", "CA", ()),
    ("traviscounty", "Travis County", "Austin", "TX", ()),
    ("roundrock", "City of Round Rock", "Round Rock", "TX", ()),
    ("houston", "City of Houston", "Houston", "TX", ()),
    ("massachusetts", "Commonwealth of Massachusetts", "", "MA", ("Boston", "Worcester", "Springfield",
                                                                 "Lowell", "Cambridge", "Quincy", "Chelsea")),
)

# Public job boards of US non-tech employers: (ats, slug, company)
US_BOARDS = (
    ("greenhouse", "onemedical", "One Medical"),
    ("greenhouse", "oscar", "Oscar Health"),
    ("greenhouse", "zocdoc", "Zocdoc"),
    ("greenhouse", "talkspace", "Talkspace"),
    ("greenhouse", "twochairs", "Two Chairs"),
    ("greenhouse", "galileo", "Galileo Health"),
    ("greenhouse", "parsleyhealth", "Parsley Health"),
    ("greenhouse", "achievementfirst", "Achievement First"),
    ("greenhouse", "mejuri", "Mejuri"),
    ("greenhouse", "reformation", "Reformation"),
    ("greenhouse", "aloyoga", "Alo Yoga"),
    ("greenhouse", "everlane", "Everlane"),
    ("greenhouse", "aimeleondore", "Aimé Leon Dore"),
    ("greenhouse", "bombas", "Bombas"),
    ("greenhouse", "convene", "Convene"),
    ("lever", "everlywell", "Everlywell"),
    ("ashby", "industrious", "Industrious"),
    ("ashby", "classpass", "ClassPass"),
    # retail, health and mid-size US employers (product, data, design, marketing, support), checked live Dec 2026
    ("greenhouse", "lush", "Lush"),
    ("greenhouse", "doordashusa", "DoorDash"),
    ("greenhouse", "instacart", "Instacart"),
    ("greenhouse", "affirm", "Affirm"),
    ("greenhouse", "chime", "Chime"),
    ("greenhouse", "sofi", "SoFi"),
    ("greenhouse", "betterment", "Betterment"),
    ("greenhouse", "peloton", "Peloton"),
    ("greenhouse", "harrys", "Harry's"),
    ("greenhouse", "mavenclinic", "Maven Clinic"),
    ("greenhouse", "axios", "Axios"),
    ("greenhouse", "voxmedia", "Vox Media"),
    ("greenhouse", "squarespace", "Squarespace"),
    ("greenhouse", "taskrabbit", "Taskrabbit"),
    ("lever", "ro", "Ro"),
    ("lever", "rover", "Rover"),
    ("lever", "bisnow", "Bisnow"),
    ("lever", "outreach", "Outreach"),
    ("lever", "floqast", "FloQast"),
    ("ashby", "headway", "Headway"),
    ("ashby", "whoop", "WHOOP"),
    ("ashby", "zip", "Zip"),
    ("ashby", "clickup", "ClickUp"),
    ("ashby", "tonal", "Tonal"),
    ("ashby", "eightsleep", "Eight Sleep"),
    ("ashby", "poshmark", "Poshmark"),
    ("ashby", "webflow", "Webflow"),
    ("ashby", "strava", "Strava"),
    ("ashby", "dave", "Dave"),
    ("ashby", "acorns", "Acorns"),
)

# SmartRecruiters US pulls: (slug, company, city or "" for the whole US), one page of up to 100 each
SR_US_PULLS = (
    ("HMGroup", "H&M", ""),
    ("HMGroup", "H&M", "New York"),
)

# Socrata job postings outside the US: (key, label, url, parser name)
CANADA_FEEDS = (
    ("calgary", "City of Calgary", "https://data.calgary.ca/resource/5fsi-n9xm.json?$limit=500"),
    ("edmonton", "City of Edmonton", "https://data.edmonton.ca/resource/7kmt-35ac.json?$limit=500"),
)

# Workday CXS (unpublished): (key, company, host, tenant, site, searchText, default city, state)
WORKDAY_US = (
    ("mgb", "Mass General Brigham", "massgeneralbrigham.wd1.myworkdayjobs.com", "massgeneralbrigham",
     "MGBExternal", "", "Boston", "MA"),
    ("uw", "University of Washington", "uw.wd5.myworkdayjobs.com", "uw", "UWHires", "", "Seattle", "WA"),
    ("uchicago", "University of Chicago", "uchicago.wd5.myworkdayjobs.com", "uchicago", "External", "",
     "Chicago", "IL"),
    ("cvs-nyc", "CVS Health", "cvshealth.wd1.myworkdayjobs.com", "cvshealth", "CVS_Health_Careers", "New York",
     "", ""),
    ("target-nyc", "Target", "target.wd5.myworkdayjobs.com", "target", "targetcareers", "New York", "", ""),
    ("nordstrom", "Nordstrom", "nordstrom.wd501.myworkdayjobs.com", "nordstrom", "nordstrom_careers", "", "", ""),
)


# ---------------------------------------------------------------------------
# HTTP (shares sources_uk's 429/403 pause table)
# ---------------------------------------------------------------------------

def _ssl_context() -> ssl.SSLContext | None:
    """System CAs plus certifi's when it's installed (it comes with openai/httpx; not a new dependency): the
    macOS python.org bundle lacks the GlobalSign R46 root that the Socrata open-data sites use."""
    try:
        import certifi
    except ImportError:
        return None
    ctx = ssl.create_default_context()
    try:
        ctx.load_verify_locations(cafile=certifi.where())
    except (OSError, ssl.SSLError):
        return None
    return ctx


_SSL_CONTEXT = _ssl_context()


def _request(key: str, url: str, accept: str, body: bytes | None = None, timeout: float = TIMEOUT_SECONDS,
             max_bytes: int | None = None) -> bytes:
    sources_uk._check_block(key)
    headers = {"Accept": accept, "User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        extra = {"context": _SSL_CONTEXT} if _SSL_CONTEXT is not None else {}
        with urllib.request.urlopen(req, timeout=min(timeout, TIMEOUT_SECONDS), **extra) as resp:
            gz = "gzip" in str((getattr(resp, "headers", None) or {}).get("Content-Encoding", "")).lower()
            if gz:
                data = gzip.GzipFile(fileobj=resp).read(max_bytes) if max_bytes else gzip.decompress(resp.read())
            else:
                data = resp.read(max_bytes) if max_bytes else resp.read()
            return data
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            with sources_uk._BLOCK_LOCK:
                sources_uk._BLOCKED_UNTIL[key] = time.time() + sources_uk.BLOCK_SECONDS
            LOGGER.warning("source blocked us (%s): %s, pausing it", exc.code, key)
            raise sources_uk.SourceBlocked(key) from exc
        raise


def _get_json(key: str, url: str) -> Any:
    return json.loads(_request(key, url, "application/json").decode("utf-8"))


def _post_json(key: str, url: str, payload: dict) -> Any:
    return json.loads(_request(key, url, "application/json", json.dumps(payload).encode()).decode("utf-8"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _short(value: Any, limit: int = DESC_MAX) -> str:
    text = _clean_text(_clean_text(value))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _nice_case(text: Any) -> str:
    """'ADMINISTRATIVE SPECIALIST' -> 'Administrative Specialist'; mixed case is left alone."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if s and s.upper() == s and any(c.isalpha() for c in s):
        s = " ".join(w if len(w) <= 3 and w in ("NYC", "IT", "HR", "EMS", "DOE", "II", "III", "IV", "RN", "LPN")
                     else w.capitalize() for w in s.split(" "))
    return s


def us_place(city: str, state: str) -> str:
    city = _nice_case(city).strip(" ,-")
    st = state.upper() if state.upper() in US_STATES else _STATE_BY_NAME.get(state.strip().lower(), "")
    if city and st:
        return f"{city}, {st}, United States"
    if st:
        return f"{US_STATES[st]}, {st}, United States"
    return f"{city}, United States" if city else "United States"


_ST_ZIP_RE = re.compile(r"^\s*([A-Z]{2})(?:\s+\d{5}(?:-\d{4})?)?\s*$")
_CITY_DASH_ST_RE = re.compile(r"^\s*([A-Za-z .'-]+?)\s*-\s*([A-Z]{2})\s*$")  # 'Boston-MA'
_ST_DASH_CITY_RE = re.compile(r"^\s*([A-Z]{2})\s*-\s*([A-Za-z .'-]+?)\s*$")  # 'MN - Detroit Lakes'


def us_location(text: Any, default_city: str = "", default_state: str = "") -> str:
    """Normalise a US job location to 'City, ST, United States'. Handles 'Seattle, WA', 'Boston-MA',
    'MN - Detroit Lakes', '3001 Archer Dr, Chambersburg,PA 17202-7736' and 'New York, New York'. Anything
    else ('34 Locations', 'Statewide', a street address) falls back to the default city/state."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if s:
        for rx, ci, si in ((_CITY_DASH_ST_RE, 1, 2), (_ST_DASH_CITY_RE, 2, 1)):
            m = rx.match(s)
            if m and m.group(si) in US_STATES:
                return us_place(m.group(ci), m.group(si))
        parts = [p.strip() for p in s.split(",")]
        for i in range(1, len(parts)):
            m = _ST_ZIP_RE.match(parts[i])
            st = m.group(1) if m and m.group(1) in US_STATES else _STATE_BY_NAME.get(parts[i].lower(), "")
            city = parts[i - 1]
            if st and city and not re.search(r"\d", city):
                return us_place(city, st)
    return us_place(default_city, default_state) if (default_city or default_state) else ""


def _iso(value: Any) -> str:
    return sources_uk._iso_date(value)


def _rfc822_iso(value: Any) -> str:
    """'Sat, 12 Dec 2026 00:13:55 GMT' or NEOGOV's 'Tue, 05 Jan 2027 16:00:00:0' -> ISO date."""
    s = re.sub(r":\d+$", "", str(value or "").strip())  # NEOGOV adds ':0' milliseconds
    try:
        dt = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        return ""
    return dt.date().isoformat() if dt else ""


def _interval(freq: Any) -> str:
    low = str(freq or "").strip().lower()
    if low.startswith(("hour", "hr")):
        return "per-hour"
    if low.startswith(("day", "daily")):
        return "per-day"
    if low.startswith("week"):
        return "per-week"
    if low.startswith("month"):
        return "per-month"
    return ""


def _pay(lo: Any, hi: Any, currency: str, freq: Any) -> str:
    """Salary label; bi-weekly pay (Houston) is shown as a yearly figure."""
    if str(freq or "").strip().lower().startswith(("biweek", "bi-week")):
        def _x26(v: Any) -> Any:
            try:
                return float(v) * 26
            except (TypeError, ValueError):
                return v
        lo, hi, freq = _x26(lo), _x26(hi), "year"
    return sources.salary_range(lo, hi, currency or "USD", _interval(freq))


# ---------------------------------------------------------------------------
# Parsers (pure: raw payload -> jobs)
# ---------------------------------------------------------------------------

_NYC_BOROUGHS = (
    ("Brooklyn", r"\bbrooklyn\b|\bbklyn\b"),
    ("Bronx", r"\bbronx\b"),
    ("Staten Island", r"\bstaten\s+island\b|\bs\.?\s?i\.?,?\s+n\.?y"),
    ("Queens", r"\bqueens\b|\bqns\b|\bl\.?\s?i\.?\s+city\b|long island city|\bjamaica\b|\bcorona\b|\bflushing\b|"
               r"\bastoria\b|\bwoodside\b|\bfar rockaway\b|\bridgewood\b|\belmhurst\b"),
)
_POST_UNTIL_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")


def _nyc_borough(address: str) -> str:
    low = address.lower()
    return next((name for name, rx in _NYC_BOROUGHS if re.search(rx, low)), "")


def parse_nyc_jobs(data: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("job_id") or not raw.get("business_title"):
            continue
        job_id = str(raw["job_id"]).strip()
        if job_id in seen:
            continue
        seen.add(job_id)
        title = _nice_case(raw.get("business_title"))
        civil = _nice_case(raw.get("civil_service_title"))
        agency = _nice_case(raw.get("agency"))
        borough = _nyc_borough(str(raw.get("work_location") or ""))
        where = f"{borough}, New York, NY, United States" if borough else "New York, NY, United States"
        closes = ""
        m = _POST_UNTIL_RE.match(str(raw.get("post_until") or "").strip())
        if m:
            try:
                closes = datetime.datetime.strptime(f"{m.group(1)}-{m.group(2).title()}-{m.group(3)}",
                                                    "%d-%b-%Y").date().isoformat()
            except ValueError:
                closes = ""
        hours = {"F": "Full-time", "P": "Part-time"}.get(str(raw.get("full_time_part_time_indicator") or ""), "")
        desc = " · ".join(x for x in (civil, raw.get("job_category"), raw.get("career_level"), hours,
                                       _nice_case(raw.get("division_work_unit"))) if x)
        # match on the civil service title too: 'Exemptions Processor' is a PRINCIPAL ADMINISTRATIVE ASSOC job
        match = f"{title} ({civil})" if civil and civil.lower() not in title.lower() else ""
        out.append(sources_uk._job(
            id=f"nyc-{job_id}", title=title, company=f"NYC {agency}" if agency else "City of New York",
            location=where,
            salary=_pay(raw.get("salary_range_from"), raw.get("salary_range_to"), "USD", raw.get("salary_frequency")),
            url=f"https://cityjobs.nyc.gov/job/{urllib.parse.quote(job_id)}", description=_short(desc),
            created=_iso(raw.get("posting_date")), closes=closes, source="NYC Jobs", match_text=match,
        ))
    return out


_ITEM_RE = re.compile(rb"<item\b.*?</item>", re.S)
_NEOGOV_CLASS_RE = re.compile(r"\s+\d{4}$")  # LA City: 'Event Attendant 3172' (class code)
_NEOGOV_NS = "{http://www.neogov.com/namespaces/JobListing}"


def _town_in(text: str, towns: tuple) -> str:
    low = text.lower()
    return next((t for t in towns if re.search(rf"(?<![a-z]){re.escape(t.lower())}(?![a-z])", low)), "")


def parse_neogov_rss(payload: bytes | str, agency: str, employer: str, city: str, state: str,
                     towns: tuple = ()) -> list[dict[str, str]]:
    """governmentjobs.com RSS. The payload may be cut short (FEED_MAX_BYTES): only whole <item>s are read."""
    raw_bytes = payload.encode("utf-8") if isinstance(payload, str) else (payload or b"")
    out = []
    for chunk in _ITEM_RE.findall(raw_bytes):
        try:
            item = ET.fromstring(chunk)
        except ET.ParseError:
            continue

        def get(tag: str, ns: bool = True) -> str:
            return (item.findtext(f"{_NEOGOV_NS}{tag}" if ns else tag) or "").strip()

        title, link = _nice_case(get("title", False)), get("link", False)
        if agency == "lacity":
            title = _NEOGOV_CLASS_RE.sub("", title).strip()
        if not title or not link:
            continue
        where_text = get("location")
        town = _town_in(where_text, ((city,) if city else ()) + tuple(towns)) or city
        kind = get("jobType")
        dept = get("department")
        desc = " · ".join(x for x in (kind, dept) if x)
        body = _clean_text(get("description", False))
        out.append(sources_uk._job(
            id=f"neogov-{agency}-{get('jobId') or link.rsplit('/', 1)[-1]}", title=title, company=employer,
            location=us_place(town, state),
            salary=_pay(get("minimumSalary"), get("maximumSalary"), get("salaryCurrency"), get("salaryInterval")),
            url=link, description=_short(f"{desc}. {body}" if desc and body else desc or body),
            created=_rfc822_iso(get("advertiseFromDate")) or _rfc822_iso(get("pubDate", False)),
            closes=_rfc822_iso(get("advertiseToDateTime")) if get("continuous").lower() != "yes" else "",
            source=f"{employer} (governmentjobs.com)",
        ))
    return out


def parse_calgary(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("job_opening_id"):
            continue
        url = str(raw.get("job_description") or "")
        out.append(sources_uk._job(
            id=f"calgary-{raw['job_opening_id']}", title=raw.get("title"), company="City of Calgary",
            location="Calgary, AB, Canada", url=url if url.startswith("http") else "https://www.calgary.ca/careers.html",
            description=_short(raw.get("area")), created="", closes=_iso(raw.get("closing_date")),
            source="City of Calgary (open data)",
        ))
    return out


def parse_edmonton(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("url"):
            continue
        url = re.sub(r"\?utm_[^#]*$", "", str(raw["url"]))
        city = str(raw.get("city") or "Edmonton").strip()
        out.append(sources_uk._job(
            id=f"edmonton-{raw.get('reqid') or raw.get('reference_number')}", title=raw.get("title"),
            company=raw.get("company") or "City of Edmonton", location=f"{city}, AB, Canada", url=url,
            description=_short(" · ".join(str(raw.get(k)) for k in ("job_type", "category") if raw.get(k))),
            created=_iso(raw.get("posted_date")), source="City of Edmonton (open data)",
        ))
    return out


def parse_workday_us(data: Any, company: str, host: str, site: str, city: str = "", state: str = "",
                     today: datetime.date | None = None) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobPostings") or []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("externalPath"):
            continue
        path = str(raw["externalPath"])
        ref = next((str(b) for b in raw.get("bulletFields") or [] if b), "") or path.rsplit("_", 1)[-1]
        where = us_location(raw.get("locationsText"), city, state) or "United States"
        out.append(sources_uk._job(
            id=f"wdus-{site}-{ref}", title=raw.get("title"), company=company, location=where,
            url=f"https://{host}/en-US/{site}{path}", description="",
            created=sources_uk._date_from_words(raw.get("postedOn"), today), source=f"{company} careers",
        ))
    return out


# ---------------------------------------------------------------------------
# Fetchers (one request each)
# ---------------------------------------------------------------------------

def fetch_nyc_jobs() -> list[dict[str, str]]:
    url = NYC_JOBS_URL + "?" + urllib.parse.urlencode({
        "$select": NYC_JOBS_FIELDS, "$where": "posting_type='External'", "$order": "posting_date DESC",
        "$limit": NYC_JOBS_LIMIT})
    return parse_nyc_jobs(_get_json("nyc-jobs", url))


def fetch_neogov(agency: str, employer: str, city: str, state: str, towns: tuple = ()) -> list[dict[str, str]]:
    url = "https://www.governmentjobs.com/SearchEngine/JobsFeed?" + urllib.parse.urlencode({"agency": agency})
    payload = _request(f"neogov:{agency}", url, "application/rss+xml, application/xml, text/xml",
                       max_bytes=FEED_MAX_BYTES)
    return parse_neogov_rss(payload, agency, employer, city, state, towns)


def fetch_neogov_all(agencies: tuple | None = None, gap: float | None = None) -> list[dict[str, str]]:
    """All agency feeds, one after another (the site stops answering a burst of parallel calls). An agency that
    fails keeps its jobs from the last pull; a timeout or 429/403 ends this run so the site is left alone."""
    previous = sources_uk._previous_jobs("neogov")
    out: list[dict[str, str]] = []
    stop = False
    for i, (agency, employer, city, state, towns) in enumerate(NEOGOV_AGENCIES if agencies is None else agencies):
        if not stop:
            if i:
                time.sleep(NEOGOV_GAP_SECONDS if gap is None else gap)
            try:
                out.extend(fetch_neogov(agency, employer, city, state, towns))
                continue
            except sources_uk.SourceBlocked:
                stop = True
            except (TimeoutError, urllib.error.URLError) as exc:
                LOGGER.warning("governmentjobs.com feed failed: %s %s", agency, type(exc).__name__)
                stop = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
            except (OSError, ValueError) as exc:
                LOGGER.warning("governmentjobs.com feed failed: %s %s", agency, type(exc).__name__)
        prefix = f"neogov-{agency}-"
        out.extend(j for j in previous if str(j.get("id", "")).startswith(prefix))
    if not out and stop:
        raise sources_uk.SourceBlocked("neogov")  # nothing at all: keep the old index entry as it is
    return sources_uk._unique(out)


def fetch_board_us(ats: str, slug: str, company: str) -> list[dict[str, str]]:
    template, parser = sources._ATS[ats]
    data = _get_json(f"{ats}:{slug}", template.format(slug=urllib.parse.quote(slug, safe=".-_")))
    return parser(data, company, slug)


def fetch_sr_us(slug: str, company: str, city: str = "") -> list[dict[str, str]]:
    params: dict[str, Any] = {"limit": 100, "country": "us"}
    if city:
        params["city"] = city
    url = (f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings?"
           + urllib.parse.urlencode(params))
    data = _get_json(f"sr:{slug}", url)
    if isinstance(data, dict) and isinstance(data.get("content"), list):
        # SmartRecruiters answers 200 for any slug: keep only postings that really belong to this company.
        data = {**data, "content": [r for r in data["content"] if isinstance(r, dict) and str(
            ((r.get("company") or {}).get("identifier")) or slug).lower() == slug.lower()]}
    return sources.parse_smartrecruiters(data, company, slug)


def fetch_canada(key: str, url: str) -> list[dict[str, str]]:
    data = _get_json(f"opendata:{key}", url)
    jobs = parse_calgary(data) if key == "calgary" else parse_edmonton(data)
    # Calgary gives no posted date: use the day we first saw the job (kept across refreshes)
    seen = {j["id"]: j.get("created") for j in sources_uk._previous_jobs(f"opendata:{key}")}
    today = datetime.date.today().isoformat()
    for j in jobs:
        if not j.get("created"):
            j["created"] = seen.get(j["id"]) or today
    return jobs


def fetch_workday_us(key: str, company: str, host: str, tenant: str, site: str, search: str = "",
                     city: str = "", state: str = "") -> list[dict[str, str]]:
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    data = _post_json(f"workday:{host}", url, {"limit": 20, "offset": 0, "searchText": search, "appliedFacets": {}})
    fresh = parse_workday_us(data, company, host, site, city, state)
    kept = sources_uk._still_open(sources_uk._previous_jobs(f"workday-us:{key}"), max_age_days=WORKDAY_KEEP_DAYS)
    return sources_uk._unique(fresh + kept)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def index_tasks() -> list[tuple[str, str, Callable[[], list[dict[str, str]]], float]]:
    """(feed key, label, fn, min refresh interval) for sources._index_tasks."""
    tasks: list[tuple[str, str, Callable[[], list[dict[str, str]]], float]] = [
        ("nyc-jobs", "NYC Jobs", fetch_nyc_jobs, NYC_REFRESH_SECONDS),
    ]
    if sources_uk.UNPUBLISHED_SOURCES:  # governmentjobs.com's terms ban scraping: grey, behind the same switch
        tasks.append(("neogov", "governmentjobs.com", fetch_neogov_all, GOV_REFRESH_SECONDS))
    for ats, slug, company in US_BOARDS:
        tasks.append((f"{ats}-us:{slug}", f"{sources._ATS_LABEL[ats]} · {company}",
                      (lambda a=ats, s=slug, c=company: fetch_board_us(a, s, c)), BOARD_REFRESH_SECONDS))
    for slug, company, city in SR_US_PULLS:
        tasks.append((f"smartrecruiters-us:{slug}:{city or 'us'}", f"SmartRecruiters · {company}",
                      (lambda s=slug, c=company, ci=city: fetch_sr_us(s, c, ci)), BOARD_REFRESH_SECONDS))
    for key, label, url in CANADA_FEEDS:
        tasks.append((f"opendata:{key}", label, (lambda k=key, u=url: fetch_canada(k, u)), CANADA_REFRESH_SECONDS))
    if sources_uk.UNPUBLISHED_SOURCES:  # the one switch for unpublished careers-site endpoints (UK and US)
        for key, company, host, tenant, site, search, city, state in WORKDAY_US:
            tasks.append((f"workday-us:{key}", f"{company} careers",
                          (lambda k=key, co=company, h=host, t=tenant, si=site, q=search, c=city, s=state:
                           fetch_workday_us(k, co, h, t, si, q, c, s)), WORKDAY_REFRESH_SECONDS))
    return tasks
