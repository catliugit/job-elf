"""Job Elf location engine: one gazetteer-backed reading of every place, for jobs and for what users type.

    normalize("Austin, TX; Washington D.C.")  -> {"locs": [{city, admin1, admin2, country, lat, lon, postcode}, ...],
                                                  "remote": False, "remote_countries": None, "unknown": False,
                                                  "countries": frozenset({"US"})}
    parse_place("Perth", home_country="GB")   -> {"kind": "city", "ambiguous": True, "candidates": [...], ...}
    matches(job_geo, place, radius_miles)     -> bool
    miles(a, b), min_miles(job_geo, lat, lon), nearest_towns(lat, lon, ...)

Data: data/geo/*.tsv, trimmed from GeoNames (CC-BY 4.0, https://www.geonames.org/) by scripts/build_geo.py.
Countries are ISO 3166 alpha-2 codes ("GB", "US"); admin1 codes are GeoNames codes ("TX", "08", "SCT");
admin2 is the UK county ("Kent", "Greater London"). Loading is lazy and thread-safe; normalize() and parse_place()
are memoised, so treat the dicts they return as read-only.
"""
from __future__ import annotations

import math
import os
import re
import threading
import unicodedata
from array import array
from functools import lru_cache

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "geo")
_LOCK = threading.Lock()
_DB = None  # the loaded gazetteer (a _Gazetteer), built once


def fold(text) -> str:
    """Lowercase and strip accents: 'Zürich' -> 'zurich', 'Kraków' -> 'krakow', 'Straße' -> 'strasse'."""
    s = unicodedata.normalize("NFKD", str(text or "")).replace("ß", "ss").replace("ø", "o").replace("Ø", "O")
    s = s.replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("ı", "i").replace("æ", "ae")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


_KEY_DROP = re.compile(r"[.'’`\"]")
_KEY_SPACE = re.compile(r"[\s\-_/]+")


def _key(text) -> str:
    """Lookup key: folded, dots/apostrophes dropped, hyphens as spaces: 'St. Louis' -> 'st louis'."""
    return _KEY_SPACE.sub(" ", _KEY_DROP.sub("", fold(text).replace("&", " and "))).strip(" ,")


_PLAIN = re.compile(r"[a-z0-9 ]*")


def _fast_key(text: str) -> str:
    """_key() with a fast path for plain ASCII names (most of the gazetteer)."""
    if text.isascii():
        k = text.lower()
        if _PLAIN.fullmatch(k) and "  " not in k:
            return k.strip()
    return _key(text)


def _key_variants(k: str) -> list[str]:
    """'st louis' <-> 'saint louis', 'ft worth' <-> 'fort worth', 'mt vernon' <-> 'mount vernon'."""
    out = [k]
    for short, long in (("st", "saint"), ("st", "sankt"), ("ste", "sainte"), ("ft", "fort"), ("mt", "mount")):
        if k.startswith(short + " "):
            out.append(long + k[len(short):])
        elif k.startswith(long + " ") and short + k[len(long):] not in out:
            out.append(short + k[len(long):])
    return out


# ---------- hand tables: abbreviations, regions, time zones ----------

# City nicknames and abbreviations job ads use. Value: (GeoNames name, country, admin1).
CITY_ABBR = {
    "sf": ("San Francisco", "US", "CA"), "sfo": ("San Francisco", "US", "CA"),
    "san fran": ("San Francisco", "US", "CA"), "bay area": ("San Francisco", "US", "CA"),
    "sf bay area": ("San Francisco", "US", "CA"), "san francisco bay area": ("San Francisco", "US", "CA"),
    "silicon valley": ("San Jose", "US", "CA"), "south bay": ("San Jose", "US", "CA"),
    "nyc": ("New York City", "US", "NY"), "ny": ("New York City", "US", "NY"), "new york": ("New York City", "US", "NY"),
    "new york metro": ("New York City", "US", "NY"), "nyc metro": ("New York City", "US", "NY"),
    "flatiron": ("New York City", "US", "NY"), "soho nyc": ("New York City", "US", "NY"),
    "la": ("Los Angeles", "US", "CA"), "los angeles metro": ("Los Angeles", "US", "CA"),
    "sea": ("Seattle", "US", "WA"), "dc": ("Washington", "US", "DC"), "washington dc": ("Washington", "US", "DC"),
    "washington d c": ("Washington", "US", "DC"), "dmv": ("Washington", "US", "DC"),
    "nola": ("New Orleans", "US", "LA"), "atl": ("Atlanta", "US", "GA"), "philly": ("Philadelphia", "US", "PA"),
    "phl": ("Philadelphia", "US", "PA"), "bos": ("Boston", "US", "MA"), "dfw": ("Dallas", "US", "TX"),
    "pdx": ("Portland", "US", "OR"), "slc": ("Salt Lake City", "US", "UT"), "chi": ("Chicago", "US", "IL"),
    "twin cities": ("Minneapolis", "US", "MN"), "rtp": ("Raleigh", "US", "NC"),
    "research triangle": ("Raleigh", "US", "NC"), "tysons corner": ("Tysons", "US", "VA"),
    "long island": ("Hicksville", "US", "NY"), "vegas": ("Las Vegas", "US", "NV"),
    "ldn": ("London", "GB", "ENG"), "lon": ("London", "GB", "ENG"), "lon metro": ("London", "GB", "ENG"),
    "city of london": ("London", "GB", "ENG"), "central london": ("London", "GB", "ENG"),
    "blr": ("Bengaluru", "IN", "19"), "bangalore": ("Bengaluru", "IN", "19"), "hyd": ("Hyderabad", "IN", "40"),
    "gurgaon": ("Gurugram", "IN", "10"), "bombay": ("Mumbai", "IN", "16"), "new delhi": ("New Delhi", "IN", "07"),
    "kl": ("Kuala Lumpur", "MY", "14"), "bcn": ("Barcelona", "ES", "56"), "cdmx": ("Mexico City", "MX", "09"),
    "mtl": ("Montreal", "CA", "10"), "yvr": ("Vancouver", "CA", "02"), "yyz": ("Toronto", "CA", "08"),
    "gta": ("Toronto", "CA", "08"), "tor": ("Toronto", "CA", "08"), "delhi ncr": ("New Delhi", "IN", "07"),
    "ncr": ("New Delhi", "IN", "07"), "warszawa": ("Warsaw", "PL", "78"), "praha": ("Prague", "CZ", "52"),
    "wien": ("Vienna", "AT", "09"), "lisboa": ("Lisbon", "PT", "14"), "kobenhavn": ("Copenhagen", "DK", "17"),
    "bruxelles": ("Brussels", "BE", "BRU"), "brussel": ("Brussels", "BE", "BRU"), "milano": ("Milan", "IT", "09"),
    "roma": ("Rome", "IT", "07"), "torino": ("Turin", "IT", "12"), "napoli": ("Naples", "IT", "04"),
    "den haag": ("The Hague", "NL", "11"), "goteborg": ("Gothenburg", "SE", "28"), "greater toronto area": ("Toronto", "CA", "08"),
    "saigon": ("Ho Chi Minh City", "VN", "20"), "munchen": ("Munich", "DE", "02"),
    "muenchen": ("Munich", "DE", "02"), "koln": ("Cologne", "DE", "07"), "koeln": ("Cologne", "DE", "07"),
    "dusseldorf": ("Duesseldorf", "DE", "07"), "nurnberg": ("Nuremberg", "DE", "02"),
    "frankfurt": ("Frankfurt am Main", "DE", "05"), "the hague": ("The Hague", "NL", "11"),
}
# Abbreviations that are only a city when written in capitals ("Retail - LA", "SF, NYC, SEA").
_CAPS_ONLY_ABBR = {"ny", "tor", "ncr", "la", "sea", "chi", "bos", "lon", "kl", "atl", "phl", "hyd", "blr", "bcn", "mtl", "sfo", "pdx",
                   "slc", "dfw", "gta", "rtp", "dmv", "yvr", "yyz", "ldn"}

_EU = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
_MIDDLE_EAST = set("AE SA IL QA KW BH OM JO LB TR EG IQ IR YE SY PS CY".split())
_NORDICS = set("DK FI IS NO SE".split())
_US_TZ = {"US", "CA"}
_UK_TZ = {"GB", "IE", "PT", "IS"}

# Region words -> how to build their country set (continent codes from countryInfo, or explicit ISO2 sets).
_REGION_DEF = {
    "europe": ("cont", {"EU"}), "european": ("cont", {"EU"}), "european union": ("set", _EU), "eu": ("set", _EU),
    "eea": ("set", _EU | {"IS", "LI", "NO"}), "western europe": ("cont", {"EU"}), "eastern europe": ("cont", {"EU"}),
    "central europe": ("cont", {"EU"}), "cee": ("cont", {"EU"}), "dach": ("set", {"DE", "AT", "CH"}),
    "nordics": ("set", _NORDICS), "nordic": ("set", _NORDICS), "scandinavia": ("set", {"DK", "NO", "SE"}),
    "benelux": ("set", {"BE", "NL", "LU"}), "uk and ireland": ("set", {"GB", "IE"}), "uki": ("set", {"GB", "IE"}),
    "emea": ("emea", None), "europe middle east and africa": ("emea", None),
    "americas": ("cont", {"NA", "SA"}), "the americas": ("cont", {"NA", "SA"}), "amer": ("cont", {"NA", "SA"}),
    "amers": ("cont", {"NA", "SA"}), "north america": ("set", {"US", "CA"}),
    "namer": ("set", {"US", "CA"}), "noram": ("set", {"US", "CA"}), "na": ("set", {"US", "CA"}),
    "latam": ("latam", None), "latin america": ("latam", None), "south america": ("cont", {"SA"}),
    "central america": ("set", {"BZ", "CR", "SV", "GT", "HN", "NI", "PA", "MX"}),
    "caribbean": ("set", {"JM", "TT", "BS", "BB", "DO", "PR", "CU", "HT"}),
    "apac": ("apac", None), "asia pacific": ("apac", None), "asiapac": ("apac", None), "asia": ("cont", {"AS"}),
    "southeast asia": ("set", {"SG", "MY", "TH", "VN", "PH", "ID", "KH", "LA", "MM", "BN"}),
    "south asia": ("set", {"IN", "PK", "BD", "LK", "NP"}), "anz": ("set", {"AU", "NZ"}),
    "oceania": ("cont", {"OC"}), "australasia": ("set", {"AU", "NZ"}), "middle east": ("set", _MIDDLE_EAST),
    "mena": ("set", _MIDDLE_EAST | {"MA", "DZ", "TN", "LY"}), "gcc": ("set", {"AE", "SA", "QA", "KW", "BH", "OM"}),
    "africa": ("cont", {"AF"}), "sub saharan africa": ("cont", {"AF"}),
    # time zones in remote ads: 'Remote (PST)', 'EST hours', 'CET +/- 2'
    "pst": ("set", _US_TZ), "pdt": ("set", _US_TZ), "pacific time": ("set", _US_TZ), "est": ("set", _US_TZ),
    "edt": ("set", _US_TZ), "eastern time": ("set", _US_TZ), "cst": ("set", _US_TZ), "cdt": ("set", _US_TZ),
    "central time": ("set", _US_TZ), "mst": ("set", _US_TZ), "mountain time": ("set", _US_TZ),
    "us time zones": ("set", _US_TZ), "us timezones": ("set", _US_TZ), "north american time zones": ("set", _US_TZ),
    "gmt": ("set", _UK_TZ), "bst": ("set", _UK_TZ), "uk time": ("set", _UK_TZ), "uk timezone": ("set", _UK_TZ),
    "cet": ("cont", {"EU"}), "cest": ("cont", {"EU"}), "central european time": ("cont", {"EU"}),
    "ist": ("set", {"IN"}), "aest": ("set", {"AU"}), "aedt": ("set", {"AU"}), "nzst": ("set", {"NZ"}),
    "sgt": ("set", {"SG"}), "jst": ("set", {"JP"}),
}
# Time-zone-ish words that restrict a remote job to somewhere we can't name ('Remote (UTC+2)').
_GEO_SMALL_REGIONS = {"north america", "namer", "noram", "na", "dach", "benelux", "anz", "uk and ireland", "uki",
                      "australasia", "scandinavia"}
_UNKNOWN_RESTRICT = re.compile(r"\b(?:utc|gmt)\s*[+\-±]\s*\d|\btime ?zones?\b|\btz\b|\boverlap\b", re.I)

# Extra UK county names (historic/ceremonial) job ads use -> the postal-data counties they cover.
_UK_COUNTY_EXTRA = {
    "perthshire": ["Perth and Kinross"], "morayshire": ["Moray"], "lanarkshire": ["South Lanarkshire",
    "North Lanarkshire"], "ayrshire": ["South Ayrshire", "East Ayrshire", "North Ayrshire"],
    "yorkshire": ["North Yorkshire", "South Yorkshire", "West Yorkshire", "East Riding of Yorkshire"],
    "east yorkshire": ["East Riding of Yorkshire"], "middlesex": ["Greater London"],
    "avon": ["County of Bristol", "Somerset"],
    "tyne and wear": ["Tyne and Wear"], "glamorgan": ["Vale of Glamorgan", "Cardiff", "Swansea", "Bridgend",
    "Rhondda Cynon Taff", "Merthyr Tydfil", "Neath Port Talbot"], "south glamorgan": ["Vale of Glamorgan", "Cardiff"],
    "mid glamorgan": ["Bridgend", "Rhondda Cynon Taff", "Merthyr Tydfil"], "west glamorgan": ["Swansea",
    "Neath Port Talbot"], "gwent": ["Monmouthshire", "Newport", "Torfaen", "Blaenau Gwent", "Caerphilly"],
    "dyfed": ["Ceredigion", "Carmarthenshire", "Pembrokeshire"], "clwyd": ["Flintshire", "Denbighshire", "Wrexham",
    "Conwy"], "anglesey": ["Isle of Anglesey"], "ynys mon": ["Isle of Anglesey"],
    "county durham": ["Durham"], "co durham": ["Durham"], "dunbartonshire": ["Dunbartonshire",
    "East Dunbartonshire", "West Dunbart"], "west mids": ["West Midlands"],
    "east sussex": ["East Sussex"], "sussex": ["East Sussex", "West Sussex"], "greater london": ["Greater London"],
    "hereford and worcester": ["Herefordshire", "Worcestershire"], "humberside": ["East Riding of Yorkshire",
    "Lincolnshire"], "cleveland": ["North Yorkshire", "Durham"], "staffs": ["Staffordshire"],
    "hants": ["Hampshire"], "herts": ["Hertfordshire"], "bucks": ["Buckinghamshire"], "beds": ["Bedfordshire"],
    "berks": ["Berkshire"], "lancs": ["Lancashire"], "lincs": ["Lincolnshire"], "notts": ["Nottinghamshire"],
    "northants": ["Northamptonshire"], "oxon": ["Oxfordshire"], "glos": ["Gloucestershire"], "wilts": ["Wiltshire"],
    "worcs": ["Worcestershire"], "cambs": ["Cambridgeshire"], "leics": ["Leicestershire"], "derbys": ["Derbyshire"],
}

# Words that say how/where you work but name no place.
_WORK_WORDS = {
    "remote", "remotely", "fully remote", "100 remote", "hybrid", "onsite", "on site", "in office", "office",
    "in person", "flexible", "flex", "work from home", "wfh", "home based", "homebased", "distributed",
    "telecommute", "virtual", "n a", "na", "tbd", "tbc", "various", "multiple locations", "multiple", "several",
    "locations", "location", "any", "headquarters", "hq", "field", "field based", "travel", "travel required",
    "remote friendly", "remote first", "remote ok", "hub", "office based", "anywhere", "worldwide", "global",
    "globally", "international", "world wide", "everywhere", "nationwide", "national", "country", "only", "based",
    "preferred", "eligible", "main office", "head office", "campus", "contract", "full time", "part time",
}
_NOISE_WORDS = {"remote", "remotely", "hybrid", "onsite", "on-site", "office", "offices", "hq", "headquarters",
                "based", "only", "area", "areas", "metro", "metropolitan", "region", "greater", "city", "centre",
                "center", "downtown", "or", "and", "in", "the", "of", "near", "surrounding", "within", "based",
                "flexible", "first", "friendly", "preferred", "location", "locations", "home", "from", "work",
                "fully", "remote-first", "remote-friendly", "local", "locally", "candidates", "residents", "job", "jobs",
                "role", "roles", "position", "positions", "opportunity", "team", "any", "all", "open", "to"}
_REMOTE_RE = re.compile(r"\b(?:remote(?:ly)?|work(?:ing)? from home|wfh|distributed|telecommut\w*|home[ -]?based|"
                        r"anywhere|worldwide|world wide|virtual)\b", re.I)
_WORLDWIDE_RE = re.compile(r"\b(?:worldwide|world wide|anywhere(?!\s+in\b)|global(?:ly)?|international|"
                           r"all countries|any country|any location|everywhere)\b", re.I)
_WORKMODE_RE = re.compile(r"\b(?:hybrid|on-?site|in[- ]office|in[- ]person|office[- ]based)\b", re.I)

_EDGE = (r"remote(?:ly)?|hybrid|on-?site|in-?office|office|fully|100%|work from home|wfh|home ?office|based|"
         r"only|in|the|within|from|anywhere in|across|all|select|locations?|wide|hq|headquarters|metro|area|"
         r"we're hiring|nationwide|friendly|first|preferred|eligible|time|full-time|part-time")
_EDGE_WORDS_START = re.compile(r"^(?:(?:" + _EDGE + r")\b[\s:]*)+", re.I)
_EDGE_WORDS_END = re.compile(r"(?:[\s:]*\b(?:" + _EDGE + r"))+$", re.I)
_UK_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b")
_UK_OUTCODE_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)$")
_ZIP_RE = re.compile(r"(?:^|\s)(\d{4,5})(?:-\d{4})?\s*$")
_SPLIT_SEG = re.compile(r"\s*(?:[;|\n\r]+|\s/\s|/|\s+or\s+|\s*&\s*|\s+and\s+|\s+\+\s+)\s*", re.I)
_SPLIT_TOK = re.compile(r"\s*(?:[,()\[\]{}·•:]+|\s[-–—]+\s|\s[-–—]+|[-–—]+\s)\s*")
_REPUBLIC_OF = re.compile(r"(?i),\s*(?:the\s+)?(?:(?:democratic|islamic|united|federal|people'?s)\s+)*republic\s+of(?:\s+the)?\b")
_CODE_DASH = re.compile(r"\b([A-Z]{2,3})[-–](?=[A-Z][a-zA-Z])")
_MODE_DASH = re.compile(r"(?i)\b(remote|hybrid|onsite|on-site)[-–](?=\w)|(?<=\w)[-–](remote|hybrid|onsite)\b")


def _region_sets(countries: dict) -> dict:
    by_cont = {}
    for iso2, c in countries.items():
        by_cont.setdefault(c[2], set()).add(iso2)
    europe = by_cont.get("EU", set())
    latam = (by_cont.get("NA", set()) - {"US", "CA", "GL", "BM", "PM"}) | by_cont.get("SA", set())
    asia = by_cont.get("AS", set())
    out = {}
    for name, (how, val) in _REGION_DEF.items():
        if how == "cont":
            s = set().union(*(by_cont.get(v, set()) for v in val))
        elif how == "emea":
            s = europe | by_cont.get("AF", set()) | _MIDDLE_EAST
        elif how == "latam":
            s = latam
        elif how == "apac":
            s = (asia - _MIDDLE_EAST) | by_cont.get("OC", set())
        else:
            s = set(val)
        out[name] = frozenset(s)
    return out


class _Gazetteer:
    """Everything from data/geo, indexed for O(1) lookups."""

    def __init__(self):
        self.countries = {}  # iso2 -> (iso3, name, continent, population)
        self.country_key = {}  # folded name / alias / iso3 -> iso2
        self.iso3 = {}
        self.a1_name = {}  # (cc, code) -> name
        self.a1_key = {}  # folded name/alias -> [(cc, code)]
        self.a1_abbr = {}  # 'TX', 'NSW', 'ON' -> [(cc, code)]
        self.a1_pop = {}
        self.county_key = {}  # folded county -> frozenset(postal county names)
        self.county_nation = {}  # county -> GB admin1 code
        self.county_pop = {}
        self.outcodes = {}  # 'SY23' -> (lat, lon, nation, county, first place)
        self.c_name, self.c_cc, self.c_a1, self.c_a2 = [], [], [], []
        self.c_lat, self.c_lon, self.c_pop = array("d"), array("d"), array("l")
        self.name_ix = {}  # key -> tuple(ids) (primary names)
        self.alt_ix = {}  # key -> tuple(ids) (alternate names)
        self.abbr_ix = {}  # key -> id
        self.c_gone = set()  # ids of historical / abandoned places and sections of a bigger one (PPLH/PPLQ/PPLX)
        self.regions = {}
        self.max_words = 1
        self._grid = None
        self._load()

    def _load(self):
        intern = {}

        def s(x):
            return intern.setdefault(x, x)

        with open(os.path.join(_DIR, "countries.tsv"), encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                iso2, iso3, name, cont, pop, aliases = line.rstrip("\n").split("\t")
                self.countries[iso2] = (iso3, name, cont, int(pop))
                self.iso3[iso3] = iso2
                for n in [name] + [a for a in aliases.split("|") if a]:
                    self.country_key.setdefault(_key(n), iso2)
                    if _key(n).startswith("the "):
                        self.country_key.setdefault(_key(n)[4:], iso2)
        with open(os.path.join(_DIR, "admin1.tsv"), encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                cc, code, name, aliases = line.rstrip("\n").split("\t")
                self.a1_name[(cc, code)] = name
                names = [name] + [a for a in aliases.split("|") if a]
                if cc == "US":
                    names.append(code)
                for n in names:
                    if re.fullmatch(r"[A-Z]{2,4}", n):
                        self.a1_abbr.setdefault(n, []).append((cc, code))
                    else:
                        self.a1_key.setdefault(_key(n), []).append((cc, code))
                        st = re.sub(r"^state of ", "", _key(n))
                        if st != _key(n):
                            self.a1_key.setdefault(st, []).append((cc, code))
        with open(os.path.join(_DIR, "uk_outcodes.tsv"), encoding="utf-8") as f:
            nation_votes = {}
            for line in f:
                if line.startswith("#"):
                    continue
                code, lat, lon, nation, county, places = line.rstrip("\n").split("\t")
                first = places.split("|", 1)[0]
                self.outcodes[code] = (float(lat), float(lon), s(nation), s(county), first)
                if county:
                    v = nation_votes.setdefault(county, {})
                    v[nation] = v.get(nation, 0) + 1
            for county, v in nation_votes.items():
                self.county_nation[county] = max(v, key=v.get)
                self.county_key.setdefault(_key(county), set()).add(county)
                bare = re.sub(r"^(?:county|city of) ", "", _key(county))
                self.county_key.setdefault(bare, set()).add(county)
                self.county_key.setdefault("county " + bare, set()).add(county)
                self.county_key.setdefault("co " + bare, set()).add(county)
            for k, names in _UK_COUNTY_EXTRA.items():
                self.county_key.setdefault(k, set()).update(n for n in names if n in self.county_nation)
            self.county_key = {k: frozenset(v) for k, v in self.county_key.items() if v}
        name_ix, alt_ix = {}, {}

        def add(ix, k, i):
            v = ix.get(k)
            if v is None:
                ix[k] = i  # one id (most names) as a bare int, several as a tuple: saves ~10 MB
            elif isinstance(v, int):
                if v != i:
                    ix[k] = (v, i)
            elif i not in v:
                ix[k] = v + (i,)

        f = open(os.path.join(_DIR, "cities.tsv"), encoding="utf-8")
        i = 0
        names, ccs, a1s, a2s, pops = self.c_name, self.c_cc, self.c_a1, self.c_a2, self.c_pop
        lats, lons = self.c_lat, self.c_lon
        a1_pop, county_pop = self.a1_pop, self.county_pop
        max_words = 1
        for line in f:
            if line[0] == "#":
                continue
            name, cc, a1, a2, lat, lon, pop, alts, *fc = line.rstrip("\n").split("\t")
            if fc and fc[0]:
                self.c_gone.add(i)
            pop = int(pop)
            k = _fast_key(name)
            names.append(k if name == k.title() else name)  # most names are their key in Title Case: share it
            ccs.append(s(cc))
            a1s.append(s(a1))
            a2s.append(s(a2))
            lats.append(float(lat))
            lons.append(float(lon))
            pops.append(pop)
            add(name_ix, k, i)
            if " " in k:
                max_words = max(max_words, k.count(" ") + 1)
            if alts:
                for a in alts.split("|"):
                    ak = _fast_key(a)
                    if ak != k:
                        add(alt_ix, ak, i)
            if pop:
                a1_pop[(cc, a1)] = a1_pop.get((cc, a1), 0) + pop
                if a2:
                    county_pop[a2] = county_pop.get(a2, 0) + pop
            i += 1
        f.close()
        self.max_words = min(max_words, 5)
        self.name_ix = name_ix
        for k in [k for k in alt_ix if k in name_ix and len(k) <= 3]:
            del alt_ix[k]
        self.alt_ix = alt_ix
        for k, (name, cc, a1) in CITY_ABBR.items():
            ids = [i for i in self.cities(_key(name)) if self.c_cc[i] == cc and self.c_a1[i] == a1]
            if not ids:
                ids = [i for i in self.alt_cities(_key(name)) if self.c_cc[i] == cc]
            if ids:
                self.abbr_ix[k] = max(ids, key=lambda j: self.c_pop[j])
        self.regions = _region_sets(self.countries)
        self.capital = {}  # biggest city per country
        self.county_town = {}  # biggest town per UK county
        for i in range(len(self.c_name)):
            j = self.capital.get(self.c_cc[i])
            if j is None or self.c_pop[i] > self.c_pop[j]:
                self.capital[self.c_cc[i]] = i
            a2 = self.c_a2[i]
            if a2:
                j = self.county_town.get(a2)
                if j is None or self.c_pop[i] > self.c_pop[j]:
                    self.county_town[a2] = i
        # a phrase containing 'and' that is one place ('Trinidad and Tobago', 'Perth and Kinross'): never split it
        self.and_names = sorted({k for k in list(self.country_key) + list(self.a1_key) + list(self.county_key)
                                 + list(self.regions) if " and " in k}, key=len, reverse=True)

    # ----- lookups -----
    def name(self, i: int) -> str:
        n = self.c_name[i]
        return n.title() if n.islower() else n

    def cities(self, k: str) -> tuple:
        out = ()
        for v in _key_variants(k):  # 'st louis' and 'saint louis' are one name
            ids = self.name_ix.get(v)
            if ids is not None:
                out += (ids,) if isinstance(ids, int) else ids
        return out

    def alt_cities(self, k: str) -> tuple:
        for v in _key_variants(k):
            ids = self.alt_ix.get(v)
            if ids is not None:
                return (ids,) if isinstance(ids, int) else ids
        return ()

    def admin1(self, k: str) -> list:
        hit = self.a1_key.get(k)
        if hit:
            return hit
        suffix = r"\s+(?:county|province|state|region|lan|prefecture|oblast|governorate|district|territory)$"
        k2 = re.sub(r"^(?:province|state|region|county) of ", "", re.sub(suffix, "", k))
        if k2 == k:
            return []
        return self.a1_key.get(k2) or self.a1_key.get(re.sub("s" + suffix, "", k), [])  # 'Jonkopings lan'

    def grid(self):
        if self._grid is None:
            g = {}
            for i in range(len(self.c_name)):
                if self.c_pop[i] >= 1000 or self.c_cc[i] == "GB":
                    g.setdefault((int(math.floor(self.c_lat[i])), int(math.floor(self.c_lon[i]))), []).append(i)
            self._grid = g
        return self._grid


def _db() -> _Gazetteer:
    global _DB
    if _DB is None:
        with _LOCK:
            if _DB is None:
                _DB = _Gazetteer()
    return _DB


def load() -> None:
    """Load the gazetteer now (it otherwise loads on first use)."""
    _db()


# ---------- distance ----------

def _hav(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _ll(x):
    if x is None:
        return None
    if isinstance(x, dict):
        return (x["lat"], x["lon"]) if x.get("lat") is not None and x.get("lon") is not None else None
    return (x[0], x[1]) if len(x) >= 2 and x[0] is not None and x[1] is not None else None


def miles(a, b) -> float | None:
    """Great-circle miles between two points: (lat, lon) tuples or dicts with lat/lon. None if either is unknown."""
    pa, pb = _ll(a), _ll(b)
    if not pa or not pb:
        return None
    return _hav(pa[0], pa[1], pb[0], pb[1])


def min_miles(job_geo: dict, lat: float, lon: float) -> float | None:
    """Miles from (lat, lon) to the nearest of a job's places; None when none of them has coordinates."""
    best = None
    for loc in (job_geo or {}).get("locs", ()):
        if loc.get("lat") is not None:
            d = _hav(lat, lon, loc["lat"], loc["lon"])
            if best is None or d < best:
                best = d
    return best


def nearest_towns(lat: float, lon: float, radius_miles: float = 50, min_pop: int = 10000, limit: int = 10,
                  country: str | None = None) -> list[dict]:
    """Towns within radius_miles of a point, nearest first: [{city, admin1, country, lat, lon, pop, miles}]."""
    db = _db()
    g = db.grid()
    span_lat = int(radius_miles / 69) + 1
    span_lon = int(radius_miles / max(10.0, 69 * math.cos(math.radians(lat)))) + 1
    out = []
    by, bx = int(math.floor(lat)), int(math.floor(lon))
    for dy in range(-span_lat, span_lat + 1):
        for dx in range(-span_lon, span_lon + 1):
            for i in g.get((by + dy, bx + dx), ()):
                if db.c_pop[i] < min_pop or (country and db.c_cc[i] != country):
                    continue
                d = _hav(lat, lon, db.c_lat[i], db.c_lon[i])
                if d <= radius_miles:
                    out.append((d, -db.c_pop[i], i))
    out.sort()
    seen, res = set(), []
    for d, _, i in out:
        k = (db.name(i), db.c_cc[i])
        if k in seen:
            continue
        seen.add(k)
        r = _city_dict(i)
        r["miles"] = round(d, 1)
        res.append(r)
        if len(res) >= limit:
            break
    return res


def _city_dict(i: int) -> dict:
    db = _db()
    return {"city": db.name(i), "admin1": db.c_a1[i] or None, "admin2": db.c_a2[i] or None,
            "country": db.c_cc[i], "lat": db.c_lat[i], "lon": db.c_lon[i], "pop": db.c_pop[i]}


# ---------- reading one token ----------

class _Tok:
    __slots__ = ("raw", "key", "ids", "alt", "a1", "cc", "county", "region", "pc", "zip", "abbr", "unknown",
                 "is_city_abbr", "small")

    def __init__(self, raw):
        self.raw = raw
        self.key = ""
        self.ids = ()  # candidate city ids
        self.alt = False  # ids came from alternate names / sub-phrases (weaker)
        self.a1 = []  # [(cc, code)] this token can mean
        self.cc = set()  # countries this token can mean
        self.county = frozenset()  # UK counties
        self.region = None  # frozenset of countries
        self.pc = None  # UK outward code
        self.zip = 0  # digits of a trailing zip/postcode (4 = AU-style, 5 = US-style)
        self.abbr = False  # an uppercase code (state/country abbreviation)
        self.unknown = False  # text we could not place
        self.is_city_abbr = False
        self.small = ()  # small towns found inside unknown text: only trusted when a state/country agrees

    @property
    def can_mod(self):
        return bool(self.a1 or self.cc or self.county)

    @property
    def can_city(self):
        return bool(self.ids) or self.unknown


def _classify(raw: str, db: _Gazetteer) -> _Tok | None:
    t = _Tok(raw)
    text = raw.strip(" .-–")
    m = _UK_POSTCODE_RE.search(text)
    if m and m.group(1) in db.outcodes:
        t.pc = m.group(1)
        text = (text[:m.start()] + " " + text[m.end():]).strip(" ,.-")
    elif _UK_OUTCODE_RE.match(text) and text in db.outcodes and not (text in db.a1_abbr or len(text) <= 2):
        t.pc = text
        text = ""
    zm = _ZIP_RE.search(text)
    if zm:
        t.zip = len(zm.group(1))
        text = text[:zm.start()].strip(" ,.-")
    text = re.sub(r"^\d+[a-z]?\s+(?=[A-Za-z])", "", text)  # '5 Greenwich Office Park' -> 'Greenwich Office Park'
    k = _key(text)
    if not k:
        return t if t.pc else None
    t.key = k
    if k in _WORK_WORDS or all(w in _NOISE_WORDS or w in _WORK_WORDS for w in k.split()):
        return t if t.pc else None
    upper = text.strip(".")
    if re.fullmatch(r"[A-Z]{2,4}", upper) or re.fullmatch(r"(?:[A-Z]\.){2,3}", text.strip()):
        code = upper.replace(".", "")
        t.abbr = True
        t.a1 = list(db.a1_abbr.get(code, []))
        if len(code) == 2 and code in db.countries and code not in ("NA",):
            t.cc.add(code)
        if code == "UK":
            t.cc.add("GB")
        if len(code) == 3 and code in db.iso3:
            t.cc.add(db.iso3[code])
        if code.lower() in db.regions and code not in ("NA",) or code == "EU":
            t.region = db.regions.get(code.lower())
        ak = db.abbr_ix.get(code.lower())
        if ak is not None:
            t.ids, t.is_city_abbr = (ak,), True
        if code == "DC":
            t.a1 = [("US", "DC")]
        if t.zip == 5 and any(x[0] == "US" for x in t.a1):  # 'San Francisco, CA 94111' is California, not Canada
            t.a1, t.cc, t.region, t.ids = [x for x in t.a1 if x[0] == "US"], set(), None, ()
        if t.a1 or t.cc or t.region or t.ids:
            return t
    if k in db.regions and not (k == "na" and not t.abbr):
        t.region = db.regions[k]
        return t
    iso2 = db.country_key.get(k)
    if iso2:
        t.cc.add(iso2)
    t.a1 = [x for x in db.admin1(k) if x[0] != iso2]  # 'Mexico' the country, not the State of Mexico
    t.county = db.county_key.get(k, frozenset())
    if len(k) <= 2:
        return t if (t.cc or t.a1 or t.pc) else None  # 'PO', 'NE': a province code I don't know, not a town
    ids = db.cities(k)
    if not ids and k in db.abbr_ix and (k not in _CAPS_ONLY_ABBR):
        ids, t.is_city_abbr = (db.abbr_ix[k],), True
    elif k in db.abbr_ix and k not in _CAPS_ONLY_ABBR and len(k) > 3:
        ids, t.is_city_abbr = (db.abbr_ix[k],), True  # 'Bay Area', 'New York', 'Gurgaon': the abbreviation wins
    if not ids:
        alt = db.alt_cities(k)
        if alt:
            ids, t.alt = alt, True
    elif not t.is_city_abbr and not t.cc:
        alt = db.alt_cities(k)
        if alt and max(db.c_pop[i] for i in alt) >= max(300000, 20 * max(db.c_pop[i] for i in ids)):
            ids = tuple(alt) + tuple(ids)  # 'Cologne' is Köln, not the Italian village of that name
    t.ids = ids
    if t.ids or t.can_mod:
        return t
    stripped = _EDGE_WORDS_END.sub("", _EDGE_WORDS_START.sub("", text)).strip(" .-")
    if stripped != text:  # 'Remote US', 'US Remote', 'Remote within the UK', 'The Hague - hybrid'
        if not stripped:
            return t if t.pc else None
        t2 = _classify(stripped, db)
        if t2 is None:
            return t if t.pc else None
        t2.raw, t2.pc, t2.zip = raw, t.pc, t.zip or t2.zip
        return t2
    # text we don't know as a whole: look for a known place inside it ('Strava SF', 'Retail - LA',
    # 'Leicester & Surrounding Areas', 'Fenny Lock (National Distribution Centre)')
    raw_words = re.findall(r"[^\W_]+", text.replace("'", ""))
    words = [fold(w) for w in raw_words]
    # 'hosur road bangalore': no capitals anywhere, so case gives no clue (but '40% per sale' is prose)
    all_lower = text == text.lower() and not re.search(r"\d", text) and len(text.split()) <= 4
    proper = [all_lower or w[:1].isupper() or w[:1].isdigit() for w in raw_words]
    caps = set(re.findall(r"\b[A-Z]{2,4}\b", text))
    found, ccs, a1s, small, region = [], set(), [], [], None
    i = 0
    while i < len(words):
        hit = 0
        if not proper[i]:  # place names are capitalised: '40% per sale' names no town
            i += 1
            continue
        for n in range(min(db.max_words, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + n])
            if n == 1 and (phrase in _NOISE_WORDS or phrase in _WORK_WORDS or len(phrase) < 3):
                if phrase.upper() in caps and phrase in ("uk", "us"):
                    ccs.add("GB" if phrase == "uk" else "US")
                    hit = 1
                elif phrase.upper() in caps and phrase in db.abbr_ix:
                    found.append(db.abbr_ix[phrase])
                    hit = 1
                break
            ids = db.cities(phrase)
            if ids:
                small.extend(j for j in ids if db.c_pop[j] >= 1000)
                big = [j for j in ids if db.c_pop[j] >= (15000 if n == 1 else 1000)]
                if big:
                    found.extend(big)
                    hit = n
                    break
            if phrase in db.abbr_ix and (phrase not in _CAPS_ONLY_ABBR or phrase.upper() in caps):
                found.append(db.abbr_ix[phrase])
                hit = n
                break
            if phrase in db.regions and (len(phrase) > 3 or phrase.upper() in caps):
                region = (region or frozenset()) | db.regions[phrase]
                hit = n
                break
            if len(phrase) > 3 or phrase.upper() in caps:
                c2 = db.country_key.get(phrase)
                if c2:
                    ccs.add(c2)
                    hit = n
                    break
                if n >= 2 and db.admin1(phrase):
                    a1s.extend(db.admin1(phrase))
                    hit = n
                    break
        i += max(hit, 1)
    if found and ccs:
        inside = [j for j in found if db.c_cc[j] in ccs]
        if inside:  # 'UK London': the country word just confirms the town
            found, ccs = inside, set()
    if found:
        t.ids, t.alt = tuple(dict.fromkeys(found)), True
    t.cc |= ccs
    t.a1 = a1s
    t.small = tuple(small)
    if region is not None and not (t.ids or t.can_mod):
        t.region = region
        return t
    if not (t.ids or t.can_mod):
        t.unknown = True
    return t


def _inner_places(db, raw: str) -> list:
    """Towns named inside a longer token ('East London' -> London), for when the whole name doesn't fit."""
    words = [fold(w) for w in re.findall(r"[^\W_]+", str(raw or "").replace("'", ""))]
    out = []
    for n in range(min(3, len(words) - 1), 0, -1):
        for i in range(len(words) - n + 1):
            phrase = " ".join(words[i:i + n])
            if len(phrase) >= 4 and phrase not in _NOISE_WORDS:
                out.extend(j for j in db.cities(phrase) if db.c_pop[j] >= 1000)
    return out


# ---------- grouping tokens into places ----------

def _fits(db, i: int, mod: _Tok) -> bool:
    """City id i is consistent with this modifier token (state, country, county)."""
    cc, a1 = db.c_cc[i], db.c_a1[i]
    if (cc, a1) in mod.a1 or cc in mod.cc:
        return True
    if cc in ("HK", "MO") and "CN" in mod.cc:  # 'China - Hong Kong'
        return True
    if mod.county and cc == "GB":
        return True
    return False


def _mod_fits_any(db, city: _Tok, mod: _Tok) -> bool:
    if city.unknown or not city.ids:
        return True
    return any(_fits(db, i, mod) for i in city.ids)


def _overlap(a: _Tok, b: _Tok) -> bool:
    """Two modifiers can describe the same place ('Texas' + 'US', 'NSW' + 'Australia')."""
    ca = a.cc | {x[0] for x in a.a1} | ({"GB"} if a.county else set())
    cb = b.cc | {x[0] for x in b.a1} | ({"GB"} if b.county else set())
    return bool(ca & cb)


def _prefer_city(db, t: _Tok, nxt: _Tok | None) -> bool:
    """A token that can be a city or a state/country, read on its own or before `nxt`."""
    if not t.ids:
        return False
    if not t.can_mod:
        return True
    if t.is_city_abbr:
        return True
    if t.alt and (t.cc or t.a1):
        return False  # 'Andorra' is a country; that Andorra la Vella is also called so doesn't matter
    if t.cc and nxt is not None and (nxt.county or nxt.a1) and any(_fits(db, i, nxt) for i in t.ids):
        return True  # 'New England, Lincolnshire': the village, not the US region
    if t.cc and not any(db.c_cc[i] in t.cc for i in t.ids) and max(db.c_pop[i] for i in t.ids) < 100000:
        return False  # 'Ireland', 'Mexico': the country, not a village of that name somewhere else
    if t.county and not t.cc and not t.a1:
        # 'Newport', 'Cardiff', 'Wrexham': a real town before it is a county; 'Avon', 'Midlothian' are counties;
        # 'Norfolk, VA': a state code after it makes it the US town
        if nxt is not None and nxt.a1 and any(db.c_cc[i] != "GB" and _fits(db, i, nxt) for i in t.ids):
            return True
        return any(db.c_cc[i] == "GB" and db.c_pop[i] >= 20000 for i in t.ids)
    big = max(db.c_pop[i] for i in t.ids)
    # a city state ('Singapore', 'Hong Kong', 'Luxembourg') or a big city named like its state ('New York')
    if t.cc and any(db.c_cc[i] in t.cc and db.c_pop[i] >= 100000 for i in t.ids):
        return True
    if t.a1 and any((db.c_cc[i], db.c_a1[i]) in t.a1 and db.c_pop[i] >= 200000 for i in t.ids):
        return True
    a1cc = {x[0] for x in t.a1} - {"US", "CA", "AU"}
    if a1cc and any(db.c_cc[i] in a1cc and db.c_pop[i] >= 100000 for i in t.ids):
        return True  # 'Sofia', 'Bern', 'Buenos Aires': a capital named like its region
    if nxt is not None and nxt.can_mod and any(_fits(db, i, nxt) for i in t.ids):
        if not (t.a1 or t.cc):
            return True
        # 'Washington, DC', 'Victoria, BC': a state/country can't sit inside another state, so this is a town.
        # 'California, USA', 'Oregon, United States', 'Georgia, US': the state reading fits too, so the state.
        own = {x[0] for x in t.a1} | t.cc
        if nxt.a1 and not (set(nxt.a1) & set(t.a1)) and not (nxt.cc & own):
            return True
        return not _overlap(t, nxt)
    if t.cc or t.county:
        return False
    return big >= 200000


class _Group:
    __slots__ = ("city", "mods", "pc")

    def __init__(self):
        self.city = None
        self.mods = []
        self.pc = None


def _group(db, toks: list, listy: bool = False) -> list:
    groups, cur = [], None
    for n, t in enumerate(toks):
        nxt = toks[n + 1] if n + 1 < len(toks) else None
        if cur is None:
            cur = _Group()
            groups.append(cur)
        if t.pc and not (t.can_city or t.can_mod):
            if cur.pc and cur.city:
                cur = _Group()
                groups.append(cur)
            cur.pc = cur.pc or t.pc
            continue
        if t.pc and not cur.pc:
            cur.pc = t.pc
        if t.region is not None and not (t.can_city or t.can_mod):
            continue
        if cur.city is None:
            if t.a1 and len(cur.mods) == 1 and not cur.mods[0].abbr and not _overlap(cur.mods[0], t) and (
                    t.abbr or not cur.mods[0].cc):
                # 'Mexico, NY': a town named like a country, in a state
                last = cur.mods[0]
                last.unknown, last.cc, last.a1, last.county = not last.ids, set(), [], frozenset()
                cur.mods, cur.city = [t], last
                continue
            if t.can_mod and not t.unknown and not _prefer_city(db, t, nxt):
                if t.a1 and not t.cc and any(m.a1 and not m.cc and not (set(m.a1) & set(t.a1)) and _overlap(m, t)
                                             for m in cur.mods):
                    country_mods = [m for m in cur.mods if m.cc and not m.a1]
                    cur = _Group()  # 'Canada - Remote (ON, AB, BC, or NS Only)': one place per province
                    groups.append(cur)
                    cur.mods.extend(country_mods)
                    cur.mods.append(t)
                    continue
                if cur.mods and not _overlap(cur.mods[-1], t):
                    if t.cc and not t.a1 and any(m.cc for m in cur.mods):
                        cur = _Group()  # 'United Kingdom, Andorra, Belarus': a list of countries
                        groups.append(cur)
                cur.mods.append(t)
                continue
            if t.can_city:
                if cur.mods and t.ids and not t.unknown:
                    # 'KR - Seoul', 'Germany - Berlin': a prefix; if nothing fits it is a list, start afresh
                    if not any(all(_fits(db, i, m) for m in cur.mods) for i in t.ids) and cur.mods[-1].abbr is False \
                            and any(m.cc and not m.a1 for m in cur.mods):
                        cur = _Group()
                        groups.append(cur)
                cur.city = t
                if t.pc:
                    cur.pc = t.pc
            continue
        # this group has a city already
        city = cur.city
        if t.unknown and not t.pc:
            continue  # 'San Francisco, CA (Presidio office)', 'Tranås, Jönköpings län': not another place
        tiny = bool(city.ids) and max(db.c_pop[i] for i in city.ids) < 1000
        if (city.unknown or city.alt or tiny) and not cur.mods and t.ids and not t.alt and _prefer_city(db, t, nxt) \
                and max(db.c_pop[i] for i in t.ids) >= 15000:
            cur.city = t  # 'Multrees Walk, Edinburgh', 'Victoria Road, Macclesfield': a street before the town
            if t.pc:
                cur.pc = t.pc
            continue
        # ('Retail - LA': after text I can't place, LA is the city, not Louisiana)
        if t.can_mod and not t.unknown and _mod_fits_any(db, city, t) and not (
                t.is_city_abbr and t.ids and city.unknown):
            if cur.mods and t.cc and any(m.cc and not (m.cc & t.cc) and not m.a1 for m in cur.mods):
                cur = _Group()  # 'Paris, France, Madrid, Spain' style lists
                groups.append(cur)
            cur.mods.append(t)
            continue
        if t.can_mod and t.abbr and t.a1 and not t.ids and not cur.mods and not city.unknown:
            cur.mods.append(t)  # 'Westlake, TX': a town I don't have, in Texas
            continue
        big_elsewhere = listy and t.cc and city.ids and not any(_fits(db, i, t) for i in city.ids) and max(
            db.c_pop[i] for i in city.ids) >= 100000  # 'UK - Remote, Dublin, Spain': a list of places
        if t.can_mod and not t.unknown and not cur.mods and (t.cc or t.county) and not t.abbr and not city.cc \
                and not big_elsewhere and not _prefer_city(db, t, nxt):
            # 'Leamington Spa, United Kingdom', 'East London, United Kingdom': a country right after a town is that
            # town's country even when my town of that name is elsewhere
            cur.mods.append(t)
            continue
        if t.can_city:
            if city.unknown and not cur.mods and t.ids and not t.alt:
                cur.city = t  # 'Sheffiled, Sheffield S5 7AU': a typo before the real town; keep the known one
                if t.pc:
                    cur.pc = t.pc
                continue
            cur = _Group()
            groups.append(cur)
            if t.can_mod and not _prefer_city(db, t, nxt):
                cur.mods.append(t)
            else:
                cur.city = t
                cur.pc = t.pc
            continue
        if t.can_mod:
            cur = _Group()
            groups.append(cur)
            cur.mods.append(t)
    return [g for g in groups if g.city or g.mods or g.pc]


def _resolve(db, g: _Group, prior: set, hint: str | None) -> dict | None:
    """One group -> a loc dict (or None when nothing in it can be placed)."""
    pc = db.outcodes.get(g.pc) if g.pc else None
    mods = g.mods
    city = g.city
    # countries / states the modifiers allow (each modifier may have several readings)
    conflict = False
    cands = list(city.ids) if city is not None and city.ids else []
    if city is not None and not cands and city.small and mods:
        cands = [i for i in city.small if all(_fits(db, i, m) for m in mods)]
    if city is not None and city.zip and cands:
        want = {"US"} if city.zip == 5 else {"AU", "NZ", "CH", "AT", "DK", "NO", "BE"}
        keep = [i for i in cands if db.c_cc[i] in want]
        cands = keep or cands
        if keep and mods and all(m.cc == {"GB"} and not m.a1 and not m.pc for m in mods):
            mods = []  # UK postcodes are never all digits: 'Villawood, 2163, United Kingdom' is Sydney's (a feed slip)
    # a modifier that fits none of the towns is ignored when another one fits ('Magdeburg, SA, Germany')
    fitting = [m for m in mods if any(_fits(db, i, m) for i in cands)] if cands else []
    if fitting:
        # an explicit code in the same country as a fitting word still binds ('Washington, WA, United States' is
        # Washington state, not DC); other misfits are ignored ('Magdeburg, SA, Germany')
        strong = [m for m in mods if m not in fitting and m.abbr and any(_overlap(m, f) for f in fitting)]
        if strong:
            fitting = []
    elif cands and mods and max(db.c_pop[i] for i in cands) >= 100000 and all(
            m.a1 and not m.abbr and not m.cc and not m.county for m in mods):
        mods = []  # '12 South, Nashville': a street word that is also a region somewhere else
    for m in fitting:
        keep = [i for i in cands if _fits(db, i, m)]
        if m.zip and keep:
            want = {"US"} if m.zip == 5 else {"AU", "NZ"}
            keep = [i for i in keep if db.c_cc[i] in want] or keep
        if keep:
            cands = keep
    if cands and mods and not fitting:
        # nothing of this name in that state/country: the state/country wins, the town is unknown, unless a
        # place inside its words or its other name fits ('East London, United Kingdom', 'Cologne, Germany')
        pool = list(city.small) + list(db.alt_cities(city.key)) + list(_inner_places(db, city.raw)) \
            if city is not None else []
        cands = [i for i in dict.fromkeys(pool) if all(_fits(db, i, mm) for mm in mods)]
        conflict = not cands
    counties = {c for m in mods for c in m.county}
    if counties and cands and city is not None and max(db.c_pop[i] for i in cands) < 50000:
        # a district in a county ('Kensington, Greater London', not Liverpool's; 'Whitehall, Greater London'
        # with no Whitehall of mine in London -> the county's town)
        cands = [i for i in cands if db.c_a2[i] in counties]
        conflict = conflict or not cands
    if pc:
        near = [i for i in cands if db.c_cc[i] == "GB" and _hav(pc[0], pc[1], db.c_lat[i], db.c_lon[i]) <= 30]
        cands = near
    elif cands and not any(any(_fits(db, i, m) for i in cands) for m in mods):
        # the feed's country always breaks a tie ('Perth' on NHS Jobs); a country named elsewhere in the string
        # only when its town is not tiny next to the other ('London; Remote (US)' is still London, England)
        top = max(db.c_pop[i] for i in cands)
        for soft, ratio in (({hint} if hint else set(), 0.0), (prior, 0.05)):
            if not soft:
                continue
            pref = [i for i in cands if db.c_cc[i] in soft]
            if not pref and city is not None and city.small:
                pref = [i for i in city.small if db.c_cc[i] in soft]
            if pref and max(db.c_pop[i] for i in pref) >= ratio * top:
                cands = pref
                break
    best = None
    if cands:
        best = max(cands, key=lambda i: db.c_pop[i])
    # country / admin1 implied by the modifiers when there is no city match
    cc, a1, a2 = None, None, None
    if best is not None:
        cc, a1, a2 = db.c_cc[best], db.c_a1[best] or None, db.c_a2[best] or None
    else:
        a1s = [x for m in mods for x in m.a1]
        ccs = [c for m in mods for c in m.cc]
        counties = [c for m in mods for c in m.county]
        if pc:
            cc = "GB"
        elif ccs and a1s:
            both = [x for x in a1s if x[0] in ccs]
            if both:
                cc, a1 = both[0]
            else:
                cc = ccs[0]
        elif a1s:
            # 'Texas', 'NSW', 'WA' with nothing else: prefer the prior/hint country, then the US
            soft = prior | ({hint} if hint else set())
            pick = [x for x in a1s if x[0] in soft] or [x for x in a1s if x[0] == "US"] or a1s
            cc, a1 = max(pick, key=lambda x: db.a1_pop.get(x, 0))
        elif ccs:
            soft = prior | ({hint} if hint else set())
            pick = [c for c in ccs if c in soft] or ccs
            cc = pick[0]
        elif counties:
            cc = "GB"
        if counties and cc == "GB" and not a2:
            a2 = counties[0]
            a1 = a1 or db.county_nation.get(a2)
    if cc is None and pc is None and best is None:
        return None
    loc = {"city": None, "admin1": a1, "admin2": a2, "country": cc, "lat": None, "lon": None, "postcode": None}
    if best is not None:
        loc["city"] = db.name(best)
        loc["lat"], loc["lon"] = db.c_lat[best], db.c_lon[best]
    elif city is not None and (city.unknown or conflict) and cc and not city.alt:
        loc["city"] = city.raw.strip().title() if city.raw.islower() or city.raw.isupper() else city.raw.strip()
    if pc:
        loc["postcode"] = g.pc
        loc["country"] = _CROWN.get(g.pc[:2], "GB")
        loc["lat"], loc["lon"] = pc[0], pc[1]
        loc["admin1"] = pc[2] or loc["admin1"]
        loc["admin2"] = pc[3] or loc["admin2"]
        if not loc["city"]:
            loc["city"] = (city.raw.strip() if city is not None and (city.unknown or city.ids) else None) or \
                pc[4] or None
    if loc["country"] == "GB" and loc["admin2"] and not loc["admin1"]:
        loc["admin1"] = db.county_nation.get(loc["admin2"])
    if loc["lat"] is None and loc["country"] == "GB" and loc["admin2"] and loc["city"]:
        i = db.county_town.get(loc["admin2"])  # 'Freshbrook, Wiltshire': a district I don't have -> its county town
        if i is not None:
            loc["lat"], loc["lon"] = db.c_lat[i], db.c_lon[i]
    return loc


def _protect_and(db, low_text: str, text: str) -> str:
    """Join one-place names containing 'and'/'&' so the splitter leaves them whole."""
    if " and " not in low_text and "&" not in text:
        return text
    for name in db.and_names:
        pat = re.compile(r"\b" + r"\s*(?:and|&)\s*".join(re.escape(p) for p in name.split(" and ")) + r"\b", re.I)
        text = pat.sub(lambda m: m.group(0).replace("&", "\x00").replace(" and ", "\x01").replace(" And ", "\x01"),
                       text)
    return text


def _unprotect(s: str) -> str:
    return s.replace("\x00", "&").replace("\x01", " and ")


_LOC_POOL = {}  # identical places share one dict ('Leeds, LS1 3EB' and 'Leeds, LS1 4DY' are both Leeds LS1)
_SET_POOL = {}
_MODE_WORD = re.compile(r"^(?:fully |100% )?(?:remote|hybrid|on-?site|in office|office based|wfh)$")
_CROWN = {"IM": "IM", "JE": "JE", "GY": "GG"}  # Isle of Man, Jersey, Guernsey postcodes: their own ISO countries
_CITY_STATES = {"SG", "HK", "MO", "MC", "LU", "MT", "BH", "GI", "AD", "SM", "LI", "VA"}
_EMPTY = {"locs": [], "remote": False, "remote_countries": None, "unknown": True, "countries": frozenset(),
          "named_countries": frozenset()}


@lru_cache(maxsize=65536)
def normalize(location: str, hint_country: str | None = None) -> dict:
    """Read a job location string into places. `hint_country` (ISO2) is the feed's home country, used only to
    break ties ('Perth' on NHS Jobs is Scotland). The returned dict is shared: do not mutate it."""
    text = str(location or "").strip()
    if not text:
        return _EMPTY
    db = _db()
    low = fold(text)
    remote = bool(_REMOTE_RE.search(low))
    worldwide = bool(_WORLDWIDE_RE.search(low))
    restrict_unknown = bool(_UNKNOWN_RESTRICT.search(low))
    t = _protect_and(db, low, text)
    t = re.sub(r"(?i)\bn/a\b", " ", t)
    t = _REPUBLIC_OF.sub("", t)  # 'Yongin, Korea, republic of': the ISO list's country name, not Republic, Missouri
    t = re.sub(r"(?i)\b(?:remote|hybrid)\s*/\s*(?:remote|hybrid|on-?site|office)\b", " remote ", t)
    t = _CODE_DASH.sub(r"\1 - ", t)
    t = _MODE_DASH.sub(lambda m: (m.group(1) or "") + " - " + (m.group(2) or ""), t)
    segments = [s for s in _SPLIT_SEG.split(t) if s and s.strip()]
    toks_all, groups = [], []
    for seg in segments:
        toks = []
        for piece in _SPLIT_TOK.split(seg):
            piece = _unprotect(piece).strip()
            if not piece:
                continue
            ct = _classify(piece, db)
            if ct is None and toks and re.fullmatch(r"\d{4}", piece) and not toks[-1].zip:
                toks[-1].zip = 4  # 'Villawood, 2163, United Kingdom': the town's own (Australian-style) postcode
            elif ct is not None:
                toks.append(ct)
            elif toks and _MODE_WORD.match(fold(piece)):
                # 'UK - Remote, Dublin, Spain': a work mode closes the place before it (UK is not Dublin's country)
                toks_all.extend(toks)
                groups.append(toks)
                toks = []
        toks_all.extend(toks)
        groups.append(toks)
    # countries named anywhere in the string: a soft prior for towns that have none ('Austin, TX; Seattle')
    priors = []  # (token, countries it names); a group never takes its prior from its own tokens
    for tk in toks_all:
        named = set()
        if tk.cc and not tk.abbr:
            named |= tk.cc
        if tk.a1 and not tk.abbr:
            named |= {x[0] for x in tk.a1}
        if tk.pc or (tk.county and not tk.ids):
            named.add("GB")
        if named:
            priors.append((tk, named))
    locs, regions, unknown_tok, small_regions = [], set(), False, []
    for toks in groups:
        for g in _group(db, toks, len([x for x in groups if x]) > 1):
            own = [g.city] + g.mods
            prior = set().union(*[c for tk, c in priors if not any(tk is o for o in own)])
            loc = _resolve(db, g, prior, hint_country)
            if loc is None:
                if g.city is not None and g.city.unknown:
                    unknown_tok = True
                continue
            locs.append(loc)
        for tk in toks:
            if tk.region is not None and not (tk.ids or tk.a1 or tk.cc):
                regions |= tk.region
                if len(tk.region) <= 3 and _key(tk.raw) in _GEO_SMALL_REGIONS:
                    small_regions.append(tk.region)
            elif tk.region is not None and tk.abbr and tk.raw.strip().upper() in ("EU", "EMEA", "APAC", "LATAM",
                                                                                     "AMER", "NAMER"):
                regions |= tk.region
    # de-duplicate (same city/country, or the same postcode area)
    seen, uniq = set(), []
    for loc in locs:
        k = (loc["city"], loc["country"], loc["admin1"] if not loc["city"] else None,
             loc["postcode"] if not loc["city"] else None)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(loc)
    # a loc that is only a country/state which another loc already covers adds nothing ('Germany - Berlin')
    locs = [lc for lc in uniq if lc["city"] or lc["postcode"] or not any(
        o is not lc and o["country"] == lc["country"] and (o["city"] or o["postcode"]) and
        (lc["admin1"] is None or o["admin1"] == lc["admin1"]) for o in uniq)]
    named = frozenset(lc["country"] for lc in locs if lc["country"])  # named outright, not via a region word
    for r in small_regions:
        named |= r  # 'North America', 'DACH', 'ANZ': as good as naming the countries
    countries = set(named) | regions
    if remote:
        if worldwide:
            rc = "*"
        elif countries:
            rc = frozenset(countries)
        elif unknown_tok or restrict_unknown:
            rc = None
        else:
            rc = "*"
    else:
        rc = None
    # a pure 'Remote (Germany)' names a country to live in, not an office: its places are flagged remote, and
    # on-site searches skip them
    pure_remote = remote and locs and all(lc["city"] is None and lc["postcode"] is None for lc in locs) and not \
        _WORKMODE_RE.search(low)
    for lc in locs:
        lc["remote"] = bool(pure_remote)
    unknown = not countries and rc != "*"
    for lc in locs:  # 'Hong Kong', 'Ngau Tau Kok, Hong Kong': a city state is its own city
        if lc["lat"] is None and lc["country"] in _CITY_STATES and not lc["admin1"] and not lc["remote"]:
            i = db.capital.get(lc["country"])
            if i is not None:
                lc["lat"], lc["lon"] = db.c_lat[i], db.c_lon[i]
                lc["city"] = lc["city"] or db.name(i)
    locs = [_LOC_POOL.setdefault(tuple(lc.values()), lc) for lc in locs]
    allc = frozenset(countries) | (frozenset(rc) if isinstance(rc, frozenset) else frozenset())
    allc = _SET_POOL.setdefault(allc, allc)
    if isinstance(rc, frozenset):
        rc = _SET_POOL.setdefault(rc, rc)
    return {"locs": locs, "remote": remote, "remote_countries": rc, "unknown": unknown, "countries": allc,
            "named_countries": _SET_POOL.setdefault(named, named)}


# ---------- what users type ----------

_PLACE_STRIP = re.compile(r"^(?:in|near|around|at|the|greater|central|downtown)\s+|\s+(?:area|region|and nearby|"
                          r"and around|or nearby|or remote|metro|metro area)$")


def _cand(kind, name, cc, a1=None, a2=None, city=None, lat=None, lon=None, pop=0, countries=None) -> dict:
    return {"kind": kind, "name": name, "city": city, "admin1": a1, "admin2": a2, "country": cc,
            "lat": lat, "lon": lon, "pop": pop, "countries": frozenset(countries or ({cc} if cc else ()))}


def _city_cands(db, ids, alt=False) -> list:
    out = []
    for i in ids:
        pop = db.c_pop[i] // (50 if alt else 1)
        out.append(_cand("city", db.name(i), db.c_cc[i], db.c_a1[i] or None, db.c_a2[i] or None, db.name(i),
                         db.c_lat[i], db.c_lon[i], pop))
        if i in db.c_gone:
            out[-1]["gone"] = True  # a former town or a district (PPLH/PPLQ/PPLX): a pick, never a rival
    return out


def _admin_cands(db, a1s) -> list:
    return [_cand("admin1", db.a1_name[x], x[0], x[1], pop=db.a1_pop.get(x, 0) // 2) for x in a1s
            if x in db.a1_name]


def _county_cands(db, counties) -> list:
    if not counties:
        return []
    names = sorted(counties)
    pop = sum(db.county_pop.get(c, 0) for c in names) // 2
    label = names[0] if len(names) == 1 else " / ".join(names)
    return [{**_cand("admin2", label, "GB", db.county_nation.get(names[0]), names[0] if len(names) == 1 else None,
                     pop=pop), "admin2s": frozenset(names)}]


def _distinct(a: dict, b: dict) -> bool:
    if a["kind"] != b["kind"]:
        for c, r in ((a, b), (b, a)):  # 'Newport' the city and 'Newport' the county are one place
            if c["kind"] == "city" and r["kind"] == "admin2" and c.get("admin2") in (r.get("admin2s") or ()):
                return False
        return True
    if a["kind"] == "city":
        if a["lat"] is None or b["lat"] is None:
            return a["country"] != b["country"]
        return _hav(a["lat"], a["lon"], b["lat"], b["lon"]) > 50
    return (a["country"], a["admin1"], a.get("admin2")) != (b["country"], b["admin1"], b.get("admin2"))


@lru_cache(maxsize=8192)
def parse_place(text: str, home_country: str | None = None) -> dict:
    """What a user typed as a place -> {kind, name, candidates, ambiguous, country, ...best candidate fields}.

    kind: city | admin1 | admin2 (UK county) | country | region | remote | anywhere | unknown. Candidates are
    ordered best first: the user's home country first, then by size. `ambiguous` means two real places share the
    name and the user should be asked ('Perth': Scotland or Western Australia)."""
    db = _db()
    raw = str(text or "").strip()
    low = fold(raw)
    home = (home_country or "").upper() or None
    k = _key(raw)
    if not k or k in ("anywhere", "worldwide", "any", "everywhere", "anywhere in the world", "global", "world"):
        return _result("anywhere", raw, [_cand("anywhere", "anywhere", None)], False)
    if _REMOTE_RE.search(low) and not _WORLDWIDE_RE.search(low.replace("anywhere", "")):
        rest = _key(_REMOTE_RE.sub(" ", low))
        rest = re.sub(r"\b(?:only|jobs?|roles?|work|in|from|the|open to|based)\b", " ", rest).strip()
        rest = " ".join(rest.split())
        if not rest:
            c = _cand("remote", "remote", home)
            return _result("remote", raw, [c], False)
        inner = parse_place(rest, home)
        cs = inner["candidates"][0] if inner["candidates"] else None
        countries = (cs or {}).get("countries") or frozenset()
        c = _cand("remote", "remote", (cs or {}).get("country"), countries=countries)
        return _result("remote", raw, [c], False)
    if _REMOTE_RE.search(low):
        return _result("anywhere", raw, [_cand("anywhere", "anywhere", None)], False)
    # 'Perth, Scotland', 'London, Ontario', 'Portland, OR', 'Kent, UK'
    qual = None
    if "," in raw:
        head, tail = raw.split(",", 1)
        qt = _classify(tail.strip(), db)
        if qt is not None and (qt.can_mod or qt.region is not None):
            qual, raw2 = qt, head
            k = _key(head)
        else:
            raw2 = raw
    else:
        raw2 = raw
    up = raw2.strip().upper().replace(" ", "")
    pcm = re.fullmatch(r"([A-Z]{1,2}\d[A-Z\d]?)(\d[A-Z]{2})?", up)
    if pcm and pcm.group(1) in db.outcodes and (pcm.group(2) or not db.cities(k)):
        o = db.outcodes[pcm.group(1)]
        c = _cand("city", pcm.group(1), "GB", o[2] or None, o[3] or None, o[4] or pcm.group(1), o[0], o[1], 0)
        c["postcode"] = pcm.group(1)
        return _result("city", raw, [c], False)
    zm = re.fullmatch(r"(\d{5})(?:-\d{4})?", raw2.strip())
    if zm:  # a US ZIP code: its prefix's main city ('10001' -> New York)
        z = _zip3().get(zm.group(1)[:3])
        if z:
            ids = [i for i in db.cities(_key(z[3])) if db.c_cc[i] == "US" and db.c_a1[i] == z[2]]
            c = _city_cands(db, [max(ids, key=lambda i: db.c_pop[i])])[0] if ids else _cand(
                "city", z[3], "US", z[2], None, z[3], z[0], z[1], 0)
            c["postcode"] = zm.group(1)
            return _result("city", raw, [c], False)
        return _result("unknown", raw, [], False)
    caps = raw2.strip().isupper()

    def gather(k: str) -> list:
        m = re.match(r"^(.*\S)\s+(?:state|province)$", k)
        state_only = bool(m) and bool(db.admin1(m.group(1)))
        if state_only:
            k = m.group(1)
        out = []
        iso2 = db.country_key.get(k) or (db.iso3.get(raw2.strip().upper()) if caps and len(k) == 3 else None)
        if not iso2 and caps and raw2.strip() in db.countries:
            iso2 = raw2.strip()
        if iso2 and not state_only:
            out.append(_cand("country", db.countries[iso2][1], iso2, pop=db.countries[iso2][3]))
        a1s = list(db.admin1(k))
        if caps and re.fullmatch(r"[A-Z]{2,4}", raw2.strip()):
            a1s += db.a1_abbr.get(raw2.strip(), [])
        out += _admin_cands(db, [x for x in a1s if x[0] != iso2])
        if state_only:
            return out
        out += _county_cands(db, db.county_key.get(k))
        ids = db.cities(k) if len(k) > 2 else ()
        abbr = db.abbr_ix.get(k)
        if abbr is not None and (k not in _CAPS_ONLY_ABBR or caps):
            c = _city_cands(db, [abbr])[0]
            if " " in k and _key(c["name"]) != k:
                c["name"] = raw2.strip()  # 'Long Island', 'Bay Area': keep the user's words, use the town's map pin
            out.append(c)
            ids = tuple(i for i in ids if i != abbr)
        out += _city_cands(db, ids)
        if not ids and abbr is None:
            out += _city_cands(db, db.alt_cities(k), alt=True)
        elif ids:
            # 'Newcastle' (a small town's own name) is also what everyone calls Newcastle upon Tyne: only a short
            # form of the big town's own name, never any old alternate name (Richmond, Virginia was once
            # 'Manchester', and that never makes it a rival of Manchester)
            out += _city_cands(db, [i for i in db.alt_cities(k) if i not in ids and db.c_pop[i] >= 100000
                                    and i not in db.c_gone and _key(db.name(i)).startswith(k + " ")])
        return out

    if k in db.regions and qual is None:
        c = _cand("region", raw.strip(), None, countries=db.regions[k])
        return _result("region", raw, [c], False)
    cands = gather(k)
    if not cands:
        k2 = _PLACE_STRIP.sub("", _PLACE_STRIP.sub("", k).strip()).strip()
        if k2 in db.regions and qual is None:
            return _result("region", raw, [_cand("region", raw.strip(), None, countries=db.regions[k2])], False)
        if k2 and k2 != k:
            cands = gather(k2)
    corrected = None
    if not cands and qual is None:
        corrected = _fuzzy(db, k)  # 'Las Veegas', 'Manchster', 'Edinbrugh'
        if corrected:
            cands = gather(_key(corrected))
    if qual is not None:
        def ok(c):
            if c["kind"] == "city":
                i_cc, i_a1, i_a2 = c["country"], c["admin1"], c.get("admin2")
                return (i_cc, i_a1) in qual.a1 or i_cc in qual.cc or (
                    bool(qual.county) and i_cc == "GB" and (i_a2 in qual.county)) or (
                    qual.region is not None and i_cc in qual.region)
            return c["country"] in qual.cc or (c["country"], c["admin1"]) in qual.a1
        cands = [c for c in cands if ok(c)]  # 'Perth, Texas' with no such place: nothing, never the wrong Perth
    # tiny homonyms are noise: keep villages only when nothing bigger shares the name
    if cands:
        top = max(c["pop"] for c in cands)
        cands = [c for c in cands if c["kind"] != "city" or c["pop"] >= 5000 or c["pop"] * 20 >= top
                 or (home and c["country"] == home and c["pop"] > 0) or top == 0]
        # one candidate per place: drop cities within 50 miles of a bigger same-name city
        cands.sort(key=lambda c: -c["pop"])
        uniq = []
        for c in cands:
            if all(_distinct(c, u) for u in uniq):
                uniq.append(c)
            elif c["kind"] == "city" and any(u["kind"] == "admin1" and u["country"] == c["country"]
                                            and u["admin1"] == c["admin1"] for u in uniq):
                uniq.append(c)
        cands = uniq
        # a big city named like its own state/county ('New York', 'Washington' is DC though): the city
        for c in list(cands):
            if c["kind"] == "city" and c["pop"] >= 500000:
                for o in cands:
                    if o["kind"] in ("admin1", "admin2") and o["country"] == c["country"] and (
                            o["admin1"] == c["admin1"]):
                        cands.remove(o)
                        cands.append(o)
                        o["_shadow"] = True
                        break
    if not cands:
        return _result("unknown", raw, [], False)

    real_town = any(c["kind"] == "city" and not c.get("gone") and c["pop"] >= 5000 for c in cands)

    def rank(c):
        in_home = bool(home) and (c["country"] == home or (c["kind"] == "region" and home in c["countries"]))
        boost = 0 if c.get("_shadow") else 1
        if c["kind"] == "city" and c["pop"] < 1000 and not (home and c["country"] == home):
            boost = 0
        if c.get("gone") and real_town:
            boost = 0  # 'Gravesend' is the Kent town, never the Brooklyn neighbourhood (a PPLX section)
        return (in_home and c["pop"] >= 0, boost, c["pop"])

    cands.sort(key=rank, reverse=True)
    first = cands[0]
    ambiguous = False
    for other in cands[1:6]:
        if other.get("_shadow") or other.get("gone") or not _distinct(first, other):
            continue
        if home and first["country"] == home:
            if other["country"] != home:
                ambiguous = other["pop"] >= 40000 and other["pop"] >= 5 * max(first["pop"], 1)
            else:
                ambiguous = other["pop"] >= 40000 and other["pop"] >= 0.1 * first["pop"]
        else:
            ambiguous = other["pop"] >= 40000 and other["pop"] >= 0.015 * first["pop"]
        if ambiguous:
            break
    for c in cands:
        c.pop("_shadow", None)
    out = _result(first["kind"], raw, cands[:8], ambiguous)
    if corrected:
        out["corrected"] = corrected
    return out


_ZIP3: dict | None = None


def _zip3() -> dict:
    """US ZIP prefix -> (lat, lon, state, main place), from data/geo/us_zip3.tsv (empty when the file is absent)."""
    global _ZIP3
    if _ZIP3 is None:
        out = {}
        try:
            with open(os.path.join(_DIR, "us_zip3.tsv"), encoding="utf-8") as f:
                for line in f:
                    if not line.startswith("#"):
                        z, lat, lon, st, place = line.rstrip("\n").split("\t")
                        out[z] = (float(lat), float(lon), st, place)
        except OSError:
            pass
        _ZIP3 = out
    return _ZIP3


_FUZZ: dict | None = None
_FUZZ_LOCK = threading.Lock()
# GB towns whose first word is not what anyone calls them: Kingston upon Hull is 'Hull', never 'Kingston'
# (scripts/build_geo.py gives them no short alias; places.in_city never matches them by the first word)
GB_LONG_ONLY = frozenset({"Kingston upon Hull"})
FUZZY_MIN_POP = 50000  # typo correction only aims at places this big (or states/countries): fewer false fixes


def _fuzzy_index(db) -> dict:
    """First letter -> [(key, display name, weight)] for cities of FUZZY_MIN_POP+, states/provinces and countries."""
    global _FUZZ
    with _FUZZ_LOCK:
        if _FUZZ is None:
            best = {}
            for k, ids in db.name_ix.items():
                ids = ids if isinstance(ids, tuple) else (ids,)
                pop = max(db.c_pop[i] for i in ids)
                if pop >= FUZZY_MIN_POP and len(k) >= 4:
                    best[k] = (db.name(max(ids, key=lambda i: db.c_pop[i])), pop)
            for (cc, code), name in db.a1_name.items():
                k = _key(name)
                if len(k) >= 4:
                    best[k] = (name, max(best.get(k, ("", 0))[1], db.a1_pop.get((cc, code), 0) or 1000000))
            for iso2, c in db.countries.items():
                k = _key(c[1])
                best[k] = (c[1], max(best.get(k, ("", 0))[1], c[3] or 1000000))
            for k, names in db.county_key.items():  # UK counties ('Surery' -> Surrey)
                if len(k) >= 5 and k not in best:
                    name = sorted(names)[0] if not isinstance(names, str) else names
                    best[k] = (name, db.county_pop.get(name, 0) or 500000)
            idx = {}
            for k, (name, pop) in best.items():
                idx.setdefault(k[0], []).append((k, name, pop))
            _FUZZ = idx
    return _FUZZ


def _one_edit(a: str, b: str) -> bool:
    """a and b differ by one swap of neighbouring letters, one insertion/deletion or one substitution."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _fuzzy(db, k: str) -> str | None:
    """The one big place a misspelt name most likely means, or None when unsure. Same first letter, near the same
    length, string similarity 0.84+; a clear winner by similarity, with population breaking near-ties."""
    import difflib

    if len(k) < 5 or not re.fullmatch(r"[a-z][a-z .'-]+", k):
        return None
    scored = []
    for key, name, pop in _fuzzy_index(db).get(k[0], ()):
        if abs(len(key) - len(k)) > 2:
            continue
        sm = difflib.SequenceMatcher(None, k, key)
        if sm.real_quick_ratio() < 0.8 or sm.quick_ratio() < 0.8:
            continue
        r = sm.ratio()
        if r < 0.84 and pop >= 300000 and _one_edit(k, key):
            r = 0.86  # one letter swapped, missing, extra or wrong ('Surery' -> Surrey)
        if r >= 0.84:
            scored.append((r + 0.03 * math.log10(max(pop, 1)), r, name, pop))
    if not scored:
        return None
    scored.sort(reverse=True)
    top = scored[0]
    if len(scored) > 1 and top[0] - scored[1][0] < 0.03:
        return None  # two places fit about as well: ask, never guess
    return top[2]


def _result(kind, text, cands, ambiguous) -> dict:
    best = cands[0] if cands else {}
    out = {"kind": kind, "text": text, "ambiguous": ambiguous, "candidates": cands}
    for f in ("name", "city", "admin1", "admin2", "country", "lat", "lon", "countries", "admin2s", "postcode"):
        if f in best:
            out[f] = best[f]
    out.setdefault("countries", frozenset())
    return out


# ---------- does a job fit a place ----------

def city_radius(pop: int) -> float:
    """How far from a city's centre still counts as 'in' it: 5 mi for a town, ~12 for Seattle, ~16 for London."""
    if pop < 100000:
        return 5.0
    return 8.0 + 4.0 * math.log10(pop / 100000)


def matches(job_geo: dict, place: dict, radius_miles: float = 0, include_remote: bool = False) -> bool:
    """Is a job (its normalize() result) in this place (a parse_place() result or one of its candidates)?

    City: a job place within radius_miles (at least the city's own size) of the centre, or the same named city
    when the job has no coordinates. admin1/admin2/country/region: the job's structured fields. Remote jobs count
    only for kind 'remote'/'anywhere', or when include_remote and the job is open to the place's country."""
    if not job_geo or not place:
        return False
    kind = place.get("kind")
    if kind == "anywhere":
        return True
    rc = job_geo.get("remote_countries")
    if kind == "remote":
        if not job_geo.get("remote"):
            return False
        want = place.get("countries") or (frozenset({place["country"]}) if place.get("country") else frozenset())
        return rc == "*" or (bool(want) and isinstance(rc, frozenset) and bool(rc & want)) or (
            not want and rc is not None)
    locs = [lc for lc in job_geo.get("locs", ()) if not lc.get("remote")]  # on-site places only
    cc = place.get("country")
    if kind == "city":
        plat, plon = place.get("lat"), place.get("lon")
        r = max(radius_miles or 0, city_radius(place.get("pop") or 0))
        pname = fold(place.get("city") or place.get("name") or "")
        for loc in locs:
            if loc["lat"] is not None and plat is not None:
                if _hav(plat, plon, loc["lat"], loc["lon"]) <= r:
                    return True
            elif loc["city"] and fold(loc["city"]) == pname and loc["country"] == cc:
                return True
    elif kind == "admin1":
        a1 = place.get("admin1")
        if any(loc["country"] == cc and loc["admin1"] == a1 for loc in locs):
            return True
    elif kind == "admin2":
        names = place.get("admin2s") or frozenset({place.get("admin2")})
        if any(loc["country"] == "GB" and loc["admin2"] in names for loc in locs):
            return True
    elif kind == "country":
        if any(loc["country"] == cc for loc in locs):
            return True
    elif kind == "region":
        want = place.get("countries") or frozenset()
        if any(loc["country"] in want for loc in locs):
            return True
    if include_remote and job_geo.get("remote"):
        want = place.get("countries") or (frozenset({cc}) if cc else frozenset())
        return rc == "*" or (isinstance(rc, frozenset) and bool(rc & want))
    return False
