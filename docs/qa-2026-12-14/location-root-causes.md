# Job Elf location root-cause report (loc-analyst, 2026-12-14)

Method: in-process boot (copy of run_regression `_boot`), index 41,487 jobs / 11,287 unique location strings, read-only.
Scripts in this folder: measure.py (3,000-job sample), full.py (whole pool), unit.py (100+ function probes),
probe.py (66 searches + brute-force oracle), probe2.py (26 edge searches), p3-p9 (drill-downs). Raw: probe_*.json, o*.txt.
Note: the working tree changed during the run (a second Seattle-retail run found the 2 Seattle jobs; the first widened to all US).

## 1. Data measurement (3,000 random jobs)
- Placed in a country: 92% (unplaced 5.2% non-remote). Worst: arbeitnow 24.5%, lever 23.7%, hn 14.3%, greenhouse 11.3%.
- City with coordinates: 37% overall, and only UK jobs (teaching/nhs/uni 97-100%); 0-5% for every US/EU/AU/IN feed.
  Whole pool: 14,229 on-site non-UK jobs (34%) can never get a distance.
- Remote: 420/3,000 (14%); 74 judged worldwide, 342 restricted, 4 unknown.
- Top unplaced: "Hybrid" (34), "Washington, D.C." (9), "Seoul, South Korea" (8), "Gurugram" (7), "Bengaluru" (6),
  "In-Office" (5), Sofia/Budapest/Tallinn/Greece/Albania/China/Malaysia, "SF, NYC, SEA", "Strava SF", "Retail - LA",
  "Bellevue, Washington", "KR - Seoul", "MY - Kuala Lumpur", "Tysons Corner", "Flatiron", "FL - Jacksonville; UT - ...".
- Whole pool: 3,183 multi-location strings (7.7%); 525 work-mode-only/empty (1.3%); 424 Washington DC forms (395 fail
  in_city DC); 403 alias-city strings (192 unplaced); 123 remote strings wrongly judged worldwide; 30 UK-board jobs
  counted as US (Boston PE21, Portland DT5, Virginia Water); 22 job ids reused across 44 different-location rows.

## 2. Search probes (92)
See o*.txt. Wrong/missed: Seattle retail (first run), Austin/Pittsburgh/Portland OR/Cambridge MA/Montreal/Dublin OH/
Birmingham AL -> whole country, New York first, no distance; St. Louis -> "St" -> Bury St Edmunds UK; Texas none (3 Austin TX
exist); Ontario 3 of 24; Washington state -> Washington DC (60 Seattle SWE missed); Perth, Scotland -> Macclesfield/Oldham/London
80% Top pick (miles None); Aberystwyth/Llanelli/Phoenix/Georgia/Long Island/Bellevue/St Louis -> flat none, no widening;
New South Wales -> "New South"; Kent -> Kent, WA; Newport -> Isle of Wight; Software engineer in Wales -> none (2 Cardiff exist);
Croydon misses Purley CR8 / CR4.

## 3. Top 30 root causes
(see final message table; same content)

## 4. Architecture
Normalise once at ingest into job["geo"] = {locs:[{city, admin1, country, lat, lon, pc}], remote, remote_countries|"*"|None,
unknown:bool}. Data: GeoNames cities15000 (+ GB/IE/AU/CA towns from cities1000), admin1CodesASCII, countryInfo (continents),
UK outward-code centroids (ONS/OS Code-Point Open, OGL). Pre-trimmed TSV ~3-4 MB committed in data/, CC-BY attribution in README.
Cost: ~20-30 MB RSS, ~0.4 s load, ~1-2 s to geocode 11.3k unique strings (memo by string) per index refresh; per-search place
filter becomes set/float compares (today 0.5-0.9 s per scan of regexes), which also helps the 20-concurrent GIL issue.
Fixes causes 1-4, 6-13, 15-17, 19-24, 26-30; partly 5, 14, 18, 25.

## Top 30 (rank, cause, evidence, where, fix)
1 Distance exists only for UK (coords=UK_COORDS) | 14,229 non-UK jobs (34%) miles=None; Birmingham AL nurse -> Chicago/NY 80% Top pick | places.coords/miles_between | worldwide lat/lon at ingest
2 No nearby ring outside UK: city -> whole country | Pittsburgh, Montreal, Portland OR, Cambridge MA, Dublin OH, Austin -> "all of the US/Canada", New York first | agent._near_cities, _localize_ring | radius ring for any geocoded city, then admin1, then country
3 Unknown-country places get no widening | Phoenix, St Louis, Georgia, Long Island, Bellevue, Aberystwyth, Llanelli -> flat none | agent._place_country -> None | gazetteer resolves country+admin1
4 States/provinces/counties matched as literal text | Texas none (3 Austin TX); Ontario 3/24; Kent -> Kent WA; Yorkshire 1 | matcher._find_location -> places.in_city | admin1 match on structured field
5 Remote + unknown token = worldwide | 'Seoul (Remote)','Remote, AMER','NAMER (Remote)','Remote (Türkiye)','Remote (PST)', French towns; 123 strings | places.remote_open_to 'plain Remote' branch | worldwide only when nothing but work-mode words remain
6 Homonyms resolved by name, no country check | Boston PE21/Portland DT5 counted US (30 UK-board jobs); AU Perth '~32 mi from Edinburgh'; Newport -> PO30 | places.in_country city loop, miles_between | postcode/admin/country tokens decide; population prior
7 'Perth, Perthshire/Perth and Kinross, UK' rejected for Perth, Scotland and counted AU | 7 jobs | places.in_city must_name | any UK marker satisfies
8 coords() ignores ', Scotland/Alabama/Ontario' suffix | Perth, Scotland -> Macclesfield/Oldham/London 80% Top pick, miles None | places.coords | coords(split_city_region head)
9 Alias cities not placed in a country | Bengaluru/Gurugram/München: 192 jobs unplaced | places.in_country last line (canonical only) | iterate city_variants / alternates
10 Washington DC / Washington state | 395 DC jobs fail in_city; 'Washington state' -> DC, 60 Seattle SWE missed | CITY_ALIASES, _find_location | DC aliases; state words -> WA
11 City abbreviations | 'SF, NYC, SEA' not Seattle; 'Retail - LA', 'Strava SF' | CITY_ALIASES | abbreviation table
12 'St.' truncates the place | 'Accountant jobs in St. Louis' -> 'St' -> Bury St Edmunds | matcher._find_location | accept St./Saint; longest gazetteer match
13 2-word cap on typed places | 'New South Wales' -> 'New South' | _find_location regex | up to 4 words
14 Remote jobs pass on-site country filters | Seattle widen shows 'Remote (LATAM, Canada, USA)'; Cardiff SWE widen 3 remote | places.in_country on remote strings | on-site search excludes remote unless asked, label top-ups
15 'america' in Latin/South America = US | 'Remote (Latin America)' open to US; 11 jobs | COUNTRY_WORDS/_ALL_NAMES | mask region names
16 Hard-coded region country lists | Europe lacks Romania/Greece/Bulgaria; Asia lacks Korea/China/Malaysia; Seoul unplaced | places.REMOTE_REGIONS/_EUROPE/_ASIA | GeoNames countryInfo continents
17 Work-mode-only locations unplaceable | 'Hybrid','In-Office','N/A','' = 525 jobs | ingest | feed default country / description / company HQ, else geo.unknown
18 Reused id per location -> dedupe drops cities | 'Software engineer jobs in Wales' none, 2 Starling Cardiff exist; 44 rows | sources.search_index seen-by-id, parse_workable | key (id, location) or merge to locs[]
19 Multi-location strings matched as text | 3,183 jobs; 'Atlanta; ...; Washington DC' read as a DC job; Ashby keeps 3 secondaries | sources ashby parse, places.in_city | split to locs[], any-match, min distance
20 Code after comma misread | 'Berlin, DE' -> US; 'Mexico, NY' -> Mexico; 'Fremantle, WA' -> US | places._REGION_CODES/_CODE_OWNER | resolve (city, code) pair in gazetteer
21 Full US state names missing | 'Bellevue, Washington' unplaced | COUNTRY_WORDS (only 'washington state') | admin1 table
22 Only Perth gets 'did you mean' | Newport, Richmond, Kent, Birmingham, Cambridge, Portland silently pick one | agent._TWO_PLACE_CITIES | generic ambiguity from gazetteer + home-country prior
23 UK towns outside UK_COORDS | Aberystwyth (SY23), Llanelli -> none, no ring | places.UK_COORDS | GB towns >=1k + outward codes
24 Postcode-area centroids too coarse | Croydon misses Purley CR8, 'London, CR4' | places.UK_POSTCODE_AREAS | district centroids (~2.9k)
25 Regression oracle reuses places.py | checks.countries_in/city_in call places.in_country | evals/regression/checks.py | independent golden fixtures
26 Unknown distance still Top pick in a widened search | Seattle user sees Brooklyn/St Louis 🌟 | matcher.fit_tier, agent FAR_MILES | unknown miles never Top pick; 'Elsewhere in <country>'
27 ISO-prefix / native forms | 'KR - Seoul','MY - Kuala Lumpur','GBR - LON Metro' unplaced | places._countries_named | ISO alpha-2/3 table
28 Non-searched countries invisible | Kuala Lumpur, Malaysia / Sofia / Budapest unplaced; 'Remote (Türkiye)' worldwide | COUNTRY_WORDS (51) + _OTHER_COUNTRIES | all 250 countries
29 Four place checkers disagree | sources.location_filter, agent._in_place (CITY_BUTTONS), matcher.location_fit (WORLD_CITIES/_UK_TOKENS), places.in_place | multiple | one geo.matches(place) used everywhere
30 Regex scan per search | in_country over 11k strings 0.9 s; search_index 0.5-0.6 s | sources.search_index | precomputed geo -> O(1) compares

## AGENTS.md rules (paste)
## Location rules
- One source of truth: job places come from `job["geo"]`, built once at ingest by `geo.normalize()`. Never regex a job's `location` string in agent.py, matcher.py or sources.py.
- Every place has a country. A typed place resolves to {city|admin1|country|region} + country; if two real places share the name (Perth, Newport, Richmond, Kent, London, Birmingham, Portland), ask, using the user's home country as the default.
- A remote job is open to everyone only if it names no place at all. Any city, state, region, time zone or unknown word restricts it.
- On-site searches never include remote jobs unless the user asked, and top-ups are labelled.
- Widen in this order only: city -> 25/50-mile ring -> state/nation -> country. Never abroad. Say each step.
- A job with unknown distance is never Top pick in a widened search.
- Location tests must not import places.py for their expected answers. Run `tests/test_locations_golden.py` before any change to geo/places/matcher/agent place code; never edit a golden row to make code pass.

## Golden tests
Job strings: Yakima, WA, United States -> US; Fremantle, WA -> AU; Boston, PE21 7TW, United Kingdom -> UK (not US);
Perth, Perthshire, United Kingdom -> UK/Perth Scotland; Berlin, DE -> DE; Bengaluru -> IN; Washington, D.C. -> US/DC;
SF, NYC, SEA -> 3 US cities; Seoul (Remote) -> KR only; Remote, AMER -> US/CA/LatAm; Remote (Latin America) -> not US;
Hybrid -> unknown; Aberystwyth, SY23 -> Wales; 'London; Kyiv; Barcelona' -> 3 locs.
Searches: Nurse in Texas finds Austin TX; Software engineer in Washington state -> Seattle; Accountant in St. Louis -> no UK job;
New South Wales parsed whole; Nurse in Perth asks AU or Scotland; Perth, Scotland near ring <=50 mi, no London Top pick;
Retail assistant in Seattle shows Seattle/Bellevue first; Pittsburgh widen shows miles and never Top pick >60 mi;
Software engineer in Wales finds Starling Cardiff; Nurse in Kent (UK user) never Kent WA; remote Wales never NAMER-only jobs.
