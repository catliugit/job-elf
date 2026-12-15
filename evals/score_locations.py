"""Score the location parser against the independent answer key (evals/location_truth.json).

    .venv/bin/python evals/score_locations.py            # geo.normalize (after)
    .venv/bin/python evals/score_locations.py --before   # the old places.py checks
    .venv/bin/python evals/score_locations.py --misses 40

Weighted by each string's job count n; rows with confidence 'low' or unknown=true are skipped.
country: the set of countries a string names (offices, plus countries a remote job names outright) equals the key's.
admin1:  each key place with a state/province/nation gets the same one (labels compared via the gazetteer's names
         and abbreviations: 'NY', 'England', 'Bavaria', 'Île-de-France').
city:    each key place with a city has a parsed place in that city (same name, an alternate name, or within the
         city's own radius of it).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import geo  # noqa: E402

TRUTH = os.path.join(ROOT, "evals", "location_truth.json")


def _labels(db, cc: str, code: str | None) -> set:
    """Every label an admin1 goes by: its code, GeoNames name, abbreviations and local names."""
    if not code:
        return set()
    out = {geo._key(code)}
    name = db.a1_name.get((cc, code))
    if name:
        out.add(geo._key(name))
    out |= {geo._key(a) for a, xs in db.a1_abbr.items() if (cc, code) in xs}
    out |= {k for k, xs in db.a1_key.items() if (cc, code) in xs}
    return out


def _city_ok(db, want: dict, got: dict) -> bool:
    if not got.get("city") and got.get("lat") is None:
        return False
    wk, gk = geo._key(want["city"]), geo._key(got.get("city") or "")
    strip = lambda k: k[:-5] if k.endswith(" city") else k  # noqa: E731
    if wk == gk or strip(wk) == strip(gk):
        return True
    if gk and (f" {wk} ".find(f" {gk} ") >= 0 or f" {gk} ".find(f" {wk} ") >= 0) and min(len(wk), len(gk)) >= 5:
        return True  # 'Staines' / 'Staines-upon-Thames', 'Leamington Spa' / 'Royal Leamington Spa'
    if got.get("lat") is None:
        return False
    ids = list(db.cities(wk)) + list(db.alt_cities(wk))
    if wk in db.abbr_ix:
        ids.append(db.abbr_ix[wk])
    for i in ids:
        if db.c_cc[i] != want["country"]:
            continue
        r = max(10.0, geo.city_radius(db.c_pop[i]))
        if geo._hav(db.c_lat[i], db.c_lon[i], got["lat"], got["lon"]) <= r:
            return True
    return False


def parse_after(s: str) -> dict:
    g = geo.normalize(s)
    return {"locs": list(g["locs"]), "countries": {lc["country"] for lc in g["locs"] if lc["country"]}
            | set(g.get("named_countries") or ())}


def score(parse, misses: int = 0, before: bool = False) -> dict:
    db = geo._db()
    truth = json.load(open(TRUTH, encoding="utf-8"))
    tot = {"country": [0, 0], "admin1": [0, 0], "city": [0, 0]}
    bad = {"country": [], "admin1": [], "city": []}
    for s, row in truth.items():
        if row.get("confidence") == "low" or row.get("unknown"):
            continue
        n = row.get("n") or 1
        want_locs = row.get("locs") or []
        got = parse(s)
        scope = row.get("remote_scope")
        want_cc = {lc["country"] for lc in want_locs if lc.get("country")} | (
            {c for c in scope if c in db.countries} if isinstance(scope, list) else set())
        ok = want_cc == got["countries"]
        tot["country"][0] += n * ok
        tot["country"][1] += n
        if not ok:
            bad["country"].append((n, s, sorted(want_cc), sorted(got["countries"])))
        for w in want_locs:
            if w.get("admin1") and w.get("country"):
                if before:
                    hit = got["admin1"](w)
                else:
                    same = [g for g in got["locs"] if g["country"] == w["country"]]
                    if w.get("city"):
                        same = [g for g in same if _city_ok(db, w, g)] or same
                    want = geo._key(w["admin1"])
                    hit = any(want in _labels(db, g["country"], g["admin1"]) for g in same)
                tot["admin1"][0] += n * hit
                tot["admin1"][1] += n
                if not hit:
                    bad["admin1"].append((n, s, w["admin1"], [(g["country"], g["admin1"]) for g in got["locs"]]))
            if w.get("city") and w.get("country"):
                if before:
                    hit = got["city"](w)
                else:
                    hit = any(g["country"] == w["country"] and _city_ok(db, w, g) for g in got["locs"])
                tot["city"][0] += n * hit
                tot["city"][1] += n
                if not hit:
                    bad["city"].append((n, s, w["city"], [(g["city"], g["country"]) for g in got["locs"]]))
    out = {k: round(100.0 * a / b, 2) if b else None for k, (a, b) in tot.items()}
    out["weights"] = {k: b for k, (a, b) in tot.items()}
    if misses:
        for k in bad:
            print(f"--- {k} misses (top {misses} by n)")
            for row in sorted(bad[k], reverse=True)[:misses]:
                print("  ", row)
    return out


def parse_before(s: str) -> dict:
    """What the old places.py checks could say about a string (the stable public surface before the geo round)."""
    import places
    db = geo._db()
    ccs = set()
    for name in places.COUNTRY_WORDS:
        if places.in_country(s, name):
            iso2 = db.country_key.get(geo._key(name))
            if iso2:
                ccs.add(iso2)

    def admin1(w):
        if w["country"] == "US":
            return places.in_us_state(s, w["admin1"])
        if w["country"] == "GB":
            return (places.location_nation(s) or "") == w["admin1"].lower()
        return False

    def city(w):
        return bool(places.in_city(s, w["city"]))
    return {"locs": [], "countries": ccs, "admin1": admin1, "city": city}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", action="store_true")
    ap.add_argument("--misses", type=int, default=0)
    a = ap.parse_args()
    res = score(parse_before if a.before else parse_after, a.misses, before=a.before)
    print(json.dumps(res))
