"""
Job Elf coaching tools (offline heuristics, stdlib only):
- check_job: a pasted job link or job text -> fit %, matched/missing skills, level match, red flags, a verdict
  (Apply / Maybe / Skip) and one tip.
- prep_for: 5 likely interview questions, a 2-line way to answer the biggest gap, and 2 questions to ask them.

Fetching a job link: one GET, <= 6s, a clear User-Agent, at most 600 KB read, public http(s) hosts only (never
localhost or a private network address). Nothing about the user is ever sent: only the URL they pasted.
"""

from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.parse
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any

import matcher

USER_AGENT = "JobElf/1.0 (job search agent)"
FETCH_TIMEOUT = 6.0
MAX_BYTES = 600_000
_CACHE: dict[str, dict | None] = {}
_CACHE_MAX = 200

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_ATS_URL_RE = re.compile(r"(?:greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com)/([A-Za-z0-9-]{2,40})/",
                         re.I)
_BLOCKED_HOSTS_RE = re.compile(r"(?:^|\.)linkedin\.com$|(?:^|\.)indeed\.[a-z.]+$|(?:^|\.)glassdoor\.[a-z.]+$", re.I)


# ------------------------------------------------------------------------------------------------ fetching
def _public_host(host: str) -> bool:
    """Only public internet hosts (blocks localhost, private, link-local and reserved addresses)."""
    if not host or host.lower() in {"localhost"} or host.lower().endswith((".local", ".internal", ".localhost")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
                or ip.is_unspecified:
            return False
    return True


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another public host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        host = urllib.parse.urlparse(newurl).hostname or ""
        if not newurl.lower().startswith(("http://", "https://")) or not _public_host(host):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.ld: list[str] = []
        self._skip = 0
        self._in_title = False
        self._in_ld = False
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and "ld+json" in str(a.get("type") or "").lower():
            self._in_ld = True
            self.ld.append("")
        elif tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"}:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = str(a.get("property") or a.get("name") or "").lower()
            if key in {"og:title", "og:description", "description", "og:site_name"} and a.get("content"):
                self.meta[key] = str(a["content"])
        if tag in {"p", "br", "li", "div", "h1", "h2", "h3", "h4", "tr", "section"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self._in_ld = False
        elif tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"} and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_ld:
            self.ld[-1] += data
        elif self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def _ld_job(blobs: list[str]) -> dict | None:
    """A schema.org JobPosting from the page's JSON-LD (most career sites publish one)."""
    def walk(o):
        if isinstance(o, list):
            for x in o:
                yield from walk(x)
        elif isinstance(o, dict):
            t = o.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                yield o
            for k in ("@graph", "mainEntity"):
                if k in o:
                    yield from walk(o[k])

    for raw in blobs:
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        for jp in walk(data):
            return jp
    return None


def _ld_salary(jp: dict) -> str:
    bs = jp.get("baseSalary") or {}
    if not isinstance(bs, dict):
        return ""
    cur = {"GBP": "£", "USD": "$", "EUR": "€"}.get(str(bs.get("currency") or "").upper(), "")
    val = bs.get("value") or {}
    if isinstance(val, dict):
        lo, hi = val.get("minValue") or val.get("value"), val.get("maxValue")
        unit = str(val.get("unitText") or "").lower()
    else:
        lo, hi, unit = val, None, ""
    try:
        lo = float(lo) if lo not in (None, "") else None
        hi = float(hi) if hi not in (None, "") else None
    except (TypeError, ValueError):
        return ""
    if not lo and not hi or not cur:
        return ""
    fmt = (lambda n: f"{cur}{n:,.0f}") if (hi or lo or 0) >= 1000 else (lambda n: f"{cur}{n:,.2f}")
    out = fmt(lo or hi) + (f" - {fmt(hi)}" if lo and hi and hi != lo else "")
    return out + (" per hour" if unit == "hour" else " per day" if unit == "day" else "")


def parse_html(raw: str, url: str = "") -> dict:
    """Job page HTML -> {title, company, location, salary, created, description, url}."""
    p = _TextParser()
    try:
        p.feed(raw)
    except Exception:  # noqa: BLE001  (broken HTML still gives us something)
        pass
    jp = _ld_job(p.ld) or {}
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    desc = jp.get("description") or ""
    if desc:
        desc = re.sub(r"<[^>]+>", " ", html.unescape(str(desc)))
        desc = " ".join(desc.split())
    org = jp.get("hiringOrganization") or {}
    loc = jp.get("jobLocation") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    addr = (loc.get("address") if isinstance(loc, dict) else {}) or {}
    if isinstance(addr, dict):
        loc_text = ", ".join(str(addr.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry")
                             if addr.get(k) and isinstance(addr.get(k), str))
    else:
        loc_text = str(addr)
    if str(jp.get("jobLocationType") or "").upper() == "TELECOMMUTE":
        loc_text = ("Remote, " + loc_text).strip(", ")
    title = str(jp.get("title") or p.meta.get("og:title") or p.title or "").strip()
    title = re.split(r"\s+[|–-]\s+", title)[0].strip()[:120]
    company = str((org.get("name") if isinstance(org, dict) else "") or p.meta.get("og:site_name") or "").strip()
    if not company:  # career-site URLs name the company: job-boards.greenhouse.io/<company>/jobs/123
        m = _ATS_URL_RE.search(url or "")
        company = m.group(1).replace("-", " ").title() if m else ""
    return {"is_posting": bool(jp), "fetched": True, "title": html.unescape(title), "company": company[:80],
            "location": loc_text[:120], "salary": _ld_salary(jp), "created": str(jp.get("datePosted") or "")[:25],
            "closes": str(jp.get("validThrough") or "")[:10], "description": (desc or text)[:12000], "url": url}


_DEAD: set = set()  # links that answered 404 / 410 (or bounced to the careers home page) this process


class _Gone(Exception):
    pass


def _sent_to_board_home(asked: str, final: str) -> bool:
    """A job link ('/acme/jobs/123') that redirected to the board's home ('/acme'): the job has closed."""
    a, f = urllib.parse.urlparse(asked), urllib.parse.urlparse(final)
    if not re.search(r"/jobs?/[\w-]+", a.path) or a.path.rstrip("/") == f.path.rstrip("/"):
        return False
    return not re.search(r"/jobs?/[\w-]+", f.path) and len(f.path.rstrip("/")) < len(a.path.rstrip("/"))


def fetch_job(url: str, timeout: float = FETCH_TIMEOUT) -> tuple[dict | None, str]:
    """(job, '') or (None, reason). One fetch per URL per process (cached)."""
    url = url.strip().rstrip(".,;")
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme not in {"http", "https"} or not host:
        return None, "not_a_link"
    if _BLOCKED_HOSTS_RE.search(host):
        return None, "blocked_site"
    if url in _DEAD:
        return None, "dead_link"
    if url in _CACHE:
        hit = _CACHE[url]
        return (hit, "") if hit else (None, "fetch_failed")
    if not _public_host(host):
        return None, "not_public"
    job = None
    try:
        opener = urllib.request.build_opener(_SafeRedirect())
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5"})
        with opener.open(req, timeout=min(timeout, 8.0)) as resp:
            if _sent_to_board_home(url, str(resp.geturl() or url)):
                raise _Gone()  # a closed ad redirects to the careers home page
            ctype = str(resp.headers.get("Content-Type") or "")
            if "html" in ctype or "text" in ctype or not ctype:
                body = resp.read(MAX_BYTES)
                charset = resp.headers.get_content_charset() or "utf-8"
                job = parse_html(body.decode(charset, errors="replace"), url)
    except _Gone:
        _DEAD.add(url)
        return None, "dead_link"
    except urllib.error.HTTPError as e:  # 404 / 410: the ad is gone; 403 / 429: the site blocks agents
        if e.code in (404, 410):
            _DEAD.add(url)
            return None, "dead_link"
        job = None
    except Exception:  # noqa: BLE001  (timeouts, TLS errors: the user is asked to paste the text)
        job = None
    if job and len(job.get("description") or "") < 150 and not job.get("title"):
        job = None
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[url] = job
    return (job, "") if job else (None, "fetch_failed")


# ------------------------------------------------------------------------------------------------ pasted text
_AD_MARKERS = re.compile(r"\b(?:we are looking for|we're looking for|you will|you'll|about the role|the role|"
                         r"responsibilities|requirements|what you'll do|what we offer|we offer|benefits|"
                         r"the ideal candidate|job description|key duties|duties|essential|desirable|"
                         r"apply now|how to apply|salary|per annum|join our|join us|about us|job type|"
                         r"must have|nice to have|qualifications)\b", re.I)


# A short question in front of a pasted ad: 'is this a good job for me?', 'what do you think of this job:',
# 'thoughts on this one?' (the ad itself starts after the '?' or ':')
_QUESTION_LEAD_RE = re.compile(
    r"^\s*(?:hi|hey|hello)?[\s,!]*[^.?!:\n]{0,80}?\b(?:this|job|role|apply|ad|advert|think|thoughts|worth|fit|suit\w*)\b"
    r"[^.?!:\n]{0,40}[?:]+\s*", re.I)


def looks_like_job_ad(text: str) -> bool:
    """A pasted job advert (not a CV): long, and written to a candidate ('you will', 'requirements', ...)."""
    t = str(text or "")
    if len(t) < 160:
        # a short ad pasted as lines ('Data Analyst / Acme Ltd, Manchester M1 / £32,000 / We need SQL...'): its
        # shape counts when there's no first person
        body = strip_ask(t)
        if len(body) < 50 or len([ln for ln in body.splitlines() if ln.strip()]) < 3:
            return False
        signals = {i for i, rx in enumerate(_AD_SIGNALS) if rx.search(body)}
        return len(signals) >= 2 and not re.search(r"\b(?:i|my|me|i've|i'm|i am)\b", body, re.I)
    hits = {m.group(0).lower() for m in _AD_MARKERS.finditer(t[:8000])}
    if len(t) < 250:  # a short ad: three stock phrases ('we are looking for', 'you will', 'join our') and no 'I'
        return len(hits) >= 3 and not re.search(r"\b(?:i|my|me|i've|i'm|i am)\b", strip_ask(t), re.I)
    first_person = len(re.findall(r"\b(?:I|my|I've|I'm)\b", t[:4000]))
    if len(hits) >= 3:
        return first_person <= 3
    # a short ad without the stock phrases: its shape (pay, years, hours, 'we need') counts, but only when nobody
    # writes in the first person (a CV says 'I have 3 years experience, full-time')
    signals = {i for i, rx in enumerate(_AD_SIGNALS) if rx.search(t[:8000])}
    body = strip_ask(t)  # 'should I apply? <ad>': the question is not the ad
    first_any = len(re.findall(r"\b(?:i|my|me|i've|i'm|i am)\b", body[:4000], re.I))
    return len(hits) + len(signals) >= 4 and first_any == 0


# A request in front of a pasted ad with no '?' or ':': 'can you check this for me Nursery Nurse, ...'
_REQUEST_LEAD_RE = re.compile(
    r"^\s*(?:(?:hi|hey|hello)[\s,!]+)?(?:(?:(?:can|could|would|will)\s+(?:you|u)|please|pls)\s+)*"
    r"(?:check|rate|review|assess|read|look\s+(?:at|over)|(?:have|take)\s+a\s+look\s+at|go\s+over)\s+"
    r"(?:over\s+)?(?:this|that|it|the\s+following|a|my)(?:\s+(?:job|role|ad|advert|one|posting|listing|vacancy))*"
    r"(?:\s+(?:for\s+me|please|pls))*\s*[:\-?!.]*\s*", re.I)


def strip_ask(text: str) -> str:
    """The pasted ad without the request or question typed in front of it."""
    t = _REQUEST_LEAD_RE.sub("", str(text or ""), count=1)
    return _QUESTION_LEAD_RE.sub("", t, count=1)


# What short ads have even without the stock phrases: a pay amount, 'N+ years', a work pattern, a closing date, an
# employer asking ('we need'), and a 'Job title - Company' opening line
_AD_SIGNALS = (
    re.compile(r"[£$€]\s?\d[\d,.]*\s*[kK]?\b(?:\s*(?:-|–|to)\s*[£$€]?\s?\d[\d,.]*\s*[kK]?)?(?:\s*(?:an hour|per hour|"
               r"a year|per year|per annum|pa|p\.a\.|/hr|/year))?", re.I),
    re.compile(r"\b\d{1,2}\+?\s*(?:years?|yrs?)(?:'|’)?\s+(?:of\s+)?(?:experience|exp)\b", re.I),
    re.compile(r"\b(?:hybrid|fully remote|on-?site|full[- ]time|part[- ]time|\d{1,2}(?:\.\d)? hours (?:a|per) week|"
               r"permanent|fixed[- ]term|temporary contract)\b", re.I),
    re.compile(r"\b(?:apply by|closing date|closes on|deadline)\b", re.I),
    re.compile(r"\b(?:we need|we want|we're hiring|we are hiring|you'll need|you need|you must|you should have)\b", re.I),
    re.compile(r"^\s*[A-Z][\w&/()' ]{2,60}\s[-–—|@]\s[A-Z][\w&.' ]{1,50}[,.]", re.M),
    # what employers write and job seekers don't: 'X required', 'training given', perks, a postcode district
    re.compile(r"\b(?:required|essential|preferred|desirable|(?:full\s+)?training (?:given|provided)|no experience "
               r"(?:needed|necessary|required))\b", re.I),
    re.compile(r"\b(?:\d{1,2}\s+days?\s+(?:annual\s+)?holiday|holiday|staff (?:meals|discount)|discount|overtime|"
               r"pension|tips)\b", re.I),
    re.compile(r"\b\d{1,2}(?:\.\d)?\s*(?:hours|hrs)\b|\b\d\s+(?:nights|days|shifts)\s+(?:a|per)\s+week\b", re.I),
    re.compile(r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\b(?:\s+\d[A-Z]{2}\b)?"),
)


_LINK_RE = re.compile(r"\[([^\]]*)\]\((?:[a-z]+:)[^)]*\)|(?:https?|javascript|data|vbscript):\S+", re.I)
_TITLE_LINE_RE = re.compile(r"^(?:job title|role|position|title|vacancy)\s*[:\-–]\s*(.{3,80}?)\s*$", re.I | re.M)
_TITLE_INLINE_RE = re.compile(
    r"\b(?:job title|role|position|vacancy)\s*[:\-–]\s*([A-Z][\w&/' -]{2,60}?)(?=\s*(?:[,.;|(\n]|\s[-–]\s|$|"
    r"\b(?:at|in|for)\b))|"
    r"\b(?:looking for|seeking|hiring)\s+(?:an?\s+)?(?:enthusiastic\s+|experienced\s+|passionate\s+|friendly\s+|"
    r"motivated\s+|talented\s+)*([A-Z][\w&/' -]{2,50}?)(?=\s+(?:to|who|with|for|at|in|join)\b|[,.;])", re.M)
_AS_TITLE_RE = re.compile(r"\b(?:join|joining)\s+(?:our|the|us)\b[^.]{0,40}?\bas\s+(?:an?|our|the)\s+"
                          r"([A-Z][\w&/' -]{2,50}?(?:\s*\([^)]{1,20}\))?)(?=\s*[,.;!]|\s+(?:to|who|with|for|at|in|on)\b|$)")
_HEADING_WORDS_RE = re.compile(r"^(?:about|the role|responsibilities|requirements|benefits|what|job description|"
                               r"key duties|duties|we are|we're|our|you|apply|salary|location|hours)\b", re.I)


def _strip_links(text: str) -> str:
    """Pasted text with its links taken out ('[Click](javascript:...)' -> 'Click'): a link is never ad text, so
    'javascript:' never becomes a 'missing skill' and a link in the paste is never promoted as the job's own."""
    return _LINK_RE.sub(lambda m: m.group(1) or " ", str(text or ""))


# A work pattern written after a dash in an ad's first line ('Barista - Full time'): never the company
_JOB_TYPE_ONLY_RE = re.compile(r"^(?:(?:full|part)[- ]?time|permanent|temporary|temp|contract|fixed[- ]term|"
                               r"nights?|days|evenings?|weekends?|night shifts?|day shifts?|seasonal|zero[- ]hours?|"
                               r"term[- ]time(?: only)?|flexible|ft|pt|\d{1,2}(?:\.\d)?\s*(?:hours|hrs)(?:\s+(?:a|per)\s+week)?)"
                               r"(?:\s*(?:/|,|and|&)\s*(?:(?:full|part)[- ]?time|permanent|temporary|nights?|days|weekends?))*$",
                               re.I)


def parse_text(text: str) -> dict:
    """Pasted job text -> a job dict: the title from a 'Job title:' line, a short first line, or 'looking for a
    Commis Chef to...'; the place from a known city; the salary; links removed."""
    t = str(text or "").strip()
    t = re.sub(r"^\s*(?:(?:can you\s+)?(?:please\s+)?(?:check|rate|review)\s+(?:this|a|my)\s+job\s*(?:ad)?\s*"
               r"(?:for me)?\s*(?:please)?)\s*[:\-?!.]?\s*", "", t, flags=re.I)
    t = _REQUEST_LEAD_RE.sub("", t, count=1) if len(t) >= 60 else t
    if len(t) >= 120:
        t = _QUESTION_LEAD_RE.sub("", t, count=1)  # 'is this a good job for me? Barista, ...': the ad starts after it
    t = _strip_links(t).strip()
    lines = [ln.strip(" *#•-") for ln in t.splitlines() if ln.strip(" *#•-")]
    m = _TITLE_LINE_RE.search(t)
    title = m.group(1).strip() if m else ""
    company = ""
    if not title and lines:
        # 'Senior Data Analyst - Acme Ltd, London. We need...' / 'Staff Nurse (Band 5), Leeds': a first line that
        # opens with a job title (and maybe the company after a dash)
        head = re.split(r"(?<=[a-z0-9)])[.!?]\s|\n", lines[0], maxsplit=1)[0]
        bits = [b.strip(" ,.") for b in re.split(r"\s[-–—|]\s|\s@\s|\bat\s+(?=[A-Z])", head) if b.strip(" ,.")]
        first = re.sub(r"\s*\([^)]*\)\s*$", "", bits[0]) if bits else ""
        first_role = re.split(r",", first)[0].strip()
        if bits and 3 <= len(first_role) <= 60 and len(first_role.split()) <= 7 \
                and matcher._looks_like_role(re.sub(r"[^\w\s]", " ", first_role)) \
                and not re.match(r"(?i)^(?:we|our|you|i|is|are|about|the role|job description)\b", first_role):
            commas = [c.strip() for c in bits[0].split(",") if c.strip()]
            title = commas[0] if len(bits) == 1 and len(commas) > 1 else (bits[0] if len(bits[0]) <= 60 else first_role)
            cands = [re.split(r",", b)[0].strip() for b in bits[1:]]
            if len(bits) == 1 and len(commas) > 1:  # 'Teaching Assistant (Level 2), Oakwood Primary School, Leeds'
                cands = commas[1:2]
            if cands and _JOB_TYPE_ONLY_RE.match(cands[0]):
                # 'Barista - Full time' / 'Warehouse Operative - Nights': the work pattern, never the employer. The
                # employer is the next line or sentence ('The Daily Grind Café, Bristol BS1', 'Amazon, Coventry')
                after = lines[1] if len(lines) > 1 else lines[0][len(head):]
                after = re.split(r"(?<=[a-z0-9)])[.!?]\s", after.strip(" .,"), maxsplit=1)[0]
                cands = [re.split(r",", after)[0].strip(" .")]
            co = cands[0] if cands else ""
            if 2 <= len(co) <= 50 and len(co.split()) <= 6 and not matcher._find_location(co) \
                    and not _JOB_TYPE_ONLY_RE.match(co) and not re.search(r"[£$€\d]{2}", co) \
                    and co[:1].isupper() and not matcher._looks_like_role(re.sub(r"[^\w\s]", " ", co)):
                company = co
    if not title and len(lines) > 1:
        title = next((ln for ln in lines[:5] if 3 <= len(ln) <= 80 and not ln.endswith(".")
                      and not _HEADING_WORDS_RE.match(ln) and len(ln.split()) <= 10), "")
    if not title:  # 'looking for a nurse to join our ward as a Staff Nurse (Band 5)': the 'as a <Title>' is the job
        m = _AS_TITLE_RE.search(t[:1500])
        title = m.group(1).strip() if m and matcher._looks_like_role(re.sub(r"[^\w\s]", " ", m.group(1))) else ""
    if not title:
        m = _TITLE_INLINE_RE.search(t[:1500])
        title = (m.group(1) or m.group(2) or "").strip() if m else ""
    if not title and len(lines) == 1:  # one line: 'Barista - Pret A Manger - London. We are...'
        head = re.split(r"(?<=[a-z])[.!]\s|\s[|–—]\s", lines[0], maxsplit=1)[0]
        head = re.split(r"\s-\s", head)[0].strip()
        title = head if 3 <= len(head) <= 60 and len(head.split()) <= 6 else ""
    sal = re.search(r"[£$€]\s?\d[\d,.]*\d\s*[kK]?(?:\s*(?:-|–|to)\s*[£$€]?\s?\d[\d,.]*\d\s*[kK]?)?"
                    r"(?:\s*(?:per hour|an hour|per annum|a year|per year|p\.?a\.?|/hr|per day))?", t)
    date = re.search(r"\b(?:posted|date posted)[:\s]+(\d{4}-\d{2}-\d{2})", t, re.I)
    loc = matcher._find_location(t[:3000]) or ""
    return {"title": title[:120], "company": company, "location": loc, "salary": sal.group(0).strip(" .,") if sal else "",
            "created": date.group(1) if date else "", "description": t[:12000], "url": "", "pasted": True}


# ------------------------------------------------------------------------------------------------ checking
_SCAM_RE = re.compile(r"\b(?:pay (?:a |an )?(?:fee|deposit)|registration fee|training fee|starter kit|upfront (?:fee|"
                      r"payment)|send (?:us )?(?:your )?bank details|whatsapp|telegram|crypto|gift cards?|"
                      r"commission[- ]only|unpaid|earn £?\d+ (?:a|per) day from home|no experience needed.*£\d{3,} a day)\b",
                      re.I)
# Concrete duties in plain words ('serve customers', 'work the till', 'care for residents'): a short ad with these is
# specific, not vague
_DUTY_RE = re.compile(r"\b(?:serv(?:e|ing) customers|work(?:ing)? the tills?|till|stock(?:ing)? shelves|replenish\w*|"
                      r"clean(?:ing)?|cook(?:ing)?|prepar(?:e|ing) (?:food|meals|drinks)|mak(?:e|ing) (?:coffee|drinks)|"
                      r"care for|personal care|support(?:ing)? (?:pupils|patients|residents|customers|clients)|"
                      r"pick(?:ing)?|pack(?:ing)?|load(?:ing)?|deliver(?:ing|ies)?|driv(?:e|ing)|answer(?:ing)? (?:calls|"
                      r"the phone)|greet(?:ing)?|teach(?:ing)?|plan(?:ning)? lessons|administer\w*|medication|"
                      r"build(?:ing)?|design(?:ing)?|analy[sz](?:e|ing)|report(?:ing)?|dashboards?|maintain\w*|"
                      r"repair\w*|install\w*|lift(?:ing)?|scan(?:ning|ners?)?|sort(?:ing)?|unload(?:ing)?|"
                      r"safeguarding|plan(?:ning)? activities|key person|patrol\w*|phonics|small-group|behaviour)\b", re.I)
_VAGUE_RE = re.compile(r"\b(?:various duties|other duties as required|fast[- ]paced environment|rockstar|ninja|"
                       r"work hard play hard|competitive salary|DOE|depending on experience)\b", re.I)


# Skills ordinary job ads ask for (hospitality, retail, care, warehouse, trades), on top of the tech skill vocabulary
EVERYDAY_SKILLS = {
    "Food hygiene": r"food (?:hygiene|safety)", "Knife skills": r"knife skills", "Cash handling": r"cash handling|tills?\b",
    "Customer service": r"customer service", "Manual handling": r"manual handling", "First aid": r"first aid",
    "Safeguarding": r"safeguarding", "Latte art": r"latte art", "SIA licence": r"\bsia\b", "DBS check": r"\bdbs\b",
    "Personal care": r"personal care", "Medication": r"medication", "Care Certificate": r"care certificate",
    "Allergens": r"allergens?", "HACCP": r"\bhaccp\b", "Stock control": r"stock (?:control|rotation|management)",
    "Forklift": r"forklift|\bflt\b", "Driving licence": r"driving licen[cs]e", "Teamwork": r"team ?work|team player",
    "Communication": r"communication skills", "Microsoft Office": r"microsoft office|\bms office\b",
    "Food preparation": r"food prep(?:aration)?", "Barista skills": r"barista|espresso|coffee machine",
    "QTS": r"\bqts\b", "NMC registration": r"\bnmc\b", "Visual merchandising": r"visual merchandising",
}


def _everyday_asks(text: str) -> list[str]:
    return [label for label, rx in EVERYDAY_SKILLS.items() if re.search(rf"\b(?:{rx})", text, re.I)]


def check_job(job: dict, profile: dict) -> dict:
    """Fit %, matched / missing skills, level match, red flags, a verdict and one tip for one job. A job already
    scored in this chat's results keeps that fit %, so the same ad never gets two different numbers."""
    prof = {"role": profile.get("role") or job.get("title") or "", "skills": list(profile.get("skills") or []),
            "level": profile.get("level"), "location": profile.get("location") or None}
    has_profile = bool(profile.get("role") or profile.get("skills"))
    if job.get("score") is not None and job.get("fit_parts"):
        scored = {**job, "id": job.get("id") or "checked"}
    else:
        scored = {**job, "id": job.get("id") or "checked", **matcher.keyword_score(prof, job)}
    desc = str(job.get("description") or "")
    asks = matcher._vocab_skills(f"{job.get('title', '')} {desc}"[:20000], strict=True)
    for s in _everyday_asks(f"{job.get('title', '')} {desc}"[:20000]):
        low = s.lower()
        if any(a.lower() in low or low in a.lower() for a in asks):
            asks = [a for a in asks if not (a.lower() in low and a.lower() != low)]  # keep the fuller label
            if any(low in a.lower() for a in asks):
                continue
        asks.append(s)
    have = [s.lower() for s in prof["skills"]]
    matched = [s for s in asks if any(s.lower() in h or h in s.lower() for h in have)]
    missing = [s for s in asks if s not in matched][:5]
    level_ok = matcher.level_ok(prof["level"], job.get("title", ""), str(profile.get("role") or ""))
    flags: list[str] = []
    serious = False
    if not str(job.get("salary") or "").strip():
        flags.append("No salary listed")
    if job.get("off_site_link"):
        flags.append("The paste links somewhere other than the employer: apply through the employer's own site")
    age = matcher.age_days(job.get("created"))
    if age is not None and age > matcher.FRESH_MAX_DAYS:
        flags.append(f"Old ad ({matcher.posted_text(job.get('created')).lower()})")
    left = matcher.days_to_close(job.get("closes"))
    if left is not None and left < 0:
        flags.append("The closing date in the ad has passed")
        serious = True
    elif left is not None and left <= matcher.CLOSING_SOON_DAYS:
        flags.append(f"{matcher.closes_text(job.get('closes'))}: apply soon")
    duties = len({m.group(0).lower() for m in _AD_MARKERS.finditer(desc[:8000])}) + \
        len({m.group(0).lower() for m in _DUTY_RE.finditer(desc[:8000])})
    summary_only = not job.get("pasted") and not matcher.desc_complete(job) and len(desc) < 300
    # a job from my index holds only the first part of its ad (feeds cut the text): never call that 'vague'
    partial = not job.get("pasted") and not job.get("fetched") and not summary_only and (
        not matcher.desc_complete(job) or bool(job.get("source")))
    if summary_only or partial:
        pass  # I only hold the feed's summary of this ad: that says nothing about how vague the real ad is
    elif (len(desc) < 300 and duties < 3) or (not asks and duties < 3 and len(desc) < 1500):
        flags.append("Vague: very little about the actual work")
    elif _VAGUE_RE.search(desc):
        flags.append("Some vague wording (e.g. 'competitive salary', 'other duties')")
    scam = _SCAM_RE.search(desc)
    if scam:
        flags.append(f"Warning sign: mentions '{scam.group(0)}'. Never pay to apply or share bank details")
        serious = True
    fit = int(scored["score"]) if has_profile else None
    if serious:
        verdict = "Skip"
    elif fit is None:
        verdict = "Maybe"
    elif fit >= 75 and level_ok and len(flags) <= 1:
        verdict = "Apply"
    elif fit >= 55 or (fit >= 45 and level_ok):
        verdict = "Maybe"
    else:
        verdict = "Skip"
    if serious:
        tip = "Real employers never ask you to pay or move to WhatsApp to apply. Report the ad and move on."
    elif not has_profile:
        tip = "Tell me your job and skills (or paste your CV) and I'll give you a personal fit %."
    elif verdict == "Skip":
        why = ("the level looks off for you" if not level_ok else
               f"it's a different job from {profile.get('role')}" if profile.get("role") and
               float((scored.get("fit_parts") or {}).get("role_hit") or 0) < 0.5 else "it's a weak match for you")
        tip = (f"Skip: {why}. What would change my mind: if most of the duties are things you've done, apply and "
               f"say so in your first line.")
    elif not level_ok:
        tip = "The level looks off for you: apply only if you meet most of the must-haves."
    elif missing:
        tip = (f"The ad asks for {missing[0]}. If you've used it at all, put it in your CV's top lines; "
               f"if not, say how you'd learn it fast.")
    elif "No salary listed" in flags:
        tip = "Ask for the salary range before the first interview, so you don't waste a day."
    elif verdict == "Maybe":
        tip = "Worth a closer look: check the must-haves, and apply if you meet most of them."
    else:
        tip = "Mirror two phrases from the ad in your CV summary, then apply this week."
    return {"job": scored, "asks": asks, "summary_only": summary_only, "partial": partial, "fit": fit, "matched": matched, "missing": missing, "level_ok": level_ok,
            "level": prof["level"], "flags": flags, "verdict": verdict, "tip": tip, "has_profile": has_profile}


# ------------------------------------------------------------------------------------------------ interview prep
_FIELD_QUESTIONS = [
    # early years first: 'Nursery Nurse' is childcare, never a hospital ward
    (re.compile(r"nurser(?:y|ies)|early years|childcare|child care|childminder|nanny|pre-?school|eyfs|creche", re.I),
     ["How do you keep children safe, and what would you do if you had a safeguarding worry about a child?",
      "Tell me about an activity you planned for a child's development and how you followed it up with parents."]),
    (re.compile(r"\bsecurity (?:officer|guard|supervisor|operative|staff|team|patrol)|door supervisor|\bguard\b|\bsia\b|cctv|"
                r"patrol|\bsteward|concierge|loss prevention", re.I),
     ["Tell me about a time you calmed down an angry or aggressive person. What did you say and do?",
      "What goes into a good incident report, and how do you stay alert on a long night shift or patrol?"]),
    (re.compile(r"nurs(?!er)|midwi|health|care|clinic|patient|doctor|pharm|physio", re.I),
     ["Tell me about a time you had to put a patient's safety first.",
      "How do you stay calm and organised on a very busy shift?"]),
    (re.compile(r"teach|tutor|lectur|school|classroom|education|nursery", re.I),
     ["How would you support a pupil who is falling behind?",
      "How do you manage behaviour in a classroom that's losing focus?"]),
    (re.compile(r"\bchef|\bcook\b|commis|sous|kitchen|catering|baker|pastry", re.I),
     ["How do you keep food safe and hygienic when the kitchen is under pressure?",
      "Tell me about a busy service where something went wrong. How did you keep the food going out?"]),
    (re.compile(r"warehouse|picker|packer|forklift|logistics|distribution|fulfil+ment|operative|loader|sorter|"
                r"delivery driver|van driver|stock", re.I),
     ["How do you stay safe and accurate when you're working to a pick rate or a deadline?",
      "Tell me about a time you spotted a safety problem at work. What did you do?"]),
    (re.compile(r"engineer|developer|software|devops|programm|frontend|backend|full ?stack", re.I),
     ["Tell me about a bug or outage you fixed and what you learned.",
      "How do you decide when code is good enough to ship? What do you look for in a code review?"]),
    (re.compile(r"retail|store|shop|barista|chef|cook|waiter|bartender|hotel|hospitality|restaurant|kitchen|cashier|"
                r"sales (?:assistant|advisor|adviser|associate|colleague)|customer (?:assistant|advisor)|team member|"
                r"checkout|till|warehouse|picker|packer|cleaner|housekeep",
                re.I),
     ["Tell me about a time you turned an unhappy customer around.",
      "How do you keep standards up when it's really busy?"]),
    (re.compile(r"design|ux|ui|creative|graphic|illustrat|brand", re.I),
     ["Walk me through one project in your portfolio, from brief to final design.",
      "How do you handle feedback you disagree with?"]),
    (re.compile(r"data|analy|scien|statist|\bbi\b|business intelligence|insight", re.I),
     ["Tell me about an analysis that changed a decision.",
      "How do you explain a number to someone who isn't technical?"]),
    (re.compile(r"engineer|developer|software|devops|programm|frontend|backend|full ?stack", re.I),
     ["Tell me about a bug or outage you fixed and what you learned.",
      "How do you decide when code is good enough to ship?"]),
    (re.compile(r"market|sales|account|business development|growth|social media|content|seo", re.I),
     ["Tell me about a campaign or deal you're proud of, with the numbers.",
      "How would you reach our customers in your first month?"]),
    (re.compile(r"recruit|hr|people|talent|operations|office|admin|project|coordinator", re.I),
     ["Tell me about a time you juggled several deadlines at once.",
      "How do you keep people informed when plans change?"]),
]


# Registrations, licences and checks: you hold them or you don't. Never a 'tool you used' or 'learn it this week'.
_REGISTRATIONS = {"nmc": "NMC PIN", "nmc registration": "NMC PIN", "hcpc": "HCPC registration",
                  "hcpc registration": "HCPC registration", "gmc": "GMC registration", "dbs": "DBS check",
                  "dbs check": "DBS check", "sia": "SIA licence", "sia licence": "SIA licence", "qts": "QTS",
                  "care certificate": "Care Certificate", "food hygiene": "food hygiene certificate",
                  "driving licence": "driving licence", "gas safe": "Gas Safe registration", "cscs": "CSCS card",
                  "first aid": "first aid certificate", "forklift": "forklift licence", "social work england":
                  "Social Work England registration", "gphc": "GPhC registration"}


def _registration(skill: str) -> str | None:
    return _REGISTRATIONS.get(str(skill or "").strip().lower())


def prep_for(job: dict, profile: dict) -> dict:
    """{'questions': [5], 'gap': str, 'gap_answer': [2 lines], 'ask_them': [2]} from the job's title and skills."""
    raw_title = str(job.get("title") or "").strip()
    title = raw_title if raw_title and raw_title.lower() not in {"this job", "this role"} else ""
    company = str(job.get("company") or "").strip()
    hay = f"{title} {job.get('description', '')}"
    asks = matcher._vocab_skills(hay[:20000], strict=True)
    have = [s.lower() for s in profile.get("skills") or []]
    matched = [s for s in asks if any(s.lower() in h or h in s.lower() for h in have)]
    missing = [s for s in (list(job.get("missing_skills") or []) + asks)
               if s not in matched and s.lower() != str(profile.get("role") or "").lower()]
    missing = list(dict.fromkeys(missing))
    regs = list(dict.fromkeys(r for r in (_registration(s) for s in asks + missing) if r))
    missing = [s for s in missing if not _registration(s)]  # a registration is never a 'skill gap' to learn
    at = f" at {company}" if company else ""
    # 'Barista, Northern Quarter, Manchester' -> 'Barista' in the questions (the place isn't part of the job)
    short = re.split(r"\s*,\s*|\s+[-–—|]\s+", title)[0].strip() if title else ""
    qs = [f"Why do you want this {short} role{at}, and why now?" if short else f"Why do you want this role{at}, and why now?"]
    if regs:
        qs.append(f"Is your {regs[0]} current? Have the number or certificate ready to show them.")
    for s in [x for x in (matched or asks) if not _registration(x)][:1]:
        qs.append(f"Tell me about a time you used {s} to solve a real problem. What was the result?")
    # the user's own field first when the title is in it too: 'Data Analyst - Software Engineering' for a data
    # analyst is a data job (never 'tell me about a bug or outage'); else the title's field, else the user's
    user_role = str(profile.get("role") or "")
    field = next((q for rx, q in _FIELD_QUESTIONS if user_role and rx.search(user_role) and rx.search(title)), None) or \
        next((q for rx, q in _FIELD_QUESTIONS if rx.search(title)), None) or \
        next((q for rx, q in _FIELD_QUESTIONS if rx.search(user_role)),
             ["Tell me about a piece of work you're proud of and your part in it.",
              "How do you prioritise when everything feels urgent?"])
    qs += field
    level = profile.get("level")
    if level in {"entry", "junior"}:
        qs.append("What's something you taught yourself recently, and how did you go about it?")
    elif level == "senior" or matcher._SENIOR_TITLE_RE.search(title):
        qs.append("Tell me about a time you led others through a hard change. What did you do?")
    else:
        qs.append("Tell me about a time something went wrong at work. What did you do next?")
    qs = list(dict.fromkeys(qs))[:5]
    while len(qs) < 5:
        qs.append("What would you want to have achieved in your first 3 months here?")
    if missing and have:  # with no skills from the user I can't know what they lack: never call an ad's duty a gap
        gap = missing[0]
        bridge = matched[0] if matched else "a similar tool or task"
        gap_answer = [f"\"I haven't used {gap} in a job yet, but I've used {bridge}, which is close, and I pick up "
                      f"new tools fast.\"",
                      f"\"I've already started learning {gap} (a free course this week) so I can be useful with it "
                      f"in my first month.\""]
    elif level in {"entry", "junior"}:
        gap = "experience"
        gap_answer = ["\"I'm early in my career, so here's what I've done that's closest: one project or job, and "
                      "the result.\"", "\"I learn fast, and I'm asking for a team where I can grow, which this "
                      "role offers.\""]
    else:
        gap = ""
        gap_answer = ["Lead with your closest matching example and a number (time saved, customers served, sales).",
                      "Finish each answer with what you'd do the same way here."]
    ask_them = ["What does a great first 90 days look like in this role?"]
    if not str(job.get("salary") or "").strip():
        ask_them.append("What's the salary range for this role, and how is pay reviewed?")
    else:
        ask_them.append("Who would I work with most, and how does the team like to work?")
    return {"title": title or "this role", "company": company, "questions": qs, "gap": gap, "gap_answer": gap_answer,
            "ask_them": ask_them}
