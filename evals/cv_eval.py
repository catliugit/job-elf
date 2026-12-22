"""100 mock CVs, pasted the three ways people paste them, checked against labels written by people who never saw the parser.

    cd ~/code/job-elf && .venv/bin/python evals/cv_eval.py [--workers 6] [--only cv-a01,cv-d07] [--tag before]

Paths:  first  = the CV is the first message, then the questions are answered to the end
        last   = place, job and experience are answered, the CV is pasted at the optional last step
        job    = the CV is pasted when Job Elf asks 'Which job?' (someone who doesn't know what to type)
Checks: no_crash, latency, saved, role, city, level (first) | finish, on_role (first, last) | keeps_role (last) |
        job_buttons (job: the buttons offered after the CV include the right job).
Offline: same boot as evals/agent_eval.py (saved job snapshot, no network). Writes evals/cv/LAST_RUN[_tag].json + .md.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import multiprocessing
import os
import re
import sys
import time
import traceback
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
CHECKS = ["no_crash", "latency", "saved", "role", "city", "level", "finish", "on_role", "keeps_role", "job_buttons"]
SLOW_S = 12.0
_LEVEL_WORDS = {"senior", "junior", "lead", "head", "principal", "graduate", "trainee", "experienced", "qualified", "of",
                "group", "mid", "staff", "registered", "the", "and", "a", "intern", "internship", "deputy", "assistant"}
_A: dict = {}


def load() -> list[dict]:
    return [x for f in sorted(glob.glob(os.path.join(HERE, "cv", "*.json"))) if not os.path.basename(f).startswith("LAST_RUN") for x in json.load(open(f))]


def boot() -> None:
    import agent_eval
    agent_eval.boot()
    _A["agent"] = agent_eval._W["agent"]


def words(s) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", str(s or "").lower())}


def core(s) -> set[str]:
    return (words(s) - {w.rstrip("s") for w in _LEVEL_WORDS}) or words(s)


def same_job(got, cv: dict) -> bool:
    """The read title is one of the labelled titles (level words aside): equal, or one contains the other."""
    g = core(got)
    return bool(g) and any(g == core(r) or g <= core(r) or core(r) <= g for r in [cv["role"], *cv["ok_roles"]])


def level_ok(got, want: str) -> bool:
    return {"entry": "junior", "junior": "junior", "mid": "mid", "senior": "senior"}.get(str(got or "")) == want


def buttons(r: dict) -> list[tuple[str, dict]]:
    out: list = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "button":
                out.append((x.get("label", ""), (x.get("action") or {}).get("selection") or {}))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    try:
        walk(json.loads(r["metadata"]["card_payload"]))
    except (KeyError, TypeError, ValueError):
        pass
    return out


def run_one(cv: dict) -> dict:
    agent = _A["agent"]
    res: dict = {"id": cv["id"], "checks": {}, "notes": {}, "secs": 0.0}
    checks, notes = res["checks"], res["notes"]

    def say(text: str, s: str) -> dict:
        t = time.perf_counter()
        r = agent.route_message(text, s)
        res["secs"] = max(res["secs"], time.perf_counter() - t)
        return r

    def intake(s: str) -> dict | None:
        return agent._get_state(s).get("intake")

    def answer_rest(s: str, r: dict) -> dict:
        """Answer whatever is still asked, truthfully, until the search runs."""
        for _ in range(7):
            it = intake(s)
            if it is None:
                break
            step = agent._intake_next(it)
            a = {"country": cv["city"] or cv["country"] or "Remote / anywhere", "city": cv["city"] or "Any city",
                 "role": cv["role"], "level": {"junior": "0-1 years", "mid": "2-4 years"}.get(cv["level"], "5+ years"),
                 "cv": "Show my jobs"}.get(step, "")
            r = say(a, s)
        return r

    def judge_results(s: str, label: str) -> None:
        st = agent._get_state(s)
        checks["finish"] = checks.get("finish", True) and st.get("intake") is None and bool(st.get("role"))
        jobs = list(st.get("page") or st.get("ranked") or [])[:5]
        titles = [str(j.get("title") or "") for j in jobs if isinstance(j, dict)]
        import sources
        bad = [t for t in titles if not any(sources.role_matches(r, t) for r in [cv["role"], *cv["ok_roles"]])
               and not same_job(t, cv)]
        if bad and len(bad) * 2 > len(titles):
            checks["on_role"] = False
            notes[f"on_role_{label}"] = bad[:3]
        checks.setdefault("on_role", True)
        notes[f"jobs_{label}"] = len(st.get("ranked") or [])

    try:
        s = f"cv-first-{cv['id']}"
        agent.forget_sender(s)
        r = say(cv["cv"], s)
        it = intake(s) or {}
        checks["saved"] = bool(it.get("cv")) and "CV" in r.get("text", "")
        checks["role"] = same_job(it.get("role"), cv)
        notes["role"] = it.get("role")
        city = it.get("_cv_city") or it.get("city")
        same = lambda c: agent.places.canonical_city(str(c or "").split(",")[0]) or agent.places.fold(str(c or "").split(",")[0])  # noqa: E731
        checks["city"] = same(city) == same(cv["city"])  # 'Halifax, NS' = Halifax, 'Bangalore' = Bengaluru
        notes["city"] = city
        checks["level"] = level_ok(it.get("level"), cv["level"]) or not it.get("level")  # unread = asked, not wrong
        notes["level"] = it.get("level")
        notes["skills"] = len(it.get("skills") or [])
        if city and checks["city"]:
            r = say(json.dumps({"action": "intake", "value": city, "step": "city"}), s)
        answer_rest(s, r)
        judge_results(s, "first")

        s = f"cv-last-{cv['id']}"
        agent.forget_sender(s)
        r = say("hi", s)
        for _ in range(6):
            step = agent._intake_next(intake(s) or {})
            if step == "cv":
                break
            r = say({"country": cv["city"] or cv["country"] or "Remote / anywhere", "city": cv["city"] or "Any city",
                     "role": cv["role"], "level": {"junior": "0-1 years", "mid": "2-4 years"}.get(cv["level"], "5+ years")
                     }[step], s)
        say(cv["cv"], s)
        st = agent._get_state(s)
        checks["keeps_role"] = same_job(st.get("role"), cv)
        notes["role_last"] = st.get("role")
        judge_results(s, "last")

        s = f"cv-job-{cv['id']}"
        agent.forget_sender(s)
        say("hi", s)
        say("London", s)
        r = say(cv["cv"], s)
        labels = [b[0] for b in buttons(r)]
        checks["job_buttons"] = any(same_job(b, cv) for b in labels if "Back" not in b)
        notes["job_buttons"] = labels[:8]
        checks["no_crash"] = True
    except Exception:  # noqa: BLE001
        checks["no_crash"] = False
        notes["crash"] = traceback.format_exc()[-700:]
    checks["latency"] = res["secs"] <= SLOW_S
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    cvs = [c for c in load() if not a.only or c["id"] in a.only.split(",")]
    t0 = time.time()
    if len(cvs) <= 4:
        boot()
        out = [run_one(c) for c in cvs]
    else:
        with concurrent.futures.ProcessPoolExecutor(a.workers, mp_context=multiprocessing.get_context("spawn"),
                                                    initializer=boot) as ex:
            out = list(ex.map(run_one, cvs))
    by = {c["id"]: c for c in cvs}
    tally: dict = defaultdict(Counter)
    for r in out:
        for k, v in r["checks"].items():
            tally[k]["pass" if v else "fail"] += 1
    clean = sum(all(r["checks"].values()) for r in out)
    lines = [f"# {len(out)} mock CVs: {clean} pass every check ({time.time() - t0:.0f}s)", "",
             "| Check | Pass | Fail |", "|---|---|---|"]
    lines += [f"| {k} | {tally[k]['pass']} | {tally[k]['fail']} |" for k in CHECKS if k in tally]
    lines += ["", "## Failures", ""]
    for r in out:
        bad = [k for k, v in r["checks"].items() if not v]
        if bad:
            c = by[r["id"]]
            lines.append(f"- **{r['id']}** {c['role']} · {c['city']} · {c['level']}: " + "; ".join(
                f"{k} (got {r['notes'].get(k, r['notes'].get(k + '_first', r['notes'].get(k + '_last', r['notes'].get('crash', ''))))!r})"
                for k in bad))
    tag = f"_{a.tag}" if a.tag else ""
    if not a.only:
        with open(os.path.join(HERE, "cv", f"LAST_RUN{tag}.json"), "w") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)
        with open(os.path.join(HERE, "cv", f"LAST_RUN{tag}.md"), "w") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if clean == len(out) else 1


if __name__ == "__main__":
    sys.exit(main())
