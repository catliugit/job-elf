"""Job Elf regression suite: 500 deterministic conversations, run in-process, strict automatic checks.

    cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py [--workers 6] [--limit N]
        [--family typo] [--id freetext-001]

Drives agent.route_message(text, sender) directly (a button tap is the JSON {"action":..,"value":..} string ASI:One
sends). Real sources: the cached index in data/ (read-only) + live free feeds. Nothing is written outside
evals/regression/: snapshot saves, index refreshes and visa downloads are disabled in every worker.
Parallel: one process per worker (separate agent state + GIL, so latency stays honest); unique sender per scenario.
Writes LAST_RUN.md (report), LAST_RUN.json (summary) and LAST_RUN_failures.json (every failed check).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import logging
import multiprocessing
import os
import re
import sys
import time
import traceback
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
LATENCY_MAX_S = 12.0
FIT_MAX, TITLE_ONLY_FIT_MAX = 92, 86
CHECK_ORDER = ["no_crash", "identity", "latency", "card_valid", "on_topic", "understood", "role_family", "location",
               "widen_note", "level", "one_per_company", "more_no_repeat", "fit_cap", "why_skills", "currency",
               "honest_none", "sponsors_rule", "top10_rule", "state_kept", "intake_kept", "stale_safe", "malformed_safe"]

_W: dict = {}  # per-worker globals


# --------------------------------------------------------------------------------------------- worker side
def _boot() -> None:
    sys.path[:0] = [ROOT, HERE]
    os.chdir(ROOT)
    logging.disable(logging.WARNING)  # the agent logs every search; keep worker output quiet
    import sources
    sources.save_snapshot = lambda *a, **k: None       # never write data/index_cache.json
    sources.refresh_index = lambda *a, **k: 0          # no background index refresh
    sources.start_background_index = lambda *a, **k: None
    sources.warm_up = lambda *a, **k: None
    sources.load_snapshot()
    sources.set_enabled(True)
    import visa
    visa.download = lambda *a, **k: False              # never touch data/visa_sponsors.csv
    visa.start_background = lambda *a, **k: None
    visa.load_csv()
    import agent  # noqa: F401  (loads .env read-only, like the live agent)
    import checks
    import scenarios
    _W.update(agent=agent, sources=sources, checks=checks, scenarios=scenarios,
              roles={r["role"]: r for r in scenarios.ROLES}, places={p["key"]: p for p in scenarios.PLACES + [scenarios.ANYWHERE]})
    with sources._LOCK:
        pool = [j for f in sources._FEEDS.values() for j in f.get("jobs") or []]
    _W["pool"] = [(str(j.get("title", "")), str(j.get("location", "")), str(j.get("created", ""))) for j in pool]


# a recruiter / talent-acquisition listing is a different job, never a live job for the role asked (matches the agent
# eval's recruiter_listing rule): "Senior Recruitment Consultant - Doctors Division" does not disprove "no doctor jobs"
_RECRUITER_LISTING_RE = re.compile(r"\brecruit(?:er|ers|ing|ment)\b|talent acquisition|\bsourcer\b|headhunter", re.I)


def _oracle(role: str, place: dict, level: str | None, city_only: bool = False, commute_miles: int | None = None
            ) -> list[str]:
    """Index jobs whose title contains every word of the role, in the place, level-ok and posted <= 21 days ago.
    If any exist, 'no live jobs' is not true. With commute_miles (a '70% fit' claim for a city), a job known to be
    further than that from the city doesn't count: distance is part of the fit (matcher.distance_adj)."""
    ck = _W["checks"]
    words = [w for w in re.findall(r"[a-z]+", role.lower()) if len(w) > 1]
    phrase = re.compile(r"\b" + r"[\s-]+".join(re.escape(w) for w in words) + r"s?\b", re.I)  # the exact title phrase
    out = []
    wants_recruiter = bool(_RECRUITER_LISTING_RE.search(role))
    for title, loc, created in _W["pool"]:
        if not phrase.search(title):
            continue
        if not wants_recruiter and _RECRUITER_LISTING_RE.search(title):
            continue
        if not ck.fresh_enough(created) or not ck.oracle_level_ok(level, title, role):
            continue
        if place["kind"] != "remote" and ck.REMOTE_RE.search(loc) and not ck.countries_in(re.sub(r"(?i)remote", "", loc)):
            continue  # a remote-only job does not disprove 'none in <city/country>'
        if city_only and place["kind"] == "city":
            if not ck.city_in(loc, place["city"]):
                continue
        elif ck.location_verdict(loc, place, True)[0] != "ok":
            continue
        if commute_miles and place["kind"] == "city":
            import places as _places
            miles = _places.miles_between(loc, place["city"])
            if miles is not None and miles > commute_miles:
                continue
        out.append(f"{title} @ {loc}")
        if len(out) >= 3:
            break
    return out


def run_scenario(scn: dict) -> dict:
    agent, ck = _W["agent"], _W["checks"]
    sender = f"reg-{scn['id']}"
    agent.forget_sender(sender)
    results: list[dict] = []
    turns_log: list[dict] = []
    intent = dict(scn["intent"])
    role = _W["roles"].get(intent.get("role") or "")
    place = _W["places"].get(intent.get("place") or "")
    level, skills = intent.get("level"), list(intent.get("skills") or [])
    cv_text = ""
    pages_seen: set = set()
    widened = False
    had_results = had_search = False
    full_cache: dict = {}

    def rec(check, ok, detail="", ti=0, say=""):
        results.append({"check": check, "ok": bool(ok), "detail": "" if ok else str(detail)[:300], "turn": ti,
                        "say": say[:120]})

    for ti, turn in enumerate(scn["turns"]):
        say, kind = turn["say"], turn["kind"]
        upd = turn.get("intent") or {}
        if "role" in upd:
            role = _W["roles"].get(upd["role"])
            pages_seen = set()
        if "place" in upd:
            place = _W["places"].get(upd["place"])
        if "skills" in upd:
            skills = list(upd["skills"])
        if upd.get("cv"):
            cv_text = say
        if kind == "remote_followup" and place:
            place = {"key": "remote-followup", "kind": "remote", "city": None,
                     "country": place.get("country"), "texts": [], "buttons": ()}
        st0 = agent._get_state(sender)
        step0 = agent._intake_next(st0["intake"]) if st0.get("intake") is not None else None
        t0 = time.perf_counter()
        try:
            r = agent.route_message(say, sender)
        except Exception as exc:  # noqa: BLE001
            rec("no_crash", False, f"{type(exc).__name__}: {exc} | {traceback.format_exc(limit=3)[-400:]}", ti, say)
            turns_log.append({"say": say[:120], "kind": kind, "error": repr(exc)})
            break
        dt = time.perf_counter() - t0
        text = ck.visible_text(r)
        rec("no_crash", not ck.TRACE_RE.search(text), "traceback/exception text in reply", ti, say)
        rec("identity", str(r.get("title", "")).startswith("Job Elf"), f"title={r.get('title')!r}", ti, say)
        rec("latency", dt < LATENCY_MAX_S, f"{dt:.1f}s", ti, say)
        ok, why = ck.check_card(r)
        rec("card_valid", ok, why, ti, say)
        # a scenario's own rules for this turn: what the reply must say ('expect') and must never say ('forbid')
        seen = text + "\n" + ck.card_text(r)
        if turn.get("expect"):
            rec("expect", re.search(turn["expect"], seen), f"expect {turn['expect']!r} missing; "
                f"title={r.get('title')!r} text={str(r.get('text', ''))[:200]!r}", ti, say)
        if turn.get("forbid"):
            hit = re.search(turn["forbid"], seen)
            rec("forbid", not hit, f"forbid matched {hit.group(0) if hit else ''!r}; title={r.get('title')!r}", ti, say)
        st = agent._get_state(sender)
        for j in st.get("ranked") or []:
            full_cache[(j.get("url"), j.get("title"))] = j
        jobs = ck.shown_jobs(r)
        turns_log.append({"say": say[:120], "kind": kind, "title": r.get("title"), "latency_s": round(dt, 2),
                          "n_jobs": len(jobs), "text": str(r.get("text", ""))[:240]})

        search_kinds = {"search", "search_sponsors", "top10", "cv", "remote_followup", "sponsors", "more"}
        if kind in {"search", "search_sponsors", "cv", "remote_followup"}:
            pages_seen = set()
        if jobs and kind not in {"more", "top10", "sponsors"} or kind == "top10" and ti == 0:
            cname = {"united kingdom": "(?:the )?UK", "united states": "(?:the )?US"}.get((place or {}).get("country") or "",
                                                                                        ((place or {}).get("country") or "").title())
            widened = bool(ck.WIDEN_NOTE_RE.search(text)) or bool(
                place and place["kind"] == "city" and cname and re.search(rf"jobs? (?:in|across) {cname}\b", text))
        if kind == "sponsors":
            pages_seen = set()

        # ---- chat-like turns: never a generic chatbot, keep state
        if kind in {"chat", "chat_fresh", "midintake_chat", "stale", "malformed"}:
            rec("on_topic", not ck.GENERIC_BOT_RE.search(text) and re.search(r"\bjobs?\b|job elf|role", text, re.I),
                f"reply={str(r.get('text', ''))[:160]!r}", ti, say)
        if kind == "chat" and had_search:
            rec("state_kept", bool(st.get("role")), "search state lost after chit-chat", ti, say)
        if kind == "midintake_chat":
            step1 = agent._intake_next(st["intake"]) if st.get("intake") is not None else None
            ok = step0 is not None and step1 == step0 and "as a place" not in text
            if re.match(r"who are you|what can you do|help", say, re.I):
                ok = ok and "Job Elf" in text
            rec("intake_kept", ok, f"step {step0} -> {step1}; reply={str(r.get('text', ''))[:140]!r}", ti, say)
        if kind == "stale":
            bad = "as a place" in text or re.search(r"2-4 years jobs|show my jobs jobs|\bskip jobs\b", text, re.I)
            if not had_search:
                bad = bad or bool(jobs)
            rec("stale_safe", not bad, f"title={r.get('title')!r} jobs={len(jobs)} text={str(r.get('text', ''))[:140]!r}", ti, say)
        if kind == "malformed":
            bad = bool(jobs) and not had_results
            rec("malformed_safe", not bad, f"title={r.get('title')!r} jobs={len(jobs)}", ti, say)
            if had_search:
                rec("state_kept", bool(st.get("role")), "search state lost after a malformed tap", ti, say)

        # ---- results
        if jobs and role and place:
            fam = re.compile(role["family"], re.I)
            stems = Counter()
            search_country = place.get("country")
            if place["kind"] == "remote" and not search_country:
                m = re.search(r"open to (?:the )?([A-Z][A-Za-z ]+?)(?:\*|\s·|$)", text)
                search_country = (places_canon(m.group(1)) if m else None)
            eff_place = dict(place, country=search_country) if place["kind"] == "remote" else place
            for j in jobs:
                full = full_cache.get((j["url"], j["title"])) or {}
                loc = full.get("location") or j["loc"]
                tag = f"{j['title']!r} @ {loc!r} ({j['company']})"
                rec("role_family", fam.search(j["title"]), f"{role['role']}: {tag}", ti, say)
                if place["kind"] == "anywhere":
                    status = "ok" if ck.REMOTE_RE.search(loc) or "on-site" in j["why"].lower() else "onsite_unlabelled"
                    why = f"on-site {loc!r} in a 'Remote / anywhere' list without an on-site label"
                else:
                    status, why = ck.location_verdict(loc, eff_place, widened)
                if status == "widened_no_note":
                    rec("widen_note", False, why, ti, say)
                    rec("location", True, "", ti, say)
                else:
                    rec("location", status == "ok", f"[{status}] {why} | {tag}", ti, say)
                lp = ck.level_problem(level, j["title"], role["role"])
                rec("level", not lp, lp, ti, say)
                fit = ck.fit_of(j)
                cited = ck.cited_skills(j["why"])
                if fit is not None:
                    cap = FIT_MAX if cited else TITLE_ONLY_FIT_MAX
                    rec("fit_cap", fit <= cap, f"{fit}% (cap {cap}, why={j['why']!r}) {tag}", ti, say)
                if cited:
                    allowed = [s.lower() for s in skills]
                    hay = f"{full.get('title', j['title'])} {full.get('description', '')}"
                    for s in cited:
                        from_user = s.lower() in allowed or (cv_text and ck.has_skill(cv_text, s))
                        in_job = (not full) or ck.has_skill(hay, s)
                        rec("why_skills", from_user and in_job,
                            f"cites {s!r}; user gave {skills or ('CV' if cv_text else 'none')}; in job text={in_job}", ti, say)
                prob = ck.currency_problem(j, full, search_country if place["kind"] != "remote" else None)
                rec("currency", not prob, prob, ti, say)
                stems[ck.company_stem(full.get("company") or j["company"])] += 1
                key = (j["url"], j["title"].lower())
                if kind == "more":
                    rec("more_no_repeat", key not in pages_seen, f"repeat {tag}", ti, say)
                abroad_ok = (kind == "search_sponsors" and search_country != "united kingdom"
                             and re.search(r"visa sponsor list I check is the UK's", text)
                             and not any("🛂" in b for b in j["badges"]))
                if abroad_ok:  # QA round: a search abroad runs without the UK-only sponsor filter and says so
                    rec("sponsors_rule", True, "", ti, say)
                elif kind in {"sponsors", "search_sponsors"} or (kind == "more" and st.get("sponsors_only")):
                    rec("sponsors_rule", any("🛂" in b for b in j["badges"]), f"no sponsor badge on {tag}", ti, say)
                    if search_country != "united kingdom":
                        rec("sponsors_rule", False, f"sponsor filter applied to a non-UK search ({search_country})", ti, say)
            for j in jobs:
                pages_seen.add((j["url"], j["title"].lower()))
            # Top 20 ('All N good matches' / 'Your top 20 of N good matches') is the same list the 'more' pages walk
            # through, so it may hold a company's 2nd job (never a 3rd); a normal page is one job per company
            full_list = kind == "top10" or bool(re.search(r"good match", str(r.get("title", ""))))
            # a short page is topped up with a company's 2nd good job only when fewer than 3 companies are left
            # (QA round: 'top 2' pages); a 3rd job from one company, or a repeat beside 3+ companies, still fails
            topped_up = len([s for s in stems if s]) < min(3, len(jobs))
            dups = [s for s, n in stems.items() if n > (2 if (full_list or topped_up) else 1) and s]
            rec("one_per_company", not dups, f"repeated companies on one page: {dups}", ti, say)
            if kind == "top10":
                fits = [ck.fit_of(j) for j in jobs]
                rec("top10_rule", len(jobs) <= 20 and all(f is None or f >= 70 for f in fits), f"n={len(jobs)} fits={fits}", ti, say)  # Top 20
            had_results = True
            had_search = True
            if kind in search_kinds | {"intake", "intake_or_search"}:
                rec("understood", True, "", ti, say)
        elif kind in {"more", "top10", "sponsors", "remote_followup"} and not had_search:
            pass  # a follow-up with no search behind it: the opener's failure is already recorded
        elif kind in search_kinds and role and place:
            # ---- nothing shown on a search-type turn: must be an honest 'none', never a silent question
            if kind == "more":
                lost = re.search(r"don'?t have a recent search", text, re.I)
                rec("state_kept", not (lost and had_search), "more forgot the search", ti, say)
                rec("honest_none", bool(ck.NONE_RE.search(text)) or bool(lost and not had_search),
                    f"empty more page without saying so: {str(r.get('text', ''))[:160]!r}", ti, say)
            elif ck.is_question(r):
                rec("understood", False, f"asked {r.get('title')!r} instead of searching", ti, say)
            elif kind in {"sponsors", "search_sponsors"} and place.get("country") != "united kingdom":
                rec("sponsors_rule", bool(re.search(r"\bUK\b", text) or ck.NONE_RE.search(text)),
                    "non-UK sponsor request not explained", ti, say)
                rec("understood", True, "", ti, say)
            else:
                rec("understood", True, "", ti, say)
                honest = bool(ck.NONE_RE.search(text)) and not re.search(r"Your top \d", text)
                rec("honest_none", honest, f"no jobs and no honest message: {r.get('title')!r} {str(r.get('text', ''))[:160]!r}", ti, say)
                if honest and kind in {"search", "remote_followup"}:
                    claim_none = re.search(r"no live|couldn'?t find", text, re.I)
                    no_strong = re.search(r"reach \d+% fit|no \d+%\+", text, re.I)
                    if no_strong:  # fit is judgement: flag only when 2+ exact-title, level-ok, fresh jobs exist there
                        hits = _oracle(role["role"], place, level, commute_miles=agent.NEAR_MILES)
                        rec("honest_none", len(hits) < 2,
                            f"says none reach 70%, but exact-title level-ok jobs here: {hits}", ti, say)
                    elif claim_none:
                        hits = _oracle(role["role"], place, level)
                        rec("honest_none", not hits, f"says none, but index has: {hits}", ti, say)
            had_search = had_search or bool(st.get("role"))
        elif kind == "intake_or_search" or (kind == "search" and not role):
            pass
        if kind == "cv_first":
            rec("understood", ck.is_question(r) and re.search(r"saved your CV", text, re.I),
                f"CV first: {r.get('title')!r} {str(r.get('text', ''))[:140]!r}", ti, say)
    return {"id": scn["id"], "family": scn["family"], "results": results, "turns": turns_log}


def places_canon(name: str) -> str | None:
    import places
    return places.canonical_country(name.strip())


# --------------------------------------------------------------------------------------------- parent side
def _signature(f: dict) -> str:
    """Root-cause bucket for grouping: check + the stable part of the detail."""
    d, c = f["detail"], f["check"]
    if c == "location":
        m = re.match(r"\[(\w+)\]", d)
        return f"location:{m.group(1) if m else '?'}"
    if c == "role_family":
        return f"role_family:{d.split(':')[0]}"
    if c == "level":
        return f"level:{d.split(' ')[0]}"
    if c == "honest_none" and f.get("family") == "typo":
        return "honest_none:typo not corrected -> false 'none'"
    if c == "honest_none":
        return "honest_none:" + ("index has matches" if "index has" in d else "70% claim" if "70%" in d else "no message")
    if c == "understood":
        shape = "" if f["say"].startswith("{") else (" [one-liner without 'in']" if not re.search(r"\bin\b", f["say"], re.I)
                                                    else " [one-liner with 'in']")
        return "understood:" + (re.search(r"asked '([^']+)'", d).group(1) if "asked" in d else d[:40]) + shape
    if c == "fit_cap":
        return "fit_cap:" + ("title-only" if "cap 86" in d else "skills")
    if c == "why_skills":
        return "why_skills:" + ("not in job" if "in job text=False" in d else "not user's")
    if c == "currency":
        return "currency:" + d[:2]
    if c == "latency":
        return "latency"
    return f"{c}:{re.sub(r'[0-9]+', 'N', d[:50])}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--family", default="")
    ap.add_argument("--id", default="")
    args = ap.parse_args()
    sys.path[:0] = [HERE]
    import scenarios
    scns = scenarios.build_scenarios()
    if args.family:
        scns = [s for s in scns if s["family"] == args.family]
    if args.id:
        scns = [s for s in scns if s["id"] == args.id]
    if args.limit:
        scns = scns[: args.limit]
    started = time.time()
    out: list[dict] = []
    ctx = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers, mp_context=ctx, initializer=_boot) as ex:
        futs = {ex.submit(run_scenario, s): s for s in scns}
        for i, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            s = futs[fut]
            try:
                out.append(fut.result())
            except Exception as exc:  # noqa: BLE001  (a worker died: count as a crash)
                out.append({"id": s["id"], "family": s["family"], "turns": [],
                            "results": [{"check": "no_crash", "ok": False, "detail": f"worker error {exc!r}", "turn": 0, "say": ""}]})
            if i % 50 == 0:
                print(f"  {i}/{len(scns)} scenarios, {time.time() - started:.0f}s", flush=True)
    out.sort(key=lambda x: x["id"])
    elapsed = time.time() - started
    write_report(out, scns, elapsed, args)


def write_report(out: list[dict], scns: list[dict], elapsed: float, args) -> None:
    by_check = defaultdict(lambda: [0, 0])
    by_family = defaultdict(lambda: {"scenarios": 0, "passed": 0, "checks": 0, "failed_checks": 0})
    failures = []
    lat = []
    for res in out:
        fam = by_family[res["family"]]
        fam["scenarios"] += 1
        bad = [x for x in res["results"] if not x["ok"]]
        fam["passed"] += not bad
        fam["checks"] += len(res["results"])
        fam["failed_checks"] += len(bad)
        for x in res["results"]:
            by_check[x["check"]][0 if x["ok"] else 1] += 1
        for x in bad:
            failures.append({"id": res["id"], "family": res["family"], **x, "signature": _signature({**x, "family": res["family"]})})
        lat += [t.get("latency_s", 0) for t in res["turns"] if "latency_s" in t]
    groups = defaultdict(list)
    for f in failures:
        groups[f["signature"]].append(f)
    n_checks = sum(a + b for a, b in by_check.values())
    n_fail = sum(b for _, b in by_check.values())
    lat.sort()
    summary = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"), "elapsed_s": round(elapsed, 1), "seed": __import__("scenarios").SEED,
        "scenarios": len(out), "scenarios_passed": sum(f["passed"] for f in by_family.values()),
        "turns": sum(len(r["turns"]) for r in out), "checks": n_checks, "failed_checks": n_fail,
        "latency_p50_s": lat[len(lat) // 2] if lat else 0, "latency_p95_s": lat[int(len(lat) * 0.95)] if lat else 0,
        "latency_max_s": lat[-1] if lat else 0,
        "by_check": {c: {"pass": by_check[c][0], "fail": by_check[c][1]} for c in CHECK_ORDER if c in by_check},
        "by_family": dict(sorted(by_family.items())),
        "failure_groups": {k: {"count": len(v), "scenarios": len({f["id"] for f in v}),
                               "examples": [{"id": f["id"], "say": f["say"], "detail": f["detail"]} for f in v[:3]]}
                           for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))},
        "filters": {"family": args.family, "id": args.id, "limit": args.limit},
    }
    with open(os.path.join(HERE, "LAST_RUN.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(HERE, "LAST_RUN_failures.json"), "w", encoding="utf-8") as fh:
        json.dump({"failures": failures, "transcripts": {r["id"]: r["turns"] for r in out if any(not x["ok"] for x in r["results"])}},
                  fh, ensure_ascii=False, indent=1)
    md = [f"# Job Elf regression run · {summary['when']}", "",
          f"**{summary['scenarios_passed']}/{summary['scenarios']} scenarios passed** · {summary['turns']} turns · "
          f"{n_checks - n_fail}/{n_checks} checks passed ({n_fail} failed) · {elapsed:.0f}s wall · seed {summary['seed']}", "",
          f"Latency per reply: p50 {summary['latency_p50_s']}s · p95 {summary['latency_p95_s']}s · max {summary['latency_max_s']}s "
          f"(limit {LATENCY_MAX_S:.0f}s)", "",
          "Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`", "",
          "## By check", "", "| check | pass | fail | fail % |", "|---|---:|---:|---:|"]
    for c, v in summary["by_check"].items():
        tot = v["pass"] + v["fail"]
        md.append(f"| {c} | {v['pass']} | {v['fail']} | {100 * v['fail'] / tot:.1f}% |")
    md += ["", "## By scenario family", "", "| family | scenarios | passed | failed checks / checks |", "|---|---:|---:|---:|"]
    for fam, v in summary["by_family"].items():
        md.append(f"| {fam} | {v['scenarios']} | {v['passed']} | {v['failed_checks']} / {v['checks']} |")
    md += ["", "## Failure groups (check : bucket)", "",
           "| group | failed checks | scenarios | example |", "|---|---:|---:|---|"]
    for k, v in summary["failure_groups"].items():
        ex = v["examples"][0]
        md.append(f"| {k} | {v['count']} | {v['scenarios']} | `{ex['id']}` “{ex['say'][:60]}” → {ex['detail'][:140].replace('|', '/')} |")
    md += ["", "Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.", ""]
    with open(os.path.join(HERE, "LAST_RUN.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    print("\n".join(md[:8]))


if __name__ == "__main__":
    main()
