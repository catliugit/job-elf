"""
UK non-tech job sources for Job Elf (stdlib only, free, no key, no sign-up).

These widen Job Elf beyond tech/startup boards so nurses, carers, teachers, retail, hospitality, security
and warehouse job seekers get real results. All feed the background index in sources.py (registered from
sources._index_tasks), and every job has the sources._job shape incl. `created` (posted date, ISO) and,
where the source has it, `closes` (closing date, ISO).

Published / documented sources:
  - NHS Jobs XML search (Crown copyright public feed). Attribute "NHS Jobs", link to the advert.
    Also a query-time source for health roles (one call per search, cached), see nhs_live_search.
  - Teaching Vacancies API (DfE, Open Government Licence v3).
  - SmartRecruiters Posting API: keyword pulls for big UK hospitality employers (parse_smartrecruiters).
  - Teamtailor RSS / Pinpoint JSON public job boards for a few UK employers.
  - University vacancy RSS feeds (Stonefish "rss/rss.aspx", published by each university for syndication).
Unpublished careers-site endpoints (the JSON each employer's own careers site calls). Kept low-rate: one
small fetch per employer per refresh, cached in the index, skipped for hours after a 429/403, and all
switched off with ONE flag: UNPUBLISHED_SOURCES (env JOB_ELF_UNPUBLISHED_SOURCES=off):
  - Oracle Recruiting Cloud CE REST: M&S, Morrisons, Sainsbury's/Argos, Next
  - Workday CXS: Asda, John Lewis & Waitrose
  - Amazon Jobs JSON (UK warehouse/operations)

Politeness: clear User-Agent, timeouts <= 8s, small page counts, long refresh intervals. Only the role and
place words of a search are ever sent (to NHS Jobs for the query-time search); never user/CV data.
Logs only source names and error types.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

import sources
from jobs import _clean_text

LOGGER = logging.getLogger("job_elf.sources_uk")

USER_AGENT = "JobElf/1.0 (job search agent)"
TIMEOUT_SECONDS = 8.0
UK_DESC_MAX = 600  # keep the index (and its snapshot) small: thousands of jobs here

# The single switch for the unpublished careers-site endpoints (Oracle, Workday, Amazon, NEOGOV and the grey feeds in
# sources_more). OFF unless JOB_ELF_UNPUBLISHED_SOURCES=on: a missing setting must never turn them on (rc1 review).
UNPUBLISHED_SOURCES = os.environ.get("JOB_ELF_UNPUBLISHED_SOURCES", "off").strip().lower() in (
    "1", "on", "true", "yes")

NHS_REFRESH_SECONDS = 3 * 3600.0
TV_REFRESH_SECONDS = 12 * 3600.0
UNI_REFRESH_SECONDS = 12 * 3600.0
EMPLOYER_REFRESH_SECONDS = 3 * 3600.0
WORKDAY_REFRESH_SECONDS = 6 * 3600.0
BLOCK_SECONDS = 6 * 3600.0  # after a 429/403, leave that source alone this long

NHS_KEYWORDS = ("nurse", "healthcare assistant", "care assistant", "support worker", "midwife", "pharmacy",
                "physiotherapist", "occupational therapist", "paramedic", "administrator")
NHS_PAGES = 2
NHS_PAGE_SIZE = 100  # the feed's `limit` parameter (default 10): 100 jobs per call, so far fewer calls per job
# Big English/Welsh cities get their own small pull, so a city search finds local NHS jobs in the index.
NHS_CITIES = ("London", "Manchester", "Birmingham", "Leeds", "Liverpool", "Bristol", "Sheffield", "Newcastle",
              "Nottingham", "Leicester", "Cardiff", "Southampton", "Coventry", "Bradford", "Hull", "Plymouth",
              "Brighton", "Oxford")
NHS_CITY_KEYWORDS = ("nurse", "care assistant", "support worker", "administrator")
NHS_CITY_DISTANCE_MILES = 10
TV_MAX_PAGES = 60  # about 100 per page, newest first (52 pages in all, Dec 2026): the whole feed

SR_KEYWORD_PULLS = (  # (slug, company, keyword[, pages]): pages of up to 100 UK jobs each (default 1)
    # Greene King has ~850 UK chef, ~1,800 kitchen and ~1,250 bar jobs (Dec 2026): a few pages each
    ("GreeneKing", "Greene King", "chef", 5),
    ("GreeneKing", "Greene King", "bar", 3),
    ("GreeneKing", "Greene King", "kitchen", 3),
    ("GreeneKing", "Greene King", "manager"),
    ("Aramark", "Aramark", "chef"),
    # front-of-house and catering crew (waiters, bar staff, baristas): the commonest hospitality searches
    ("GreeneKing", "Greene King", "team member", 3),
    ("GreeneKing", "Greene King", "waiting"),
    ("Aramark", "Aramark", "barista"),
    ("Aramark", "Aramark", "catering assistant"),
    # security officers and door staff (about 100 UK jobs, checked Dec 2026)
    ("Securitas", "Securitas", "security"),
)
ORACLE_EMPLOYERS = (  # (key, company, host, site)
    ("ms", "M&S", "fa-eqid-saasfaprod1.fa.ocs.oraclecloud.com", "CX_1"),
    ("morrisons", "Morrisons", "eicg.fa.em2.oraclecloud.com", "MorrisonsJobs"),
    ("sainsburys", "Sainsbury's / Argos", "hdhe.fa.em3.oraclecloud.com", "CX"),
    ("next", "Next", "ekeq.fa.em2.oraclecloud.com", "CX_3001"),
)
WORKDAY_EMPLOYERS = (  # (key, company, host, tenant, site)
    ("asda", "Asda", "asda.wd103.myworkdayjobs.com", "asda", "AsdaJobs"),
    ("jlp", "John Lewis & Waitrose", "jlp.wd3.myworkdayjobs.com", "jlp", "JLPjobs_careers"),
)
AMAZON_QUERY = "warehouse"
TEAMTAILOR_BOARDS = (("pret", "Pret A Manger"), ("huel", "Huel"), ("atis", "Atis"), ("yonder", "Yonder"),
                     ("pizzapilgrims", "Pizza Pilgrims"),  # checked live Dec 2026
                     # retail (UK stores) and Oatly (mostly US/EU), checked live 14 Dec 2026: 33, 21, 20 jobs
                     ("whitestuff", "White Stuff"), ("jojomamanbebe", "JoJo Maman Bébé"), ("oatly", "Oatly"))
# University vacancy RSS (Stonefish): (host, employer, city). Only feeds that listed jobs when checked (Dec 2026).
UNI_RSS = (
    ("jobs.leeds.ac.uk", "University of Leeds", "Leeds"),
    ("jobs.nottingham.ac.uk", "University of Nottingham", "Nottingham"),
    ("www.bath.ac.uk/jobs", "University of Bath", "Bath"),
    ("jobs.royalholloway.ac.uk", "Royal Holloway, University of London", "Egham"),
    ("jobs.soton.ac.uk", "University of Southampton", "Southampton"),
    ("jobs.surrey.ac.uk", "University of Surrey", "Guildford"),
    ("jobs.aston.ac.uk", "Aston University", "Birmingham"),
    ("jobs.lincoln.ac.uk", "University of Lincoln", "Lincoln"),
    ("jobs.lancashire.ac.uk", "University of Lancashire (UCLan)", "Preston"),  # was jobs.uclan.ac.uk (redirects)
    ("hr-jobs.lancs.ac.uk", "Lancaster University", "Lancaster"),
    ("jobs.derby.ac.uk", "University of Derby", "Derby"),
    ("jobs.cumbria.ac.uk", "University of Cumbria", "Carlisle"),
    ("jobs.bcu.ac.uk", "Birmingham City University", "Birmingham"),
    ("jobs.mdx.ac.uk", "Middlesex University", "London"),
    ("jobs.staffs.ac.uk", "Staffordshire University", "Stoke-on-Trent"),
    ("jobs.brighton.ac.uk", "University of Brighton", "Brighton"),
    ("jobs.edgehill.ac.uk", "Edge Hill University", "Ormskirk"),
    ("jobs.bradford.ac.uk", "University of Bradford", "Bradford"),
    ("jobs.gold.ac.uk", "Goldsmiths, University of London", "London"),
    ("jobs.chester.ac.uk", "University of Chester", "Chester"),
    ("jobs.yorksj.ac.uk", "York St John University", "York"),
    ("jobs.bolton.ac.uk", "University of Bolton", "Bolton"),
    ("jobs.uel.ac.uk", "University of East London", "London"),
    ("jobs.kent.ac.uk", "University of Kent", "Canterbury"),
    ("jobs.gre.ac.uk", "University of Greenwich", "London"),
)
PINPOINT_BOARDS = (("crisis", "Crisis"),
                   # home care, retail, EV charging; checked live 14 Dec 2026: 277, 27, 9, 17 UK jobs.
                   # Not added: mariecurie / nspcc serve Pinpoint's demo board (no real jobs).
                   ("helpinghands", "Helping Hands"), ("homeinstead", "Home Instead"), ("lush", "Lush"),
                   ("pod-point", "Pod Point"))
PINPOINT_DEMO_TITLE = "head of dei - uk"  # Pinpoint serves demo postings for unknown boards

_BLOCKED_UNTIL: dict[str, float] = {}
_BLOCK_LOCK = threading.Lock()


class SourceBlocked(Exception):
    """The source said 429/403 (or is cooling down after one): skip it, keep the old index entries."""


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _check_block(key: str) -> None:
    with _BLOCK_LOCK:
        until = _BLOCKED_UNTIL.get(key, 0.0)
    if until > time.time():
        raise SourceBlocked(key)


def _request(key: str, url: str, timeout: float, accept: str, body: bytes | None = None) -> bytes:
    _check_block(key)
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=min(timeout, TIMEOUT_SECONDS)) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            with _BLOCK_LOCK:
                _BLOCKED_UNTIL[key] = time.time() + BLOCK_SECONDS
            LOGGER.warning("source blocked us (%s): %s, pausing it", exc.code, key)
            raise SourceBlocked(key) from exc
        raise


def _get_json(key: str, url: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    return json.loads(_request(key, url, timeout, "application/json").decode("utf-8"))


def _post_json(key: str, url: str, payload: dict, timeout: float = TIMEOUT_SECONDS) -> Any:
    return json.loads(_request(key, url, timeout, "application/json", json.dumps(payload).encode()).decode("utf-8"))


def _get_xml(key: str, url: str, timeout: float = TIMEOUT_SECONDS) -> bytes:
    return _request(key, url, timeout, "application/xml, text/xml")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _short(value: Any, limit: int = UK_DESC_MAX) -> str:
    text = _clean_text(_clean_text(value))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


# Postcode district -> the city people search for, so "Tottenham, N15 4RH" is found for "London". Only the
# districts inside (or right next to) that city: BS22 is Weston-super-Mare, not Bristol; LS29 is Ilkley.
def _districts(*spans: Any) -> frozenset:
    out: set[int] = set()
    for span in spans:
        lo, hi = span if isinstance(span, tuple) else (span, span)
        out.update(range(lo, hi + 1))
    return frozenset(out)


_ALL = None  # every district in the area
_POSTCODE_CITY: dict[str, tuple[str, frozenset | None]] = {
    **{a: ("London", _ALL) for a in ("E", "EC", "N", "NW", "SE", "SW", "W", "WC")},
    "M": ("Manchester", _districts((1, 46))), "B": ("Birmingham", _districts((1, 48))),
    "L": ("Liverpool", _districts((1, 38))), "G": ("Glasgow", _districts((1, 53))),
    "LS": ("Leeds", _districts((1, 28))), "BS": ("Bristol", _districts((1, 16))),
    "S": ("Sheffield", _districts((1, 14))), "NG": ("Nottingham", _districts((1, 16))),
    "NE": ("Newcastle", _districts((1, 15))), "EH": ("Edinburgh", _districts((1, 17))),
    "CF": ("Cardiff", _districts((3, 5), (10, 11), (14, 15), (23, 24))), "LE": ("Leicester", _districts((1, 5))),
    "CV": ("Coventry", _districts((1, 6))), "BN": ("Brighton", _districts((1, 3))),
    "SO": ("Southampton", _districts((14, 19))), "PL": ("Plymouth", _districts((1, 9))),
    "AB": ("Aberdeen", _districts((10, 25))), "DD": ("Dundee", _districts((1, 5))),
    "PO": ("Portsmouth", _districts((1, 6))), "NR": ("Norwich", _districts((1, 7))),
    "BD": ("Bradford", _districts((1, 10))), "HU": ("Hull", _districts((1, 9))),
    "WV": ("Wolverhampton", _districts((1, 14))), "DE": ("Derby", _districts((1, 3), (21, 24))),
    "OX": ("Oxford", _districts((1, 4))), "CB": ("Cambridge", _districts((1, 5))),
    "YO": ("York", _districts(1, 10, (23, 26), (30, 31))), "RG": ("Reading", _districts((1, 6), (30, 31))),
    "MK": ("Milton Keynes", _districts((1, 15))), "EX": ("Exeter", _districts((1, 4))),
    "SA": ("Swansea", _districts((1, 8))), "BT": ("Belfast", _districts((1, 17))),
}
_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2})(\d[A-Z\d]?)\s*(\d[A-Z]{2})\b")


def uk_location(*parts: Any) -> str:
    """'Tottenham', 'N15 4RH' -> 'Tottenham, London N15 4RH, United Kingdom'. Always ends with the country so
    location filters see it as a UK job; adds the city of a big-city postcode area if it's missing."""
    bits = [str(p).strip() for p in parts if p and str(p).strip()]
    text = ", ".join(dict.fromkeys(bits))
    m = _POSTCODE_RE.search(text.upper())
    if m:
        city, districts = _POSTCODE_CITY.get(m.group(1), ("", frozenset()))
        district = int(re.match(r"\d+", m.group(2)).group(0))
        if city and (districts is _ALL or district in districts) and not re.search(rf"\b{city}\b", text, re.I):
            start = m.start()
            text = f"{text[:start]}{city} {text[start:]}"
    if not re.search(r"\b(united kingdom|uk|england|scotland|wales|northern ireland)\s*$", text, re.I):
        text = f"{text}, United Kingdom" if text else "United Kingdom"
    return text


_MONEY_RE = re.compile(r"£\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?", re.I)


def money_label(text: Any) -> str:
    """'£33262.00 to £36027.00' -> '£33k–£36k'; '£12.21 to £12.60 an hour' -> '£12.21–£12.60 an hour';
    text with no amount (e.g. 'MPR', 'Depending on experience') is kept short as it is."""
    raw = _clean_text(text)
    nums = []
    for amount, k in _MONEY_RE.findall(raw):
        try:
            n = float(amount.replace(",", ""))
        except ValueError:
            continue
        nums.append(n * 1000 if k else n)
    if not nums:
        return raw[:40]
    lo, hi = min(nums), max(nums)
    if hi < 200:  # hourly
        label = f"£{lo:.2f}" if lo == hi else f"£{lo:.2f}–£{hi:.2f}"
        return f"{label} an hour"
    return sources.salary_range(lo, hi, "GBP")


_PAY_SPAN_RE = re.compile(r"£\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?(?:\s*(?:-|–|to|and)\s*£?\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?)?", re.I)
_HOURLY_CTX_RE = re.compile(r"^\s*(?:per hour|an hour|p/?h\b|ph\b|/\s*h(?:ou)?r|hourly)", re.I)


def tv_pay_label(text: Any) -> str:
    """School pay text mixes full-time-equivalent, actual (part-time, term-time) and hourly amounts:
    '£25,219.00 Annually (FTE) Actual salary is £5,862 per annum' -> '£6k a year (part-time pay)';
    '£25,614.00 Annually (FTE)' -> '£26k (full-time rate)'; 'FTE £13.28 per hour' -> '£13.28 an hour'.
    Never a min/max across different kinds of amount ('£1k–£29k')."""
    raw = _clean_text(text)
    spans = []
    prev_end = 0
    for m in _PAY_SPAN_RE.finditer(raw):
        try:
            lo = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
            hi = float(m.group(3).replace(",", "")) * (1000 if m.group(4) else 1) if m.group(3) else lo
        except ValueError:
            continue
        before = raw[max(prev_end, m.start() - 30):m.start()]
        after = re.split(r"[)£;\n]", raw[m.end():m.end() + 30], maxsplit=1)[0]
        prev_end = m.end()
        lo, hi = min(lo, hi), max(lo, hi)
        if _HOURLY_CTX_RE.search(raw[m.end():m.end() + 12]) or hi < 200:
            kind = "hour"
        elif hi < 1000:
            continue  # 'scale point 20', a stray number: never pay
        elif re.search(r"\bactual\b", before + " " + after, re.I) or re.search(r"pro[- ]?rat", before, re.I):
            kind = "actual"
        elif re.search(r"\bFTE\b|full[- ]time equivalent", before + " " + after, re.I):
            kind = "fte"
        else:
            kind = "year"
        spans.append((kind, lo, hi))
    if not spans:
        return money_label(raw)
    by = {k: next((s for s in spans if s[0] == k), None) for k in ("actual", "year", "fte", "hour")}
    if by["actual"]:
        _, lo, hi = by["actual"]
        full = next((s for s in spans if s[0] in ("fte", "year") and s[2] > hi * 1.1), None)
        return sources.salary_range(lo, hi, "GBP") + (" a year (part-time pay)" if full else "")
    if by["year"]:
        return sources.salary_range(by["year"][1], by["year"][2], "GBP")
    if by["hour"]:
        _, lo, hi = by["hour"]
        return (f"£{lo:.2f}" if lo == hi else f"£{lo:.2f}–£{hi:.2f}") + " an hour"
    return sources.salary_range(by["fte"][1], by["fte"][2], "GBP") + " (full-time rate)"


def _iso_date(value: Any) -> str:
    s = str(value or "").strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}:\d{2}))?", s)
    if not m:
        return ""
    return f"{m.group(1)}T{m.group(2)}Z" if m.group(2) else m.group(1)


def _date_from_words(text: Any, today: datetime.date | None = None) -> str:
    """'December  3, 2026' -> '2026-12-03'; Workday 'Posted 3 Days Ago' / 'Posted Today' -> ISO date."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    try:
        return datetime.datetime.strptime(s, "%B %d, %Y").date().isoformat()
    except ValueError:
        pass
    today = today or datetime.date.today()
    low = s.lower()
    if "today" in low:
        return today.isoformat()
    if "yesterday" in low:
        return (today - datetime.timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*days?\s+ago", low)
    if m:
        return (today - datetime.timedelta(days=int(m.group(1)))).isoformat()
    return ""


def _job(**fields: Any) -> dict[str, str]:
    job = sources._job(**fields)
    if fields.get("closes"):
        job["closes"] = str(fields["closes"])
    return job


# ---------------------------------------------------------------------------
# Parsers (pure: raw payload -> jobs)
# ---------------------------------------------------------------------------

def _xml_text(node: ET.Element | None, tag: str) -> str:
    if node is None:
        return ""
    child = node.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse_nhs_xml(payload: bytes | str) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return []
    out = []
    for vac in root.iter("vacancyDetails"):
        title, url = _xml_text(vac, "title"), _xml_text(vac, "url")
        if not title or not url:
            continue
        locs = [(loc.text or "").strip() for loc in vac.iter("location") if loc.text and loc.text.strip()]
        kind = _xml_text(vac, "type")
        desc = _xml_text(vac, "description")
        out.append(_job(
            id=f"nhs-{_xml_text(vac, 'id') or _xml_text(vac, 'reference')}", title=re.sub(r"\s+", " ", title),
            company=_xml_text(vac, "employer"), location=uk_location(locs[0] if locs else ""),
            salary=money_label(_xml_text(vac, "salary")), url=url,
            description=_short(" · ".join(x for x in (kind, desc) if x)),
            created=_iso_date(_xml_text(vac, "postDate")), closes=_iso_date(_xml_text(vac, "closeDate")),
            source="NHS Jobs",
        ))
    return out


_TV_PAY = {"mpr": "Main pay range (MPR)", "upr": "Upper pay range (UPR)", "mpr/upr": "MPR / UPR"}


def _tv_places(job_location: Any) -> list[str]:
    items = job_location if isinstance(job_location, list) else [job_location]
    places = []
    for item in items:
        addr = (item or {}).get("address") if isinstance(item, dict) else None
        if isinstance(addr, dict):
            parts = [addr.get("addressLocality"), addr.get("postalCode")]
            places.append(", ".join(str(p).strip() for p in parts if p and str(p).strip()))
    return [p for p in places if p]


def parse_teaching_vacancies(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("data") or []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("url"):
            continue
        places = _tv_places(raw.get("jobLocation"))
        location = uk_location(places[0]) if len(places) == 1 else uk_location(*places[:2]) if places else "United Kingdom"
        pay = ((raw.get("baseSalary") or {}).get("value") or {}).get("value") if isinstance(raw.get("baseSalary"), dict) else ""
        salary = tv_pay_label(pay)
        salary = _TV_PAY.get(salary.lower(), salary)
        org = raw.get("hiringOrganization") or {}
        kinds = ", ".join(str(k).replace("_", " ").lower() for k in raw.get("employmentType") or [] if k)
        cat = str(raw.get("occupationalCategory") or "").replace("_", " ")
        slug = str(raw["url"]).rstrip("/").rsplit("/", 1)[-1]
        out.append(_job(
            id=f"tv-{slug}", title=raw.get("title"), company=org.get("name") if isinstance(org, dict) else "",
            location=location, salary=salary, url=raw.get("url"),
            description=_short(" · ".join(x for x in (cat, kinds, _clean_text(raw.get("description"))) if x)),
            created=_iso_date(raw.get("datePosted")), closes=_iso_date(raw.get("validThrough")),
            source="Teaching Vacancies",
        ))
    return out


_REQ_CODE_RE = re.compile(r"\s*\((?:[A-Z]{0,3}\d{4,})\)\s*$")


def parse_oracle_ce(data: Any, company: str, host: str, site: str) -> list[dict[str, str]]:
    items = (data or {}).get("items") or []
    reqs = (items[0] or {}).get("requisitionList") or [] if items and isinstance(items[0], dict) else []
    out = []
    for raw in reqs:
        if not isinstance(raw, dict) or not raw.get("Id") or not raw.get("Title"):
            continue
        if raw.get("PrimaryLocationCountry") and raw.get("PrimaryLocationCountry") != "GB":
            continue  # M&S lists Ireland, Next lists Ireland, Sainsbury's lists Hong Kong sourcing...
        title = _REQ_CODE_RE.sub("", re.sub(r"\s+", " ", str(raw["Title"]))).strip()
        primary = str(raw.get("PrimaryLocation") or "").strip()
        if not primary or primary.lower() in ("united kingdom", "uk", "gb"):
            # M&S puts the store in the title ('Customer Assistant - Lingerie - Glasgow Silverburn'), but the last
            # part is only a place when it names a town ('Register your Interest - Warehouse Operatives' is not)
            import places
            parts = [p.strip() for p in re.split(r"\s+-\s+", title) if p.strip()]
            primary = parts[-1] if len(parts) > 1 and places.towns_in_text(parts[-1]) else ""
            if not primary:
                towns = places.towns_in_text(title)
                primary = towns[0].title() if towns else ""
            if not primary:
                second = [str((x or {}).get("Name") or "").strip() for x in raw.get("secondaryLocations") or []
                          if isinstance(x, dict)]
                primary = next((x for x in second if x and x.lower() not in ("united kingdom", "uk")), "")
        out.append(_job(
            id=f"orc-{site}-{raw['Id']}", title=title, company=company, location=uk_location(primary),
            url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{urllib.parse.quote(str(raw['Id']))}",
            description=_short(raw.get("ShortDescriptionStr") or raw.get("WorkplaceType") or ""),
            created=_iso_date(raw.get("PostedDate")), source=f"{company} careers",
        ))
    return out


_WD_STORE_CODE_RE = re.compile(r"^(?:[A-Z]{2,8}\s*-\s*)?\d{2,6}\s+")  # Asda: 'EXPPFS - 5163 Crewe Bastford West PFS'


def parse_workday(data: Any, company: str, host: str, site: str,
                  today: datetime.date | None = None) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobPostings") or []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("externalPath"):
            continue
        path = str(raw["externalPath"])
        ref = next((str(b) for b in raw.get("bulletFields") or [] if b), "") or path.rsplit("_", 1)[-1]
        out.append(_job(
            id=f"wd-{site}-{ref}", title=raw.get("title"), company=company,
            location=uk_location(_WD_STORE_CODE_RE.sub("", str(raw.get("locationsText") or ""))),
            url=f"https://{host}/en-GB/{site}{path}",
            description="", created=_date_from_words(raw.get("postedOn"), today), source=f"{company} careers",
        ))
    return out


def parse_amazon(data: Any) -> list[dict[str, str]]:
    out = []
    for raw in (data or {}).get("jobs") or []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("job_path"):
            continue
        if raw.get("country_code") and raw.get("country_code") != "GBR":
            continue
        loc = re.sub(r",?\s*GBR$", "", str(raw.get("normalized_location") or raw.get("city") or ""))
        out.append(_job(
            id=f"amz-{raw.get('id_icims') or raw.get('id')}", title=raw.get("title"), company="Amazon",
            location=uk_location(loc), url="https://www.amazon.jobs" + str(raw["job_path"]),
            description=_short(raw.get("description_short")), created=_date_from_words(raw.get("posted_date")),
            source="Amazon Jobs",
        ))
    return out


_TT_NS = "{https://teamtailor.com/locations}"


def parse_teamtailor_rss(payload: bytes | str, company: str, slug: str) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        title, link = _xml_text(item, "title"), _xml_text(item, "link")
        if not title or not link:
            continue
        loc = item.find(f"{_TT_NS}locations/{_TT_NS}location")
        city = _xml_text(loc, f"{_TT_NS}city") if loc is not None else ""
        zipc = _xml_text(loc, f"{_TT_NS}zip") if loc is not None else ""
        country = _xml_text(loc, f"{_TT_NS}country") if loc is not None else ""
        created = ""
        try:
            created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(
                datetime.datetime.strptime(_xml_text(item, "pubDate"), "%a, %d %b %Y %H:%M:%S %z").timestamp()))
        except ValueError:
            pass
        location = uk_location(city, zipc) if country in ("", "United Kingdom") else ", ".join(x for x in (city, country) if x)
        out.append(_job(
            id=f"tt-{slug}-{_xml_text(item, 'guid') or link}", title=re.sub(r"\s+", " ", title), company=company,
            location=location, url=link, description=_short(_xml_text(item, "description")), created=created,
            source=f"Teamtailor · {company}",
        ))
    return out


def parse_pinpoint(data: Any, company: str, slug: str) -> list[dict[str, str]]:
    rows = (data or {}).get("data") or []
    if any(PINPOINT_DEMO_TITLE in str((r or {}).get("title", "")).lower() for r in rows if isinstance(r, dict)):
        return []  # demo board, not the employer's real jobs
    out = []
    for raw in rows:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("url"):
            continue
        loc = raw.get("location") or {}
        location = uk_location(loc.get("city") or loc.get("name"), loc.get("postal_code")) if isinstance(loc, dict) else ""
        if str(raw.get("workplace_type") or "").lower() == "remote" and "remote" not in location.lower():
            location = f"{location} (Remote)"
        salary = ""
        if raw.get("compensation_visible"):
            salary = sources.salary_range(raw.get("compensation_minimum"), raw.get("compensation_maximum"),
                                          raw.get("compensation_currency") or "GBP", raw.get("compensation_frequency") or "")
        out.append(_job(
            id=f"pp-{slug}-{raw.get('id')}", title=raw.get("title"), company=company, location=location,
            salary=salary, url=raw.get("url"), description=_short(raw.get("description")),
            created=_iso_date(raw.get("published_at") or raw.get("created_at")),
            closes=_iso_date(raw.get("deadline_at")), source=f"Pinpoint · {company}",
        ))
    return out


_STONEFISH_REF_RE = re.compile(r"\s*\(([A-Z0-9][A-Z0-9-]{3,})\)\s*$")  # 'Credit Controller (FAB544226X1)'
_CLOSING_RE = re.compile(r"Closing Date:\s*(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})", re.I)
_SALARY_TEXT_RE = re.compile(r"£\s?\d[\d,.]*(?:\s*(?:-|–|to)\s*£?\s?\d[\d,.]*)?(?:\s*(?:per hour|an hour|/hour|/hr))?", re.I)


def _rfc822_date(value: Any) -> str:
    try:
        return datetime.datetime.strptime(str(value or "").strip(), "%a, %d %b %Y %H:%M:%S %Z").date().isoformat()
    except ValueError:
        return ""


def parse_stonefish_rss(payload: bytes | str, employer: str, city: str, host: str = "") -> list[dict[str, str]]:
    """A university's Stonefish vacancy feed (rss/rss.aspx). No location field: the university's own town."""
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        title, link = re.sub(r"\s+", " ", _xml_text(item, "title")), _xml_text(item, "link")
        if not title or not link:
            continue
        m = _STONEFISH_REF_RE.search(title)
        ref = m.group(1) if m else link.rsplit("=", 1)[-1]
        title = _STONEFISH_REF_RE.sub("", title).strip()
        body = _clean_text(_xml_text(item, "description"))
        closes = ""
        cm = _CLOSING_RE.search(body)
        if cm:
            try:
                closes = datetime.datetime.strptime(cm.group(1), "%d %b %Y").date().isoformat()
            except ValueError:
                closes = ""
        pay = _SALARY_TEXT_RE.search(body)
        category = _xml_text(item, "category")
        out.append(_job(
            id=f"uni-{host or re.sub(r'\W+', '', employer.lower())}-{ref}", title=title, company=employer, location=uk_location(city),
            salary=money_label(pay.group(0)) if pay else "", url=link,
            description=_short(" · ".join(x for x in (category, body) if x)),
            created=_rfc822_date(_xml_text(item, "pubDate")), closes=closes, source=f"{employer} (jobs feed)",
        ))
    return out


# ---------------------------------------------------------------------------
# Fetchers (background index)
# ---------------------------------------------------------------------------

NHS_SEARCH = "https://www.jobs.nhs.uk/api/v1/search_xml"


def fetch_nhs(keywords: tuple = NHS_KEYWORDS, pages: int = NHS_PAGES, cities: tuple = NHS_CITIES,
              city_keywords: tuple = NHS_CITY_KEYWORDS) -> list[dict[str, str]]:
    """England-wide newest jobs for each keyword, plus one page per (big city, keyword)."""
    out: list[dict[str, str]] = []
    searches = [({"keyword": kw, "limit": NHS_PAGE_SIZE}, pages) for kw in keywords]
    searches += [({"keyword": kw, "location": city, "distance": NHS_CITY_DISTANCE_MILES, "limit": NHS_PAGE_SIZE}, 1)
                 for city in cities for kw in city_keywords]
    for params, n_pages in searches:
        for page in range(1, n_pages + 1):
            payload = _get_xml("nhs", f"{NHS_SEARCH}?{urllib.parse.urlencode({**params, 'page': page})}")
            found = parse_nhs_xml(payload)
            out.extend(found)
            m = re.search(rb"<totalPages>(\d+)</totalPages>", payload or b"")
            if not found or (m and page >= int(m.group(1))):
                break
    return _unique(out)


TV_URL = "https://teaching-vacancies.service.gov.uk/api/v1/jobs.json?page={page}"


def fetch_teaching_vacancies(max_pages: int = TV_MAX_PAGES) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    total = max_pages
    for page in range(1, max_pages + 1):
        if page > total:
            break
        try:
            data = _get_json("teaching", TV_URL.format(page=page))
        except Exception:  # noqa: BLE001 - keep the pages we have; a later refresh fills the rest
            if out:
                break
            raise
        out.extend(parse_teaching_vacancies(data))
        try:
            total = min(max_pages, int(((data or {}).get("meta") or {}).get("totalPages") or max_pages))
        except (TypeError, ValueError):
            pass
    # The API's order is not stable inside one posting date, so pages overlap and each pull misses some
    # jobs. Keep still-open jobs from the last pull so the index fills in over a few refreshes.
    return _unique(out + _still_open(_previous_jobs("teaching")))


def _previous_jobs(feed_key: str) -> list[dict[str, str]]:
    with sources._LOCK:
        feed = sources._FEEDS.get(feed_key) or {}
        return list(feed.get("jobs") or [])


def _still_open(jobs: list[dict[str, str]], today: datetime.date | None = None, max_age_days: int = 45) -> list[dict[str, str]]:
    today = today or datetime.date.today()
    keep = []
    for j in jobs:
        closes, created = str(j.get("closes") or "")[:10], str(j.get("created") or "")[:10]
        try:
            if closes and datetime.date.fromisoformat(closes) < today:
                continue
            if created and (today - datetime.date.fromisoformat(created)).days > max_age_days:
                continue
        except ValueError:
            continue
        keep.append(j)
    return keep


def fetch_sr_keyword(slug: str, company: str, keyword: str, pages: int = 1) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for page in range(max(1, pages)):
        params: dict[str, Any] = {"limit": 100, "country": "gb", "q": keyword}
        if page:
            params["offset"] = page * 100
        url = (f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings?"
               + urllib.parse.urlencode(params))
        data = _get_json(f"sr:{slug}", url)
        if isinstance(data, dict) and isinstance(data.get("content"), list):
            # SmartRecruiters answers 200 for any slug: keep only postings that really belong to this company.
            data = {**data, "content": [r for r in data["content"] if isinstance(r, dict) and str(
                ((r.get("company") or {}).get("identifier")) or slug).lower() == slug.lower()]}
        out.extend(sources.parse_smartrecruiters(data, company, slug))
        try:
            if (page + 1) * 100 >= int((data or {}).get("totalFound") or 0):
                break
        except (TypeError, ValueError, AttributeError):
            break
    return _unique(out)


def fetch_oracle(company: str, host: str, site: str) -> list[dict[str, str]]:
    url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
           f"&expand=requisitionList.secondaryLocations"
           f"&finder=findReqs;siteNumber={urllib.parse.quote(site)},limit=100,offset=0,sortBy=POSTING_DATES_DESC")
    return parse_oracle_ce(_get_json(f"oracle:{host}", url), company, host, site)


def fetch_workday(company: str, host: str, tenant: str, site: str) -> list[dict[str, str]]:
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    data = _post_json(f"workday:{host}", url, {"limit": 20, "offset": 0, "searchText": "", "appliedFacets": {}})
    return parse_workday(data, company, host, site)


def fetch_amazon(query: str = AMAZON_QUERY) -> list[dict[str, str]]:
    url = "https://www.amazon.jobs/en/search.json?" + urllib.parse.urlencode(
        {"base_query": query, "country": "GBR", "result_limit": 100, "sort": "recent"})
    return parse_amazon(_get_json("amazon", url))


def fetch_teamtailor(slug: str, company: str) -> list[dict[str, str]]:
    return parse_teamtailor_rss(_get_xml(f"tt:{slug}", f"https://{slug}.teamtailor.com/jobs.rss"), company, slug)


def fetch_pinpoint(slug: str, company: str) -> list[dict[str, str]]:
    return parse_pinpoint(_get_json(f"pp:{slug}", f"https://{slug}.pinpointhq.com/postings.json"), company, slug)


def fetch_uni_rss(host: str, employer: str, city: str) -> list[dict[str, str]]:
    import sources_us  # lazy (sources_us imports this module): its request adds certifi's CAs, some uni sites need them

    payload = sources_us._request(f"uni:{host}", f"https://{host}/rss/rss.aspx", "application/rss+xml, text/xml")
    return parse_stonefish_rss(payload, employer, city, host)


def _unique(jobs: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[str] = set()
    out = []
    for j in jobs:
        if j["id"] in seen:
            continue
        seen.add(j["id"])
        out.append(j)
    return out


def index_tasks() -> list[tuple[str, str, Callable[[], list[dict[str, str]]], float]]:
    """(feed key, label, fn, min refresh interval) for sources._index_tasks."""
    tasks: list[tuple[str, str, Callable[[], list[dict[str, str]]], float]] = [
        ("nhs", "NHS Jobs", fetch_nhs, NHS_REFRESH_SECONDS),
        ("teaching", "Teaching Vacancies", fetch_teaching_vacancies, TV_REFRESH_SECONDS),
    ]
    for slug, company, kw, *more in SR_KEYWORD_PULLS:
        tasks.append((f"smartrecruiters-uk:{slug}:{kw}", f"SmartRecruiters · {company}",
                      (lambda s=slug, c=company, k=kw, n=(more[0] if more else 1): fetch_sr_keyword(s, c, k, n)),
                      EMPLOYER_REFRESH_SECONDS))
    for slug, company in TEAMTAILOR_BOARDS:
        tasks.append((f"teamtailor:{slug}", f"Teamtailor · {company}",
                      (lambda s=slug, c=company: fetch_teamtailor(s, c)), EMPLOYER_REFRESH_SECONDS))
    for slug, company in PINPOINT_BOARDS:
        tasks.append((f"pinpoint:{slug}", f"Pinpoint · {company}",
                      (lambda s=slug, c=company: fetch_pinpoint(s, c)), EMPLOYER_REFRESH_SECONDS))
    for host, employer, city in UNI_RSS:
        tasks.append((f"uni:{host}", employer, (lambda h=host, e=employer, c=city: fetch_uni_rss(h, e, c)),
                      UNI_REFRESH_SECONDS))
    if UNPUBLISHED_SOURCES:
        for key, company, host, site in ORACLE_EMPLOYERS:
            tasks.append((f"oracle:{key}", f"{company} careers",
                          (lambda c=company, h=host, s=site: fetch_oracle(c, h, s)), EMPLOYER_REFRESH_SECONDS))
        for key, company, host, tenant, site in WORKDAY_EMPLOYERS:
            tasks.append((f"workday:{key}", f"{company} careers",
                          (lambda c=company, h=host, t=tenant, s=site: fetch_workday(c, h, t, s)),
                          WORKDAY_REFRESH_SECONDS))
        tasks.append(("amazon", "Amazon Jobs", fetch_amazon, WORKDAY_REFRESH_SECONDS))
    return tasks


# ---------------------------------------------------------------------------
# Query-time NHS search (health roles only; one small call per search, cached)
# ---------------------------------------------------------------------------

_HEALTH_ROLE_RE = re.compile(
    r"\b(nurs\w*|midwi\w*|carer|care|health\w*|hca|pharmac\w*|physio\w*|therapist|paramedic|radiograph\w*|"
    r"sonograph\w*|phlebotom\w*|porter|ward|clinical|clinician|doctor|gp|dental|dentist|dietitian|"
    r"optometrist|psycholog\w*|counsell?or|nhs|hospital|medical|theatre|odp|podiatr\w*|speech)\b", re.I)
NHS_LIVE_CACHE_SECONDS = 20 * 60.0
NHS_LIVE_DISTANCE_MILES = 20
NHS_LIVE_LIMIT = 50  # one call, up to 50 jobs near the town (the feed's default is 10)
_NHS_LIVE_CACHE: dict[tuple[str, str], tuple[float, list[dict[str, str]]]] = {}


def is_health_role(role: str) -> bool:
    return bool(_HEALTH_ROLE_RE.search(role or ""))


def nhs_live_search(role: str, location: str | None, timeout: float = sources.LIVE_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    """NHS Jobs for this role near this place. Only for health/care roles and a real place (England & Wales
    feed): everything else returns [] without a network call."""
    loc = (location or "").strip()
    if not is_health_role(role) or not loc or "remote" in loc.lower():
        return []
    import places

    if places.is_country(loc) and places.canonical_country(loc) != "united kingdom":
        return []
    if not places.is_country(loc) and places.country_of(loc) not in (None, "united kingdom"):
        return []
    key = (" ".join(sources._tokens(role)), loc.lower())
    hit = _NHS_LIVE_CACHE.get(key)
    if hit and time.time() - hit[0] < NHS_LIVE_CACHE_SECONDS:
        return [dict(j) for j in hit[1]]
    params = {"keyword": key[0] or role, "page": 1, "limit": NHS_LIVE_LIMIT}
    if not places.is_country(loc):
        params.update({"location": loc, "distance": NHS_LIVE_DISTANCE_MILES})
    jobs = parse_nhs_xml(_get_xml("nhs", f"{NHS_SEARCH}?{urllib.parse.urlencode(params)}", timeout))
    if len(_NHS_LIVE_CACHE) > 500:
        _NHS_LIVE_CACHE.clear()
    _NHS_LIVE_CACHE[key] = (time.time(), jobs)
    return [dict(j) for j in jobs]


NHS_LIVE_FEED = "nhs-live"
NHS_LIVE_FEED_MAX = 1500


def absorb_nhs_live(role: str, location: str | None, timeout: float = sources.LIVE_TIMEOUT_SECONDS) -> int:
    """Query-time NHS Jobs results for a town the background pull doesn't cover, kept in the index (feed
    'nhs-live') so every index search in this and later messages sees them: the city check, the nearby-towns ring,
    the related-role tip. Health/care roles in a UK place only (else no call). Closed or 45+ day old jobs drop out.
    Returns how many jobs were new to the index."""
    try:
        found = nhs_live_search(role, location, timeout)
    except Exception as exc:  # noqa: BLE001 - a slow or blocked NHS Jobs never breaks a search
        LOGGER.warning("nhs live search failed: %s", type(exc).__name__)
        return 0
    found = _still_open(found)
    if not found:
        return 0
    with sources._LOCK:
        have = {j.get("id") for f in sources._FEEDS.values() for j in f.get("jobs") or []}
        old = list((sources._FEEDS.get(NHS_LIVE_FEED) or {}).get("jobs") or [])
    new = [j for j in found if j.get("id") not in have]
    if not new:
        return 0
    kept = new + _still_open(old)
    kept.sort(key=lambda j: str(j.get("created") or ""), reverse=True)
    sources._store(NHS_LIVE_FEED, "NHS Jobs (live)", kept[:NHS_LIVE_FEED_MAX])
    return len(new)
