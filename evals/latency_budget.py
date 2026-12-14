"""Per-reply latency budget: 50 typical messages through agent.route_message in-process, p50 / p95 / max report.

    cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/latency_budget.py [--fixture] [--json]

Exit code 1 if p95 > 4 s or max > 12 s (or a reply is empty / raises). Default: the cached index in data/ (read-only,
like evals/regression: no snapshot writes, no index refresh, no visa download) plus live free feeds, i.e. what a user
sees. --fixture: a tiny in-memory index and no network, for a deterministic CI check of the agent's own overhead.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P95_MAX_S = 4.0
MAX_S = 12.0


def tap(action, value=None):
    d = {"action": action}
    if value is not None:
        d["value"] = value
    return json.dumps(d, separators=(",", ":"))


# 50 typical messages: one-liner searches, guided taps, follow-ups, side questions. (script_id, [messages])
SEARCHES = [
    "Data analyst jobs in Manchester, SQL and Python", "Nurse jobs in Birmingham", "Junior graphic designer in London",
    "Chef jobs in Bristol", "Primary teacher jobs in Leeds", "Software engineer in Glasgow",
    "Accountant jobs in Edinburgh", "Care worker jobs in Cardiff", "Marketing jobs in Newcastle",
    "Product manager jobs in Dublin", "Retail assistant jobs in Seattle", "Software engineer in Washington state",
    "Nurse in Texas", "Warehouse operative near Leicester", "Electrician in Sheffield", "UX designer remote",
    "Data scientist in Berlin", "Project manager in Sydney", "Customer service jobs in Liverpool",
    "Graduate scheme in finance, London", "Paralegal jobs in Nottingham", "Mechanical engineer in Aberdeen",
    "Social media manager in Brighton", "Pharmacist in Belfast", "Software engineer in Wales",
    "Teacher jobs in New South Wales", "Accountant in St. Louis", "Barista jobs in Cambridge", "Dentist in Perth, Scotland",
]
GUIDED = ["hi", tap("intake", "Europe"), tap("intake", "United Kingdom"), tap("intake", "London"),
          tap("intake", "Data & AI"), tap("intake", "Data analyst"), tap("intake", "2-4 years"),
          tap("intake", "Skip, show my jobs")]
FOLLOWUPS = [tap("more"), "why 1", "prep 1", "weaker", "start over", "help", "events", "what can you do?",
             "I need visa sponsorship", "remote only", "thanks", "not for me 1", "refine"]


def build_script() -> list[tuple[str, str]]:
    """-> [(sender, message)] of exactly 50 messages."""
    msgs = [(f"lat-s{i}", m) for i, m in enumerate(SEARCHES)]
    msgs += [("lat-guided", m) for m in GUIDED]
    msgs += [("lat-s0", m) for m in FOLLOWUPS[:6]]
    msgs += [("lat-s1", m) for m in FOLLOWUPS[6:]]
    return msgs[:50]


def _boot(fixture: bool):
    sys.path[:0] = [ROOT]
    os.chdir(ROOT)
    logging.disable(logging.WARNING)
    import sources
    sources.save_snapshot = lambda *a, **k: None
    sources.refresh_index = lambda *a, **k: 0
    sources.start_background_index = lambda *a, **k: None
    sources.warm_up = lambda *a, **k: None
    import visa
    visa.download = lambda *a, **k: False
    visa.start_background = lambda *a, **k: None
    if fixture:
        import matcher
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))
        rows = [("Data Analyst", "London, United Kingdom"), ("Nurse", "Birmingham, United Kingdom"),
                ("Software Engineer", "Seattle, WA"), ("Teacher", "Leeds, United Kingdom"), ("Chef", "Bristol, UK")]
        jobs = [{"id": f"lb{i}", "title": t, "company": f"Co{i}", "location": loc, "url": f"https://example.test/{i}",
                 "description": f"{t} role. SQL Python.", "created": day, "source": "fixture"}
                for i, (t, loc) in enumerate(rows * 8)]
        sources._FEEDS.clear()
        sources._FEEDS["fixture"] = {"label": "fixture", "jobs": jobs, "fetched": time.time()}
        sources.set_enabled(True)
        sources.LIVE_SOURCES.clear()
        import events_live
        events_live._http_get = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("offline"))
        matcher.adzuna_search = lambda *a, **k: []
        matcher.llm_score = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline"))
    else:
        sources.load_snapshot()
        sources.set_enabled(True)
        visa.load_csv()
    import agent
    return agent


def run(fixture: bool = False) -> dict:
    agent = _boot(fixture)
    script = build_script()
    for sender in {s for s, _ in script}:
        agent.forget_sender(sender)
    timings, errors, empties = [], [], []
    for sender, msg in script:
        t = time.perf_counter()
        try:
            reply = agent.route_message(msg, sender)
            if not str((reply or {}).get("text") or (reply or {}).get("title") or "").strip():
                empties.append(msg)
        except Exception as exc:  # noqa: BLE001 - a crash is a budget failure
            errors.append(f"{msg!r}: {type(exc).__name__}: {exc}")
        timings.append((time.perf_counter() - t, msg))
    lat = sorted(t for t, _ in timings)
    p95 = lat[min(len(lat) - 1, int(round(0.95 * len(lat))) - 1)]
    return {"n": len(lat), "p50_s": round(statistics.median(lat), 3), "p95_s": round(p95, 3),
            "max_s": round(lat[-1], 3), "slowest": [(round(t, 2), m[:60]) for t, m in sorted(timings, reverse=True)[:5]],
            "errors": errors, "empty_replies": empties,
            "pass": p95 <= P95_MAX_S and lat[-1] <= MAX_S and not errors and not empties}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", action="store_true", help="tiny in-memory index, no network")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    r = run(args.fixture)
    if args.json:
        print(json.dumps(r, indent=2))
    else:
        print(f"Job Elf latency budget ({r['n']} messages, {'fixture' if args.fixture else 'live index'})")
        print(f"  p50 {r['p50_s']:.2f}s   p95 {r['p95_s']:.2f}s (limit {P95_MAX_S:.0f}s)   max {r['max_s']:.2f}s (limit {MAX_S:.0f}s)")
        print("  slowest:")
        for t, m in r["slowest"]:
            print(f"    {t:6.2f}s  {m}")
        for e in r["errors"]:
            print("  ERROR", e)
        for m in r["empty_replies"]:
            print("  EMPTY REPLY", repr(m))
        print("  RESULT:", "PASS" if r["pass"] else "FAIL")
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
