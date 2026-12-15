"""Build the compact gazetteer that geo.py loads (data/geo/*.tsv) from raw GeoNames dumps.

Inputs (data/geo-src/, gitignored; download from https://download.geonames.org/export/):
  cities5000.txt         dump/cities5000.zip      places with population >= 5,000
  admin1CodesASCII.txt   dump/admin1CodesASCII.txt
  countryInfo.txt        dump/countryInfo.txt
  GB_postal.txt          zip/GB.zip (GB.txt)       UK postcode outward codes with place names and counties
  US_postal.txt          zip/US.zip (US.txt)       US ZIP codes (optional: without it, no us_zip3.tsv)

All four are GeoNames data, CC-BY 4.0 (https://www.geonames.org/). The UK postal file also carries
"Royal Mail data Royal Mail copyright and database right" per the GeoNames readme.

Outputs (data/geo/, committed):
  countries.tsv     iso2, iso3, name, continent, population, aliases (|)
  admin1.tsv        country, code, name, aliases (| : postal abbreviations and local names)
  cities.tsv        name, country, admin1, admin2 (UK county), lat, lon, population, alternate names (|),
                    [feature code when PPLH/PPLQ/PPLX]
  uk_outcodes.tsv   outward code, lat, lon, nation (ENG/SCT/WLS/NIR), county, place names (|)
  us_zip3.tsv       ZIP prefix (3 digits), lat, lon, state, main place (the biggest city among its ZIPs)

Run:  python scripts/build_geo.py
"""
from __future__ import annotations

import collections
import math
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "geo-src")
OUT = os.path.join(ROOT, "data", "geo")


def fold(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).replace("ß", "ss").replace("ø", "o").replace("Ø", "O")
    s = s.replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("ı", "i").replace("æ", "ae")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# ---------- hand-curated aliases (common forms seen in job ads) ----------

COUNTRY_ALIASES = {
    "GB": ["UK", "U.K.", "Great Britain", "Britain", "United Kingdom of Great Britain and Northern Ireland"],
    "US": ["USA", "U.S.", "U.S.A.", "America", "United States of America", "United States (US)",
           "New England"],
    "KR": ["Korea", "South Korea", "Republic of Korea", "Korea, Republic of", "Korea (South)"],
    "KP": ["North Korea"],
    "TR": ["Türkiye", "Turkiye", "Turkey"],
    "CZ": ["Czech Republic", "Czechia"],
    "AE": ["UAE", "U.A.E.", "Emirates"],
    "NL": ["Holland", "The Netherlands", "Nederland"],
    "DE": ["Deutschland"],
    "ES": ["España", "Espana"],
    "BR": ["Brasil"],
    "MX": ["México"],
    "IT": ["Italia"],
    "PL": ["Polska"],
    "CH": ["Schweiz", "Suisse", "Svizzera"],
    "AT": ["Österreich", "Osterreich"],
    "SE": ["Sverige"],
    "DK": ["Danmark"],
    "NO": ["Norge"],
    "FI": ["Suomi"],
    "IE": ["Eire", "Republic of Ireland"],
    "HK": ["Hong Kong SAR", "Hong Kong S.A.R."],
    "MO": ["Macau", "Macao SAR"],
    "TW": ["Taiwan, Province of China", "Republic of China"],
    "CN": ["Mainland China", "PRC", "People's Republic of China"],
    "RU": ["Russian Federation"],
    "VN": ["Viet Nam"],
    "SA": ["KSA", "Kingdom of Saudi Arabia"],
    "CI": ["Ivory Coast", "Côte d'Ivoire", "Cote d'Ivoire"],
    "BA": ["Bosnia", "Bosnia-Herzegovina"],
    "MK": ["Macedonia", "North Macedonia"],
    "MM": ["Burma"],
    "SK": ["Slovak Republic"],
    "MD": ["Republic of Moldova"],
    "LA": ["Lao PDR"],
    "IR": ["Islamic Republic of Iran"],
    "SY": ["Syrian Arab Republic"],
    "PS": ["Palestinian Territories", "Palestine"],
    "CD": ["DRC", "DR Congo", "Democratic Republic of Congo"],
    "CG": ["Republic of the Congo", "Congo-Brazzaville"],
    "BO": ["Bolivia, Plurinational State of"],
    "VE": ["Venezuela, Bolivarian Republic of"],
    "TZ": ["Tanzania, United Republic of"],
    "PH": ["The Philippines"],
    "CV": ["Cape Verde"],
    "SZ": ["Swaziland"],
    "TL": ["East Timor"],
    "VA": ["Vatican", "Vatican City", "Holy See"],
    "FM": ["Micronesia"],
    "BS": ["The Bahamas"],
    "GM": ["The Gambia"],
}

# Abbreviations people write after a city ("Austin, TX", "London, ON", "Perth, WA", "Homburg, SL, Germany").
# Keyed by admin1 name as GeoNames spells it; US codes already are the postal codes.
ADMIN1_ALIASES = {
    "CA": {"Alberta": ["AB"], "British Columbia": ["BC"], "Manitoba": ["MB"], "New Brunswick": ["NB"],
           "Newfoundland and Labrador": ["NL", "Newfoundland"], "Nova Scotia": ["NS"], "Ontario": ["ON", "Ont"],
           "Prince Edward Island": ["PE", "PEI"], "Quebec": ["QC", "Québec"], "Saskatchewan": ["SK"],
           "Yukon": ["YT"], "Northwest Territories": ["NT"], "Nunavut": ["NU"]},
    "AU": {"Australian Capital Territory": ["ACT"], "New South Wales": ["NSW"], "Northern Territory": ["NT"],
           "Queensland": ["QLD"], "South Australia": ["SA"], "Tasmania": ["TAS"], "Victoria": ["VIC"],
           "Western Australia": ["WA"]},
    "DE": {"Baden-Wurttemberg": ["BW", "Baden-Württemberg"], "Bavaria": ["BY", "Bayern"], "Bremen": ["HB"],
           "Hamburg": ["HH"], "Hesse": ["HE", "Hessen"], "Lower Saxony": ["NI", "Niedersachsen"],
           "North Rhine-Westphalia": ["NW", "NRW", "Nordrhein-Westfalen"],
           "Rheinland-Pfalz": ["RP", "Rhineland-Palatinate"], "Saarland": ["SL"],
           "Schleswig-Holstein": ["SH"], "Brandenburg": ["BB"], "Mecklenburg-Vorpommern": ["MV"],
           "Saxony": ["SN", "Sachsen"], "Saxony-Anhalt": ["ST", "Sachsen-Anhalt"], "Thuringia": ["TH", "Thüringen"],
           "State of Berlin": ["BE", "Berlin"]},
    "IN": {"Karnataka": ["KA"], "Maharashtra": ["MH"], "Tamil Nadu": ["TN"], "Delhi": ["DL", "NCR",
           "Delhi NCR", "National Capital Territory of Delhi", "NCT"], "Haryana": ["HR"], "Telangana": ["TG", "TS"],
           "Uttar Pradesh": ["UP"], "West Bengal": ["WB"], "Gujarat": ["GJ"], "Kerala": ["KL"],
           "Andhra Pradesh": ["AP"], "Rajasthan": ["RJ"], "Punjab": ["PB"], "Madhya Pradesh": ["MP"]},
    "GB": {"England": [], "Scotland": [], "Wales": ["Cymru"], "Northern Ireland": ["NI"]},
    "US": {"District of Columbia": ["D.C.", "Washington DC", "Washington D.C."],
           "Washington": ["Washington State", "WA State"]},
    "BR": {"Sao Paulo": ["SP"], "Rio de Janeiro": ["RJ"], "Minas Gerais": ["MG"], "Parana": ["PR"],
           "Santa Catarina": ["SC"], "Rio Grande do Sul": ["RS"], "Federal District": ["DF", "Distrito Federal"]},
    "MX": {"Mexico City": ["CDMX", "Ciudad de Mexico", "Distrito Federal"], "Jalisco": ["JAL"],
           "Nuevo Leon": ["NL"]},
    "CH": {"Zurich": ["Zürich"], "Geneva": ["Genève", "Geneve", "Genf"], "Bern": ["Berne"],
           "Basel-City": ["Basel-Stadt"], "Vaud": [], "Lucerne": ["Luzern"], "Ticino": [], "Zug": []},
    "ES": {"Catalonia": ["Cataluña", "Catalunya"], "Madrid": ["Comunidad de Madrid", "Community of Madrid"]},
    "FR": {"Île-de-France": ["Ile-de-France", "IDF"]},
    "CN": {"Shanghai": [], "Beijing": []},
    "NL": {"North Holland": ["Noord-Holland"], "South Holland": ["Zuid-Holland"]},
}

# Other names for admin1 regions (local spellings, '... County', '... Region' forms) seen in job ads.
ADMIN1_EXTRA = {
    "PL.78": ["Masovian", "Masovian Voivodeship", "Mazowieckie"], "PL.82": ["Pomeranian", "Pomeranian Voivodeship",
    "Pomorskie"], "PL.72": ["Lower Silesian", "Lower Silesian Voivodeship", "Dolnoslaskie"],
    "PL.77": ["Lesser Poland", "Lesser Poland Voivodeship", "Malopolskie"], "PL.74": ["Lodz", "Łódź",
    "Lodz Voivodeship"], "PL.86": ["Greater Poland", "Wielkopolskie"], "PL.83": ["Silesian", "Slaskie"],
    "FR.75": ["Nouvelle-Aquitaine"], "FR.53": ["Bretagne"], "FR.28": ["Normandie"], "FR.84": ["Auvergne-Rhône-Alpes",
    "Auvergne-Rhone-Alpes"], "FR.93": ["Provence-Alpes-Côte d'Azur", "PACA"], "FR.76": ["Occitanie"],
    "FR.44": ["Grand Est"], "FR.32": ["Hauts-de-France"], "FR.52": ["Pays de la Loire"],
    "BG.42": ["Sofia City", "Sofia City Province", "Sofia-Grad"], "DK.17": ["Capital Region of Denmark",
    "Hovedstaden"], "DK.18": ["Central Denmark", "Central Denmark Region", "Midtjylland"],
    "DK.19": ["North Denmark", "Nordjylland"], "DK.21": ["Southern Denmark", "Syddanmark"], "DK.20": ["Zealand"],
    "PH.NCR": ["Metro Manila", "NCR"], "BE.BRU": ["Brussels", "Brussels-Capital", "Brussels-Capital Region",
    "Bruxelles-Capitale"], "EE.01": ["Harju", "Harju County"], "RS.SE": ["Belgrade"], "UA.12": ["Kyiv", "Kiev"],
    "AR.07": ["Buenos Aires", "CABA", "Ciudad Autónoma de Buenos Aires"], "AL.51": ["Vlorë", "Vlore"],
    "CO.34": ["Bogotá", "Bogota", "Bogotá D.C."], "NL.06": ["Noord-Brabant"], "NL.07": ["Noord-Holland"],
    "NL.11": ["Zuid-Holland"], "IL.05": ["Tel Aviv District"], "SK.02": ["Bratislava"], "SK.03": ["Košice", "Kosice"],
    "LT.65": ["Vilnius County"], "VN.79": ["Ho Chi Minh City", "HCMC"], "CI.93": ["Abidjan"], "RO.13": ["Cluj"],
    "RO.01": ["Alba"], "RO.02": ["Arad"], "RO.36": ["Timiș", "Timis"], "RO.10": ["Bucharest", "București"],
    "SA.10": ["Riyadh"], "QA.01": ["Doha"], "TW.04": ["Taipei"], "CR.04": ["Heredia"], "HR.21": ["City of Zagreb"],
    "IT.02": ["Basilicata"], "IT.10": ["Marche"], "IT.12": ["Piemonte"], "IT.09": ["Lombardia"], "IT.07": ["Lazio"],
    "MK.F6": ["Skopje"], "HU.11": ["Heves"], "ES.56": ["Cataluña", "Catalunya"], "ES.60": ["Valencian Community",
    "Comunitat Valenciana", "Comunidad Valenciana"], "ES.51": ["Andalucía", "Andalucia"],
    "DE.07": ["NRW"], "AT.09": ["Wien"], "CZ.52": ["Prague", "Praha", "Hlavní město Praha"],
    "PT.14": ["Lisboa"], "PT.17": ["Porto"], "SE.26": ["Stockholm County", "Stockholms län"],
    "SE.28": ["Västra Götaland", "Vastra Gotaland"], "NO.12": ["Oslo"],
    "KR.11": ["Seoul"], "KR.13": ["Gyeonggi", "Gyeonggi-do"], "JP.40": ["Tokyo"], "CN.23": ["Shanghai"],
    "CN.22": ["Beijing"], "TH.40": ["Bangkok"], "MY.14": ["Kuala Lumpur"], "ID.04": ["Jakarta", "DKI Jakarta"],
    "CL.12": ["Santiago Metropolitan", "Santiago Metropolitan Region", "Región Metropolitana"],
    "MX.09": ["CDMX"], "GR.ESYE31": ["Attica", "Attiki"], "HU.05": ["Budapest"], "SI.61": ["Ljubljana"],
}

# Alternate names never worth keeping: generic words that would match free text in a job location.
STOP_ALTS = {"remote", "hybrid", "office", "centre", "center", "city", "town", "downtown", "uptown", "north",
             "south", "east", "west", "central", "station", "park", "port", "bay", "hill", "hills", "lake", "new",
             "old", "saint", "st", "san", "santa", "the", "and", "area", "region", "district", "county", "state",
             "metro", "mall", "store", "street", "road", "hub", "hq", "home", "field", "flexible", "various",
             "multiple", "global", "international", "worldwide", "anywhere"}

_LATIN_ALT = re.compile(r"^[a-z][a-z .'\-]{2,30}$")


# GeoNames feature codes of places that are not a town of their own today: historical (PPLH), abandoned (PPLQ),
# a section of a bigger place (PPLX). They stay in the gazetteer (ads name neighbourhoods) but are never a rival.
GONE_CODES = {"PPLH", "PPLQ", "PPLX"}
# GB towns whose first word is not what anyone calls them: Kingston upon Hull is 'Hull', never 'Kingston'
GB_LONG_ONLY = {"Kingston upon Hull"}


def clean_alts(name: str, alts: str, pop: int, cap: int) -> list[str]:
    """Latin-script alternate names that differ from the main name (folded), most useful first."""
    own = fold(name)
    seen, out = {own}, []
    for a in alts.split(","):
        fa = fold(a).strip()
        if not fa or fa in seen or fa in STOP_ALTS or not _LATIN_ALT.match(fa):
            continue
        if len(fa) <= 3 and pop < 1_000_000:  # short codes (IATA etc.) only for very big cities
            continue
        seen.add(fa)
        out.append(a.strip())
        if len(out) >= cap:
            break
    return out


def miles(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def read_tsv(path: str):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            yield line.rstrip("\n").split("\t")


def build_countries() -> dict:
    out = {}
    for r in read_tsv(os.path.join(SRC, "countryInfo.txt")):
        iso2, iso3, name, pop, cont = r[0], r[1], r[4], int(r[7] or 0), r[8]
        out[iso2] = (iso2, iso3, name, cont, pop, COUNTRY_ALIASES.get(iso2, []))
    out["XK"] = out.get("XK") or ("XK", "XKX", "Kosovo", "EU", 1_800_000, [])
    return out


def build_admin1() -> list:
    rows = []
    for r in read_tsv(os.path.join(SRC, "admin1CodesASCII.txt")):
        cc, code = r[0].split(".", 1)
        name, ascii_name = r[1], r[2]
        aliases = list(ADMIN1_ALIASES.get(cc, {}).get(ascii_name, [])) + ADMIN1_EXTRA.get(f"{cc}.{code}", [])
        if fold(name) != fold(ascii_name):
            aliases.append(name)
        rows.append((cc, code, ascii_name, aliases))
    return rows


def build_outcodes() -> tuple[list, dict]:
    """Outward code -> centroid, nation, county, place names; plus (place, county) -> centroid for UK villages."""
    by_code = collections.defaultdict(list)
    for r in read_tsv(os.path.join(SRC, "GB_postal.txt")):
        if len(r) < 11 or not r[9]:
            continue
        code, place, nation, county = r[1].strip().upper(), r[2].strip(), r[3].strip(), r[5].strip()
        by_code[code].append((place, nation, county, float(r[9]), float(r[10])))
    rows, places = [], collections.defaultdict(list)
    for code, items in sorted(by_code.items()):
        lat = sum(i[3] for i in items) / len(items)
        lon = sum(i[4] for i in items) / len(items)
        nation = collections.Counter(i[1] for i in items if i[1]).most_common(1)
        county = collections.Counter(i[2] for i in items if i[2]).most_common(1)
        nation = nation[0][0] if nation else ""
        county = county[0][0] if county else ""
        names = list(dict.fromkeys(i[0] for i in items if i[0]))
        rows.append((code, lat, lon, nation, county, names))
        for i in items:
            if i[0]:
                places[(i[0], i[2] or county)].append((i[3], i[4], i[1] or nation))
    return rows, places


def main() -> int:
    for f in ("cities5000.txt", "admin1CodesASCII.txt", "countryInfo.txt", "GB_postal.txt"):
        if not os.path.exists(os.path.join(SRC, f)):
            print(f"missing {SRC}/{f} (see module docstring for download links)")
            return 1
    os.makedirs(OUT, exist_ok=True)
    countries = build_countries()
    admin1 = build_admin1()
    outcodes, uk_places = build_outcodes()

    # UK county for a point: the county of the nearest outward-code centroid (grid lookup).
    grid = collections.defaultdict(list)
    for code, lat, lon, nation, county, _ in outcodes:
        grid[(int(lat * 4), int(lon * 4))].append((lat, lon, county, nation))

    def uk_county(lat: float, lon: float) -> tuple[str, str]:
        gy, gx = int(lat * 4), int(lon * 4)
        best, bd = ("", ""), 1e9
        for r in (1, 2, 4):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    for p in grid.get((gy + dy, gx + dx), ()):
                        d = (p[0] - lat) ** 2 + ((p[1] - lon) * math.cos(math.radians(lat))) ** 2
                        if d < bd and p[2]:
                            bd, best = d, (p[2], p[3])
            if bd < 1e9:
                break
        return best

    nation_code = {"England": "ENG", "Scotland": "SCT", "Wales": "WLS", "Northern Ireland": "NIR"}
    cities, gb_names = [], collections.defaultdict(list)
    for r in read_tsv(os.path.join(SRC, "cities5000.txt")):
        name, ascii_name, alts = r[1], r[2], r[3]
        lat, lon, cc, a1, pop = float(r[4]), float(r[5]), r[8], r[10], int(r[14] or 0)
        cap = 40 if pop >= 1_000_000 else 8 if pop >= 100_000 else 0
        keep = clean_alts(name, alts, pop, cap) if cap else []
        if fold(ascii_name) != fold(name) and ascii_name not in keep:
            keep.insert(0, ascii_name)
        a2 = ""
        if cc == "GB":
            # 'Newcastle' for Newcastle upon Tyne, 'Leamington Spa' for Royal Leamington Spa, 'Staines' for
            # Staines-upon-Thames: the short names ads use
            short = re.sub(r"^Royal ", "", name)
            short = re.split(r"[- ](?:upon|on|under)[- ]", short)[0] if re.search(r"[- ]upon[- ]", short) else short
            if short != name and short not in keep and name not in GB_LONG_ONLY:
                keep.append(short)
            a2, _ = uk_county(lat, lon)
            gb_names[fold(name)].append((lat, lon))
        cities.append((name, cc, a1, a2, lat, lon, pop, keep, r[7] if r[7] in GONE_CODES else ""))

    # UK villages and towns under 5,000 people that job ads name ("Usk", "Ambrosden", "Purley"): from the
    # postal place names, one per (name, county), only when the spread of its outward codes is small.
    added = 0
    for (place, county), pts in uk_places.items():
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        if max(miles((lat, lon), (p[0], p[1])) for p in pts) > 25:
            continue
        nation = collections.Counter(p[2] for p in pts).most_common(1)[0][0]
        if fold(place) in gb_names:
            # a bigger town of this name exists; keep the village only if it is far from every same-name town
            if any(miles((lat, lon), xy) < 15 for xy in gb_names[fold(place)]):
                continue
        cities.append((place, "GB", nation_code.get(nation, ""), county, lat, lon, 0, [], ""))
        added += 1

    with open(os.path.join(OUT, "countries.tsv"), "w", encoding="utf-8") as f:
        f.write("# GeoNames countryInfo (CC-BY 4.0, geonames.org): iso2 iso3 name continent population aliases\n")
        for iso2 in sorted(countries):
            c = countries[iso2]
            f.write(f"{c[0]}\t{c[1]}\t{c[2]}\t{c[3]}\t{c[4]}\t{'|'.join(c[5])}\n")
    with open(os.path.join(OUT, "admin1.tsv"), "w", encoding="utf-8") as f:
        f.write("# GeoNames admin1CodesASCII (CC-BY 4.0, geonames.org): country code name aliases\n")
        for cc, code, name, aliases in sorted(admin1):
            f.write(f"{cc}\t{code}\t{name}\t{'|'.join(aliases)}\n")
    with open(os.path.join(OUT, "cities.tsv"), "w", encoding="utf-8") as f:
        f.write("# GeoNames cities5000 + GB postal places (CC-BY 4.0, geonames.org): "
                "name country admin1 admin2 lat lon population alternates [PPLH/PPLQ/PPLX: historical or a section]\n")
        for name, cc, a1, a2, lat, lon, pop, keep, fc in sorted(cities, key=lambda c: (c[1], -c[6], c[0])):
            f.write(f"{name}\t{cc}\t{a1}\t{a2}\t{lat:.3f}\t{lon:.3f}\t{pop}\t{'|'.join(keep)}" + (f"\t{fc}" if fc else "") + "\n")
    with open(os.path.join(OUT, "uk_outcodes.tsv"), "w", encoding="utf-8") as f:
        f.write("# GeoNames GB postal codes (CC-BY 4.0, geonames.org; contains Royal Mail data (c) Royal Mail "
                "copyright and database right): outcode lat lon nation county places\n")
        for code, lat, lon, nation, county, names in outcodes:
            f.write(f"{code}\t{lat:.3f}\t{lon:.3f}\t{nation_code.get(nation, '')}\t{county}\t{'|'.join(names)}\n")

    us_src = os.path.join(SRC, "US_postal.txt")
    if os.path.exists(us_src):
        # ZIP prefix -> its biggest city (by cities5000 population) and that city's centre, else the ZIPs' centroid
        us_pop = {(fold(c[0]), c[2]): (c[6], c[4], c[5], c[0]) for c in cities if c[1] == "US"}
        by3 = collections.defaultdict(list)
        for r in read_tsv(us_src):
            if len(r) >= 11 and r[9] and len(r[1]) == 5:
                by3[r[1][:3]].append((r[2], r[4], float(r[9]), float(r[10])))
        with open(os.path.join(OUT, "us_zip3.tsv"), "w", encoding="utf-8") as f:
            f.write("# GeoNames US postal codes (CC-BY 4.0, geonames.org): zip3 lat lon state place\n")
            for z3, items in sorted(by3.items()):
                best = max(items, key=lambda i: us_pop.get((fold(i[0]), i[1]), (0,))[0])
                hit = us_pop.get((fold(best[0]), best[1]))
                if hit:
                    lat, lon, place = hit[1], hit[2], hit[3]
                else:
                    lat = sum(i[2] for i in items) / len(items)
                    lon = sum(i[3] for i in items) / len(items)
                    place = collections.Counter(i[0] for i in items).most_common(1)[0][0]
                state = collections.Counter(i[1] for i in items).most_common(1)[0][0]
                f.write(f"{z3}\t{lat:.3f}\t{lon:.3f}\t{state}\t{place}\n")

    total = sum(os.path.getsize(os.path.join(OUT, n)) for n in os.listdir(OUT))
    print(f"countries {len(countries)}, admin1 {len(admin1)}, cities {len(cities)} (+{added} UK postal places), "
          f"outcodes {len(outcodes)}; data/geo = {total / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
