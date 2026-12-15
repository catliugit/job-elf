"""Pick a stratified sample of agent-eval scenarios for an LLM or human relevance judge. No API calls.

    .venv/bin/python -I evals/agent_eval_judge_sample.py [--run baseline] [--n 300] [--out evals/agent_eval/judge_sample.jsonl]

Strata: role group x place category, round-robin so every stratum with replies is represented. Each JSONL line holds the
user's words, what they wanted (role, place, level), the jobs the agent showed (title, company, location, link), which
automatic checks failed, and a blank `judge` object to fill in:
  relevance 0-3 (0 wrong field, 1 loosely related, 2 right field, 3 exactly the role), location_ok true/false,
  level_ok true/false, would_apply true/false, notes.
Uses results saved by evals/agent_eval.py (evals/agent_eval/runs/<run>/results.jsonl); without them it writes the
scenarios only (no jobs).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent_eval_data as D  # noqa: E402
import agent_eval_scenarios as S  # noqa: E402

RUBRIC = {"relevance": "0 wrong field | 1 loosely related | 2 right field | 3 exactly the role asked",
          "location_ok": "every job is in the place asked, within the stated radius, or honestly labelled remote/relocation/widened",
          "level_ok": "titles fit the experience level asked (entry-level gets no Senior/Staff/Head)", "would_apply": "would a real person apply?"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="baseline")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--out", default=os.path.join(HERE, "agent_eval", "judge_sample.jsonl"))
    args = ap.parse_args()
    scns = {s["id"]: s for s in S.load()}
    res = {}
    path = os.path.join(HERE, "agent_eval", "runs", args.run, "results.jsonl")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                res[r["id"]] = r
    places = {p["key"]: p for p in D.PLACES}
    pool = [i for i in sorted(scns) if (not res or any(t.get("jobs") for t in res.get(i, {}).get("turns", [])))]
    strata: dict = defaultdict(list)
    for i in pool:
        s = scns[i]
        strata[(s["group"], s["place_cat"])].append(i)
    rng = random.Random(300)
    for v in strata.values():
        rng.shuffle(v)
    keys = sorted(strata)
    rng.shuffle(keys)
    picked: list[str] = []
    while len(picked) < args.n and any(strata.values()):
        for k in keys:
            if strata[k] and len(picked) < args.n:
                picked.append(strata[k].pop())
    rows = []
    for i in sorted(picked):
        s, r = scns[i], res.get(i)
        last = None
        if r:
            last = next((t for t in reversed(r["turns"]) if t.get("jobs")), None)
        rows.append({
            "id": i, "stratum": [s["group"], s["place_cat"], s["style"]],
            "user_said": [t["say"][:300] for t in s["turns"]],
            "wanted": {"role": s["role"], "place": places[s["place"]]["say"], "level": s.get("level"), "has_cv": s["cv"]},
            "agent_title": last["title"] if last else None,
            "agent_text": last["text"] if last else None,
            "jobs": last["jobs"] if last else [],
            "failed_checks": sorted({x["check"] for x in r["recs"] if not x["ok"]}) if r else [],
            "rubric": RUBRIC, "judge": {"relevance": None, "location_ok": None, "level_ok": None, "would_apply": None, "notes": ""}})
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"wrote {len(rows)} rows ({len(strata)} strata) -> {args.out}; with replies: {sum(bool(r['jobs']) for r in rows)}")


if __name__ == "__main__":
    main()
