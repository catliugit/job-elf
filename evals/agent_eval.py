"""Job Elf whole-agent accuracy eval: 5,000 deterministic scenarios, run in-process, strict automatic checks.

    cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py [--workers 6] [--run baseline]
        [--sample N] [--only CHECK[,CHECK]] [--shard i/n] [--fresh] [--report-only] [--no-serial-latency]

Drives agent.route_message(text, sender) directly (fresh sender per scenario), booted like evals/regression/run_regression.py
(saves, index refreshes and visa downloads disabled; data/index_cache.json read-only). Parallel: one process per worker.
Resumable: every finished scenario is appended to evals/agent_eval/runs/<run>/results.jsonl; rerun the same command to
continue. Writes evals/agent_eval/LAST_RUN.md + LAST_RUN.json (full runs) and PREV_RUN.json (the run it is compared with).
Latency: a reply that is slow while 6 processes share the machine is re-timed alone (single process) before it can fail.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import logging
import multiprocessing
import os
import random
import re
import sys
import time
import traceback
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(HERE, "agent_eval")
sys.path.insert(0, HERE)

CHECK_ORDER = ["no_crash", "latency", "no_fallthrough", "understood", "place_echo", "location", "role", "level", "gap_none",
               "buttons", "recruiters_links", "recruiters_match", "events_date", "events_link", "events_time", "events_where",
               "events_relevance", "events_dupes"]
_W: dict = {}


# ------------------------------------------------------------------------------------------------ worker side
def boot() -> None:
    sys.path[:0] = [ROOT, HERE]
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
    import agent_eval_checks as C
    import agent_eval_data as D
    C.geo()
    C.truth_labels()
    _W.update(agent=agent, C=C, D=D, places={p["key"]: p for p in D.PLACES}, today=dt.date.today())


def excerpt(reply: dict | None, jobs: list[dict]) -> str:
    if not reply:
        return ""
    t = re.sub(r"\s+", " ", f"{reply.get('title', '')} | {reply.get('text', '')}")[:260]
    js = " || ".join(f"{j['title']} @ {j['loc']}" for j in jobs[:3])
    return t + (f"  JOBS: {js}" if js else "")


def run_scenario(scn: dict) -> dict:
    agent, C, D, places = _W["agent"], _W["C"], _W["D"], _W["places"]
    sender = f"ae-{scn['id']}"
    agent.forget_sender(sender)
    recs: list[dict] = []
    turns_log: list[dict] = []
    job_stats: dict = defaultdict(lambda: [0, 0])
    role = D.ROLES.get(scn["role"]) if scn["turns"][0]["kind"] != "intake_place" else None
    place = places[scn["place"]]
    level, has_cv = scn.get("level"), False
    place_known = scn["turns"][0]["kind"] != "intake_place"
    role_known = scn["turns"][0]["kind"] != "intake_place"
    last_scope: dict = {}
    had_search = False
    intake_failed = False

    def rec(check, ok, sig="", detail="", ti=0, say="", reply=None, jobs=()):
        recs.append({"check": check, "ok": bool(ok), "sig": "" if ok else sig, "detail": "" if ok else str(detail)[:300],
                     "turn": ti, "say": say[:140], "ex": "" if ok else excerpt(reply, list(jobs))})

    for ti, turn in enumerate(scn["turns"]):
        say, kind, upd = turn["say"], turn["kind"], turn.get("intent") or {}
        prev_role, prev_place, prev_known = role, place, place_known
        if upd.get("reset"):
            role, place_known, role_known, had_search, level = None, False, False, False, None
        if "role" in upd:
            role, role_known = D.ROLES[upd["role"]], True
        if "place" in upd:
            place, place_known = places[upd["place"]], True
        if "level" in upd and upd["level"]:
            level = upd["level"]
        if kind == "cv":
            has_cv = True
        t0, c0 = time.perf_counter(), time.process_time()
        try:
            reply = agent.route_message(say, sender)
            exc = None
        except Exception as e:  # noqa: BLE001
            reply, exc = None, f"{type(e).__name__}: {e} | {traceback.format_exc(limit=3)[-300:]}"
        dt_s, cpu = time.perf_counter() - t0, time.process_time() - c0
        ok, sig, det = C.check_no_crash("" if exc else C.reply_text(reply) + C.card_text(reply), exc)
        rec("no_crash", ok, sig, det, ti, say, reply)
        if exc:
            turns_log.append({"say": say[:140], "kind": kind, "error": exc[:200], "dt": round(dt_s, 2)})
            break
        rec("latency", dt_s < C.LATENCY_MAX_S, "slow_reply", f"{dt_s:.1f}s wall / {cpu:.1f}s cpu (limit {C.LATENCY_MAX_S:.0f}s)", ti, say, reply)
        ok, sig, det = C.check_no_fallthrough(reply)
        rec("no_fallthrough", ok, sig, det, ti, say, reply)
        # the guided intake may ask for more (experience, skills): answer plainly so the search itself gets judged
        extra = 0
        while kind in {"search", "intake_role", "change_role", "change_city"} and extra < 3 and place_known and role \
                and re.search(r"Step \d+ · (?!Place|Job)", C.reply_text(reply)):
            blob = C.reply_text(reply)
            ans = ("0-1 years" if level == "entry" else "5+ years" if level == "senior" else "2-4 years") \
                if re.search(r"experience", blob, re.I) else "skip"
            extra += 1
            t0, c0 = time.perf_counter(), time.process_time()
            try:
                reply = agent.route_message(ans, sender)
            except Exception as e:  # noqa: BLE001
                rec("no_crash", False, "exception", f"{type(e).__name__}: {e}", ti, ans)
                break
            dt_s, cpu = time.perf_counter() - t0, time.process_time() - c0
            rec("latency", dt_s < C.LATENCY_MAX_S, "slow_reply", f"{dt_s:.1f}s wall / {cpu:.1f}s cpu (limit {C.LATENCY_MAX_S:.0f}s)", ti, ans, reply)
            ok, sig, det = C.check_no_fallthrough(reply)
            rec("no_fallthrough", ok, sig, det, ti, ans, reply)
        text = C.reply_text(reply)
        card = C.card_text(reply)
        jobs = C.shown_jobs(reply)
        st = agent._get_state(sender)
        raw = {(j.get("url"), j.get("title")): j.get("location") for j in (st.get("ranked") or [])}
        ok, sig, det = C.check_buttons(reply)
        rec("buttons", ok, sig, det, ti, say, reply)
        turns_log.append({"say": say[:140], "kind": kind, "title": str(reply.get("title", ""))[:100], "dt": round(dt_s, 2),
                          "cpu": round(cpu, 2), "text": re.sub(r"\s+", " ", str(reply.get("text", "")))[:260],
                          "jobs": [{"t": j["title"], "c": j["company"], "l": j["loc"], "u": j["url"]} for j in jobs[:6]],
                          "n_events": len(C.shown_events(reply)),
                          "events": [{"t": e["title"], "when": e["when"], "where": e["where"], "u": e["url"]} for e in C.shown_events(reply)[:8]],
                          "recruiters": [{"label": r["label"], "u": r["url"]} for r in C.recruiter_links(reply)[:10]],
                          "md_links": ([{"label": m.group(1), "u": m.group(2)} for m in
                                        re.finditer(r"\[([^\]]{3,160})\]\((https?://[^)\s]+)\)",
                                                    re.split(r"At the employers on your list", str(reply.get("text", "")))[0])][:12]
                                       if kind in {"events", "recruiters"} else [])})

        if kind in {"back", "start_over", "cv"}:
            continue
        searching = kind in {"search", "intake_role", "change_role", "change_city", "more"}
        if kind == "intake_place":
            asks_role = bool(re.search(r"Step \d+ · Job|what \*{0,2}job|which job|what (?:role|kind of job)|what (?:are you|do you) (?:looking|want)",
                                       text + card, re.I)) and not jobs
            if not asks_role:
                intake_failed = True
                asks_place = bool(re.search(r"Step \d+ · Place|where do you want", text + card, re.I))
                rec("understood", False, f"{'place_not_understood' if asks_place else 'intake_no_role_question'}:{place['cat']}",
                    f"title={reply.get('title')!r} text={str(reply.get('text', ''))[:140]!r}", ti, say, reply, jobs)
            else:
                rec("understood", True, ti=ti)
            ok, sig, det = C.place_echo(place, say, reply)
            rec("place_echo", ok, sig, det, ti, say, reply)
            continue
        if kind == "events":
            ok, sig, det = C.place_echo(place, say, reply) if place_known else (True, "", "")
            rec("place_echo", ok, sig, det, ti, say, reply)
            for chk, ok, sig, det in C.check_events(reply, role, place, _W["today"]):
                rec(chk, ok, sig, det, ti, say, reply)
            continue
        if kind == "recruiters":
            links = C.recruiter_links(reply)
            if C.all_links(reply):
                ok, sig, det = C.check_recruiter_links(reply)
                rec("recruiters_links", ok, sig, det, ti, say, reply)
            if links and role and place_known:
                ok, sig, det = C.check_recruiter_match(reply, place, role)
                rec("recruiters_match", ok, sig, det, ti, say, reply)
            continue
        if not searching or not (role and place_known) or (intake_failed and kind == "intake_role"):
            continue
        # ---- a search-type turn
        ambiguous = place["kind"] == "ambig"
        scope = C.widened_scope(str(reply.get("title", "")) + "\n" + str(reply.get("text", ""))) if kind != "more" else last_scope
        if kind != "more":
            last_scope = scope
        if jobs:
            had_search = True
            ok, sig, det = C.place_echo(place, say, reply)
            rec("place_echo", ok, sig, det, ti, say, reply, jobs)
            rec("understood", True, ti=ti)
            bad_loc, bad_role, bad_lvl, unv = [], [], [], 0
            for j in jobs:
                rawloc = raw.get((j["url"], j["title"])) or j["loc"]
                verdict, why = C.location_verdict(place, C.label_for(rawloc), j, scope)
                job_stats["location"][0] += 1
                if verdict == "unverifiable":
                    unv += 1
                    job_stats["unverifiable"][0] += 1
                if verdict == "out":
                    job_stats["location"][1] += 1
                    bad_loc.append((j, rawloc, why))
                job_stats["role"][0] += 1
                if not re.search(role["family"], j["title"], re.I):
                    job_stats["role"][1] += 1
                    bad_role.append(j)
                job_stats["level"][0] += 1
                if (level == "entry" and C.SENIOR_RE.search(j["title"])) or (level == "senior" and C.JUNIOR_RE.search(j["title"])):
                    job_stats["level"][1] += 1
                    bad_lvl.append(j)
            if bad_loc:
                sigs = Counter(w for _, _, w in bad_loc)
                sg = sigs.most_common(1)[0][0]
                rec("location", False, f"{place['kind']}/{place['cat']}:{re.sub(r'[0-9]+mi', 'Nmi', sg)}",
                    "; ".join(f"{j['title'][:40]!r} @ {rl!r} [{w}]" for j, rl, w in bad_loc[:3]), ti, say, reply, jobs)
            else:
                rec("location", True, ti=ti)
            ok, sig, det = C.check_role(role, jobs, remote_asked=place['kind'] == 'remote')
            rec("role", ok, sig, det, ti, say, reply, jobs)
            ok, sig, det = C.check_level(level, jobs)
            rec("level", ok, sig, det, ti, say, reply, jobs)
            ok, sig, det = C.check_gap(card, has_cv)
            rec("gap_none", ok, sig, det, ti, say, reply, jobs)
        else:
            if kind == "more":
                continue
            asked = bool(C.QUESTION_RE.search(text + card))
            none = bool(C.NONE_RE.search(text + card))
            ok = none or (asked and (ambiguous or place["kind"] in {"city", "region", "country"} and False))
            ok = ok or (asked and ambiguous)
            if not ok:
                sig = "asked_instead_of_search" if asked else "silent_empty_reply"
                rec("understood", False, f"{sig}:{place['cat']}", f"title={reply.get('title')!r} text={str(reply.get('text', ''))[:160]!r}", ti, say, reply)
                if kind in {"change_role", "change_city"}:  # the agent kept the old search: judge later turns against it
                    role, place, place_known = prev_role, prev_place, prev_known
            else:
                rec("understood", True, ti=ti)
            ok, sig, det = C.place_echo(place, say, reply)
            rec("place_echo", ok, sig, det, ti, say, reply)
    return {"id": scn["id"], "style": scn["style"], "group": scn["group"], "place_cat": scn["place_cat"],
            "recs": recs, "turns": turns_log, "job_stats": dict(job_stats)}


# ------------------------------------------------------------------------------------------------ parent side
def scn_hash(scns) -> str:
    return hashlib.md5(json.dumps([s["id"] for s in scns]).encode()).hexdigest()[:8]


def load_done(path: str) -> dict[str, dict]:
    done: dict[str, dict] = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    done[r["id"]] = r
                except (ValueError, KeyError):
                    continue
    return done


GATE_N, GATE_SEED, GATE_MAX_WORKERS = 1000, 1000, 3


def gate_subset(all_scns: list[dict], n: int = GATE_N) -> list[dict]:
    """Fixed, deterministic, stratified subset: proportional per style (largest remainder), balanced across place
    categories inside each style by round-robin. The same 1,000 ids come out every time for the same scenario file."""
    rng = random.Random(GATE_SEED)
    by_style: dict = defaultdict(list)
    for s in sorted(all_scns, key=lambda x: x["id"]):
        by_style[s["style"]].append(s)
    total = len(all_scns)
    quota = {k: n * len(v) / total for k, v in by_style.items()}
    take = {k: int(q) for k, q in quota.items()}
    for k in sorted(quota, key=lambda k: (-(quota[k] - take[k]), k))[: n - sum(take.values())]:
        take[k] += 1
    picked: list[dict] = []
    for style in sorted(by_style):
        cats: dict = defaultdict(list)
        for s in by_style[style]:
            cats[s["place_cat"]].append(s)
        for c in cats.values():
            rng.shuffle(c)
        order = []
        while any(cats.values()):
            for cat in sorted(cats):
                if cats[cat]:
                    order.append(cats[cat].pop())
        picked += order[: take[style]]
    return sorted(picked, key=lambda s: s["id"])


def select(all_scns: list[dict], args) -> list[dict]:
    scns = all_scns
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        return [s for s in all_scns if s["id"] in want]
    if args.gate:
        return gate_subset(all_scns)
    if args.sample:
        rng = random.Random(7)
        by_style: dict = defaultdict(list)
        for s in scns:
            by_style[s["style"]].append(s)
        picked: list[dict] = []
        for st in sorted(by_style):  # stratified by style, proportional, at least 1
            k = max(1, round(args.sample * len(by_style[st]) / len(scns)))
            picked += rng.sample(by_style[st], min(k, len(by_style[st])))
        scns = sorted(picked, key=lambda s: s["id"])[: args.sample]
    if args.shard:
        i, n = (int(x) for x in args.shard.split("/"))
        scns = [s for k, s in enumerate(scns) if k % n == i]
    return scns


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 2))
    ap.add_argument("--run", default="current", help="run name (results kept in evals/agent_eval/runs/<run>/)")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--only", default="", help="comma-separated checks to record")
    ap.add_argument("--shard", default="", help="i/n")
    ap.add_argument("--fresh", action="store_true", help="discard saved results for this run name")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--no-serial-latency", action="store_true")
    ap.add_argument("--ids", default="", help="comma-separated scenario ids to run (e.g. ae0264,ae0362)")
    ap.add_argument("--gate", action="store_true",
                    help="fixed stratified 1,000-scenario subset, max 3 workers, results in runs/gate (for release gates)")
    ap.add_argument("--parser", action="store_true",
                    help="score the product's location parser against evals/location_truth.json (no agent run)")
    ap.add_argument("--misses", type=int, default=0, help="with --parser: print the top N misses per level")
    args = ap.parse_args()
    if args.parser:
        return parser_mode(args.misses)
    if args.gate:
        args.workers = min(args.workers, GATE_MAX_WORKERS)
        if args.run == "current":
            args.run = "gate"
    import agent_eval_scenarios as S
    all_scns = S.load() if os.path.isfile(S.OUT) else S.build()
    scns = select(all_scns, args)
    run_dir = os.path.join(OUT_DIR, "runs", args.run)
    os.makedirs(run_dir, exist_ok=True)
    path = os.path.join(run_dir, "results.jsonl")
    if args.fresh and os.path.isfile(path):
        os.remove(path)
    done = load_done(path)
    todo = [s for s in scns if s["id"] not in done]
    started = time.time()
    print(f"{len(scns)} scenarios selected, {len(done)} already done, {len(todo)} to run, {args.workers} workers", flush=True)
    if todo and not args.report_only:
        ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers, mp_context=ctx, initializer=boot) as ex, \
                open(path, "a", encoding="utf-8") as fh:
            futs = {ex.submit(run_scenario, s): s for s in todo}
            for i, fut in enumerate(concurrent.futures.as_completed(futs), 1):
                s = futs[fut]
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001
                    r = {"id": s["id"], "style": s["style"], "group": s["group"], "place_cat": s["place_cat"], "turns": [],
                         "job_stats": {}, "recs": [{"check": "no_crash", "ok": False, "sig": "worker_died", "detail": repr(e)[:200],
                                                    "turn": 0, "say": "", "ex": ""}]}
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                fh.flush()
                done[r["id"]] = r
                if i % 100 == 0:
                    el = time.time() - started
                    print(f"  {i}/{len(todo)} done, {el:.0f}s, eta {el / i * (len(todo) - i):.0f}s", flush=True)
    results = [done[s["id"]] for s in scns if s["id"] in done]
    if not args.no_serial_latency and not args.report_only:
        retime_serial(results, {s["id"]: s for s in scns}, path)
    full = not (args.sample or args.shard or args.only or args.gate or args.ids)
    write_report(results, scns, args, time.time() - started, full)


def parser_mode(misses: int) -> None:
    """Weighted accuracy of the product's location parser (geo.normalize) against the answer key, skipping rows the key marks
    low-confidence or unknown. Same scoring as evals/score_locations.py; also writes evals/agent_eval/PARSER.json."""
    sys.path[:0] = [ROOT]
    os.chdir(ROOT)
    import score_locations as SL
    res = SL.score(SL.parse_after, misses)
    res["when"] = time.strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "PARSER.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    w = res["weights"]
    print("Location parser accuracy vs evals/location_truth.json (weighted by job count n):")
    for k in ("country", "admin1", "city"):
        print(f"  {k}: {res[k]}%  (weight {w[k]})")


def retime_serial(results: list[dict], by_id: dict, path: str) -> None:
    """A reply over the limit while workers shared the CPUs is re-timed alone; the serial time decides the check."""
    slow = [r for r in results if any(x["check"] == "latency" and not x["ok"] and "serial" not in x["detail"] for x in r["recs"])]
    if not slow:
        return
    print(f"re-timing {len(slow)} scenarios with slow replies, single process", flush=True)
    boot()
    changed = 0
    for r in slow[:300]:
        again = run_scenario(by_id[r["id"]])
        new_lat = {x["turn"]: x for x in again["recs"] if x["check"] == "latency"}
        for x in r["recs"]:
            if x["check"] == "latency" and not x["ok"] and x["turn"] in new_lat:
                n = new_lat[x["turn"]]
                x.update(ok=n["ok"], sig="" if n["ok"] else "slow_reply", detail=("serial: " + n["detail"]) if not n["ok"] else "")
                changed += 1
                if n["ok"]:
                    x["detail"] = ""
                    x["serial_recovered"] = True
    with open(path, "w", encoding="utf-8") as fh:  # persist the re-timed latency records
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"  re-timed {changed} slow replies", flush=True)


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "n/a"


def write_report(results: list[dict], scns: list[dict], args, elapsed: float, full: bool) -> None:
    only = {c.strip() for c in args.only.split(",") if c.strip()}
    by_check = defaultdict(lambda: [0, 0])
    fails: list[dict] = []
    per_scn_fail: dict[str, list[str]] = {}
    job_totals: dict = defaultdict(lambda: [0, 0])
    lat = []
    sums = {"scenarios": len(results), "turns": 0}
    by_style = defaultdict(lambda: [0, 0])
    by_cat = defaultdict(lambda: [0, 0])
    by_group = defaultdict(lambda: [0, 0])
    loc_by_cat = defaultdict(lambda: [0, 0])
    serial_recovered = 0
    for r in results:
        sums["turns"] += len(r["turns"])
        lat += [t["dt"] for t in r["turns"] if "dt" in t]
        bad_checks = []
        for x in r["recs"]:
            if only and x["check"] not in only:
                continue
            by_check[x["check"]][0 if x["ok"] else 1] += 1
            serial_recovered += bool(x.get("serial_recovered"))
            if x["check"] == "location":
                loc_by_cat[r["place_cat"]][0 if x["ok"] else 1] += 1
            if not x["ok"]:
                bad_checks.append(x["check"])
                fails.append({"id": r["id"], "style": r["style"], "group": r["group"], "place_cat": r["place_cat"], **x})
        for k, (n, b) in (r.get("job_stats") or {}).items():
            job_totals[k][0] += n
            job_totals[k][1] += b
        ok = not bad_checks
        for tbl, key in ((by_style, r["style"]), (by_cat, r["place_cat"]), (by_group, r["group"])):
            tbl[key][0 if ok else 1] += 1
        if bad_checks:
            per_scn_fail[r["id"]] = sorted(set(bad_checks))
    clusters: dict = defaultdict(list)
    for f in fails:
        clusters[(f["check"], f["sig"])].append(f)
    top = sorted(clusters.items(), key=lambda kv: -len(kv[1]))
    n_scn = len(results)
    n_pass = n_scn - len(per_scn_fail)
    lat.sort()
    labels_info = __import__("agent_eval_checks").truth_labels()[1]
    summary = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"), "run": args.run, "full": full, "gate": bool(args.gate), "elapsed_s": round(elapsed, 1),
        "scenarios": n_scn, "scenarios_passed": n_pass, "scenario_pass_rate": round(n_pass / n_scn, 4) if n_scn else 0,
        "turns": sums["turns"], "location_truth": labels_info,
        "latency_p50_s": lat[len(lat) // 2] if lat else 0, "latency_p95_s": lat[int(len(lat) * .95)] if lat else 0,
        "latency_max_s": lat[-1] if lat else 0, "latency_recovered_serial": serial_recovered,
        "by_check": {c: {"pass": by_check[c][0], "fail": by_check[c][1],
                         "rate": round(by_check[c][0] / (by_check[c][0] + by_check[c][1]), 4)} for c in CHECK_ORDER if c in by_check},
        "job_level": {k: {"jobs": v[0], "bad": v[1]} for k, v in sorted(job_totals.items())},
        "by_style": {k: {"scenarios": sum(v), "passed": v[0]} for k, v in sorted(by_style.items())},
        "by_place_cat": {k: {"scenarios": sum(v), "passed": v[0]} for k, v in sorted(by_cat.items())},
        "by_role_group": {k: {"scenarios": sum(v), "passed": v[0]} for k, v in sorted(by_group.items())},
        "location_by_place_cat": {k: {"replies": sum(v), "pass": v[0]} for k, v in sorted(loc_by_cat.items())},
        "clusters": [{"check": k[0], "sig": k[1], "count": len(v), "scenarios": len({f["id"] for f in v}),
                      "examples": [{"id": f["id"], "say": f["say"], "detail": f["detail"], "reply": f["ex"]} for f in v[:3]],
                      "root_cause_hint": hint(k[0], k[1])} for k, v in top],
        "failed_ids": per_scn_fail,
        "filters": {"sample": args.sample, "only": args.only, "shard": args.shard},
    }
    # compare with the previous full run
    stem = "GATE" if args.gate else "RUN"
    latest = os.path.join(OUT_DIR, f"LAST_{stem}.json" if (full or args.gate) else "LAST_RUN_partial.json")
    prev_path = os.path.join(OUT_DIR, f"PREV_{stem}.json" if (full or args.gate) else "PREV_RUN_partial.json")
    prev = None
    if os.path.isfile(latest):
        with open(latest, encoding="utf-8") as fh:
            old = json.load(fh)
        if old.get("run") != args.run or old.get("when") != summary["when"]:
            prev = old
            if old.get("run") != args.run or True:
                with open(prev_path, "w", encoding="utf-8") as fh:
                    json.dump(old, fh, ensure_ascii=False)
    elif os.path.isfile(prev_path):
        with open(prev_path, encoding="utf-8") as fh:
            prev = json.load(fh)
    summary["diff"] = diff(summary, prev) if prev else None
    with open(latest, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    md = render_md(summary, pct)
    with open(latest.replace(".json", ".md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    print("\n".join(md.splitlines()[:40]))


HINTS = {
    "location": "agent.py search flow + places.py/geo.py in_city/in_country filters; widening in agent._near_cities/_localize_ring",
    "role": "matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter",
    "level": "matcher.py level handling (senior/entry penalties) and agent intake level parsing",
    "understood": "agent.py intent parsing (_find_location / role+place extraction) and route_message",
    "place_echo": "agent.py reply text/title builders (cards.py headings) that name the searched place",
    "gap_none": "matcher.py/cards.py skill-gap text for users with no CV",
    "buttons": "cards.py button_rows / QUICK_ACTIONS (cap per card)",
    "recruiters_links": "extras.py contacts_for_jobs / role_recruiters (links are search pages, not people or agency pages)",
    "recruiters_match": "extras.py role_recruiters link builder (city/role terms)",
    "events_date": "events_live.py / events_sources.py window and date parsing",
    "events_time": "events_live.py parse_luma/parse_eventbrite (time missing)",
    "events_where": "events_live.py venue/online fields",
    "events_relevance": "events_live.py topic_for / events_sources.py relevance filter",
    "events_dupes": "events_live.py dedupe across Luma/Eventbrite",
    "latency": "sources.search_index scan + agent search pipeline (heavy place filter / ranking)",
    "no_crash": "agent.route_message exception path",
    "no_fallthrough": "agent.route_message fallback branch",
}


def hint(check: str, sig: str) -> str:
    h = HINTS.get(check, "")
    if check == "location" and "other_country" in sig:
        h = "places.in_country / sources location filter let other countries in (see docs/qa-2026-12-14/location-root-causes.md #1-6, #14)"
    elif check == "location" and "remote" in sig:
        h = "remote jobs passing on-site filters or wrong remote scope: places.remote_open_to (root cause #5, #14, #15)"
    elif check == "location" and "same_country" in sig:
        h = "widening/ring: agent._near_cities/_localize_ring, matcher.distance_adj (root causes #1-4, #26)"
    return h


def diff(cur: dict, prev: dict) -> dict:
    d = {"prev_run": prev.get("run"), "prev_when": prev.get("when"),
         "scenario_pass_rate": [prev.get("scenario_pass_rate"), cur["scenario_pass_rate"]], "by_check": {}, "clusters": []}
    for c, v in cur["by_check"].items():
        p = (prev.get("by_check") or {}).get(c)
        d["by_check"][c] = [p["rate"] if p else None, v["rate"]]
    pf, cf = prev.get("failed_ids") or {}, cur["failed_ids"]
    d["fixed"], d["newly_failing"] = len(set(pf) - set(cf)), len(set(cf) - set(pf))
    d["fixed_ids"], d["newly_failing_ids"] = sorted(set(pf) - set(cf))[:10], sorted(set(cf) - set(pf))[:10]
    pc = {(c["check"], c["sig"]): c["count"] for c in prev.get("clusters") or []}
    cc = {(c["check"], c["sig"]): c["count"] for c in cur["clusters"]}
    for k in sorted(set(pc) | set(cc), key=lambda k: -abs(cc.get(k, 0) - pc.get(k, 0)))[:15]:
        d["clusters"].append({"check": k[0], "sig": k[1], "before": pc.get(k, 0), "after": cc.get(k, 0)})
    return d


def render_md(s: dict, pct) -> str:
    L = [f"# Job Elf agent eval · run `{s['run']}` · {s['when']}", ""]
    L += [f"**Scenario pass rate: {s['scenarios_passed']}/{s['scenarios']} = {100 * s['scenario_pass_rate']:.1f}%** "
          f"(a scenario passes only if every check on every turn passes) · {s['turns']} turns · {s['elapsed_s']:.0f}s wall"
          + ("" if s["full"] else "  _(GATE run: fixed stratified 1,000 subset)_" if s.get("gate") else "  _(PARTIAL run: sample/only/shard)_"), "",
          f"Latency per reply (with parallel workers): p50 {s['latency_p50_s']}s · p95 {s['latency_p95_s']}s · max {s['latency_max_s']}s; "
          f"{s['latency_recovered_serial']} slow replies passed when re-timed alone. Location answer key: {s['location_truth']}", "",
          "## Per-check pass rates (one record per applicable reply)", "", "| check | pass | fail | pass rate |", "|---|---:|---:|---:|"]
    for c, v in s["by_check"].items():
        L.append(f"| {c} | {v['pass']} | {v['fail']} | {100 * v['rate']:.1f}% |")
    jl = s["job_level"]
    if jl:
        L += ["", "Job-level accuracy (every shown job): " + " · ".join(
            f"{k} {pct(v['jobs'] - v['bad'], v['jobs'])} of {v['jobs']}" for k, v in jl.items() if k in ("location", "role", "level")),
              f"Jobs with unverifiable location (no coordinates or unknown place; counted as pass): {jl.get('unverifiable', {}).get('jobs', 0)}"]
    L += ["", "## Top 15 failure clusters (check : root signature)", ""]
    for i, c in enumerate(s["clusters"][:15], 1):
        L += [f"### {i}. `{c['check']}` : `{c['sig']}` · {c['count']} failed replies in {c['scenarios']} scenarios",
              f"Likely root cause: {c['root_cause_hint']}"]
        for e in c["examples"]:
            L += [f"- `{e['id']}` say: “{e['say']}”", f"  - {e['detail'][:220]}", f"  - reply: {e['reply'][:300]}"]
        L.append("")
    L += ["## Scenario pass rate by style", "", "| style | scenarios | passed | rate |", "|---|---:|---:|---:|"]
    for k, v in s["by_style"].items():
        L.append(f"| {k} | {v['scenarios']} | {v['passed']} | {pct(v['passed'], v['scenarios'])} |")
    L += ["", "## Scenario pass rate by place category", "", "| place category | scenarios | passed | rate | location-check pass |", "|---|---:|---:|---:|---:|"]
    for k, v in s["by_place_cat"].items():
        lc = s["location_by_place_cat"].get(k)
        L.append(f"| {k} | {v['scenarios']} | {v['passed']} | {pct(v['passed'], v['scenarios'])} | {pct(lc['pass'], lc['replies']) if lc else 'n/a'} |")
    L += ["", "## Scenario pass rate by role group", "", "| group | scenarios | passed | rate |", "|---|---:|---:|---:|"]
    for k, v in s["by_role_group"].items():
        L.append(f"| {k} | {v['scenarios']} | {v['passed']} | {pct(v['passed'], v['scenarios'])} |")
    d = s.get("diff")
    L += ["", "## Diff against previous run", ""]
    if not d:
        L.append("No previous run to compare with (this is the baseline).")
    else:
        a, b = d["scenario_pass_rate"]
        L += [f"Previous: run `{d['prev_run']}` at {d['prev_when']}. Scenario pass rate {100 * (a or 0):.1f}% -> {100 * b:.1f}%. "
              f"Fixed {d['fixed']} scenarios, newly failing {d['newly_failing']}.", "", "| check | before | after |", "|---|---:|---:|"]
        for c, (x, y) in d["by_check"].items():
            L.append(f"| {c} | {'n/a' if x is None else f'{100 * x:.1f}%'} | {100 * y:.1f}% |")
        L += ["", "Biggest cluster movements:", "", "| check : signature | before | after |", "|---|---:|---:|"]
        L += [f"| {c['check']} : {c['sig']} | {c['before']} | {c['after']} |" for c in d["clusters"]]
    L += ["", "Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: "
          f"`evals/agent_eval/runs/{s['run']}/results.jsonl`.", ""]
    return "\n".join(L)


if __name__ == "__main__":
    main()
