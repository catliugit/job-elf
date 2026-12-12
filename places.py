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
    return CITY_COUNTRY.get(canonical_city(place))


def country_display(country: str) -> str:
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


_NEXT_TOKEN_RE = re.compile(r"^[\s,(\-–]*([^,|;/()\n]*)")
_PREV_TOKEN_RE = re.compile(r"([^,|;/()\n]*)[\s,(\-–]*$")


def in_city(location: str, city: str, country: str | None = None) -> bool:
    """True when a job location string is in this city (aliases and accents folded, country checked)."""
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
            if not named:  # 'Alabama, Birmingham, Montgomery': the state/country can come just before the city
                prv = _PREV_TOKEN_RE.search(raw[:m.start()])
                named = _countries_named(prv.group(1)) if prv else set()
            if not country or not named or country in named:
                return True
    return False


def in_country(location: str, country: str) -> bool:
    """True when a job location string is in this country (country words, or one of its cities)."""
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
            # country's city ("Seattle, WA" is not in Australia)
            others = [o for o, codes in _REGION_CODES.items() if o != c and code in codes]
            if not any(cc in others and city in low for city, cc in CITY_COUNTRY.items()):
                return True
    return any(in_city(location, city, c) for city, cc in CITY_COUNTRY.items() if cc == c and city in low)


def in_place(location: str, place: str, country: str | None = None) -> bool:
    """Strict check: the job is in this place (a country, or a city inside `country`)."""
    if not (place or "").strip():
        return True
    if is_country(place):
        return in_country(location, place)
    return in_city(location, place, country)


# ---------- Remote jobs: who can take them ----------
_REMOTE_WORD_RE = re.compile(r"\b(?:remote(?:ly)?|work from home|wfh|distributed|telecommute)\b", re.I)
_WORLDWIDE_RE = re.compile(r"\b(?:worldwide|anywhere|global(?:ly)?|world ?wide|international)\b", re.I)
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


def remote_open_to(location: str, country: str | None = None) -> bool:
    """Is this a remote job someone living in `country` can take? With no country: only worldwide/unrestricted.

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
    if not target:
        return False
    return target in named or any(target in REMOTE_REGIONS[r] for r in regions)


def remote_country(location: str) -> str | None:
    """'Remote UK' -> 'united kingdom', 'Remote (Germany)' -> 'germany', 'Remote' -> None."""
    rest = _REMOTE_WORD_RE.sub(" ", str(location or ""))
    rest = re.sub(r"[()\-–,·:]|\b(?:only|jobs?|roles?|open to|in)\b", " ", rest, flags=re.I).strip()
    return country_of(rest) if rest else None
