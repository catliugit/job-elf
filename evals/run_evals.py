"""Eval loop for Job Elf ranking: real sources, same path as the agent (parse_request -> find_matches).

Usage: .venv/bin/python evals/run_evals.py [--quiet]
"""
from __future__ import annotations

import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import agent  # noqa: E402,F401  (loads .env exactly like the live agent)
import sources  # noqa: E402
from matcher import find_matches, parse_request, text_has_skill  # noqa: E402

# Same as the live agent's sources, minus the background refresh thread: use the cached index in data/.
sources.set_enabled(True)
sources.load_snapshot()

SENIOR_RE = re.compile(r"\b(senior|sr\.?|snr\.?|lead|principal|head|staff|director|manager of)\b", re.I)
JUNIOR_RE = re.compile(r"\b(junior|jr\.?|graduate|grad|entry[- ]level|trainee|intern|internship|apprentice)\b", re.I)
REMOTE_RE = re.compile(r"\b(remote|anywhere|worldwide|work from home|wfh)\b", re.I)
CITY_COUNTRY = {
    "london": ("london", "uk", "united kingdom", "england", "gb"),
    "manchester": ("manchester", "uk", "united kingdom", "england", "gb"),
    "berlin": ("berlin", "germany", "deutschland", "de"),
}
STOP = {"and", "the", "for", "jobs", "job", "remote", "junior", "graduate", "senior", "entry"}
LEGAL = r"\b(ltd|limited|group|inc|plc|llc|uk|gmbh|co|company|holdings|the)\b"


def company_stem(name: str) -> str:
    s = re.sub(LEGAL, " ", str(name or "").lower())
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def checks(query: str, profile: dict, top: list[dict], latency: float) -> dict[str, int]:
    fails = {k: 0 for k in ("duplicate", "seniority", "location", "title", "why", "calibration", "latency", "empty")}
    if not top:
        fails["empty"] = 1
        return fails
    q = query.lower()
    stems, pairs = set(), set()
    for job in top:
        st = company_stem(job.get("company", ""))
        pair = (str(job.get("title", "")).lower().strip(), st)
        if (st and st in stems) or pair in pairs:
            fails["duplicate"] += 1
        stems.add(st)
        pairs.add(pair)
    q_junior = bool(JUNIOR_RE.search(q))
    q_senior = bool(SENIOR_RE.search(q))
    city = next((c for c in CITY_COUNTRY if c in q), None)
    role_tokens = [w for w in re.findall(r"[a-z]+", str(profile.get("role") or "").lower()) if len(w) > 2 and w not in STOP]
    skills = list(profile.get("skills") or [])
    for job in top:
        title = str(job.get("title", ""))
        tl = title.lower()
        if q_junior and SENIOR_RE.search(tl):
            fails["seniority"] += 1
        elif q_senior and JUNIOR_RE.search(tl):
            fails["seniority"] += 1
        if city:
            loc = f"{job.get('location', '')} ".lower()
            ok = any(re.search(rf"\b{re.escape(t)}\b", loc) for t in CITY_COUNTRY[city]) or REMOTE_RE.search(loc)
            if not ok:
                fails["location"] += 1
        if role_tokens and not any(re.search(rf"\b{re.escape(w[:5])}", tl) for w in role_tokens):
            fails["title"] += 1
        hay = f"{title} {job.get('description', '')}"
        has_skills = [s for s in skills if text_has_skill(hay, s)]
        why = str(job.get("why", ""))
        if has_skills and not any(s.lower() in why.lower() for s in has_skills):
            fails["why"] += 1
    # Calibration: never 99+ on any result, title-only (no matched skills) capped below 90, top-3 not all >=95.
    scores = [int(j.get("score") or 0) for j in top]
    for job in top:
        sc = int(job.get("score") or 0)
        if sc >= 99 or (not job.get("matched_skills") and sc >= 90):
            fails["calibration"] += 1
    if len(scores) == 3 and min(scores) >= 95:
        fails["calibration"] += 1
    if latency > 3.0:
        fails["latency"] = 1
    return fails


def main() -> None:
    quiet = "--quiet" in sys.argv
    with open(os.path.join(ROOT, "evals", "queries.txt")) as fh:
        queries = [l.strip() for l in fh if l.strip() and not l.startswith("#")]
    totals: dict[str, int] = {}
    n_results = 0
    lat = []
    for q in queries:
        profile = parse_request(q)
        t = time.monotonic()
        res = find_matches(q)
        dt = time.monotonic() - t
        lat.append(dt)
        top = res.get("matches") or []
        n_results += len(top)
        f = checks(q, profile, top, dt)
        for k, v in f.items():
            totals[k] = totals.get(k, 0) + v
        if not quiet:
            print(f"\n=== {q}  ({dt:.2f}s, path={res.get('path')}, level={profile.get('level')}, loc={profile.get('location')}, role={profile.get('role')!r}, skills={profile.get('skills')})")
            for j in top:
                print(f"  - [{j.get('score')}] {j.get('title')} | {j.get('company')} | {j.get('location')} | {j.get('source')}")
                print(f"      why: {j.get('why')}")
            bad = {k: v for k, v in f.items() if v}
            if bad:
                print(f"  FAILS: {bad}")
    total_fail = sum(totals.values())
    print("\n==== SCORE SUMMARY ====")
    print(f"queries={len(queries)} results={n_results} avg_latency={sum(lat)/len(lat):.2f}s max_latency={max(lat):.2f}s")
    for k in ("duplicate", "seniority", "location", "title", "why", "calibration", "latency", "empty"):
        print(f"  {k:10s} fails={totals.get(k, 0)}")
    print(f"  TOTAL fails={total_fail}")


if __name__ == "__main__":
    main()
