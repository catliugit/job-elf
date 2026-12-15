"""Recruiter accuracy eval: 1,000+ city x role checks on recruiters.recruiters_for, strict automatic checks.

    cd ~/code/job-elf && .venv/bin/python -I evals/recruiter_eval.py [--verbose] [--json OUT]

Every recruiter returned for (role, city) must:
  (a) place  - have an office in that city or within 25 miles of it, or name the city in its explicit 'covers' list
  (b) role   - recruit for the role's family (the eval's own expected family, not the module's guess)
  (c) link   - not be a search page (LinkedIn / Google / Indeed, '/search' paths, '?q=' / '?location=' filters)
  (d) live   - have a link that answered 2xx in scripts/check_recruiter_links.py (read from its cache; no fetching)
A check passes when every recruiter it returns passes all four. Empty answers pass (no padding is the rule) and
are counted in coverage instead: the share of city x role pairs with at least 3 verified recruiters.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.parse
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import places  # noqa: E402
import recruiters  # noqa: E402

RADIUS = 25.0
UK_CITIES = ["London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Edinburgh", "Bristol", "Liverpool",
             "Newcastle", "Sheffield", "Nottingham", "Cardiff", "Belfast", "Leicester", "Southampton", "Brighton",
             "Cambridge", "Oxford", "Aberdeen"]
UK_TOWNS = ["Wolverhampton", "Coventry", "Salford", "Stockport", "Bradford", "Sunderland", "Derby", "Reading",
            "Milton Keynes", "Portsmouth", "Swansea", "Dundee", "Plymouth", "Norwich", "York", "Inverness", "Exeter",
            "Hull", "Stoke-on-Trent"]
US_CORE = ["Seattle", "New York", "San Francisco", "Los Angeles", "Chicago", "Austin", "Boston"]
US_MORE = ["Washington", "Atlanta", "Denver", "Miami", "Dallas", "Houston", "Philadelphia", "Phoenix", "San Diego",
           "Portland", "Minneapolis"]
ABROAD = ([("Dublin", "Ireland")] + [(c, "United States") for c in US_CORE + US_MORE]
          + [("Berlin", "Germany"), ("Toronto", "Canada"), ("Sydney", "Australia")])
GROUPS = {"uk_core": set(UK_CITIES), "uk_towns": set(UK_TOWNS), "us_core": set(US_CORE), "us_more": set(US_MORE),
          "other": {"Dublin", "Berlin", "Toronto", "Sydney"}}
# role title -> the family an agency must recruit for (written by hand, independent of recruiters.ROLE_FAMILIES)
ROLES = {
    "Staff nurse": "health", "Mental health nurse": "health", "Midwife": "health",
    "Care worker": "social_care", "Support worker": "social_care", "Social worker": "social_care",
    "Primary teacher": "education", "Teaching assistant": "education", "Nursery practitioner": "education",
    "Chef": "hospitality", "Waiter": "hospitality", "Hotel receptionist": "hospitality",
    "Retail assistant": "retail", "Store manager": "retail",
    "Electrician": "trades", "Plumber": "trades", "Labourer": "trades",
    "Mechanical engineer": "engineering", "Maintenance technician": "trades",
    "Software engineer": "tech", "IT support analyst": "tech",
    "Data analyst": "data", "Data scientist": "data",
    "Accountant": "finance", "Payroll administrator": "finance",
    "Marketing executive": "marketing", "Graphic designer": "marketing",
    "Receptionist": "admin", "Office administrator": "admin", "Personal assistant": "admin",
    "Solicitor": "legal", "Paralegal": "legal",
    "Warehouse operative": "logistics", "HGV driver": "logistics",
    "Customer service advisor": "customer_service", "Call centre agent": "customer_service",
    "HR advisor": "hr", "Sales executive": "sales", "Lab technician": "science", "Clinical research associate":
    "science",
}
_SEARCH = re.compile(r"linkedin\.|google\.|indeed\.|bing\.|glassdoor\.|search|jobsuche|[?&](?:q|query|keywords?|"
                     r"location|place|s|k|l|what|where|_sectors|sector|specialism|tags|team)=", re.I)


def _miles(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def _key(s) -> str:
    s = re.sub(r"\s+", " ", str(s or "").lower().replace("-", " ")).strip()
    return {"city of london": "london", "newcastle upon tyne": "newcastle", "new york city": "new york"}.get(s, s)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    data = json.load(open(os.path.join(ROOT, "data", "recruiters.json")))
    cache = json.load(open(os.path.join(ROOT, "data", "recruiter_link_cache.json")))
    by_link = defaultdict(list)
    for e in data["entries"]:
        by_link[(e["agency"], e["family"], e["link"])].append(e)
        if e.get("desk_url"):
            by_link[(e["agency"], e["family"], e["desk_url"])].append(e)

    cases = [(r, c, None) for c in UK_CITIES + UK_TOWNS for r in ROLES]
    cases += [(r, c, k) for c, k in ABROAD for r in ROLES]
    fails = Counter()
    examples = defaultdict(list)
    passed = covered = returned = 0
    per_family_cov = defaultdict(lambda: [0, 0])
    by_group = {g: [0, 0] for g in GROUPS}
    by_city = defaultdict(lambda: [0, 0])
    for role, city, country in cases:
        fam = ROLES[role]
        items = recruiters.recruiters_for(role, city, country)
        ck = recruiters._country_key(country, city)
        here = (places.coords(city) or places.coords(_key(city))) if ck == "uk" else \
            data.get("city_coords", {}).get(f"{ck}:{_key(city)}")
        ok_case = True
        for it in items:
            returned += 1
            ents = by_link.get((it["agency"], it["family"], it["link"]), [])
            why = []
            # (a) place
            place_ok = False
            for e in ents:
                if e.get("city") and _key(e.get("city")) == _key(city):
                    place_ok = True
                elif here and e.get("lat") is not None and \
                        _miles(here, (e["lat"], e["lon"])) <= RADIUS:
                    place_ok = True
                elif any(_key(c) == _key(city) for c in e.get("covers") or []):
                    place_ok = True
            if not place_ok:
                why.append("place")
            # (b) role family
            if it["family"] != fam or not any(e["family"] == fam for e in ents):
                why.append("role")
            # (c) not a search page
            if _SEARCH.search(it["link"]) or urllib.parse.urlsplit(it["link"]).fragment.startswith("/"):
                why.append("search")
            # (d) live
            r = cache.get(it["link"])
            if not r or not r.get("ok") or not 200 <= int(r.get("status") or 0) < 300:
                why.append("live")
            for w in why:
                fails[w] += 1
                if len(examples[w]) < 5:
                    examples[w].append(f"{role} / {city}: {it['agency']} {it['link']}")
            ok_case = ok_case and not why
        passed += ok_case
        has3 = len(items) >= 3
        covered += has3
        for g, members in GROUPS.items():
            if city in members:
                by_group[g][0] += has3
                by_group[g][1] += 1
        by_city[city][0] += has3
        by_city[city][1] += 1
        per_family_cov[fam][0] += has3
        per_family_cov[fam][1] += 1
        if args.verbose and not ok_case:
            print("FAIL", role, city)
    n = len(cases)
    res = {"checks": n, "passed": passed, "pass_rate": round(100 * passed / n, 2), "recruiters_returned": returned,
           "recruiter_failures": dict(fails), "coverage_3plus": round(100 * covered / n, 1),
           "coverage_by_group": {g: round(100 * a / max(b, 1), 1) for g, (a, b) in by_group.items()},
           "coverage_by_city": {c: round(100 * a / max(b, 1), 1) for c, (a, b) in by_city.items()},
           "coverage_by_family": {f: round(100 * a / b, 1) for f, (a, b) in sorted(per_family_cov.items())},
           "examples": dict(examples)}
    print(f"checks: {n}  passed: {passed}  pass rate: {res['pass_rate']}%")
    print(f"recruiters returned: {returned}  failures by rule: {dict(fails) or 'none'}")
    print(f"coverage (>=3 verified recruiters): {res['coverage_3plus']}% of city x role pairs")
    print("coverage by group: " + ", ".join(f"{g} {v}%" for g, v in res["coverage_by_group"].items()))
    weak = sorted(res["coverage_by_city"].items(), key=lambda kv: kv[1])[:15]
    print("weakest places: " + ", ".join(f"{c} {v}%" for c, v in weak))
    print("coverage by family: " + ", ".join(f"{f} {v}%" for f, v in res["coverage_by_family"].items()))
    for w, ex in examples.items():
        print(f"  e.g. {w}: " + " | ".join(ex[:3]))
    if args.json:
        json.dump(res, open(args.json, "w"), indent=1)
    return 0 if res["pass_rate"] >= 99 else 1


if __name__ == "__main__":
    sys.exit(main())
