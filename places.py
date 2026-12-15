"""Place matching for Job Elf: city aliases, accent folding and country-aware city checks.

A job's location string matches a city when the city (or an alias: Bengaluru/Bangalore, NYC/New York,
München/Munich, Zürich/Zurich...) appears as a whole word, is not part of a longer place name ("York" inside
"New York"), and is not followed by a marker of a different country ("Cambridge, MA" is not UK Cambridge).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache


def fold(text: str) -> str:
    """Lowercase and strip accents: 'Zürich' -> 'zurich', 'São Paulo' -> 'sao paulo'."""
    s = unicodedata.normalize("NFKD", str(text or "")).replace("ß", "ss")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# canonical (folded) -> aliases (folded). Accent-only differences need no alias (fold() handles them).
CITY_ALIASES = {
    "bangalore": ["bengaluru"],
    "new york": ["nyc", "new york city", "manhattan", "brooklyn"],
    "munich": ["munchen", "muenchen"],
    "zurich": ["zuerich"],
    "cologne": ["koln", "koeln"],
    "dusseldorf": ["duesseldorf"],
    "nuremberg": ["nurnberg", "nuernberg"],
    "vienna": ["wien"],
    "prague": ["praha"],
    "warsaw": ["warszawa"],
    "krakow": ["cracow"],
    "lisbon": ["lisboa"],
    "copenhagen": ["kobenhavn"],
    "geneva": ["geneve", "genf"],
    "rome": ["roma"],
    "milan": ["milano"],
    "turin": ["torino"],
    "the hague": ["den haag"],
    "brussels": ["bruxelles", "brussel"],
    "antwerp": ["antwerpen"],
    "gothenburg": ["goteborg"],
    "mumbai": ["bombay"],
    "delhi": ["new delhi"],
    "chennai": ["madras"],
    "kolkata": ["calcutta"],
    "gurgaon": ["gurugram"],
    "ho chi minh city": ["saigon"],
    "san francisco": ["sf"],
    "mexico city": ["cdmx", "ciudad de mexico"],
}

# country (canonical, folded) -> words that name it in a job location string.
COUNTRY_WORDS = {
    "united kingdom": ["united kingdom", "uk", "u.k.", "england", "scotland", "wales", "northern ireland",
                       "great britain", "britain", "gb"],
    "united states": ["united states", "united states of america", "usa", "us", "u.s.", "u.s.a.", "america",
                      "california", "massachusetts", "texas", "washington state", "new jersey", "new hampshire",
                      "alabama", "illinois", "pennsylvania", "colorado", "florida", "virginia",
                      "north carolina", "ohio", "michigan", "oregon", "connecticut", "minnesota", "arizona",
                      "utah", "tennessee", "maryland", "missouri", "wisconsin", "new mexico"],
    "canada": ["canada", "ontario", "quebec", "british columbia", "alberta", "nova scotia", "manitoba"],
    "australia": ["australia", "new south wales", "nsw", "queensland", "western australia", "victoria, australia"],
    "new zealand": ["new zealand", "nz"],
    "ireland": ["ireland", "eire"],
    "germany": ["germany", "deutschland", "bavaria", "bayern", "de"],
    "france": ["france", "ile-de-france"],
    "netherlands": ["netherlands", "the netherlands", "holland", "nederland", "nl"],
    "spain": ["spain", "espana"],
    "portugal": ["portugal"],
    "italy": ["italy", "italia"],
    "poland": ["poland", "polska"],
    "switzerland": ["switzerland", "schweiz", "suisse", "ch"],
    "austria": ["austria", "osterreich"],
    "belgium": ["belgium", "belgique"],
    "sweden": ["sweden", "sverige"],
    "denmark": ["denmark", "danmark"],
    "norway": ["norway", "norge"],
    "finland": ["finland", "suomi"],
    "czech republic": ["czech republic", "czechia"],
    "india": ["india"],
    "singapore": ["singapore"],
    "japan": ["japan"],
    "hong kong": ["hong kong"],
    "philippines": ["philippines"],
    "brazil": ["brazil", "brasil"],
    "mexico": ["mexico"],
    "argentina": ["argentina"],
    "colombia": ["colombia"],
    "south africa": ["south africa"],
    "nigeria": ["nigeria"],
    "kenya": ["kenya"],
    "egypt": ["egypt"],
    "united arab emirates": ["united arab emirates", "uae"],
    "saudi arabia": ["saudi arabia", "ksa"],
    "israel": ["israel"],
    "qatar": ["qatar"],
}
COUNTRY_ALIASES = {"uk": "united kingdom", "great britain": "united kingdom", "britain": "united kingdom",
                   "england": "united kingdom", "scotland": "united kingdom", "wales": "united kingdom",
                   "northern ireland": "united kingdom", "usa": "united states", "us": "united states",
                   "america": "united states", "united states of america": "united states",
                   "uae": "united arab emirates", "holland": "netherlands", "the netherlands": "netherlands",
                   "czechia": "czech republic", "deutschland": "germany"}

# State / province codes written after a city ("Cambridge, MA", "London, ON").
_REGION_CODES = {
    "united states": set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
                         "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()),
    "canada": {"ON", "BC", "QC", "AB", "NS", "MB", "SK", "NB", "NL"},
    "australia": {"NSW", "VIC", "QLD", "WA", "SA", "TAS", "ACT"},
}

_CITY_COUNTRY_LISTS = {
    "united kingdom": ["Milton Keynes", "Canary Wharf", "Stoke-on-Trent", "London", "Manchester", "Birmingham",
                       "Leeds", "Bristol", "Edinburgh", "Glasgow", "Liverpool", "Sheffield", "Newcastle",
                       "Nottingham", "Leicester", "Cardiff", "Belfast", "Southampton", "Brighton", "Cambridge",
                       "Oxford", "Reading", "Coventry", "York", "Bath", "Aberdeen", "Dundee", "Norwich", "Exeter",
                       "Plymouth", "Portsmouth", "Hull", "Bradford", "Derby", "Swansea", "Sunderland",
                       "Wolverhampton", "Preston", "Luton", "Watford", "Guildford", "Salford", "Bournemouth",
                       "Middlesbrough", "Ipswich", "Chester", "Inverness"],
    "united states": ["New York", "San Francisco", "Austin", "Seattle", "Chicago", "Boston", "Los Angeles",
                      "Denver", "Atlanta", "Miami", "Washington DC", "Philadelphia", "San Diego", "San Jose",
                      "Dallas", "Houston", "Portland", "Pittsburgh", "Raleigh", "Nashville", "Salt Lake City",
                      "Palo Alto", "Mountain View", "Menlo Park", "Sunnyvale", "Minneapolis", "Detroit"],
    "canada": ["Toronto", "Vancouver", "Montreal", "Ottawa", "Calgary", "Waterloo"],
    "germany": ["Berlin", "Munich", "Hamburg", "Frankfurt", "Cologne", "Stuttgart", "Dusseldorf", "Nuremberg",
                "Leipzig", "Dresden", "Hanover"],
    "netherlands": ["Amsterdam", "Rotterdam", "Utrecht", "The Hague", "Eindhoven"],
    "france": ["Paris", "Lyon", "Marseille", "Toulouse", "Bordeaux", "Lille", "Nantes"],
    "ireland": ["Dublin", "Cork", "Galway", "Limerick"],
    "spain": ["Madrid", "Barcelona", "Valencia", "Seville", "Malaga"],
    "portugal": ["Lisbon", "Porto"],
    "italy": ["Milan", "Rome", "Turin"],
    "poland": ["Warsaw", "Krakow", "Wroclaw", "Gdansk"],
    "switzerland": ["Zurich", "Geneva", "Basel", "Lausanne"],
    "austria": ["Vienna"],
    "belgium": ["Brussels", "Antwerp"],
    "sweden": ["Stockholm", "Gothenburg"],
    "denmark": ["Copenhagen"],
    "norway": ["Oslo"],
    "finland": ["Helsinki"],
    "czech republic": ["Prague"],
    "india": ["Bangalore", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai", "Gurgaon", "Noida", "Kolkata"],
    "singapore": ["Singapore"],
    "japan": ["Tokyo", "Osaka"],
    "hong kong": ["Hong Kong"],
    "philippines": ["Manila"],
    "australia": ["Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide", "Canberra"],
    "new zealand": ["Auckland", "Wellington"],
    "brazil": ["Sao Paulo", "Rio de Janeiro"],
    "mexico": ["Mexico City", "Guadalajara", "Monterrey"],
    "argentina": ["Buenos Aires"],
    "colombia": ["Bogota", "Medellin"],
    "south africa": ["Cape Town", "Johannesburg"],
    "nigeria": ["Lagos"],
    "kenya": ["Nairobi"],
    "egypt": ["Cairo"],
    "united arab emirates": ["Dubai", "Abu Dhabi"],
    "saudi arabia": ["Riyadh"],
    "israel": ["Tel Aviv"],
    "qatar": ["Doha"],
}
CITY_COUNTRY = {fold(c): country for country, cities in _CITY_COUNTRY_LISTS.items() for c in cities}

_ALIAS_TO_CANON = {a: canon for canon, aliases in CITY_ALIASES.items() for a in aliases}
_COUNTRY_DISPLAY = {"united kingdom": "the UK", "united states": "the US", "united arab emirates": "the UAE",
                    "netherlands": "the Netherlands", "philippines": "the Philippines",
                    "czech republic": "the Czech Republic"}

# Every multi-word place name we know: used to stop "york" matching inside "new york", "wales" inside
# "new south wales", "mexico" inside "new mexico".
_ALL_NAMES = ({c for c in CITY_COUNTRY} | set(_ALIAS_TO_CANON) | set(CITY_ALIASES)
              | {w for ws in COUNTRY_WORDS.values() for w in ws} | {"new england", "new hampshire", "new jersey"})


def _word_re(word: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")


@lru_cache(maxsize=4096)
def _compiled(word: str) -> re.Pattern:
    return _word_re(word)


@lru_cache(maxsize=1024)
def _longer_names(word: str, own: frozenset) -> tuple:
    """Known place names that contain `word` as a whole word but are a different place."""
    pat = _compiled(word)
    return tuple(sorted((n for n in _ALL_NAMES if n != word and n not in own and pat.search(n)), key=len, reverse=True))


def _masked(hay: str, word: str, own: frozenset) -> str:
    for longer in _longer_names(word, own):
        hay = _compiled(longer).sub(lambda m: " " * len(m.group(0)), hay)
    return hay


def canonical_city(place: str) -> str:
    p = fold(place).strip()
    return _ALIAS_TO_CANON.get(p, p)


def canonical_country(place: str) -> str | None:
    p = re.sub(r"^the\s+", "", fold(place).strip())
    p = COUNTRY_ALIASES.get(p, p)
    return p if p in COUNTRY_WORDS else None


def is_country(place: str) -> bool:
    return canonical_country(place) is not None


def city_variants(place: str) -> frozenset:
    canon = canonical_city(place)
    return frozenset({canon, fold(place).strip(), *CITY_ALIASES.get(canon, [])} - {""})


def country_of(place: str) -> str | None:
    """Country (canonical) for a country name or a known city, else None."""
    c = canonical_country(place)
    if c:
        return c
    head, named = split_city_region(place)
    if named:
        return named
    return CITY_COUNTRY.get(canonical_city(place))


def country_display(country: str) -> str:
    nation = UK_NATIONS.get(re.sub(r"^the\s+", "", fold(country or "").strip()))
    if nation:
        return nation.title()
    c = canonical_country(country) or fold(country)
    return _COUNTRY_DISPLAY.get(c, c.title())


def is_known_city(place: str) -> bool:
    p = fold(place).strip()
    return p in CITY_COUNTRY or p in _ALIAS_TO_CANON or p in CITY_ALIASES


def known_place_names() -> set:
    """Folded names of every city, alias and country we know."""
    return set(_ALL_NAMES) | set(COUNTRY_ALIASES)


def _countries_named(token: str) -> set:
    """Countries a short location token points at: 'MA' -> {US}, 'Ontario' -> {Canada}, 'England' -> {UK}."""
    raw = token.strip(" .")
    out = {c for c, codes in _REGION_CODES.items() if raw in codes}
    low = fold(raw)
    if not low:
        return out
    for country, words in COUNTRY_WORDS.items():
        for w in words:
            if len(w) <= 2 and low != w:  # 2-letter codes only count as the whole token ("DE", not "de la")
                continue
            if _compiled(w).search(_masked(low, w, frozenset())):
                out.add(country)
                break
    return out


_WORK_MODE_RE = re.compile(r"\b(?:remote|hybrid|on-?site)\b|[-–]", re.I)  # 'UK - Remote' names the UK
_NEXT_TOKEN_RE = re.compile(r"^[\s,(\-–]*([^,|;/()\n]*)")
_PREV_TOKEN_RE = re.compile(r"([^,|;/()\n]*)[\s,(\-–]*$")


# Parts of the world a person can search ('Software engineer jobs in North America'): the countries I know there.
PLACE_REGIONS = {
    "europe": "europe", "north america": "north america", "south america": "south america",
    "latin america": "latin america", "asia": "asia", "africa": "africa", "middle east": "middle east",
    "oceania": "oceania", "apac": "apac", "asia pacific": "asia pacific", "emea": "emea",
}
UK_NATIONS = {"scotland": "scotland", "wales": "wales", "northern ireland": "northern ireland", "england": "england"}


def region_countries(place: str | None) -> list[str]:
    """'Europe' -> the European countries I know; [] for anything that isn't a part of the world."""
    key = PLACE_REGIONS.get(re.sub(r"^the\s+", "", fold(place or "").strip()))
    return list(REMOTE_REGIONS.get(key, [])) if key else []


def split_city_region(place: str | None) -> tuple[str, str | None]:
    """'London, Ontario' -> ('London', 'canada'); 'Perth, Scotland' -> ('Perth', 'united kingdom');
    'London' -> ('London', None). Only a state, province or country after the comma counts."""
    p = str(place or "")
    if "," not in p:
        return p, None
    head, tail = p.split(",", 1)
    named = _countries_named(tail)
    return (head.strip(), sorted(named)[0]) if len(named) == 1 and head.strip() else (p, None)


def _words_in_city(location: str, city: str, country: str | None = None) -> bool:
    """(Fallback for strings geo can't read.) True when a job location string is in this city (aliases and accents folded, country checked).
    A part of the world ('Europe') matches any of its countries; 'London, Ontario' is London in Canada."""
    region = region_countries(city)
    if region:
        return any(in_country(location, c) for c in region)
    state = _state_code(city)
    if state:  # 'Washington state', 'California': a whole US state
        return in_us_state(location, state)
    head, named = split_city_region(city)
    # 'London, Ontario': a bare 'London' is London UK, so only a location that names Canada counts
    must_name = bool(named) and country_of(head) not in (None, named)
    if named:
        city, country = head, named
    raw = unicodedata.normalize("NFKD", str(location or "")).replace("ß", "ss")
    raw = "".join(c for c in raw if not unicodedata.combining(c))  # same length as its lowercase fold
    low = raw.lower()
    country = canonical_country(country) if country else None
    country = country or country_of(city)
    own = city_variants(city)
    for word in own:
        hay = _masked(low, word, own)
        for m in _compiled(word).finditer(hay):
            nxt = _NEXT_TOKEN_RE.match(raw[m.end():])
            named = _countries_named(nxt.group(1)) if nxt else set()
            prv = _PREV_TOKEN_RE.search(raw[:m.start()])
            prev_token = prv.group(1) if prv else ""
            if not named:  # 'Alabama, Birmingham, Montgomery': the state/country can come just before the city
                named = _countries_named(prev_token)
            else:
                # 'UK - Remote, Dublin, Spain': another country on each side makes this a list of places (Ashby's
                # secondary locations), so 'Spain' is the next place, never the country Dublin is in
                before = _countries_named(_WORK_MODE_RE.sub(" ", prev_token))
                if before and not before & named:
                    named = set()
            if must_name and country not in named:
                # 'Perth, PH1 1NX' names no country, but a UK postcode does ('Perth, Scotland' = the Scottish one)
                if not (country == "united kingdom" and postcode_coords(raw)):
                    continue
            if not country or not named or country in named:
                return True
    return False


# A state code two countries use ('WA'): the country it means when nothing else in the location says otherwise.
_CODE_OWNER = {"WA": "united states"}


def _named_in(low: str, country: str) -> bool:
    """A country's own name (never a 2-letter code) is written in this folded location."""
    return any(_compiled(w).search(_masked(low, w, frozenset(COUNTRY_WORDS[country])))
               for w in COUNTRY_WORDS[country] if len(w) > 2 or w in ("uk", "us", "nz"))


def _old_in_country(location: str, country: str) -> bool:
    """(Fallback for strings geo can't read.) Country words, or one of its cities, in the location."""
    c = canonical_country(country)
    if not c:
        return False
    low = fold(location)
    for w in COUNTRY_WORDS[c]:
        if len(w) <= 2 and w not in ("uk", "us", "nz"):
            continue  # 'de', 'nl', 'ch', 'gb' are too ambiguous inside free text
        if _compiled(w).search(_masked(low, w, frozenset(COUNTRY_WORDS[c]))):
            return True
    raw = str(location or "")
    for code in _REGION_CODES.get(c, ()):
        if re.search(r",\s*" + code + r"\b(?![a-z])", raw):
            # 'WA' is Washington and Western Australia: an ambiguous code doesn't count next to the other
            # country's name or city ("Seattle, WA", "Yakima, WA, United States" are not in Australia), and for
            # the country that rarely uses it, only next to one of its own cities ("Perth, WA"; "Kirkland, WA" is US)
            others = [o for o, codes in _REGION_CODES.items() if o != c and code in codes]
            if not others:
                return True
            if any(_named_in(low, o) for o in others) or any(
                    cc in others and city in low for city, cc in CITY_COUNTRY.items()):
                continue
            au_postcode = bool(re.search(r",\s*" + code + r"\s+\d{4}\b(?!\d)", raw))  # 'Bunbury, WA 6230'
            if c == "australia" and au_postcode:
                return True
            if (_CODE_OWNER.get(code, c) == c and not au_postcode) or any(
                    cc == c and city in low for city, cc in CITY_COUNTRY.items()):
                return True
    return any(_words_in_city(location, city, c) for city, cc in CITY_COUNTRY.items() if cc == c and city in low)


def uk_board_city(job: dict, place: str) -> bool:
    """A bare 'Perth' on NHS Jobs or Teaching Vacancies (UK-only boards) is in 'Perth, Scotland'."""
    _, named = split_city_region(place)
    return named == "united kingdom" and bool(re.search(r"\bNHS\b|Teaching Vacancies", str(job.get("source") or ""))) \
        and in_city(str(job.get("location") or ""), place, named, "GB")  # 'Newport, Wales' keeps Wales


def in_place(location: str, place: str, country: str | None = None, hint: str | None = None) -> bool:
    """Strict check: the job is in this place (a country, or a city inside `country`)."""
    if not (place or "").strip():
        return True
    if is_country(place):
        return in_country(location, place, hint)
    # a bare city is the one I'd search ('Manchester' is Manchester UK, never Manchester, NH)
    return in_city(location, place, country or country_of(place), hint)


# ---------- Remote jobs: who can take them ----------
_REMOTE_WORD_RE = re.compile(r"\b(?:remote(?:ly)?|work from home|wfh|distributed|telecommute)\b", re.I)
_WORLDWIDE_RE = re.compile(r"\b(?:worldwide|anywhere(?!\s+in\b)|global(?:ly)?|world ?wide|international)\b", re.I)
_EUROPE = ["united kingdom", "ireland", "germany", "france", "netherlands", "spain", "portugal", "italy", "poland",
           "switzerland", "austria", "belgium", "sweden", "denmark", "norway", "finland", "czech republic"]
_EU = [c for c in _EUROPE if c not in ("united kingdom", "switzerland", "norway")]
_MIDDLE_EAST = ["united arab emirates", "saudi arabia", "israel", "qatar", "egypt"]
_AFRICA = ["south africa", "nigeria", "kenya", "egypt"]
_LATAM = ["mexico", "brazil", "argentina", "colombia"]
_ASIA = ["india", "singapore", "japan", "hong kong", "philippines"]
# Region words in a remote job's location -> the countries it is open to.
REMOTE_REGIONS = {
    "europe": _EUROPE, "european": _EUROPE, "eu": _EU, "eea": _EU, "cet": _EUROPE, "cest": _EUROPE,
    "emea": _EUROPE + _MIDDLE_EAST + _AFRICA, "gmt": ["united kingdom", "ireland", "portugal"],
    "uk timezone": ["united kingdom", "ireland", "portugal"],
    "americas": ["united states", "canada"] + _LATAM, "north america": ["united states", "canada", "mexico"],
    "latam": _LATAM, "latin america": _LATAM, "south america": ["brazil", "argentina", "colombia"],
    "apac": _ASIA + ["australia", "new zealand"], "asia pacific": _ASIA + ["australia", "new zealand"],
    "asia": _ASIA, "anz": ["australia", "new zealand"], "oceania": ["australia", "new zealand"],
    "middle east": _MIDDLE_EAST, "mena": _MIDDLE_EAST + ["egypt"], "africa": _AFRICA,
}
# Countries we don't search but that still restrict a remote job ("Remote - Luxembourg" is not open to India).
_OTHER_COUNTRIES = ["luxembourg", "peru", "chile", "uruguay", "costa rica", "romania", "bulgaria", "hungary",
                    "greece", "turkey", "ukraine", "serbia", "croatia", "estonia", "latvia", "lithuania",
                    "slovakia", "slovenia", "cyprus", "malta", "iceland", "pakistan", "bangladesh", "sri lanka",
                    "vietnam", "thailand", "malaysia", "indonesia", "south korea", "korea", "china", "taiwan",
                    "ghana", "morocco", "tunisia", "jordan", "lebanon", "armenia", "georgia", "ecuador",
                    "venezuela", "guatemala", "dominican republic", "puerto rico", "panama", "bolivia", "paraguay"]


def is_remote(location: str) -> bool:
    return bool(_REMOTE_WORD_RE.search(str(location or "")))


def _words_remote_open_to(location: str, country: str | None = None) -> bool:
    """(Fallback.) Is this a remote job someone living in `country` can take? With no country: only worldwide/unrestricted.

    'Remote', 'Remote (Worldwide)' -> open to all. 'Remote (Europe)' -> European countries. 'Remote - Mexico',
    'Remote (US)', 'Ontario - Remote' -> only that country. On-site jobs are never remote."""
    loc = str(location or "")
    if not is_remote(loc):
        return False
    if _WORLDWIDE_RE.search(loc):
        return True
    low = fold(loc)
    named = {c for c in COUNTRY_WORDS if in_country(loc, c)}
    regions = [r for r in REMOTE_REGIONS if _compiled(r).search(low)]
    other = any(_compiled(o).search(low) for o in _OTHER_COUNTRIES)
    if not named and not regions and not other:
        return True  # plain "Remote": no restriction named
    target = canonical_country(country) if country else None
    if not target and country and fold(country).strip() in REMOTE_REGIONS:  # 'Remote Europe': open to any of them
        area = set(REMOTE_REGIONS[fold(country).strip()])
        return bool(named & area) or any(area & set(REMOTE_REGIONS[r]) for r in regions)
    if not target:
        return False
    return target in named or any(target in REMOTE_REGIONS[r] for r in regions)


def remote_country(location: str) -> str | None:
    """'Remote UK' -> 'united kingdom', 'Remote (Germany)' -> 'germany', 'Remote' -> None."""
    rest = _REMOTE_WORD_RE.sub(" ", str(location or ""))
    rest = re.sub(r"[()\-–,·:]|\b(?:only|jobs?|roles?|open to|in)\b", " ", rest, flags=re.I).strip()
    if rest and PLACE_REGIONS.get(fold(rest)):  # 'Remote Europe' -> 'europe' (remote_open_to takes a region too)
        return PLACE_REGIONS[fold(rest)]
    return country_of(rest) if rest else None


# ---------- Distance: widen a city search in rings (nearby towns first, then the whole country) ----------
# Approximate (lat, lon) of UK cities and the towns that show up in job locations. Folded names.
UK_COORDS = {
    "london": (51.51, -0.13), "manchester": (53.48, -2.24), "birmingham": (52.49, -1.89), "leeds": (53.80, -1.55),
    "glasgow": (55.86, -4.25), "edinburgh": (55.95, -3.19), "bristol": (51.45, -2.59), "liverpool": (53.41, -2.98),
    "sheffield": (53.38, -1.47), "newcastle": (54.98, -1.62), "newcastle upon tyne": (54.98, -1.62),
    "nottingham": (52.95, -1.15), "leicester": (52.64, -1.13), "coventry": (52.41, -1.51), "cardiff": (51.48, -3.18),
    "belfast": (54.60, -5.93), "southampton": (50.90, -1.40), "portsmouth": (50.82, -1.09), "brighton": (50.82, -0.14),
    "reading": (51.45, -0.97), "oxford": (51.75, -1.26), "cambridge": (52.21, 0.12), "milton keynes": (52.04, -0.76),
    "derby": (52.92, -1.48), "stoke on trent": (53.00, -2.18), "stoke-on-trent": (53.00, -2.18),
    "wolverhampton": (52.59, -2.13), "york": (53.96, -1.08), "hull": (53.74, -0.33), "kingston upon hull": (53.74, -0.33),
    "bradford": (53.80, -1.75), "preston": (53.76, -2.70), "chester": (53.19, -2.89), "aberdeen": (57.15, -2.09),
    "dundee": (56.46, -2.97), "inverness": (57.48, -4.22), "stirling": (56.12, -3.94), "swansea": (51.62, -3.94),
    "newport": (51.58, -2.99), "exeter": (50.72, -3.53), "plymouth": (50.38, -4.14), "bath": (51.38, -2.36),
    "norwich": (52.63, 1.30), "ipswich": (52.06, 1.16), "chelmsford": (51.74, 0.47), "luton": (51.88, -0.42),
    "bedford": (52.14, -0.47), "northampton": (52.24, -0.90), "watford": (51.66, -0.40), "slough": (51.51, -0.59),
    "windsor": (51.48, -0.61), "maidenhead": (51.52, -0.72), "guildford": (51.24, -0.57), "woking": (51.32, -0.56),
    "croydon": (51.37, -0.10), "hatfield": (51.76, -0.23), "stevenage": (51.90, -0.20), "swindon": (51.56, -1.78),
    "gloucester": (51.86, -2.24), "cheltenham": (51.90, -2.08), "worcester": (52.19, -2.22), "shrewsbury": (52.71, -2.75),
    "macclesfield": (53.26, -2.13), "crewe": (53.10, -2.44), "warrington": (53.39, -2.60), "st helens": (53.45, -2.74),
    "bolton": (53.58, -2.43), "wigan": (53.55, -2.63), "stockport": (53.41, -2.16), "salford": (53.49, -2.29),
    "blackburn": (53.75, -2.48), "blackpool": (53.82, -3.05), "lancaster": (54.05, -2.80), "southport": (53.65, -3.01),
    "huddersfield": (53.65, -1.78), "halifax": (53.72, -1.86), "wakefield": (53.68, -1.50), "castleford": (53.72, -1.36),
    "keighley": (53.87, -1.91), "harrogate": (53.99, -1.54), "doncaster": (53.52, -1.13), "rotherham": (53.43, -1.36),
    "barnsley": (53.55, -1.48), "lincoln": (53.23, -0.54), "grimsby": (53.57, -0.08), "middlesbrough": (54.58, -1.23),
    "sunderland": (54.91, -1.38), "durham": (54.78, -1.58), "darlington": (54.52, -1.55), "carlisle": (54.89, -2.93),
    "northallerton": (54.34, -1.43), "thirsk": (54.23, -1.34), "catterick": (54.38, -1.67),
    "catterick garrison": (54.38, -1.72), "leeming": (54.30, -1.53), "barrow": (54.11, -3.23),
    "barrow-in-furness": (54.11, -3.23), "shirebrook": (53.20, -1.22), "mansfield": (53.14, -1.20),
    "chesterfield": (53.24, -1.42), "burton": (52.80, -1.64), "burton-on-trent": (52.80, -1.64),
    "burton upon trent": (52.80, -1.64), "stafford": (52.81, -2.12), "telford": (52.68, -2.45),
    "kettering": (52.40, -0.73), "rugby": (52.37, -1.26), "solihull": (52.41, -1.78), "walsall": (52.59, -1.98),
    "west bromwich": (52.52, -1.99), "smethwick": (52.49, -1.97), "oldbury": (52.50, -2.02),
    "sutton coldfield": (52.56, -1.82), "halesowen": (52.45, -2.05), "stourbridge": (52.46, -2.15), "dudley": (52.51, -2.08), "redditch": (52.31, -1.94), "banbury": (52.06, -1.34),
    "bicester": (51.90, -1.15), "abingdon": (51.67, -1.28), "didcot": (51.61, -1.24), "high wycombe": (51.63, -0.75),
    "marlow": (51.57, -0.77), "aylesbury": (51.82, -0.81), "hemel hempstead": (51.75, -0.47),
    "st albans": (51.75, -0.34), "hitchin": (51.95, -0.28), "leighton buzzard": (51.92, -0.66),
    "basingstoke": (51.27, -1.09), "winchester": (51.06, -1.31), "farnborough": (51.29, -0.75),
    "bracknell": (51.41, -0.75), "egham": (51.43, -0.55), "staines": (51.43, -0.51), "twickenham": (51.45, -0.33),
    "brentford": (51.49, -0.31), "uxbridge": (51.55, -0.48), "ruislip": (51.57, -0.42), "northwood": (51.61, -0.42),
    "west drayton": (51.51, -0.47), "heathrow": (51.47, -0.45), "erith": (51.48, 0.18), "dartford": (51.45, 0.21),
    "maidstone": (51.27, 0.52), "gillingham": (51.39, 0.55), "canterbury": (51.28, 1.08), "ashford": (51.15, 0.87),
    "crawley": (51.11, -0.19), "gatwick": (51.15, -0.18), "horsham": (51.06, -0.33), "eastbourne": (50.77, 0.28),
    "worthing": (50.82, -0.37), "chichester": (50.84, -0.78), "bognor regis": (50.78, -0.68), "havant": (50.85, -0.98),
    "waterlooville": (50.88, -1.03), "poole": (50.72, -1.98), "bournemouth": (50.72, -1.88), "wimborne": (50.80, -1.98),
    "salisbury": (51.07, -1.79), "yeovil": (50.94, -2.63), "taunton": (51.02, -3.10), "colchester": (51.89, 0.90),
    "cambourne": (52.22, -0.07), "peterborough": (52.57, -0.24), "huntingdon": (52.33, -0.18),
    "stoke gifford": (51.51, -2.54), "filton": (51.51, -2.58), "clifton": (51.46, -2.62), "usk": (51.70, -2.90),
    "cwmbran": (51.65, -3.02), "bridgend": (51.50, -3.58), "crosskeys": (51.62, -3.13), "wrexham": (53.05, -3.00),
    "bangor": (53.23, -4.13), "ellesmere port": (53.28, -2.90), "bromborough": (53.33, -2.98),
    "birkenhead": (53.39, -3.01), "linlithgow": (55.98, -3.60), "livingston": (55.90, -3.52),
    "st andrews": (56.34, -2.80), "st. andrews": (56.34, -2.80), "arbroath": (56.56, -2.58), "perth": (56.40, -3.43),
    "falkirk": (56.00, -3.78), "paisley": (55.85, -4.42), "ardersier": (57.57, -4.04), "derry": (54.99, -7.31),
    "londonderry": (54.99, -7.31), "ballymena": (54.86, -6.28), "lisburn": (54.52, -6.04), "beverley": (53.84, -0.43),
    "scunthorpe": (53.59, -0.65), "cheshunt": (51.70, -0.03), "harlow": (51.77, 0.09), "enfield": (51.65, -0.08),
    "stansted": (51.89, 0.20), "beckwithshaw": (53.97, -1.60), "langstone": (51.60, -2.90), "freshbrook": (51.56, -1.84),
    "farnham common": (51.56, -0.62), "barnwood": (51.86, -2.21),
    # West Midlands towns NHS and school ads name (postcode-area centres put them ~7 miles too close to Birmingham)
    "lichfield": (52.68, -1.83), "kidderminster": (52.39, -2.25), "smethwick": (52.49, -1.97),
    "sutton coldfield": (52.57, -1.82), "bromsgrove": (52.34, -2.06), "tamworth": (52.63, -1.69),
    "cannock": (52.69, -2.03), "stourbridge": (52.46, -2.15), "burton upon trent": (52.80, -1.64),
    "nuneaton": (52.52, -1.47), "rugby": (52.37, -1.26), "leamington spa": (52.29, -1.54), "warwick": (52.28, -1.58),
    "stafford": (52.81, -2.12), "telford": (52.68, -2.45), "worcester": (52.19, -2.22), "hereford": (52.06, -2.72),
    # distribution-centre and store towns retailers name in job titles
    "speke": (53.34, -2.85), "hadleigh": (52.04, 0.95), "corby": (52.49, -0.69), "northwich": (53.26, -2.52),
    "bury st edmunds": (52.25, 0.71), "daventry": (52.26, -1.16), "thurrock": (51.49, 0.35), "crick": (52.35, -1.14),
    "sherburn in elmet": (53.80, -1.25), "castle donington": (52.84, -1.34), "faversham": (51.32, 0.89),
    "hinckley": (52.54, -1.37), "widnes": (53.36, -2.73), "stoke-on-trent": (53.00, -2.18), "chepstow": (51.64, -2.67),
}


def _haversine_miles(a: tuple, b: tuple) -> float:
    import math

    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def coords(place: str) -> tuple | None:
    """(lat, lon) of a UK city/town we know, by its name or an alias."""
    p = fold(place).strip(" .")
    return UK_COORDS.get(p) or UK_COORDS.get(canonical_city(p))


def location_towns(location: str) -> list[str]:
    """Known towns named in a job location, in order: 'Shirebrook, England, United Kingdom' -> ['shirebrook']."""
    out = []
    for seg in re.split(r"[,|;/()\n]|\s[-–]\s|\bor\b", fold(location)):
        seg = re.sub(r"\b(?:uk|united kingdom|england|scotland|wales|office|hq|area|hybrid|remote)\b", " ", seg)
        seg = " ".join(seg.split())
        if seg in UK_COORDS or canonical_city(seg) in UK_COORDS:
            out.append(seg)
    return out


def towns_in_text(text: str) -> list[str]:
    """Known UK towns named anywhere in free text, longest name first at each spot: 'Store Manager Inverness Store'
    -> ['inverness'], 'New Lichfield Distribution Centre' -> ['lichfield']."""
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", fold(text))
    out, i = [], 0
    while i < len(words):
        for n in (3, 2, 1):
            name = " ".join(words[i:i + n])
            if len(words[i:i + n]) == n and len(name) >= 4 and (name in UK_COORDS or canonical_city(name) in UK_COORDS):
                out.append(name)
                i += n - 1
                break
        i += 1
    return list(dict.fromkeys(out))


# Rough centre of each UK postcode area (a fallback for towns we don't know: 'Sutton in Ashfield, NG17 4JL').
# Good to ~15 miles, which is enough for a 50-mile 'nearby towns' ring and for 'about N miles away'.
UK_POSTCODE_AREAS = {
    "AB": (57.15, -2.10), "AL": (51.75, -0.33), "B": (52.48, -1.90), "BA": (51.30, -2.50), "BB": (53.75, -2.40),
    "BD": (53.80, -1.85), "BH": (50.75, -1.90), "BL": (53.58, -2.45), "BN": (50.85, -0.20), "BR": (51.38, 0.03),
    "BS": (51.45, -2.60), "BT": (54.60, -6.20), "CA": (54.80, -3.00), "CB": (52.20, 0.15), "CF": (51.50, -3.30),
    "CH": (53.20, -2.95), "CM": (51.75, 0.45), "CO": (51.90, 0.85), "CR": (51.36, -0.10), "CT": (51.25, 1.15),
    "CV": (52.40, -1.50), "CW": (53.15, -2.45), "DA": (51.43, 0.20), "DD": (56.50, -2.95), "DE": (52.90, -1.50),
    "DG": (55.10, -3.80), "DH": (54.80, -1.60), "DL": (54.50, -1.60), "DN": (53.55, -0.90), "DT": (50.75, -2.40),
    "DY": (52.47, -2.10), "E": (51.53, -0.03), "EC": (51.52, -0.10), "EH": (55.93, -3.20), "EN": (51.68, -0.10),
    "EX": (50.75, -3.60), "FK": (56.05, -3.90), "FY": (53.82, -3.00), "G": (55.86, -4.25), "GL": (51.80, -2.20),
    "GU": (51.25, -0.75), "HA": (51.58, -0.35), "HD": (53.63, -1.80), "HG": (54.00, -1.55), "HP": (51.75, -0.65),
    "HR": (52.05, -2.75), "HS": (58.00, -6.80), "HU": (53.78, -0.40), "HX": (53.72, -1.88), "IG": (51.57, 0.08),
    "IP": (52.15, 1.10), "IV": (57.50, -4.50), "KA": (55.60, -4.50), "KT": (51.37, -0.30), "KW": (58.70, -3.30),
    "KY": (56.20, -3.15), "L": (53.41, -2.95), "LA": (54.15, -2.75), "LD": (52.25, -3.40), "LE": (52.63, -1.13),
    "LL": (53.10, -3.80), "LN": (53.23, -0.40), "LS": (53.82, -1.55), "LU": (51.88, -0.42), "M": (53.47, -2.24),
    "ME": (51.35, 0.55), "MK": (52.03, -0.75), "ML": (55.75, -3.90), "N": (51.58, -0.10), "NE": (55.00, -1.60),
    "NG": (53.00, -1.10), "NN": (52.30, -0.85), "NP": (51.65, -3.00), "NR": (52.65, 1.25), "NW": (51.55, -0.20),
    "OL": (53.55, -2.10), "OX": (51.80, -1.30), "PA": (55.85, -4.60), "PE": (52.60, -0.20), "PH": (56.60, -3.60),
    "PL": (50.40, -4.20), "PO": (50.82, -1.10), "PR": (53.75, -2.75), "RG": (51.42, -1.05), "RH": (51.15, -0.20),
    "RM": (51.55, 0.20), "S": (53.38, -1.45), "SA": (51.75, -4.10), "SE": (51.47, -0.06), "SG": (51.95, -0.20),
    "SK": (53.35, -2.05), "SL": (51.50, -0.65), "SM": (51.36, -0.18), "SN": (51.55, -1.85), "SO": (50.95, -1.40),
    "SP": (51.10, -1.80), "SR": (54.88, -1.40), "SS": (51.55, 0.65), "ST": (52.95, -2.10), "SW": (51.46, -0.17),
    "SY": (52.65, -3.00), "TA": (51.00, -3.10), "TD": (55.60, -2.60), "TF": (52.70, -2.45), "TN": (51.10, 0.35),
    "TQ": (50.45, -3.60), "TR": (50.25, -5.10), "TS": (54.57, -1.25), "TW": (51.45, -0.35), "UB": (51.53, -0.42),
    "W": (51.51, -0.20), "WA": (53.40, -2.55), "WC": (51.52, -0.12), "WD": (51.65, -0.40), "WF": (53.68, -1.45),
    "WN": (53.55, -2.65), "WR": (52.20, -2.20), "WS": (52.60, -1.95), "WV": (52.60, -2.15), "YO": (54.00, -1.00),
    "ZE": (60.30, -1.25),
}
_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2})(\d{1,2}[A-Z]?)\s*\d[A-Z]{2}\b")
_DISTRICT_RE = re.compile(r"(?:^|[\s,(])([A-Z]{1,2})(\d{1,2}[A-Z]?)(?=\s*(?:[,)]|$))")


def postcode_coords(location: str) -> tuple | None:
    """Rough (lat, lon) from a UK postcode or postcode district in a job location ('..., NG17 4JL, United Kingdom',
    'Pudsey LS28'), else None. A bare district only counts when the location is clearly in the UK."""
    loc = str(location or "")
    m = _POSTCODE_RE.search(loc)
    if not m and re.search(r"\b(?:united kingdom|uk|england|scotland|wales)\b", loc, re.I):
        m = _DISTRICT_RE.search(loc)
    return UK_POSTCODE_AREAS.get(m.group(1)) if m else None


def _words_miles_between(location: str, city: str) -> float | None:
    """(Fallback.) Miles from `city` to the nearest town named in a job location; for a town we don't know, its postcode area
    (None when we can't place either). A US city: the US towns (or state) named in the location."""
    us = _us_city(city)
    if us and not coords(city):
        pts = _us_points(location)
        return min(_haversine_miles(US_COORDS[us][:2], p) for p in pts) if pts else None
    home = coords(city)
    if not home:
        return None
    pc = postcode_coords(location)
    pts = [coords(t) for t in location_towns(location) if coords(t)]
    if pc and pts:
        # two towns share a name ('Newport, PO30 5QT' is on the Isle of Wight, not in Wales): the postcode decides
        pts = [p for p in pts if _haversine_miles(p, pc) <= 70] or [pc]
    dists = [_haversine_miles(home, p) for p in pts]
    if not dists and pc:
        dists = [_haversine_miles(home, pc)]
    if not dists:  # a town inside a longer place name: 'Glasgow Silverburn', 'Manchester Arndale'
        dists = [_haversine_miles(home, coords(t)) for t in towns_in_text(location) if coords(t)]
    return min(dists) if dists else None


def _words_location_nation(location: str | None) -> str | None:
    """(Fallback.) The UK nation a job location is in ('Glasgow, G1 2AB, United Kingdom' -> 'scotland'), else None."""
    loc = str(location or "")
    low = re.sub(r"\bnew south wales\b", " ", fold(loc))
    for word in ("northern ireland", "scotland", "wales", "england"):
        if _compiled(word).search(low):
            return word
    if _WELSH_PLACE_RE.search(low):  # a Welsh county or town name ('Aberystwyth, Dyfed', 'Llanelli')
        return "wales"
    m = _POSTCODE_RE.search(loc)  # a full postcode beats a town name ('Newport, PO30' is the Isle of Wight)
    if not m:
        for town in location_towns(loc):
            nation = uk_nation(town)
            if nation:
                return nation
        m = _DISTRICT_RE.search(loc)
        # a bare district counts next to a UK word, or alone when its area is outside England ('Deeside CH5')
        if m and not (re.search(r"\b(?:united kingdom|uk|england|scotland|wales)\b", loc, re.I)
                      or m.group(1) in _POSTCODE_NATION or m.group(1) in ("SY", "CH")):
            m = None
    if not m:
        return None
    if m.group(1) == "TD" and m.group(2) == "15":
        return "england"  # Berwick-upon-Tweed
    district = int(re.match(r"\d+", m.group(2)).group(0))
    if m.group(1) == "SY":  # Shrewsbury/Oswestry (SY1-14) are England, Powys/Ceredigion (SY15-25) Wales
        return "wales" if district >= 15 else "england"
    if m.group(1) == "CH":  # Chester and the Wirral are England, Flintshire (CH5-8) Wales
        return "wales" if 5 <= district <= 8 else "england"
    return _POSTCODE_NATION.get(m.group(1), "england")


# Welsh counties (old and new) and towns that job ads name without a postcode.
_WELSH_PLACE_RE = re.compile(
    r"\b(?:(?:mid|south|west|vale of) glamorgan|glamorgan|dyfed|gwynedd|powys|clwyd|gwent|anglesey|ynys mon|"
    r"carmarthenshire|pembrokeshire|ceredigion|conwy|denbighshire|flintshire|wrexham|monmouthshire|torfaen|"
    r"caerphilly|rhondda|merthyr tydfil|neath|port talbot|bridgend|aberystwyth|carmarthen|haverfordwest|"
    r"caernarfon|pontypridd|aberdare|abergavenny|ammanford|porthmadog|rhyl|holyhead|llan[a-z]+)\b")


# Postcode areas wholly in Scotland, Wales or Northern Ireland (SY and CH straddle the Welsh border: by district).
_POSTCODE_NATION = {**{a: "scotland" for a in ("AB", "DD", "DG", "EH", "FK", "G", "HS", "IV", "KA", "KW", "KY", "ML",
                                               "PA", "PH", "TD", "ZE")},
                    **{a: "wales" for a in ("CF", "LD", "LL", "NP", "SA")}, "BT": "northern ireland"}


def _nation_at(lat: float, lon: float) -> str:
    """Rough borders: enough to tell Liverpool (England) from Wrexham (Wales) and Carlisle from Dumfries."""
    if lon < -5.3 and 54.0 < lat < 55.4:
        return "northern ireland"
    if lat >= 55.85 or (lat >= 55.0 and lon < -2.05):
        return "scotland"
    if 51.35 <= lat <= 53.45 and lon <= (-3.1 if lat > 53.3 else -2.95 if lat > 52.0 else -2.65):
        return "wales"
    return "england"


# ---------- US distances and states: widen a US city search to nearby towns, then the state, then the country ----------
US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
# Rough centre of each state: a fallback distance when a US job names only its state ('Remote, TX' is not remote).
_STATE_CENTRES = {
    "AL": (32.8, -86.8), "AK": (61.4, -152.3), "AZ": (34.2, -111.7), "AR": (34.9, -92.4), "CA": (37.2, -119.5),
    "CO": (39.0, -105.5), "CT": (41.6, -72.7), "DE": (39.0, -75.5), "DC": (38.9, -77.0), "FL": (28.6, -82.4),
    "GA": (32.7, -83.4), "HI": (20.8, -156.3), "ID": (44.4, -114.6), "IL": (40.0, -89.2), "IN": (39.9, -86.3),
    "IA": (42.1, -93.5), "KS": (38.5, -98.4), "KY": (37.5, -85.3), "LA": (31.1, -92.0), "ME": (45.4, -69.2),
    "MD": (39.0, -76.8), "MA": (42.3, -71.8), "MI": (44.3, -85.4), "MN": (46.3, -94.3), "MS": (32.7, -89.7),
    "MO": (38.4, -92.5), "MT": (47.0, -109.6), "NE": (41.5, -99.8), "NV": (39.3, -116.6), "NH": (43.7, -71.6),
    "NJ": (40.2, -74.7), "NM": (34.4, -106.1), "NY": (42.9, -75.5), "NC": (35.6, -79.4), "ND": (47.5, -100.5),
    "OH": (40.3, -82.8), "OK": (35.6, -97.5), "OR": (43.9, -120.6), "PA": (40.9, -77.8), "RI": (41.7, -71.5),
    "SC": (33.9, -80.9), "SD": (44.4, -100.2), "TN": (35.9, -86.4), "TX": (31.5, -99.3), "UT": (39.3, -111.7),
    "VT": (44.1, -72.7), "VA": (37.5, -78.9), "WA": (47.4, -120.5), "WV": (38.6, -80.6), "WI": (44.6, -89.9),
    "WY": (43.0, -107.6),
}
# US cities and the towns around them that job ads name: folded name -> (lat, lon, state).
US_COORDS = {
    "new york": (40.71, -74.01, "NY"), "brooklyn": (40.68, -73.94, "NY"), "queens": (40.73, -73.79, "NY"),
    "bronx": (40.84, -73.86, "NY"), "manhattan": (40.78, -73.97, "NY"), "jersey city": (40.73, -74.08, "NJ"),
    "hoboken": (40.74, -74.03, "NJ"), "newark": (40.74, -74.17, "NJ"), "stamford": (41.05, -73.54, "CT"),
    "white plains": (41.03, -73.76, "NY"), "san francisco": (37.77, -122.42, "CA"), "oakland": (37.80, -122.27, "CA"),
    "berkeley": (37.87, -122.27, "CA"), "san jose": (37.34, -121.89, "CA"), "palo alto": (37.44, -122.14, "CA"),
    "mountain view": (37.39, -122.08, "CA"), "menlo park": (37.45, -122.18, "CA"), "sunnyvale": (37.37, -122.04, "CA"),
    "santa clara": (37.35, -121.96, "CA"), "cupertino": (37.32, -122.03, "CA"), "redwood city": (37.49, -122.24, "CA"),
    "san mateo": (37.56, -122.32, "CA"), "south san francisco": (37.65, -122.41, "CA"), "fremont": (37.55, -121.99, "CA"),
    "sacramento": (38.58, -121.49, "CA"), "los angeles": (34.05, -118.24, "CA"), "santa monica": (34.02, -118.49, "CA"),
    "pasadena": (34.15, -118.14, "CA"), "burbank": (34.18, -118.31, "CA"), "culver city": (34.02, -118.40, "CA"),
    "long beach": (33.77, -118.19, "CA"), "irvine": (33.68, -117.83, "CA"), "san diego": (32.72, -117.16, "CA"),
    "seattle": (47.61, -122.33, "WA"), "bellevue": (47.61, -122.20, "WA"), "redmond": (47.67, -122.12, "WA"),
    "kirkland": (47.68, -122.21, "WA"), "tacoma": (47.25, -122.44, "WA"), "everett": (47.98, -122.20, "WA"),
    "renton": (47.48, -122.22, "WA"), "bothell": (47.76, -122.21, "WA"), "issaquah": (47.53, -122.03, "WA"),
    "lynnwood": (47.82, -122.32, "WA"), "olympia": (47.04, -122.90, "WA"), "spokane": (47.66, -117.43, "WA"),
    "yakima": (46.60, -120.51, "WA"), "bellingham": (48.75, -122.48, "WA"), "wenatchee": (47.42, -120.31, "WA"), "kent": (47.38, -122.23, "WA"), "tukwila": (47.47, -122.26, "WA"),
    "portland": (45.52, -122.68, "OR"), "boston": (42.36, -71.06, "MA"), "somerville": (42.39, -71.10, "MA"),
    "waltham": (42.38, -71.24, "MA"), "chicago": (41.88, -87.63, "IL"), "evanston": (42.05, -87.69, "IL"),
    "naperville": (41.75, -88.15, "IL"), "schaumburg": (42.03, -88.08, "IL"), "austin": (30.27, -97.74, "TX"),
    "round rock": (30.51, -97.68, "TX"), "dallas": (32.78, -96.80, "TX"), "plano": (33.02, -96.70, "TX"),
    "irving": (32.81, -96.95, "TX"), "fort worth": (32.76, -97.33, "TX"), "frisco": (33.15, -96.82, "TX"),
    "houston": (29.76, -95.37, "TX"), "san antonio": (29.42, -98.49, "TX"), "denver": (39.74, -104.99, "CO"),
    "boulder": (40.01, -105.27, "CO"), "atlanta": (33.75, -84.39, "GA"), "miami": (25.76, -80.19, "FL"),
    "tampa": (27.95, -82.46, "FL"), "orlando": (28.54, -81.38, "FL"), "washington dc": (38.91, -77.04, "DC"),
    "arlington": (38.88, -77.10, "VA"), "alexandria": (38.80, -77.05, "VA"), "reston": (38.96, -77.36, "VA"),
    "bethesda": (38.98, -77.10, "MD"), "baltimore": (39.29, -76.61, "MD"), "philadelphia": (39.95, -75.17, "PA"),
    "pittsburgh": (40.44, -79.99, "PA"), "raleigh": (35.78, -78.64, "NC"), "durham": (35.99, -78.90, "NC"),
    "charlotte": (35.23, -80.84, "NC"), "nashville": (36.16, -86.78, "TN"), "salt lake city": (40.76, -111.89, "UT"),
    "minneapolis": (44.98, -93.27, "MN"), "detroit": (42.33, -83.05, "MI"), "st louis": (38.63, -90.20, "MO"),
    "saint louis": (38.63, -90.20, "MO"), "kansas city": (39.10, -94.58, "MO"), "phoenix": (33.45, -112.07, "AZ"),
    "tempe": (33.43, -111.94, "AZ"), "scottsdale": (33.49, -111.93, "AZ"), "las vegas": (36.17, -115.14, "NV"),
    "columbus": (39.96, -83.00, "OH"), "cleveland": (41.50, -81.69, "OH"), "cincinnati": (39.10, -84.51, "OH"),
    "indianapolis": (39.77, -86.16, "IN"), "new orleans": (29.95, -90.07, "LA"), "honolulu": (21.31, -157.86, "HI"),
}
_US_NAMES = sorted(US_COORDS, key=len, reverse=True)


def _us_city(place: str | None) -> str | None:
    p = re.sub(r"[.,]", "", canonical_city(place or "")).strip()
    p = {"nyc": "new york", "new york city": "new york", "sf": "san francisco", "washington": "washington dc"}.get(p, p)
    return p if p in US_COORDS and (p not in UK_COORDS or country_of(place or "") == "united states") else None


def has_coords(place: str | None) -> bool:
    """Do I know where this city is (a UK town, or a US city), so a search can widen in miles around it?"""
    return bool(coords(place or "") or _us_city(place))


def state_of(place: str | None) -> str | None:
    """'Seattle' -> 'WA' (a US city I know)."""
    c = _us_city(place)
    return US_COORDS[c][2] if c else None


def state_place(code: str) -> str:
    """The place string for a whole state: 'Washington state', 'New York state', 'California'."""
    name = US_STATES[code]
    return f"{name} state" if name in ("Washington", "New York") else name


def _state_code(place: str | None) -> str | None:
    p = re.sub(r"\s+state$", "", fold(place or "").strip())
    if not p or p in ("washington", "new york") and not re.search(r"state$", fold(place or "").strip()):
        return None  # 'Washington' alone is DC, 'New York' alone the city
    return next((code for code, name in US_STATES.items() if fold(name) == p), None)


def _us_town_named(name: str, low: str) -> bool:
    """Is this US town named in a folded location, and not as another state's town ('Kent, OH' is not Kent, WA)?"""
    for m in _compiled(name).finditer(low):
        code = re.match(r",\s*([a-z]{2})\b(?![a-z])", low[m.end():])
        if not (code and code.group(1).upper() in US_STATES and code.group(1).upper() != US_COORDS[name][2]):
            return True
    return False


def _us_points(location: str) -> list[tuple]:
    """(lat, lon) of US towns named in a job location, else its state's centre ('St. Louis, MO' -> St. Louis)."""
    low = re.sub(r"[.]", "", fold(location))
    pts = []
    for name in _US_NAMES:
        if _us_town_named(name, low):
            pts.append(US_COORDS[name][:2])
            low = _compiled(name).sub(" ", low)
    if pts:
        return pts
    codes = [c for c in _STATE_CENTRES if re.search(r",\s*" + c + r"\b(?![a-z])", str(location or ""))]
    codes += [c for c, name in US_STATES.items() if c not in codes and name not in ("Washington", "New York")
              and _compiled(fold(name)).search(low)]  # 'Alys Beach, Florida, United States'
    return [_STATE_CENTRES[c] for c in codes if in_country(location, "united states")]


def _words_in_us_state(location: str, code: str) -> bool:
    """(Fallback.) Is a job location in this US state ('Spokane, WA'; never 'Washington, DC' for Washington state)?"""
    loc = str(location or "")
    if not _old_in_country(loc, "united states"):
        return False
    if re.search(r",\s*" + code + r"\b(?![a-z])", loc):
        return True
    low = fold(loc)
    if any(US_COORDS[n][2] == code and _us_town_named(n, low) for n in _US_NAMES):
        return True
    name = fold(US_STATES[code])
    return bool(_compiled(name).search(low)) and not (code == "WA" and re.search(r"\bwashington,?\s*d\.?c\b", low))


def uk_nation(place: str | None) -> str | None:
    """'england' / 'scotland' / 'wales' / 'northern ireland' for a UK town I can place, else None. Rough borders from
    coordinates: enough to pick the right job board (Teaching Vacancies is England-only, NHS Jobs England and Wales)."""
    p = str(place or "")
    if re.search(r"\bscotland\b", p, re.I):
        return "scotland"
    if re.search(r"\bwales\b", p, re.I):
        return "wales"
    if re.search(r"\bnorthern ireland\b", p, re.I):
        return "northern ireland"
    c = coords(p)
    if not c:
        return None
    return _nation_at(*c)


# ---------- geo-backed checks (geo.py: the GeoNames gazetteer) ----------
# The public checks below read a job location once with geo.normalize (memoised per string and feed hint) and
# answer from its structured places. A string geo can't read at all falls back to the word-matching versions above.
import geo  # noqa: E402

_NATION_OF = {"ENG": "england", "SCT": "scotland", "WLS": "wales", "NIR": "northern ireland"}


@lru_cache(maxsize=512)
def iso_country(country: str | None) -> str | None:
    """'united kingdom' / 'UK' / 'Germany' -> 'GB' / 'GB' / 'DE' (None when unknown)."""
    if not country:
        return None
    c = canonical_country(country) or country
    db = geo._db()
    key = geo._key(c)
    iso = db.country_key.get(key) or db.country_key.get(geo._key(country))
    if not iso and len(str(country).strip()) == 2 and str(country).strip().upper() in db.countries:
        iso = str(country).strip().upper()
    return iso


def job_geo(location: str | None, hint: str | None = None) -> dict:
    """geo.normalize of a job location (cached); `hint` is the feed's country (ISO2) when it has one."""
    return geo.normalize(str(location or ""), hint)


def _usable(g: dict) -> bool:
    return bool(g["locs"]) or not g["unknown"]


def in_country(location: str, country: str, hint: str | None = None) -> bool:
    """True when a job location string is in this country. A UK nation ('Scotland', 'Wales') is its own place:
    only jobs I can place in that nation count."""
    nation = UK_NATIONS.get(re.sub(r"^the\s+", "", fold(country or "").strip()))
    if nation:
        return location_nation(location, hint) == nation
    iso = iso_country(country)
    if not iso:
        return False
    g = job_geo(location, hint)
    if not _usable(g):
        return _old_in_country(location, country)
    return iso in g["named_countries"] or any(lc["country"] == iso for lc in g["locs"])


def location_nation(location: str | None, hint: str | None = None) -> str | None:
    """The UK nation a job location is in ('Glasgow, G1 2AB, United Kingdom' -> 'scotland'), else None."""
    g = job_geo(location, hint)
    if not _usable(g):
        return _words_location_nation(location)
    for lc in g["locs"]:
        if lc["country"] == "GB":
            if lc["admin1"] in _NATION_OF:
                return _NATION_OF[lc["admin1"]]
            if lc["lat"] is not None:
                return _nation_at(lc["lat"], lc["lon"])
    return None


def in_us_state(location: str, code: str, hint: str | None = None) -> bool:
    """Is a job location in this US state ('Spokane, WA'; never 'Washington, DC' for Washington state)?"""
    g = job_geo(location, hint)
    if not _usable(g):
        return _words_in_us_state(location, code)
    return any(lc["country"] == "US" and lc["admin1"] == code for lc in g["locs"])


def _city_cands(city: str, country: str | None) -> list:
    """The cities a searched name can mean (all of them when no country is given: 'London' is London, Ontario too)."""
    iso = iso_country(country) if country else None
    p = geo.parse_place(city, iso)
    cands = [c for c in (p.get("candidates") or [p]) if c.get("kind") == "city" and c.get("country")]
    if p.get("kind") == "admin2" and p.get("country") == "GB":  # 'Durham': the town its county is named after
        db = geo._db()
        cands = geo._city_cands(db, [i for i in db.cities(geo._key(city)) if db.c_cc[i] == "GB"
                                     and db.c_pop[i] >= 20000]) + cands
    if iso:
        cands = [c for c in cands if c["country"] == iso]
    return cands


def in_city(location: str, city: str, country: str | None = None, hint: str | None = None) -> bool:
    """True when a job location string is in this city (aliases and accents folded, country checked).
    A part of the world ('Europe') matches any of its countries; 'London, Ontario' is London in Canada.
    In the city means the same named town, or a place in the city's inner half ('Kensington' is in London;
    Bellevue, 7 miles from Seattle, is a nearby town, not Seattle)."""
    region, state, city, country, cands, county = _city_spec(city, country)
    if region:
        return any(in_country(location, c, hint) for c in region)
    if state:  # 'Washington state', 'California': a whole US state
        return in_us_state(location, state, hint)
    g = job_geo(location, hint)
    if county:  # 'Greater Manchester', 'Cornwall', 'West Midlands': the whole UK county, every town in it
        if _usable(g):
            return any(lc["country"] == "GB" and lc.get("admin2") in county for lc in g["locs"])
        return _words_in_city(location, city, country)
    if not cands or not _usable(g):
        return _words_in_city(location, city, country)
    if not country or iso_country(country) == "GB":
        # 'Kingston' is Kingston upon Thames too, 'Stoke' Stoke-on-Trent: a UK town by the first part of its name
        short = fold(city).strip()
        if any(lc["country"] == "GB" and lc["city"] and lc["city"] not in geo.GB_LONG_ONLY
               and re.match(re.escape(short) + r"[- ](?:upon|on)[- ]", fold(lc["city"])) for lc in g["locs"]):
            return True
    low = None
    for c, r, words in cands:
        named = False
        for lc in g["locs"]:
            if lc["country"] != c["country"]:
                continue
            d = geo._hav(c["lat"], c["lon"], lc["lat"], lc["lon"]) if lc["lat"] is not None and c["lat"] is not None \
                else None
            if lc["city"] and fold(lc["city"]) == words[0] and (d is None or d <= r):
                return True
            if d is not None and d <= r / 2:
                return True
            if d is not None and d <= r:
                if low is None:  # 'Queens, New York, NY': the city named next to a district of it
                    low = fold(location)
                    named = any(_compiled(w).search(low) for w in words if len(w) > 2)
                if named:
                    return True
    return False


@lru_cache(maxsize=4096)
def _city_spec(city: str, country: str | None) -> tuple:
    """What a searched city means, worked out once per search: (region countries, US state code, city, country,
    ((candidate, radius, (folded names)), ...))."""
    region = region_countries(city)
    state = None if region else _state_code(city)
    full = city
    head, named = split_city_region(city)
    if named:
        city, country = head, named
    found, county = [], frozenset()
    if not (region or state):
        p = geo.parse_place(full)
        db = geo._db()
        if p.get("kind") == "admin2" and p.get("country") == "GB" and not any(
                db.c_cc[i] == "GB" and db.c_pop[i] >= 20000 for i in db.cities(geo._key(full))):
            # 'Durham' stays Durham the city, never all of County Durham
            county = frozenset(p["candidates"][0].get("admin2s") or [p.get("admin2") or p.get("name")])
        else:
            # 'Newport, Wales', 'Portland, Maine': the qualifier picks the town (a country alone can't tell them apart)
            found = _city_cands(full, None) if "," in full else []
            found = found or _city_cands(city, country)
    cands = tuple((c, geo.city_radius(c.get("pop") or 0), (fold(c["city"] or ""), fold(city).strip())) for c in found)
    return region and tuple(region), state, city, country, cands, county


_HOMEOFFICE_RE = re.compile(r"\bhomeoffice\b", re.I)

# Hands-on, in-person jobs: a '(Remote)' on these is a feed mistake (a carer can't care from home), so the job is
# read as on-site at the place listed. Virtual / phone nursing and 'driver' engineers are real remote work.
_HANDS_ON_RE = re.compile(
    r"\b(?:care\s+(?:worker|assistant)|carers?|home\s*care|(?<!it )(?<!technical )(?<!customer )support\s+worker|"
    r"health\s*care\s+assistant|(?<!virtual )(?<!telehealth )nurse(?!\s+triage)|chefs?|cooks?|cleaners?|"
    r"warehouse|pickers?|packers?|driver(?!\s+(?:engineer|developer))|(?:retail|shop|store)\s+assistant|"
    r"baristas?|waiter|waitress)\b", re.I)
_REMOTE_JOB_RE = re.compile(r"\b(?:virtual|digital|tele\w*|triage|coordinator|practitioner|educator|recruiter|"
                            r"specialist|analyst|engineer|developer|consultant|reviewer|quality|documentation|cdi|"
                            r"informatics|sales|account|trainer|financial)\b", re.I)


def on_site_location(title: str, location: str) -> str:
    """A hands-on job ('Support Worker') listed as '..., United Kingdom (Remote)': the place without the remote
    marker. Unchanged for any other job, or when no place is left ('Remote')."""
    loc = str(location or "")
    t = str(title or "")
    if not is_remote(loc) or not _HANDS_ON_RE.search(t) or _REMOTE_JOB_RE.search(t):
        return loc
    rest = _REMOTE_WORD_RE.sub(" ", loc)
    rest = re.sub(r"\(\s*\)|\[\s*\]", " ", rest)
    rest = re.sub(r"\s*[-–/|·]\s*$|^\s*[-–/|·,]\s*", "", re.sub(r"\s+", " ", rest).strip(" ,"))
    # only with a town left: 'Remote, United States' stays a country-wide remote job
    return rest if rest and not is_remote(rest) and any(x.get("city") for x in job_geo(rest)["locs"]) else loc


def remote_open_to(location: str, country: str | None = None, hint: str | None = None) -> bool:
    """Is this a remote job someone living in `country` can take? With no country: only worldwide/unrestricted.

    'Remote', 'Remote (Worldwide)' -> open to all. 'Remote (Europe)' -> European countries. 'Remote - Mexico',
    'Remote (US)', 'Ontario - Remote' -> only that country. On-site jobs are never remote."""
    loc = str(location or "")
    if not is_remote(loc):
        return False
    g = job_geo(loc, hint)
    rc = g["remote_countries"] if g["remote"] else None
    if rc in (None, "*") and _HOMEOFFICE_RE.search(loc):  # 'Homeoffice' (German boards): working from home in
        rc = frozenset({"DE", "AT", "CH"})                  # Germany, Austria or Switzerland, never worldwide
    if rc is None:  # a restriction geo can't read ('Remote - Acme HQ'): the word rules decide
        return _words_remote_open_to(loc, country)
    if rc == "*":
        return True
    if not country:
        return False
    iso = iso_country(country)
    if iso:
        return iso in rc
    area = REMOTE_REGIONS.get(fold(country).strip())  # 'Remote Europe': open to any of them
    if area:
        return any(iso_country(c) in rc for c in area)
    return False


@lru_cache(maxsize=4096)
def _home_point(city: str) -> tuple | None:
    """(lat, lon) of the user's city: my UK and US town lists first (as before), then the gazetteer."""
    c = coords(city)
    if c:
        return c
    us = _us_city(city)
    if us:
        return US_COORDS[us][:2]
    head, named = split_city_region(city)
    cands = _city_cands(head if named else city, named)
    return (cands[0]["lat"], cands[0]["lon"]) if cands and cands[0].get("lat") is not None else None


def miles_between(location: str, city: str, hint: str | None = None) -> float | None:
    """Miles from `city` to the nearest place named in a job location (None when we can't place either)."""
    home = _home_point(str(city or ""))
    if not home:
        return None
    g = job_geo(location, hint)
    d = geo.min_miles({"locs": [lc for lc in g["locs"] if not lc["remote"]]}, home[0], home[1])
    if d is None:  # a town too small for the gazetteer ('Alys Beach, Florida'): its state's centre, as before
        return _words_miles_between(location, city)
    return d
