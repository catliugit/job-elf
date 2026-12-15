"""Daily mini-check: 20 real searches against the live index, to catch job sites that break or go quiet.

    cd ~/code/job-elf && .venv/bin/python -I evals/daily_check.py [--index data/index_cache.json]

Read-only: never writes the index, never starts the agent. Writes evals/daily/<date>.md and .json, compares with the
previous run, and exits 1 when something needs a look (a search drops by half, a feed empties, a reply is slow,
a crash). Run it on the server each morning (cron) or by hand.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import logging
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "evals", "daily")
SLOW_S = 12.0
SEARCHES = [
    "Data analyst jobs in Manchester, SQL and Python", "Nurse jobs in Birmingham", "Junior graphic designer in London",
    "Software engineer jobs in London", "Product manager jobs in London", "Chef jobs in Bristol",
    "Primary teacher jobs in Leeds", "Care worker jobs in Leeds", "Retail assistant jobs in Glasgow",
    "Accountant jobs in London", "Marketing jobs remote UK", "Electrician jobs in Newcastle",
    "Software engineer jobs in Edinburgh", "Healthcare assistant jobs in Cardiff", "Teacher jobs in Belfast",
    "Data scientist jobs in Dublin", "Software engineer jobs in New York", "Backend developer jobs in Berlin",
    "Customer service jobs in Sheffield", "Admin jobs in Liverpool",
]


def boot() -> tuple:
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    logging.disable(logging.WARNING)
    import sources
    sources.save_snapshot = lambda *a, **k: None
    sources.refresh_index = lambda *a, **k: 0
    sources.start_background_index = lambda *a, **k: None
    sources.warm_up = lambda *a, **k: None
    sources.load_snapshot()
    sources.set_enabled(True)
    import visa
    visa.download = lambda *a, **k: False
    visa.start_background = lambda *a, **k: None
    visa.load_csv()
    import agent
    return agent, sources


def feed_sizes(sources) -> dict:
    with sources._LOCK:
        return {k: len(v.get("jobs") or []) for k, v in sources._FEEDS.items()}


def run() -> dict:
    agent, sources = boot()
    rows = []
    for i, q in enumerate(SEARCHES):
        sender = f"daily-{i}"
        agent.forget_sender(sender)
        t = time.perf_counter()
        err = ""
        try:
            agent.route_message(q, sender)
        except Exception as ex:  # a crash is exactly what this check is for
            err = f"{type(ex).__name__}: {ex}"[:200]
        secs = round(time.perf_counter() - t, 2)
        st = agent._get_state(sender)
        ranked = st.get("ranked") or []
        fits = [int(j.get("fit") or j.get("score") or 0) for j in ranked if isinstance(j, dict)]
        rows.append({"q": q, "secs": secs, "shown": len(ranked), "strong": sum(f >= 70 for f in fits), "error": err})
    feeds = feed_sizes(sources)
    return {"date": dt.date.today().isoformat(), "rows": rows, "feeds": feeds, "total": sum(feeds.values())}


def compare(now: dict, prev: dict | None) -> list[str]:
    alerts = [f"CRASH: {r['q']} ({r['error']})" for r in now["rows"] if r["error"]]
    alerts += [f"SLOW: {r['q']} took {r['secs']}s" for r in now["rows"] if r["secs"] > SLOW_S]
    alerts += [f"EMPTY SEARCH: {r['q']}" for r in now["rows"] if not r["shown"] and not r["error"]]
    if prev:
        before = {r["q"]: r for r in prev.get("rows", [])}
        for r in now["rows"]:
            b = before.get(r["q"])
            if b and b["strong"] >= 4 and r["strong"] < b["strong"] / 2:
                alerts.append(f"DROP: {r['q']} 70%+ matches {b['strong']} -> {r['strong']}")
        for k, n in prev.get("feeds", {}).items():
            m = now["feeds"].get(k, 0)
            if n >= 20 and m < n / 3:
                alerts.append(f"FEED DOWN: {k} {n} -> {m} jobs")
    return alerts


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    prevs = sorted(glob.glob(os.path.join(OUT, "*.json")))
    prev = json.load(open(prevs[-1])) if prevs else None
    now = run()
    alerts = compare(now, prev)
    now["alerts"] = alerts
    base = os.path.join(OUT, now["date"])
    with open(base + ".json", "w") as f:
        json.dump(now, f, indent=1)
    lines = [f"# Job Elf daily check {now['date']}", "",
             f"**{'⚠️ ' + str(len(alerts)) + ' alerts' if alerts else '✅ all good'}** · index {now['total']:,} jobs", ""]
    lines += [f"- {a}" for a in alerts] + ["", "| search | shown | 70%+ | secs |", "|---|---:|---:|---:|"]
    lines += [f"| {r['q']} | {r['shown']} | {r['strong']} | {r['secs']} |" for r in now["rows"]]
    with open(base + ".md", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[:4 + len(alerts)]))
    return 1 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
