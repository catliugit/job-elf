"""Job Elf live events: up to 3 REAL upcoming events for a role + city (stdlib only, no keys).

Core sources (public, no key, no sign-up; one small request per source per (city, topic), cached 6h):
- Luma discover API  : api.lu.ma/discover/get-paginated-events?latitude=..&longitude=..&query=..
                       (keyword search, nearest first; we keep events within ~50 km, or online ones)
- Eventbrite browse  : www.eventbrite.<tld>/d/<place>/<topic>/ -> <script type="application/ld+json"> ItemList
                       (the page's own schema.org Event data; robots.txt allows /d/) + its embedded start times
Extra sources (events_sources.py parses them; data/events_sources.json lists each one's terms note): a second Luma
query, Eventbrite jobs fairs, AllEvents city pages, dev.events (tech), and national listings from Get Into Teaching,
BCS, CIOB, CIM and RIBA. Extras are fetched when the core sources give fewer than `limit` relevant events (or for
"more events"), and prefetch() warms every source in the background.
Meetup is NOT fetched (its terms forbid scraping): extras.search_links keeps a Meetup search link instead.
confs.tech (tech conferences) stays in extras.find_conferences.

Nothing about the user is sent anywhere: only a city's coordinates or name and a topic word (e.g. "nursing").
Public API: find_events(role, city, start, end, exclude=...) -> dict; prefetch(role, city); topic_for(role).
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import html
import json
import math
import os
import zlib
from collections import OrderedDict
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

USER_AGENT = "JobElf/1.0 (job search agent)"
FETCH_TIMEOUT_SECONDS = 6.0     # per request (hard rule: <= 6s per source); a slow page keeps filling the cache
TOTAL_BUDGET_SECONDS = 6.0      # whole find_events call (the reply must stay under 8s)
CORE_SHARE = 0.6                # core sources get this share of the budget before extras are considered
MIN_EXTRA_SECONDS = 1.0         # extras are only started when at least this much budget is left
MAX_DAYS_AHEAD = 7              # events further out than this are never shown (the next 7 days)
CACHE_TTL_SECONDS = 6 * 3600    # events change slowly
FAIL_TTL_SECONDS = 10 * 60      # don't retry a failing source for 10 minutes
EMPTY_TTL_SECONDS = 10 * 60     # an empty answer is re-asked after 10 minutes (a full one is kept for CACHE_TTL)
MAX_RESULTS = 3
NEAR_KM = 40.2              # 25 miles
MIN_SCORE = 5               # one weak keyword in the title is not enough
MAX_ONLINE = 3              # online events shown when there are in-person ones nearby too
MAX_GENERIC = 2             # general careers events (resume class, jobs fair) on one page
ONLINE_HOURS = (7, 22)      # an online event is shown only if it starts 7am-10pm in the user's own time zone
ONLINE_LABEL = "🌐 Online"
ONLINE_GENERIC_ABROAD = False  # True: a US job centre's online resume / interview class is shown in the UK too
LUMA_URL = "https://api.lu.ma/discover/get-paginated-events"

MAX_CACHE_ENTRIES = 500  # cached pages and running fetches each: the oldest go first (LRU), expired ones always
_CACHE: OrderedDict[tuple, tuple[float, list[dict[str, Any]]]] = OrderedDict()
_FAILED: dict[tuple, float] = {}
_BLOCKED: dict[str, float] = {}  # source -> until when it is paused (it answered 429/403)
_STRIKES: dict[str, int] = {}    # source -> 429/403 answers in a row (the pause doubles each time)
BLOCKED_TTL_SECONDS = 15 * 60    # first pause for a rate-limited source (all cities and topics): 15 min, 30, 60 ...
BLOCKED_MAX_SECONDS = 6 * 3600   # ... never more than 6 hours
_INFLIGHT: OrderedDict[tuple, cf.Future] = OrderedDict()
_LOCK = threading.Lock()
_POOL = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="events")

# ---------------------------------------------------------------- topics

# Careers events open to anyone: a jobs fair or a recruitment day is relevant to every role family unless its title
# names another field. 'Strong' ones (a fair, a recruitment day) score more than a passing 'careers' in a title.
_STRONG_CAREER_WORDS = (r"jobs? fairs?|career(?:s)? fairs?|jobs? expos?|career(?:s)? (?:expos?|events?|days?|evenings?|"
                        r"shows?|clinics?)|recruitment (?:events?|days?|fairs?|open days?|evenings?|drives?)|"
                        r"hiring (?:events?|days?|fairs?)|jobs? (?:shows?|days?)|employability|job ?seekers?|"
                        r"apprenticeships? (?:fairs?|shows?|events?)|open days? for (?:nurses|teachers|staff)|"
                        r"meet the employers?|jobs? (?:and|&) careers? (?:fair|event|day)|"
                        r"resumes? (?:writing|workshop|review|clinic|help|tips|building|basics)|resume writing|"
                        r"cv (?:writing|workshop|review|clinic|help|tips|building)|cover letters?|"
                        r"interview(?:ing)? (?:skills|tips|prep\w*|workshop|practice|techniques)|mock interviews?|"
                        r"job ?search(?:ing)? (?:skills|tips|strategies|workshop|support|help)|"
                        r"linkedin (?:profile|workshop|tips|for job)|career (?:goals|coaching|clinic|workshop|change|"
                        r"changers?|pivot|readiness)|job ?hunting|getting hired|virtual job fair")
_CAREER_WORDS = _STRONG_CAREER_WORDS + r"|careers?|recruitment|hiring|open days?|graduate"
# (role pattern, key, label, Eventbrite topic slug, Luma query, relevance pattern). Order matters: first match wins.
_NOT_SW_ARCHITECT = r"(?<!software )(?<!solution )(?<!solutions )(?<!cloud )(?<!data )(?<!enterprise )" \
                    r"(?<!security )(?<!technical )(?<!network )(?<!it )"
TOPICS: list[tuple[str, str, str, str, str, str]] = [
    (r"nurs|midwi|\bhca\b|healthcare assistant|health ?care|doctor|\bgp\b|pharmac|physio|paramedic|dental|"
     r"dentist|clinical|nhs|radiograph|occupational therap|phlebotom|hospital|medical",
     "healthcare", "healthcare & nursing", "nursing", "healthcare",
     r"nurs\w*|midwi\w*|health\s?care|clinical|nhs|hospitals?|patients?|medical|medicine|hospice|pharmac\w*|"
     r"doctors?|gps?\b|physio\w*|paramedic\w*|allied health|public health|mental health|dementia|care homes?|"
     r"health (?:services?|professionals?|workers?|staff|sector|tech|innovation|and social care)"),
    (r"care assistant|carer|care worker|support worker|social worker|social care|caregiver|personal care|"
     r"domiciliary|home care|\bcare\b",
     "care", "social care", "healthcare", "social care",
     r"social care|care (?:workers?|homes?|sector|providers?|staff|jobs|careers|assistants?|leaders?|managers?)|"
     r"carers?|domiciliary|home care|adult social|support workers?|social work\w*|dementia|learning disabilit\w*|"
     r"autism|safeguarding|nhs|health\s?care|nursing homes?|skills for care"),
    (r"teach|\bta\b|tutor|lecturer|school|\bsen\b|\bsend\b|education|nursery|early years|headteacher|senco|"
     r"teaching assistant|learning support",
     "education", "education & teaching", "teaching", "teachers",
     r"teach\w*|education\w*|schools?|\bsend?\b|classroom|pupils?|\bite\b|tutor\w*|early years|lecturer|"
     r"curriculum|edtech|safeguarding|qts|scitt|pgce"),
    (r"electrician|electrical|plumb|carpent|joiner|bricklay|plaster|roofer|roofing|scaffold|welder|welding|"
     r"fabricator|hvac|gas engineer|heating engineer|construction|site manager|site supervisor|surveyor|labourer|"
     r"groundwork|builder|painter|decorator|tiler|glazier|kitchen fitter|multi-?trade|maintenance|mechanic|"
     r"civil engineer|structural engineer|building services|" + _NOT_SW_ARCHITECT + r"architect",
     "trades", "construction & trades", "construction", "construction",
     r"construction|built environment|electricians?|electrical|plumb\w*|trades(?:people|person|man|men)?|"
     r"carpent\w*|joiner\w*|brick\w*|plaster\w*|roof\w*|scaffold\w*|weld\w*|hvac|heating|gas engineers?|cscs|"
     r"retrofit|apprentice\w*|site managers?|surveyor\w*|" + _NOT_SW_ARCHITECT + r"architect(?:s|ure)?\b|riba|ciob|"
     r"building (?:regulations|safety|services|control)|civil engineer\w*|electrical engineer\w*|net zero|"
     r"renewables?|solar|heat pumps?|fit-?out|property maintenance|facilities management"),
    (r"\bux\b|\bui\b|user research|product design|interaction design|service design",
     "ux", "UX & product design", "ux-design", "ux design",
     r"\bux\b|\bui\b|user research|usability|figma|accessibility|product design\w*|service design\w*|"
     r"interaction design|design (?:systems?|thinking|principles|leaders?|leadership|ops|critique|meetup)|designers?"),
    (r"design|illustrat|creative|graphic|motion|art director|animator|brand designer",
     "design", "design & creative", "graphic-design", "design",
     r"design\w*|creative\w*|illustrat\w*|figma|\bux\b|\bui\b|branding|typograph\w*|animation|portfolio|"
     r"art direction"),
    (r"data|(?<!financial )(?<!finance )(?<!investment )(?<!credit )analyst|analytics|\bbi\b|machine learning|\bml\b|scientist|statistic|\bsql\b",
     "data", "data & analytics", "data-analytics", "data analytics",
     r"data|analytics|analyst|\bsql\b|python|excel|power ?bi|tableau|machine learning|\bai\b|\bml\b|"
     r"statistic\w*|dashboards?|\bllms?\b"),
    (r"software|developer|engineer|devops|\bsre\b|frontend|front-end|backend|back-end|full ?stack|programmer|"
     r"\bit\b|cloud|cyber|security (?:engineer|analyst|architect)|\bqa\b|tester|web dev|mobile dev|\bios\b|android",
     "tech", "tech & software", "software-development", "software engineering",
     r"software|developers?|(?:software|data|ml|ai|platform|backend|back-end|frontend|front-end|full-?stack|devops|"
     r"security|cloud|site reliability|design|mobile|web|qa|test) engineer\w*|engineering (?:leaders?|managers?|"
     r"teams?|culture|meetup)|coding|code|tech|\bai\b|hackathon|devops|cloud|python|javascript|"
     r"react|open source|programming|cyber|security|\bllms?\b|\bapi\b|\bbcs\b"),
    (r"chef|cook|waiter|waitress|barista|bartender|bar staff|hotel|hospitality|kitchen|catering|housekeep|"
     r"front of house|restaurant|porter|receptionist",
     "hospitality", "hospitality", "hospitality", "hospitality",
     r"hospitality|chefs?|culinary|catering|hotels?|restaurants?|barista|kitchen|front of house"),
    (r"retail|shop|store|customer assistant|sales assistant|cashier|merchandis|stock|warehouse|"
     r"customer service|delivery driver|driver",
     "retail", "retail & customer service", "careers-fair", "retail",
     r"retail|shop\w*|stores?|customer service|customer experience|merchandis\w*|supply chain|logistics|"
     r"warehouse\w*|(?:truck|delivery|hgv|lorry|van|bus) driv\w*|cdl\b"),
    (r"marketing|seo|content|social media|brand|growth|copywrit|\bpr\b|communications",
     "marketing", "marketing", "marketing", "marketing",
     r"marketing|marketers?|brand\w*|content|social media|seo|growth|digital|advertising|\bpr\b|comms|\bcim\b"),
    (r"financ|accountan|accounting|audit|bookkeep|\btax\b|payroll|actuar|banking|investment|fp&a",
     "finance", "finance & accounting", "finance", "finance",
     r"financ\w*|accounting|accountants?|fintech|audit\w*|\btax\b|banking|\bcfo\b|payroll|bookkeep\w*|"
     r"\bacca\b|\bcima\b|icaew"),
    (r"\bsales\b|business development|account (?:manager|executive)|\bbdr\b|\bsdr\b",
     "sales", "sales", "sales", "sales",
     r"\bsales\b|selling|business development|revenue|\bb2b\b|account management"),
    (r"\bhr\b|human resources|people partner|recruit|talent|\bl&d\b",
     "hr", "HR & people", "human-resources", "hr",
     r"\bhr\b|human resources|people (?:teams?|leaders?|ops|professionals?)|recruit\w*|talent|employee|workplace|"
     r"cipd"),
    (r"lawyer|solicitor|paralegal|legal|barrister|compliance",
     "legal", "legal", "law", "legal",
     r"\blaw\b|legal|solicitors?|paralegal|lawyers?|barristers?|compliance|legaltech"),
    (r"admin|administrator|office manager|personal assistant|executive assistant|secretar|clerk|data entry|"
     r"office assistant|business support",
     "admin", "admin & office", "careers-fair", "admin",
     r"admin\w*|office (?:managers?|professionals?|staff)|personal assistants?|executive assistants?|\bpas?\b|"
     r"virtual assistants?|secretar\w*|business support"),
]
_DEFAULT = ("careers", "careers & jobs fairs", "careers-fair", "careers fair", _STRONG_CAREER_WORDS)
# A second, different word for Luma per family (its search is keyword-based and mostly tech by default)
LUMA_SECOND = {"healthcare": "nhs", "care": "care", "education": "education", "trades": "construction",
               "ux": "design", "design": "creative", "data": "ai", "tech": "tech", "hospitality": "food",
               "retail": "retail", "marketing": "brand", "finance": "fintech", "sales": "sales", "hr": "people",
               "legal": "law", "admin": "careers", "careers": "careers"}
# AllEvents category page per family (every family also reads the city's 'jobs' page)
ALLEVENTS_CATEGORY = {"healthcare": "health-wellness", "care": "health-wellness", "education": "education",
                      "tech": "technology", "data": "technology", "ux": "technology", "design": "art",
                      "trades": "business", "hospitality": "business", "retail": "business",
                      "marketing": "business", "finance": "business", "sales": "business", "hr": "business",
                      "legal": "business", "admin": "business", "careers": "business"}
_CAREER_RE = re.compile(rf"\b(?:{_CAREER_WORDS})\b", re.I)
_STRONG_CAREER_RE = re.compile(rf"\b(?:{_STRONG_CAREER_WORDS})\b", re.I)
_EXCLUDE_RE = re.compile(r"\b(?:cancel+ed|postponed|sold out|for kids|kids'? class(?:es)?|toddlers?|"
                         r"baby class|speed dating|singles|annual general meeting|agm|employer tickets?|"
                         r"exhibitor(?:s|'s)? (?:tickets?|stands?|packages?)|sponsor(?:ship)? (?:tickets?|packages?))\b",
                         re.I)
# Lifestyle events that share words with health and care ('wellbeing', 'self-care', 'health & beauty'): never for a
# nurse or carer unless the role itself is in that trade (a beautician, a yoga teacher)
_LIFESTYLE_RE = re.compile(r"\b(?:beauty|hair|nails?|lash\w*|brows?|aesthetic\w*|botox|yoga|reiki|holistic|spa|"
                           r"meditation|fitness|wellness|massage|crystals?|sound bath|breathwork|pilates|retreat|"
                           r"self[- ]care|skincare|ayurved\w*|herbal|energy healing|tarot|psychic|manifest\w*|"
                           r"acting|actors?|film|comedy|stand-?up|improv|music|dance|dj|art class|paint and sip|poetry|open mic|"
                           r"supper club|pop-?up|tasting|cooking class|cook-?along|baking class|stay for (?:dinner|drinks)|run club|running club|book club|pub crawl)\b",
                           re.I)
# Generic networking and self-help (the QA's 'Elevating Your Potential' series, founders' mixers, mindset talks):
# kept only when the title also names the user's own field
_GENERIC_RE = re.compile(r"\b(?:mindset|unlock(?:ing)? your|your potential|empower\w*|confidence|personal (?:growth|"
                         r"development|brand\w*)|self[- ]development|abundance|wealth|millionaires?|side hustle|"
                         r"make money|online business|coaching|life coach\w*|vision board|goal setting|founders?|"
                         r"entrepreneur\w*|start-?ups?|investors?|business owners?|small business\w*|"
                         r"women in business|ladies|business networking|networking (?:event|evening|night|mixer|social|"
                         r"drinks|lunch|breakfast|brunch)|after ?work|socials?|mixer|meet ?(?:and|&) ?greet|"
                         r"professionals? networking|young professionals|expats?|newcomers)\b", re.I)


# Business-owner / self-help words that make even a field-named event a sales mixer, not a place to meet employers
_SALESY_RE = re.compile(r"\b(?:mindset|unlock(?:ing)? your|your potential|empower\w*|abundance|wealth|millionaires?|"
                        r"side hustle|make money|online business|life coach\w*|founders?|entrepreneur\w*|"
                        r"investors?|business owners?|service providers?|suppliers?|b2b sales|business networking|"
                        r"personal brand\w*|small business\w*|career reset)\b",
                        re.I)


def grey_enabled() -> bool:
    """Eventbrite pages, the Luma discover API, AllEvents and HTML-only listings (BCS, CIOB, CIM, RIBA, dev.events):
    their terms don't clearly allow automated reading, so they are OFF unless JOB_ELF_EVENTS_GREY=on (owner decision,
    Dec 2026). Their search LINKS stay in extras.search_links either way."""
    return os.environ.get("JOB_ELF_EVENTS_GREY", "off").strip().lower() in ("on", "1", "yes", "true")


def feed_flags() -> dict[str, bool]:
    """Per-group switches for data/events_sources.json feeds ('switch' field). luma_ics = Luma's official iCal
    subscriptions (city pages and community calendars): on unless JOB_ELF_EVENTS_LUMA_ICS=off."""
    return {"luma_ics": os.environ.get("JOB_ELF_EVENTS_LUMA_ICS", "on").strip().lower() not in ("off", "0", "no", "false")}


def _blocked_series_re() -> re.Pattern[str] | None:
    try:
        import events_sources
        pats = [p for p in events_sources.load_catalogue().get("blocked_series") or [] if isinstance(p, str)]
        return re.compile(r"\b(?:" + "|".join(pats) + r")\b", re.I) if pats else None
    except Exception:  # noqa: BLE001 - a broken catalogue never stops events
        return None


_BLOCKED_SERIES_RE = _blocked_series_re()


def topic_for(role: str | None) -> dict[str, str]:
    """'Staff nurse' -> {'key': 'healthcare', 'label': ..., 'eventbrite': 'nursing', 'luma': 'healthcare', 'match': ...}."""
    low = str(role or "").lower()
    for pat, key, label, eb, luma, match in TOPICS:
        if re.search(pat, low):
            if key == "healthcare" and re.search(r"nurs|midwi", low):
                eb = "nursing"
            elif key == "healthcare":
                eb = "healthcare"
            if key == "trades" and not re.search(r"architect|interior", low):
                match = match.replace(_NOT_SW_ARCHITECT + r"architect(?:s|ure)?\b|riba|", "")  # not for a plumber
            return {"key": key, "label": label, "eventbrite": eb, "luma": luma, "match": match}
    key, label, eb, luma, match = _DEFAULT
    return {"key": key, "label": label, "eventbrite": eb, "luma": luma, "match": match}


# ---------------------------------------------------------------- places

# Approximate centres (lat, lon). UK towns come from places.UK_COORDS; these cover the world cities places.py knows.
WORLD_COORDS: dict[str, tuple[float, float]] = {
    "new york": (40.71, -74.01), "san francisco": (37.77, -122.42), "austin": (30.27, -97.74),
    "seattle": (47.61, -122.33), "chicago": (41.88, -87.63), "boston": (42.36, -71.06),
    "los angeles": (34.05, -118.24), "denver": (39.74, -104.99), "atlanta": (33.75, -84.39),
    "miami": (25.76, -80.19), "washington dc": (38.91, -77.04), "washington": (38.91, -77.04),
    "philadelphia": (39.95, -75.17), "san diego": (32.72, -117.16), "san jose": (37.34, -121.89),
    "dallas": (32.78, -96.80), "houston": (29.76, -95.37), "portland": (45.52, -122.68),
    "pittsburgh": (40.44, -79.99), "raleigh": (35.78, -78.64), "nashville": (36.16, -86.78),
    "salt lake city": (40.76, -111.89), "palo alto": (37.44, -122.14), "mountain view": (37.39, -122.08),
    "menlo park": (37.45, -122.18), "sunnyvale": (37.37, -122.04), "minneapolis": (44.98, -93.27),
    "detroit": (42.33, -83.05), "toronto": (43.65, -79.38), "vancouver": (49.28, -123.12),
    "montreal": (45.50, -73.57), "ottawa": (45.42, -75.70), "calgary": (51.05, -114.07), "waterloo": (43.46, -80.52),
    "berlin": (52.52, 13.40), "munich": (48.14, 11.58), "hamburg": (53.55, 9.99), "frankfurt": (50.11, 8.68),
    "cologne": (50.94, 6.96), "stuttgart": (48.78, 9.18), "dusseldorf": (51.23, 6.77), "nuremberg": (49.45, 11.08),
    "leipzig": (51.34, 12.37), "dresden": (51.05, 13.74), "hanover": (52.38, 9.73),
    "amsterdam": (52.37, 4.90), "rotterdam": (51.92, 4.48), "utrecht": (52.09, 5.12), "the hague": (52.08, 4.30),
    "eindhoven": (51.44, 5.47), "paris": (48.86, 2.35), "lyon": (45.76, 4.84), "marseille": (43.30, 5.37),
    "toulouse": (43.60, 1.44), "bordeaux": (44.84, -0.58), "lille": (50.63, 3.06), "nantes": (47.22, -1.55),
    "dublin": (53.35, -6.26), "cork": (51.90, -8.47), "galway": (53.27, -9.05), "limerick": (52.66, -8.63),
    "madrid": (40.42, -3.70), "barcelona": (41.39, 2.17), "valencia": (39.47, -0.38), "seville": (37.39, -5.98),
    "malaga": (36.72, -4.42), "lisbon": (38.72, -9.14), "porto": (41.15, -8.61), "milan": (45.46, 9.19),
    "rome": (41.90, 12.50), "turin": (45.07, 7.69), "warsaw": (52.23, 21.01), "krakow": (50.06, 19.94),
    "wroclaw": (51.11, 17.04), "gdansk": (54.35, 18.65), "zurich": (47.38, 8.54), "geneva": (46.20, 6.14),
    "basel": (47.56, 7.59), "lausanne": (46.52, 6.63), "vienna": (48.21, 16.37), "brussels": (50.85, 4.35),
    "antwerp": (51.22, 4.40), "stockholm": (59.33, 18.07), "gothenburg": (57.71, 11.97),
    "copenhagen": (55.68, 12.57), "oslo": (59.91, 10.75), "helsinki": (60.17, 24.94), "prague": (50.08, 14.44),
    "bangalore": (12.97, 77.59), "mumbai": (19.08, 72.88), "delhi": (28.61, 77.21), "hyderabad": (17.39, 78.49),
    "pune": (18.52, 73.86), "chennai": (13.08, 80.27), "gurgaon": (28.46, 77.03), "noida": (28.54, 77.39),
    "kolkata": (22.57, 88.36), "singapore": (1.35, 103.82), "tokyo": (35.68, 139.69), "osaka": (34.69, 135.50),
    "hong kong": (22.32, 114.17), "manila": (14.60, 120.98), "sydney": (-33.87, 151.21),
    "melbourne": (-37.81, 144.96), "brisbane": (-27.47, 153.03), "perth": (-31.95, 115.86),
    "adelaide": (-34.93, 138.60), "canberra": (-35.28, 149.13), "auckland": (-36.85, 174.76),
    "wellington": (-41.29, 174.78), "sao paulo": (-23.55, -46.63), "rio de janeiro": (-22.91, -43.17),
    "mexico city": (19.43, -99.13), "guadalajara": (20.66, -103.35), "monterrey": (25.69, -100.32),
    "buenos aires": (-34.60, -58.38), "bogota": (4.71, -74.07), "medellin": (6.24, -75.58),
    "cape town": (-33.92, 18.42), "johannesburg": (-26.20, 28.05), "lagos": (6.52, 3.38), "nairobi": (-1.29, 36.82),
    "cairo": (30.04, 31.24), "dubai": (25.20, 55.27), "abu dhabi": (24.45, 54.38), "riyadh": (24.71, 46.68),
    "tel aviv": (32.09, 34.78), "doha": (25.29, 51.53),
}
_US_STATE = {
    "new york": "ny", "san francisco": "ca", "austin": "tx", "seattle": "wa", "chicago": "il", "boston": "ma",
    "los angeles": "ca", "denver": "co", "atlanta": "ga", "miami": "fl", "washington dc": "dc", "washington": "dc",
    "philadelphia": "pa", "san diego": "ca", "san jose": "ca", "dallas": "tx", "houston": "tx", "portland": "or",
    "pittsburgh": "pa", "raleigh": "nc", "nashville": "tn", "salt lake city": "ut", "palo alto": "ca",
    "mountain view": "ca", "menlo park": "ca", "sunnyvale": "ca", "minneapolis": "mn", "detroit": "mi",
}


def _fold(s: str) -> str:
    try:
        import places
        return places.fold(s).strip(" .")
    except Exception:  # noqa: BLE001
        return re.sub(r"\s+", " ", str(s or "").lower()).strip(" .")


def _canon(city: str) -> str:
    try:
        import places
        return places.canonical_city(_fold(city))
    except Exception:  # noqa: BLE001
        return _fold(city)


def city_coords(city: str | None) -> tuple[float, float] | None:
    if not city:
        return None
    try:
        import places
        hit = places.coords(city)
        if hit:
            return tuple(hit)  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    c = _canon(city)
    return WORLD_COORDS.get(c) or WORLD_COORDS.get(_fold(city))


def _country(city: str) -> str | None:
    try:
        import places
        return places.country_of(city)
    except Exception:  # noqa: BLE001
        return None


def _slug(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def is_remote(city: str | None) -> bool:
    return not city or bool(re.search(r"\b(remote|online|anywhere|virtual)\b", str(city), re.I))


def eventbrite_url(city: str | None, topic_slug: str) -> str:
    """Eventbrite browse page for a city (or online) + topic."""
    if is_remote(city):
        return f"https://www.eventbrite.com/d/online/{topic_slug}/"
    name = re.sub(r"^the\s+", "", str(city).strip(), flags=re.I)
    c = _canon(name)
    country = _country(name) or ""
    if country == "united kingdom":
        return f"https://www.eventbrite.co.uk/d/united-kingdom--{_slug(c)}/{topic_slug}/"
    if country == "united states" or c in _US_STATE:
        state = _US_STATE.get(c)
        place = f"{state}--{_slug(c)}" if state else f"united-states--{_slug(c)}"
        return f"https://www.eventbrite.com/d/{place}/{topic_slug}/"
    place = f"{_slug(country)}--{_slug(c)}" if country else _slug(c)
    return f"https://www.eventbrite.com/d/{place}/{topic_slug}/"


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


# ---------------------------------------------------------------- fetching

# Polite spacing per site: Eventbrite answered 429 after ~45 quick page loads, so its pages go one at a time
HOST_GAP_SECONDS = {"eventbrite.": 1.5, "allevents.in": 0.5}
_HOST_LOCKS = {h: threading.Lock() for h in HOST_GAP_SECONDS}
_HOST_LAST: dict[str, float] = {}


def _space(url: str) -> None:
    for host, gap in HOST_GAP_SECONDS.items():
        if host in url:
            with _HOST_LOCKS[host]:
                wait = _HOST_LAST.get(host, 0.0) + gap - time.monotonic()
                if wait > 0:
                    time.sleep(min(wait, gap))
                _HOST_LAST[host] = time.monotonic()
            return


def read_with_deadline(resp: Any, deadline: float, cap: int = 3_000_000) -> bytes:
    """Read a response body, but never past `deadline` (time.monotonic()): a server that trickles a byte every few
    seconds would beat the per-read socket timeout forever. Raises TimeoutError at the deadline."""
    read = getattr(resp, "read1", None) or resp.read
    chunks: list[bytes] = []
    size = 0
    while size < cap:
        if time.monotonic() > deadline:
            raise TimeoutError("response took too long")
        chunk = read(min(65536, cap - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


class _RobotsRedirect(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only when robots.txt also allows the new address (a feed may move to another host)."""

    def __init__(self, allowed: Callable[[str], bool]):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        if not self.allowed(newurl):
            raise PermissionError(f"robots.txt disallows the redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get(url: str, accept: str = "*/*", timeout: float | None = None,
              redirect_allowed: Callable[[str], bool] | None = None) -> str:
    """One GET with a hard limit: `timeout` seconds in all (connect, each socket read, redirects and the whole body;
    robots.txt goes through here too). redirect_allowed(new_url) is asked before following any redirect."""
    _space(url)
    timeout = FETCH_TIMEOUT_SECONDS if timeout is None else timeout
    deadline = time.monotonic() + timeout
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept,
                                               "Accept-Language": "en-GB,en;q=0.8"})
    opener = urllib.request.build_opener(_RobotsRedirect(redirect_allowed)).open if redirect_allowed \
        else urllib.request.urlopen
    with opener(req, timeout=min(timeout, FETCH_TIMEOUT_SECONDS)) as resp:
        if time.monotonic() > deadline:
            raise TimeoutError(f"{url} took longer than {timeout}s")
        return read_with_deadline(resp, deadline).decode("utf-8", errors="replace")


def _pause_for(source: str, exc: BaseException) -> None:
    """A 429/403: pause the whole source (every city and topic), doubling the pause each time it happens again;
    a Retry-After header that asks for longer wins. Caller holds _LOCK."""
    strikes = _STRIKES.get(source, 0) + 1
    _STRIKES[source] = strikes
    wait = min(BLOCKED_MAX_SECONDS, BLOCKED_TTL_SECONDS * 2 ** (strikes - 1))
    try:
        retry = float((getattr(exc, "headers", None) or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        retry = 0.0
    _BLOCKED[source] = time.time() + min(BLOCKED_MAX_SECONDS, max(wait, retry))


def _prune(now: float | None = None) -> None:
    """Drop expired cache entries, finished fetches, old failures and ended pauses; then the least recently used
    entries past MAX_CACHE_ENTRIES. Caller holds _LOCK."""
    now = time.time() if now is None else now
    for k in [k for k, (t, rows) in _CACHE.items() if now - t >= (CACHE_TTL_SECONDS if rows else EMPTY_TTL_SECONDS)]:
        del _CACHE[k]
    while len(_CACHE) > MAX_CACHE_ENTRIES:
        _CACHE.popitem(last=False)
    for k in [k for k, f in _INFLIGHT.items() if f.done()]:
        del _INFLIGHT[k]
    while len(_INFLIGHT) > MAX_CACHE_ENTRIES:
        _INFLIGHT.popitem(last=False)  # only forgets the dedupe handle: the fetch itself still finishes
    for k in [k for k, t in _FAILED.items() if now - t >= FAIL_TTL_SECONDS]:
        del _FAILED[k]
    for k in [k for k, t in _BLOCKED.items() if now >= t]:
        del _BLOCKED[k]


def _fresh(key: tuple) -> list[dict[str, Any]] | None:
    """Cached rows for key if still fresh (no fetching); None otherwise."""
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < (CACHE_TTL_SECONDS if hit[1] else EMPTY_TTL_SECONDS):
            _CACHE.move_to_end(key)
            return hit[1]
    return None


def _cached(key: tuple, fn: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Run fn at most once per key per TTL; failures are remembered for FAIL_TTL_SECONDS (raise)."""
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        # an empty page (blocked, rate-limited, a layout hiccup) is kept only briefly: never hours of 'no events'
        if hit and now - hit[0] < (CACHE_TTL_SECONDS if hit[1] else EMPTY_TTL_SECONDS):
            _CACHE.move_to_end(key)
            return hit[1]
        failed_at = _FAILED.get(key)
        if failed_at and now - failed_at < FAIL_TTL_SECONDS:
            raise RuntimeError(f"{key[0]} failed recently")
        if now < _BLOCKED.get(key[0], 0.0):
            raise RuntimeError(f"{key[0]} is rate-limiting us")
    try:
        rows = fn()
    except Exception as exc:
        with _LOCK:
            _FAILED[key] = time.time()
            if getattr(exc, "code", None) in (403, 429):
                _pause_for(key[0], exc)  # the site asked us to slow down: pause the whole source, every URL
        raise
    with _LOCK:
        _CACHE[key] = (time.time(), rows)
        _CACHE.move_to_end(key)
        _FAILED.pop(key, None)
        _STRIKES.pop(key[0], None)
        _prune()
    return rows


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        _FAILED.clear()
        _BLOCKED.clear()
        _STRIKES.clear()
        _INFLIGHT.clear()


# ---------------------------------------------------------------- parsers (pure: tested offline with fixtures)

def _local_dt(iso: str, tz: str | None) -> dt.datetime | None:
    try:
        when = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    if tz and ZoneInfo is not None:
        try:
            when = when.astimezone(ZoneInfo(tz))
        except Exception:  # noqa: BLE001 - unknown tz name
            pass
    return when


MAX_PRICE = 20.0  # a ticket dearer than this (any currency) is a paid course or dinner, not a networking event


def _price_of(value: Any) -> float | None:
    """A ticket price from a feed value: 12, '12.50', {'cents': 2500}, {'amount': 25}; None when unknown."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
        return float(m.group(0)) if m else None
    if isinstance(value, dict):
        if value.get("cents") is not None:
            p = _price_of(value.get("cents"))
            return p / 100 if p is not None else None
        for k in ("amount", "price", "lowPrice", "value"):
            if value.get(k) is not None:
                return _price_of(value.get(k))
    return None


def _luma_price(entry: dict) -> float | None:
    info = entry.get("ticket_info") if isinstance(entry, dict) else None
    if not isinstance(info, dict):
        return None
    if info.get("is_free"):
        return 0.0
    return _price_of(info.get("price"))


def _eventbrite_price(item: dict) -> float | None:
    offers = item.get("offers")
    offers = offers if isinstance(offers, list) else [offers] if isinstance(offers, dict) else []
    prices = [p for p in (_price_of(o.get("lowPrice", o.get("price"))) for o in offers if isinstance(o, dict))
              if p is not None]
    return min(prices) if prices else None


def parse_luma(data: Any) -> list[dict[str, Any]]:
    """Luma discover JSON -> normalised events (all of them; filtering happens later)."""
    out: list[dict[str, Any]] = []
    entries = (data or {}).get("entries") if isinstance(data, dict) else None
    for entry in entries or []:
        ev = (entry or {}).get("event") if isinstance(entry, dict) else None
        if not isinstance(ev, dict) or not ev.get("name") or not ev.get("url") or not ev.get("start_at"):
            continue
        start = _local_dt(ev["start_at"], ev.get("timezone"))
        if start is None:
            continue
        geo = ev.get("geo_address_info") or {}
        online = ev.get("location_type") == "online"
        coord = ev.get("coordinate") or (geo.get("place_coordinate") if isinstance(geo, dict) else None) or {}
        lat, lon = coord.get("latitude"), coord.get("longitude")
        venue = ""
        if isinstance(geo, dict) and geo.get("mode", "shown") == "shown":
            venue = str(geo.get("address") or geo.get("short_address") or "")
        url = str(ev["url"])
        out.append({
            "title": html.unescape(str(ev["name"])).strip(),
            "start": start.isoformat(), "date": start.date().isoformat(), "has_time": True,
            "venue": "Online" if online else venue,
            "city": "Online" if online else str((geo or {}).get("city") or ""),
            "online": online,
            "coords": (float(lat), float(lon)) if lat is not None and lon is not None else None,
            "url": url if url.startswith("http") else f"https://luma.com/{url.lstrip('/')}",
            "source": "Luma", "text": "", "price": _luma_price(entry),
        })
    return out


_LDJSON_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)


def parse_eventbrite(page: str) -> list[dict[str, Any]]:
    """Eventbrite /d/ browse page -> events from its schema.org ItemList JSON-LD."""
    out: list[dict[str, Any]] = []
    for block in _LDJSON_RE.findall(page or ""):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        lists = data if isinstance(data, list) else [data]
        for lst in lists:
            if not isinstance(lst, dict):
                continue
            for li in lst.get("itemListElement") or []:
                item = li.get("item") if isinstance(li, dict) else None
                if not isinstance(item, dict) or item.get("@type") != "Event":
                    continue
                name, url, start = item.get("name"), item.get("url"), item.get("startDate")
                if not name or not url or not start:
                    continue
                s = str(start)
                try:
                    has_time = "T" in s
                    when = dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if has_time \
                        else dt.datetime.combine(dt.date.fromisoformat(s[:10]), dt.time())
                except ValueError:
                    continue
                loc = item.get("location") or {}
                if isinstance(loc, list):
                    loc = loc[0] if loc else {}
                addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                if not isinstance(addr, dict):
                    addr = {}
                geo = (loc.get("geo") or {}) if isinstance(loc, dict) else {}
                mode = str(item.get("eventAttendanceMode") or "")
                online = "Online" in mode or (isinstance(loc, dict) and loc.get("@type") == "VirtualLocation")
                try:
                    coords = (float(geo["latitude"]), float(geo["longitude"]))
                except (KeyError, TypeError, ValueError):
                    coords = None
                venue = html.unescape(str(loc.get("name") or "")).strip() if isinstance(loc, dict) else ""
                venue = re.sub(r"\s+", " ", venue)
                city = str(addr.get("addressLocality") or "").strip()
                if not online and (not city or city == "-") and (not venue or venue.lower() == "online"):
                    online = venue.lower() == "online"
                out.append({
                    "title": re.sub(r"\s+", " ", html.unescape(str(name))).strip(),
                    "start": when.isoformat(), "date": when.date().isoformat(), "has_time": has_time,
                    "venue": "Online" if online else venue,
                    "city": "Online" if online else ("" if city == "-" else city),
                    "online": online, "coords": coords,
                    "url": str(url).split("?")[0], "source": "Eventbrite",
                    "text": re.sub(r"\s+", " ", html.unescape(str(item.get("description") or "")))[:400],
                    "price": _eventbrite_price(item),
                })
    return _eventbrite_enrich(out, page)


def _eventbrite_enrich(rows: list[dict[str, Any]], page: str) -> list[dict[str, Any]]:
    """Add the start time, series and tags from the page's embedded search data (the JSON-LD has the day only);
    drop events the organiser cancelled."""
    try:
        import events_sources
        extra = events_sources.parse_eventbrite_extra(page) if '"eventbrite_event_id"' in (page or "") else {}
    except Exception:  # noqa: BLE001 - enrichment is a bonus
        extra = {}
    if not extra:
        return rows
    out = []
    for r in rows:
        x = extra.get(events_sources.eventbrite_id(r["url"]))
        if x:
            if x.get("cancelled"):
                continue
            m = re.match(r"^(\d{1,2}):(\d{2})", str(x.get("time") or ""))
            if m and not r.get("has_time"):
                when = dt.datetime.fromisoformat(r["start"]).replace(hour=int(m.group(1)), minute=int(m.group(2)))
                r = {**r, "start": when.isoformat(), "has_time": True}
            r = {**r, "series": f"eb-series:{x['series']}" if x.get("series") else r.get("series", ""),
                 "text": f"{r.get('text') or x.get('summary') or ''} {x.get('tags') or ''}".strip()[:600]}
        out.append(r)
    return out


# ---------------------------------------------------------------- source calls

def _luma(city: str | None, topic: dict[str, str]) -> list[dict[str, Any]]:
    where = city_coords(city) if not is_remote(city) else None
    if not is_remote(city) and where is None:
        return []  # unknown place: don't fall back to the server's own location
    key = ("luma", round(where[0], 2) if where else None, round(where[1], 2) if where else None, topic["luma"])

    return _cached(key, lambda: _luma_fetch(where, topic["luma"]))


def _luma_fetch(where: tuple[float, float] | None, query: str) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"pagination_limit": 50, "query": query}
    if where:
        q.update({"latitude": where[0], "longitude": where[1]})
    return parse_luma(json.loads(_http_get(f"{LUMA_URL}?{urllib.parse.urlencode(q)}", "application/json")))


def _eventbrite(city: str | None, topic: dict[str, str]) -> list[dict[str, Any]]:
    url = eventbrite_url(city, topic["eventbrite"])
    return _cached(("eventbrite", url), lambda: parse_eventbrite(_http_get(url, "text/html")))


SOURCES: list[Callable[[str | None, dict[str, str]], list[dict[str, Any]]]] = [_luma, _eventbrite]


# ---------------------------------------------------------------- extra sources (when the core is short, or prefetch)

# (display name, cache key, fetch). key[0] is the backoff group: a 429 from any Eventbrite page pauses all of them.
ExtraPlan = tuple[str, tuple, Callable[[], list[dict[str, Any]]]]

ALLEVENTS_URL = "https://allevents.in/{city}/{category}"
DEV_EVENTS_URL = "https://dev.events/{path}"
NATIONAL_URLS = {
    "Get Into Teaching": ["https://getintoteaching.education.gov.uk/events",
                          "https://getintoteaching.education.gov.uk/events?page=2"],
    "BCS": ["https://www.bcs.org/events-calendar/"],
    "CIOB": ["https://www.ciob.org/events"],
    "CIM": ["https://www.cim.co.uk/events/"],
    "RIBA": ["https://www.architecture.com/whats-on"],
}
NATIONAL_FAMILIES = {"Get Into Teaching": {"education"}, "BCS": {"tech", "data"}, "CIOB": {"trades"},
                     "CIM": {"marketing"}, "RIBA": {"trades", "design"}}
DEV_EVENTS_FAMILIES = {"tech", "data", "ux", "design"}
_DEV_EVENTS_REGION = {"united kingdom": "EU/GB", "ireland": "EU/IE", "united states": "NA/US", "germany": "EU/DE",
                      "france": "EU/FR", "netherlands": "EU/NL", "spain": "EU/ES", "portugal": "EU/PT"}
# Get Into Teaching events are for teacher training in England
_NOT_ENGLAND = {"glasgow", "edinburgh", "aberdeen", "dundee", "inverness", "stirling", "perth", "paisley",
                "cardiff", "swansea", "newport", "wrexham", "bangor", "belfast", "derry", "londonderry", "lisburn",
                "newry"}


def _country_of(city: str | None) -> str:
    if is_remote(city):
        return "united kingdom" if re.search(r"\b(?:uk|united kingdom|england|britain)\b", str(city or ""), re.I) \
            else ""
    return _country(str(city)) or ""


def _national_parse(name: str, page: str) -> list[dict[str, Any]]:
    import events_sources as es
    today = dt.date.today()
    return {"Get Into Teaching": lambda: es.parse_get_into_teaching(page), "BCS": lambda: es.parse_bcs(page, today),
            "CIOB": lambda: es.parse_ciob(page), "CIM": lambda: es.parse_cim(page),
            "RIBA": lambda: es.parse_riba(page, today)}[name]()


def _feed_fetch(feed: dict[str, Any], url: str) -> list[dict[str, Any]]:
    """One catalogue feed: robots.txt first (cached 24h), then the feed itself."""
    import events_feeds
    def robots_ok(u: str) -> bool:
        return events_feeds.robots_allowed(u, lambda r: _http_get(r, "text/plain"))
    if not robots_ok(url):
        raise PermissionError(f"robots.txt disallows {url}")
    return events_feeds.parse_feed(feed, _http_get(url, "application/json, text/calendar, */*",
                                                   redirect_allowed=robots_ok))


def extra_plans(city: str | None, topic: dict[str, str], role: str = "") -> list[ExtraPlan]:
    """Every fetch worth making for this city + role family beyond the core sources (none of them run here):
    open feeds from data/events_sources.json (always), Get Into Teaching (OGL, always), and, only with
    JOB_ELF_EVENTS_GREY=on, the grey sources (Luma discover, Eventbrite jobs fairs, AllEvents, dev.events, HTML
    listings)."""
    import events_feeds
    import events_sources as es
    plans: list[ExtraPlan] = []
    key_fam = topic["key"]
    remote = is_remote(city)
    where = None if remote else city_coords(city)
    country = _country_of(city)
    grey = grey_enabled()
    today = dt.date.today()
    # 1. open feeds (iCal / Localist / Events Calendar REST / IEEE) near the city, or global ones
    for feed in events_feeds.feeds_for(where, key_fam, remote=remote, country=country, flags=feed_flags()):
        u = events_feeds.feed_url(feed, today)
        plans.append((str(feed.get("source") or feed["name"]), (f"feed:{feed['id']}", u),
                      lambda f=feed, u=u: _feed_fetch(f, u)))
    if grey:
        # 2. Luma discover, a second family word
        second = LUMA_SECOND.get(key_fam)
        if second and second != topic["luma"] and (remote or where):
            plans.append(("Luma", ("luma", round(where[0], 2) if where else None,
                                   round(where[1], 2) if where else None, second), lambda: _luma_fetch(where, second)))
        # 3. Eventbrite jobs fairs in the city (shared by every role there)
        if not remote and key_fam not in DEV_EVENTS_FAMILIES:
            url = eventbrite_url(city, "jobs-fair")
            plans.append(("Eventbrite", ("eventbrite", url), lambda: parse_eventbrite(_http_get(url, "text/html"))))
        # 4. AllEvents: the city's 'jobs' page + the family's category page
        ae_city = "online" if remote else _slug(_canon(re.sub(r"^the\s+", "", str(city), flags=re.I)))
        if ae_city and (remote or where or country):
            for cat in dict.fromkeys(["jobs", ALLEVENTS_CATEGORY.get(key_fam, "business")]):
                u = ALLEVENTS_URL.format(city=ae_city, category=cat)
                plans.append(("AllEvents", ("allevents", u), lambda u=u: es.parse_allevents(_http_get(u, "text/html"))))
        # 5. dev.events (tech conferences and meetups)
        if key_fam in DEV_EVENTS_FAMILIES:
            region = _DEV_EVENTS_REGION.get(country)
            path = "ON" if remote else (f"{region}/{'-'.join(w.capitalize() for w in _canon(str(city)).split())}"
                                         if region else "")
            if path:
                u = DEV_EVENTS_URL.format(path=path)
                plans.append(("dev.events", ("devevents", u),
                              lambda u=u: es.parse_jsonld_events(_http_get(u, "text/html"), "dev.events")))
    # 6. UK national listings for the family (one fetch serves every city). Get Into Teaching is GOV.UK content under
    # the Open Government Licence; BCS, CIOB, CIM and RIBA are HTML pages with no clear permission: grey only.
    if country == "united kingdom":
        for name, fams in NATIONAL_FAMILIES.items():
            if key_fam not in fams or (name != "Get Into Teaching" and not grey):
                continue
            if name == "Get Into Teaching" and not remote and _canon(str(city)) in _NOT_ENGLAND:
                continue
            if name == "RIBA" and not re.search(r"architect|design|surveyor|planner|technologist", role or "", re.I):
                continue  # RIBA talks are for architects, not for every electrician or plumber
            for u in NATIONAL_URLS[name]:
                plans.append((name, (_slug(name), u), lambda n=name, u=u: _national_parse(n, _http_get(u, "text/html"))))
    return plans


# ---------------------------------------------------------------- ranking

_SHARED_FAMILIES = {("healthcare", "care"), ("care", "healthcare"), ("ux", "design"), ("design", "ux"),
                    ("data", "tech"), ("tech", "data")}


def _other_field(title: str, key: str) -> bool:
    """True when the title is clearly about a different field (its own topic words, not this topic's)."""
    for _pat, k, _label, _eb, _luma, match in TOPICS:
        if k != key and (key, k) not in _SHARED_FAMILIES and re.search(rf"\b(?:{match})", title, re.I):
            return True
    return False


def _score(ev: dict[str, Any], topic: dict[str, str], role: str) -> int:
    """0 = not for this role. The title must name the field, or be a careers event that names no other field;
    generic networking / self-help and lifestyle events need the field in the title too."""
    # the venue named in a title ('... Hour at Hotel Lincoln') is not the field: a recruiters' social isn't for hotel staff
    title = re.sub(r"(?:\bat|@)\s+(?:[Tt]he\s+)?[Hh][oô]tel\b(?:\s+[A-Z][\w'&-]*){0,3}|(?:\bat|@)\s+(?:[Tt]he\s+)?"
                   r"(?:[A-Z][\w'&-]*\s+){1,4}(?:[Hh]otel|[Ii]nn|[Rr]estaurant)\b", " ", str(ev.get("title", "")))
    hay = f"{title} {ev.get('text', '')}"
    match_re = re.compile(rf"\b(?:{topic['match']})", re.I)
    in_title = {m.group(0).lower() for m in match_re.finditer(title)}
    hits_title = len(in_title)
    hits_desc = min(2, len({m.group(0).lower() for m in match_re.finditer(hay)} - in_title))
    if topic["key"] == "careers":
        hits_title = hits_desc = 0  # careers words are not a field: a nurses' open day stays a nurses' event
    strong = bool(_STRONG_CAREER_RE.search(title))
    career = strong or bool(_CAREER_RE.search(title))
    if not hits_title and not strong:
        return 0  # the title must name the field, or be a real careers event (a fair, a recruitment day)
    if not hits_title and _other_field(title, topic["key"]):
        return 0  # a nurses' recruitment day is a careers event, but not for a software engineer
    if not hits_title and not strong and (_GENERIC_RE.search(title) or topic["key"] == "careers"):
        return 0  # 'Elevate your career' mixers, founders' socials: not a place to meet people who hire for this
    life = [m.group(0).lower() for m in _LIFESTYLE_RE.finditer(title)]
    if life and not any(w[:4] in (role or "").lower() for w in life):
        return 0  # 'Health & Beauty networking' is not for a nurse; 'Actors networking' is not for an electrician
    if _BLOCKED_SERIES_RE is not None and _BLOCKED_SERIES_RE.search(title):
        return 0  # generic paid networking series (data/events_sources.json: blocked_series)
    score = 3 * hits_title + hits_desc + (5 if strong else 2 if career else 0)
    if _SALESY_RE.search(title) and not strong:
        score -= 4  # 'Medical Connections | Business Entrepreneurs & NHS Service Providers': a sales mixer
    if re.search(r"\b(?:networking|meet-?ups?|careers?|recruitment|conference|summit|open days?|"
                 r"talks?|panel|hackathon|fair|webinar|seminar|study days?|forum|expo|festival|open evenings?|mixer|"
                 r"social|breakfast|roundtable|information (?:session|event|evening)|q ?& ?a)\b", title, re.I):
        score += 2
    for w in {w for w in re.findall(r"[a-z]{4,}", role.lower())} - {"senior", "junior", "assistant", "manager"}:
        if re.search(rf"\b{re.escape(w)}", title, re.I):
            score += 3
    return score


# Not networking or careers events: paid courses and bootcamps, sales webinars, college/campus open days (for
# would-be students), and pay-to-present 'International Conference on ...' events
_NOT_NETWORKING_RE = re.compile(
    r"\b(?:training|course|courses|bootcamp|boot camp|intensive|certification|certificate (?:course|program\w*)|"
    r"diploma|crash course|masterclass(?:es)?|learn (?:to|how)|become an?|(?:\d+|one|two|three|five)[- ]day|"
    r"program(?:me)? (?:for|in)|transform your|"
    r"(?:\d+(?:st|nd|rd|th)\s+)?(?:global|international|world|annual) conference on|"
    r"(?:campus|college|university|sixth form|school)\b[^|]{0,30}\bopen (?:day|evening)s?|"
    r"open (?:day|evening)s?\b[^|]{0,15}\b(?:campus|college|university|sixth form)|"
    r"education festival|prospective students?|undergraduate|postgraduate open|"
    # paid courses and sales webinars: 'SQL Power Skills: Master Queries...', 'Free Career Growth Webinar',
    # '... Workshop', 'Financial Modelling', '2nd Global Summit on ...'
    r"master (?:queries|excel|sql|python|power bi|tableau|data)\w*|power skills|workshop|"
    r"free career (?:growth|guidance|advice)|explore a career in|financial modell?ing|"
    r"(?:\d+(?:st|nd|rd|th)\s+)?(?:global|international|world) summit on|"
    # 'AI for Excel in a Week', '2027 - February - Data Analytics on Power BI', 'Break into Data Analytics'
    r"in\s+(?:a|one|two|\d+)\s+(?:week|weeks|days|weekend)|break\s+into|get\s+certified|"
    r"(?:19|20)\d\d\s*[-–:]\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s*[-–:])", re.I)
# Courses and CPD sold as events, for every field (teachers too): 'Intro to Adobe Illustrator (Online) Jan 12th - Mar
# 9th', 'Power BI: Intelligence to Insights' webinars, 'Teacher Development Workshop', accredited diplomas
_COURSE_RE = re.compile(
    r"\b(?:intro(?:duction)?\s+to|workshop|cpd|accredited|diploma|masterclass(?:es)?|bootcamp|"
    r"certification|certificate\s+(?:in|course)|level\s+[1-7]\s+(?:award|certificate|course)|course|"
    r"teacher\s+development|professional\s+development|online\s+learning|e-?learning|refresher|"
    r"(?:basic|immediate|advanced) life support|first aid|manual handling|food (?:hygiene|safety) level|"
    r"training day)\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}(?:st|nd|rd|th)?\s*[-–]\s*"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}", re.I)
# Online events run for one country's job seekers (US federal fairs, US nursing boards, Canadian agencies): never shown
# to someone looking in the UK or Europe
_AMERICAS_ONLY_RE = re.compile(
    r"\b(?:usps|irs|veterans?|military\s+spouses?|board\s+of\s+nursing|post-?bon|nclex|usa|u\.s\.a?\.?|"
    r"united\s+states|america|american|canada|canadian|ontario|toronto|quebec|california|texas|florida|new\s+york|"
    r"nyc|chicago|san\s+francisco|\bsf\b|chamber\s+of\s+commerce|pst|pdt|est|edt|cst|cdt|pacific\s+time|"
    r"eastern\s+time|von\s+canada|"
    r"alabama|alaska|arizona|arkansas|colorado|connecticut|delaware|georgia\s+(?:state|usa)|hawaii|idaho|illinois|"
    r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|"
    r"montana|nebraska|nevada|new\s+hampshire|new\s+jersey|new\s+mexico|north\s+carolina|north\s+dakota|ohio|"
    r"oklahoma|oregon|pennsylvania|rhode\s+island|south\s+carolina|south\s+dakota|tennessee|utah|vermont|virginia|"
    r"washington\s+(?:state|dc|d\.c\.)|wisconsin|wyoming|atlanta|houston|dallas|seattle|boston|los\s+angeles|"
    r"philadelphia|phoenix|denver|detroit|miami|vancouver|montreal|calgary|alberta|british\s+columbia)\b", re.I)
# Eventbrite sites for other countries: an online event listed there is run for that country's job seekers
# (the plain .com site is the US one: UK and European organisers list on .co.uk, .de, .ie, .fr ...)
_FAR_EVENTBRITE_RE = re.compile(r"//(?:www\.)?eventbrite\.(?:ca|com\.au|co\.nz|com\.mx|com\.br|sg|hk|com)/", re.I)
_EUROPE_RE = re.compile(r"\b(?:uk|united\s+kingdom|england|scotland|wales|northern\s+ireland|ireland|europe|germany|"
                        r"france|spain|italy|netherlands|portugal|poland|belgium|austria|switzerland|sweden|norway|"
                        r"denmark|finland)\b", re.I)


_HIRING_EVENT_RE = re.compile(r"\b(?:jobs? fairs?|careers? fairs?|hiring (?:events?|fairs?|days?)|recruitment "
                              r"(?:events?|days?|fairs?|drives?)|jobs? expos?|meet the employers?)\b", re.I)


def _far_online(ev: dict[str, Any], city: str | None) -> bool:
    """An online event that is really for the Americas, shown to a UK/Europe job seeker."""
    if not _EUROPE_RE.search(str(city or "")):
        return False
    if _AMERICAS_ONLY_RE.search(f"{ev.get('title') or ''} {ev.get('venue') or ''}"):
        return True
    if _FAR_EVENTBRITE_RE.search(str(ev.get("url") or "")) and not _EUROPE_RE.search(str(ev.get("title") or "")):
        return True
    try:
        when = dt.datetime.fromisoformat(str(ev.get("start")))
    except (TypeError, ValueError):
        return False
    off = when.utcoffset() if when.tzinfo else None
    return off is not None and off.total_seconds() <= -3 * 3600  # an organiser in an American time zone


_STUDENT_OPEN_DAY_RE = re.compile(r"\b(?:undergraduate|postgraduate open|prospective students?|applicant days?|"
                                  r"(?:master'?s?|degree|mph|msw|mba|msc|bsc|phd|doctoral|program(?:me)?s?)\b[^|]{0,60}"
                                  r"\binfo(?:rmation)? sessions?|info(?:rmation)? sessions?\b[^|]{0,40}\b(?:master'?s?|"
                                  r"degree|program(?:me)?s?)\b|"
                                  r"pre-?degree|foundation (?:year|diploma)|education festival|"
                                  r"(?:campus|college|university|uni|sixth form|film school)\b[^|]{0,30}\bopen "
                                  r"(?:day|evening)s?)\b|\bopen (?:day|evening)s?\b[^|]{0,15}\b(?:campus|college|"
                                  r"university|sixth form)\b", re.I)
# Words that make 'design' another trade: urban planning, interiors, gardens; 'integrated care' is health policy
_OFF_DESIGN_RE = re.compile(r"\b(?:urban|interior|landscape|garden|kitchen|architectur\w*|integrated care|"
                            r"bathroom|floral|nail|cake)\b", re.I)
# Recruitment events for people who aren't teachers yet: never for a qualified teacher (only trainees and changers)
_INTO_TEACHING_RE = re.compile(r"\bget into teaching\b|\bITE\b|initial teacher (?:training|education)|"
                               r"train(?:ing)? to (?:teach|be a teacher)", re.I)
_NEW_TO_TEACHING_RE = re.compile(r"trainee|student|graduate|career chang|unqualified|aspiring|teaching assistant", re.I)
_TEACHING_ROLE_RE = re.compile(r"teach|tutor|lectur|trainer|instructor|coach|educat", re.I)


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()[:60]


def _series_key(ev: dict[str, Any]) -> str:
    """Events from one series (one organiser's weekly networking, 'X | Elevating Your Potential - <City>') share a
    key, so a series fills at most one slot."""
    if ev.get("series"):
        return str(ev["series"])
    t = str(ev.get("title") or "").lower()
    if "|" in t:
        t = t.rsplit("|", 1)[1] if len(t.rsplit("|", 1)[1].split()) >= 2 else t.split("|", 1)[0]
    t = re.sub(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b|\d+(?:st|nd|rd|th)?|[^a-z ]+", " ", t)
    return " ".join(t.split()[:4])


def _short(title: str, n: int = 28) -> str:
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    t = re.split(r"\s+[|–—]\s+|:\s", t, maxsplit=1)[0] if len(t) > n else t
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0].rstrip(",;:-") + "…"


def price_label(ev: dict[str, Any]) -> str:
    """'Free', '£5', '' (unknown)."""
    p = ev.get("price")
    if not isinstance(p, (int, float)) or isinstance(p, bool):
        return ""
    if p == 0:
        return "Free"
    cur = "$" if "eventbrite.com/" in str(ev.get("url") or "") or str(ev.get("city") or "").lower() == "new york" \
        else "€" if re.search(r"eventbrite\.(?:ie|de|fr|es|nl)/", str(ev.get("url") or "")) else "£"
    return f"{cur}{p:.0f}" if float(p).is_integer() or p >= 10 else f"{cur}{p:.2f}"


def _near(ev: dict[str, Any], home: tuple[float, float] | None, home_names: set[str]) -> bool:
    c = ev.get("coords")
    if home and c:
        return _km(home, tuple(c)) <= NEAR_KM
    if _fold(str(ev.get("city") or "")) in home_names:
        return True
    # national listings without coordinates: the town named in the venue or (BCS) the title
    blob = f" {_fold(str(ev.get('venue') or ''))} {_fold(str(ev.get('title') or ''))} "
    return any(n and re.search(rf"\b{re.escape(n)}\b", blob) for n in home_names)


def select_events(rows: list[dict[str, Any]], role: str, city: str | None, start: dt.date, end: dt.date,
                  now: dt.datetime | None = None, limit: int | None = MAX_RESULTS,
                  exclude: set[str] | frozenset[str] | None = None,
                  require_time: bool | None = None) -> list[dict[str, Any]]:
    """Pure: keep relevant, upcoming (never past), in-window (next 7 days at most), nearby (within 25 miles, or
    online) events with a start time; best first, at most one per series. `exclude`: urls or normalised titles
    already shown ('more events'). require_time defaults to on, except in the legacy grey mode (Eventbrite browse
    pages often list a day only)."""
    if require_time is None:
        require_time = not grey_enabled()
    topic = topic_for(role)
    now = now or dt.datetime.now(dt.timezone.utc)
    today = max(start, now.date() if now.tzinfo is None else now.astimezone().date())
    end = min(end, today + dt.timedelta(days=MAX_DAYS_AHEAD))
    remote = is_remote(city)
    home = None if remote else city_coords(city)
    home_names = set() if remote else {n for n in {_fold(city or ""), _canon(city or "")} if n}
    skip = {str(x) for x in (exclude or ())}
    field_re = re.compile(rf"\b(?:{topic['match']})", re.I)
    local_tz = None
    if home is not None and ZoneInfo is not None:
        import events_feeds
        name = events_feeds.tz_near(home)
        local_tz = ZoneInfo(name) if name else None
    scored: list[tuple[int, str, dict[str, Any]]] = []
    seen: set[str] = set()
    for ev in rows:
        title = str(ev.get("title") or "")
        if not title or _EXCLUDE_RE.search(title) or ev.get("cancelled"):
            continue
        norm = _norm_title(title)
        if str(ev.get("url") or "") in skip or norm in skip:
            continue  # already shown on an earlier page
        if _STUDENT_OPEN_DAY_RE.search(title):
            continue  # an undergraduate open day is for would-be students, never for job seekers (teachers too)
        if _NOT_NETWORKING_RE.search(title) and not _TEACHING_ROLE_RE.search(role or ""):
            continue  # a course or a student open day is not a place to meet people who hire
        if _COURSE_RE.search(title):
            continue  # a paid course, webinar or CPD session (Eventbrite browse pages carry no price to cap)
        price = ev.get("price")
        if isinstance(price, (int, float)) and price > MAX_PRICE:
            continue  # a £25 dinner or a $199 course: not a free or cheap place to meet people who hire
        if topic["key"] in ("design", "ux") and _OFF_DESIGN_RE.search(title) \
                and not _OFF_DESIGN_RE.search(role or ""):
            continue  # 'Urban Design Festive Social' is not for a graphic designer
        if _INTO_TEACHING_RE.search(title) and not (_NEW_TO_TEACHING_RE.search(role or "")
                                                     or not _TEACHING_ROLE_RE.search(role or "")):
            continue  # 'Get Into Teaching' is for people who aren't teachers yet
        if ev.get("source") == "Get Into Teaching" and not _NEW_TO_TEACHING_RE.search(role or "") \
                and _TEACHING_ROLE_RE.search(role or ""):
            continue  # every DfE event is teacher-training information: only for trainees, TAs and changers
        if require_time and not ev.get("has_time", "T" in str(ev.get("start") or "")):
            continue  # every event shown has a time (rows without the flag: an ISO start with a clock time)
        if not str(ev.get("url") or "").startswith(("https://", "http://")):
            continue
        try:
            when = dt.datetime.fromisoformat(str(ev["start"]))
        except (KeyError, ValueError):
            continue
        if when.tzinfo is not None and ev.get("has_time") and local_tz is not None:
            when = when.astimezone(local_tz)  # a Luma feed writes UTC: show the user's local time
            ev = {**ev, "start": when.isoformat(), "date": when.date().isoformat()}
        if when.date() < today or when.date() > end:
            continue
        if ev.get("has_time") and when.tzinfo is not None and when < now.astimezone(when.tzinfo):
            continue  # already started today
        if ev.get("online") and _far_online(ev, city if remote else _country(city or "") or city):
            continue
        if remote:
            if not ev.get("online"):
                continue
        elif not ev.get("online") and not _near(ev, home, home_names):
            continue
        elif ev.get("online") and ev.get("source") == "dev.events":
            continue  # its city pages carry worldwide online conferences (German, US...): only for remote searches
        if ev.get("online") and not remote and local_tz is not None and ev.get("has_time") and \
                not ONLINE_HOURS[0] <= when.hour < ONLINE_HOURS[1]:
            continue  # a US evening webinar at 1am in Manchester is not one to join
        if ev.get("online") and ev.get("country") and ev["country"] != (_country(city or "") or ev["country"]) and \
                (_HIRING_EVENT_RE.search(title) or (not ONLINE_GENERIC_ABROAD and
                                                     not re.search(rf"\b(?:{topic['match']})", title, re.I))):
            # an online job fair is still one country's employers, and a public job centre's resume class (US
            # résumés, state job portals) is for its own country: only events about the user's field travel
            continue
        tag = re.match(r"\s*\[([^\]]{2,30})\]", title) if ev.get("online") else None
        if tag and not remote and not any(n and n in _fold(tag.group(1)) for n in home_names):
            continue  # '[Kanpur] n8n meetup (online)': a local chapter's online meetup, for that city
        if norm in seen:
            continue
        s = _score(ev, topic, role or "")
        if s < MIN_SCORE:
            continue
        seen.add(norm)
        generic = not field_re.search(title)  # a careers event for anyone (resume class, jobs fair), not this field
        # generic events rotate by role and place, so one resume class doesn't fill every search
        rank = -s if not generic else zlib.crc32(f"{topic['key']}|{role}|{city}|{ev.get('url')}".encode())
        scored.append((rank, str(ev["start"]), {**ev, "_generic": generic}))
    # in-person events near the user first, then online ones; within each, this field's events (best first) before
    # generic careers events; at most MAX_ONLINE online when there are local ones too (remote searches are all online)
    scored.sort(key=lambda t: (bool(t[2].get("online")) and not remote, t[2]["_generic"], t[0], t[1]))
    picked: list[dict[str, Any]] = []
    series: set[str] = set()
    online_n = generic_n = 0
    for _, _, e in scored:
        sk = _series_key(e)
        if sk and sk in series:
            continue  # one slot per series: never 11 nights of the same paid networking brand
        if e.get("online") and not remote and online_n >= MAX_ONLINE and len(picked) > online_n:
            continue
        if e["_generic"] and limit is not None and generic_n >= (MAX_GENERIC if not skip else MAX_GENERIC - 1):
            continue  # at most 2 general careers classes on the first page and 1 on 'More events' (3 in all):
            # this field's own events, and variety, come first
        series.add(sk)
        picked.append(dict(e))
        online_n += bool(e.get("online"))
        generic_n += bool(e["_generic"])
        if limit is not None and len(picked) >= limit:
            break
    picked.sort(key=lambda e: e["start"])
    for e in picked:
        e["when"] = format_when_12h(e)
        e["price_label"] = price_label(e)
        e["where"] = ONLINE_LABEL if e.get("online") else ", ".join(
            x for x in dict.fromkeys([str(e.get("venue") or "")[:40], str(e.get("city") or "")]) if x) or "See listing"
        e["button_label"] = f"Open: {_short(e.get('title') or 'event')}"
        c = e.get("coords")
        e["km"] = round(_km(home, tuple(c)), 1) if home and c and not e.get("online") else None
        e.pop("text", None)
        e.pop("_generic", None)
        e.pop("coords", None)
        e.pop("series", None)
    return picked


def format_when(ev: dict[str, Any]) -> str:
    try:
        when = dt.datetime.fromisoformat(str(ev["start"]))
    except (KeyError, ValueError):
        return str(ev.get("date") or "")
    day = f"{when.strftime('%a')} {when.day} {when.strftime('%b')}"
    if ev.get("has_time"):
        return f"{day}, {when.strftime('%H:%M')}"
    return day


def format_when_12h(ev: dict[str, Any]) -> str:
    """'Thu 18 Dec, 6:30pm' / 'Thu 18 Dec, 7pm' / 'Thu 18 Dec' (no time listed)."""
    try:
        when = dt.datetime.fromisoformat(str(ev["start"]))
    except (KeyError, ValueError):
        return str(ev.get("date") or "")
    day = f"{when.strftime('%a')} {when.day} {when.strftime('%b')}"
    if not ev.get("has_time"):
        return day
    h = when.hour % 12 or 12
    clock = f"{h}{'' if when.minute == 0 else f':{when.minute:02d}'}{'am' if when.hour < 12 else 'pm'}"
    return f"{day}, {clock}"


# ---------------------------------------------------------------- public

def _jobs(role: str, city: str | None) -> list[tuple[str, cf.Future]]:
    """One future per source; a fetch already running for the same (source, city, topic) is shared."""
    topic = topic_for(role)
    futs = []
    for fn in (SOURCES if grey_enabled() else []):  # grey core sources only with JOB_ELF_EVENTS_GREY=on
        key = (fn.__name__, _fold(city or "online"), topic["key"], topic["eventbrite"], topic["luma"])
        with _LOCK:
            fut = _INFLIGHT.get(key)
            if fut is None or fut.done():  # finished fetches live on in _CACHE / _FAILED
                fut = _POOL.submit(fn, city, topic)
                _INFLIGHT[key] = fut
                _prune()
        futs.append((fn.__name__.strip("_").title(), fut))
    return futs


def _submit_plan(plan: ExtraPlan) -> cf.Future:
    name, key, fetch = plan
    with _LOCK:
        fut = _INFLIGHT.get(key)
        if fut is None or fut.done():
            fut = _POOL.submit(_cached, key, fetch)
            _INFLIGHT[key] = fut
            _prune()
    return fut


def find_events(role: str | None, city: str | None, start: dt.date | None = None, end: dt.date | None = None, *,
                budget: float = TOTAL_BUDGET_SECONDS, now: dt.datetime | None = None,
                limit: int = MAX_RESULTS, exclude: set[str] | frozenset[str] | None = None) -> dict[str, Any]:
    """-> {"events": [...up to `limit`], "more": bool, "sources_ok": [...], "sources_failed": [...],
    "extra_failed": [...], "topic": label}.

    Each event: title, start (ISO), when ('Thu 18 Dec, 6:30pm'), where ('Venue, City' or 'Online'), venue, city,
    online, url, source, price_label ('Free', '£5', ''), button_label ('Open: <short title>').
    `exclude` = urls / titles already shown, so 'more events' pages through new ones. "more" = another page exists.
    By default (JOB_ELF_EVENTS_GREY off) the sources are the open feeds near the city (data/events_sources.json) and
    Get Into Teaching, all fetched in parallel within the budget. With grey on, the core sources (Luma discover,
    Eventbrite) run first and the rest only when they give fewer than `limit` relevant events. "no_sources" = no
    feed covers this place yet. "empty_note" = the honest one-liner when nothing is shown ('No open event listings
    near Leeds this week yet'); "search_links" = Luma / Meetup / Eventbrite searches for the role and city (always)."""
    role = str(role or "")
    now = now or dt.datetime.now(dt.timezone.utc)
    start = start or now.date()
    end = end or (start + dt.timedelta(days=MAX_DAYS_AHEAD))
    topic = topic_for(role)
    t0 = time.monotonic()
    futs = _jobs(role, city)
    done, _ = cf.wait([f for _, f in futs], timeout=max(0.1, budget * CORE_SHARE))
    rows: list[dict[str, Any]] = []
    ok: list[str] = []
    for name, fut in futs:
        if fut in done and fut.exception() is None:
            rows += fut.result() or []
            ok.append(name)
    try:
        plans = extra_plans(city, topic, role)
    except Exception:  # noqa: BLE001 - extras are a bonus
        plans = []
    pending: list[ExtraPlan] = []
    extra_ok: set[str] = set()
    for plan in plans:
        hit = _fresh(plan[1])
        if hit is None:
            pending.append(plan)
        else:
            rows += hit
            extra_ok.add(plan[0])
    pool = select_events(rows, role, city, start, end, now=now, limit=None, exclude=exclude)
    extra_failed: set[str] = set()
    left = budget - (time.monotonic() - t0)
    if pending and (not futs or (len(pool) <= limit and left >= MIN_EXTRA_SECONDS)):
        efuts = [(p[0], _submit_plan(p)) for p in pending]
        rest = [f for _, f in futs if f not in done]
        done2, _ = cf.wait([f for _, f in efuts] + rest, timeout=max(0.1, budget - (time.monotonic() - t0)))
        for name, fut in futs:
            if fut in done2 and fut.exception() is None and name not in ok:
                rows += fut.result() or []
                ok.append(name)
        for name, fut in efuts:
            if fut in done2 and fut.exception() is None:
                rows += fut.result() or []
                extra_ok.add(name)
            else:
                extra_failed.add(name)
        pool = select_events(rows, role, city, start, end, now=now, limit=None, exclude=exclude)
    else:
        # a core source still running gets the rest of the budget (it keeps filling the cache either way)
        rest = [f for _, f in futs if f not in done]
        if rest:
            done2, _ = cf.wait(rest, timeout=max(0.1, budget - (time.monotonic() - t0)))
            for name, fut in futs:
                if fut in done2 and fut.exception() is None and name not in ok:
                    rows += fut.result() or []
                    ok.append(name)
            pool = select_events(rows, role, city, start, end, now=now, limit=None, exclude=exclude)
    failed = [name for name, _ in futs if name not in ok]
    if not futs:  # no core sources (the default): the open feeds are the sources, so their failures count
        failed = sorted(extra_failed - extra_ok)
    events = select_events(rows, role, city, start, end, now=now, limit=limit, exclude=exclude)
    place = "online" if is_remote(city) else (str(city).strip() or "you") if city else "you"
    try:
        import extras  # imported here: extras imports this module
        links = extras.search_links(topic["luma"], city, start, end)
    except Exception:  # noqa: BLE001 - links are a bonus, never a reason to fail
        links = []
    note = f"No open online {topic['label']} event listings this week yet" if place == "online" else \
        f"No open event listings near {place} this week yet"
    return {"empty_note": "" if events else note,
            "search_links": links, "events": events, "more": len(pool) > len(events), "sources_ok": ok + sorted(extra_ok - set(ok)),
            "sources_failed": failed, "extra_failed": sorted(extra_failed - extra_ok), "topic": topic["label"],
            "no_sources": not futs and not plans}


def more_events(role: str | None, city: str | None, shown: list[dict[str, Any]] | list[str], **kw: Any) -> dict[str, Any]:
    """The next page: events not yet shown (pass the earlier events, or their urls)."""
    seen = {str(e.get("url") if isinstance(e, dict) else e) for e in shown or []}
    seen |= {_norm_title(e.get("title")) for e in shown or [] if isinstance(e, dict) and e.get("title")}
    return find_events(role, city, exclude=seen, **kw)


def prefetch(role: str | None, city: str | None) -> None:
    """Start every fetch (core + extras) in the background (no waiting) so a later find_events is instant."""
    try:
        _jobs(str(role or ""), city)
        for plan in extra_plans(city, topic_for(role), str(role or "")):
            if _fresh(plan[1]) is None:
                _submit_plan(plan)
    except Exception:  # noqa: BLE001
        pass
