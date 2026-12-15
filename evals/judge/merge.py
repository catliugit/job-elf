"""Merge two independent judges per batch, queue disagreements for a third adjudicator, report relevance rates.

    # 1. after judges A and B have answered every batch:
    .venv/bin/python -I evals/judge/merge.py --run rc2
    #    writes evals/judge/adjudication/<run>/batch_NNN.jsonl (only the disputed items, with both verdicts)
    # 2. adjudicator answers into answers/<run>/batch_NNN.C.jsonl (same output format, only the disputed items), then rerun merge.

Answers live in evals/judge/answers/<run>/batch_NNN.{A,B,C}.jsonl, formatted as RUBRIC.md says.
A field is disputed when A and B differ at all (yes vs unsure counts). Final verdict: A when they agree; otherwise the
adjudicator C when present, else "disputed" (kept out of the rates, counted in the report). Fields: location_ok,
role_relevant, level_ok. `na` verdicts are left out of rates. Writes evals/judge/REPORT.md and REPORT.json.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS = ("location_ok", "role_relevant", "level_ok")
VALID = {"yes", "no", "unsure", "na"}


def read_jsonl(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def verdict(item: dict, field: str) -> str:
    v = item.get(field)
    v = v.get("v") if isinstance(v, dict) else v
    v = str(v or "").strip().lower()
    return v if v in VALID else "invalid"


def why(item: dict, field: str) -> str:
    v = item.get(field)
    return str(v.get("why", ""))[:200] if isinstance(v, dict) else ""


def index(rows: list[dict]) -> dict[tuple[str, int], dict]:
    return {(r["reply_id"], int(it["idx"])): it for r in rows for it in r.get("items", [])}


def merge_batch(batch_rows: list[dict], a: dict, b: dict, c: dict) -> list[dict]:
    """One record per (reply, item, field) that both judges were asked to judge."""
    out = []
    for r in batch_rows:
        for it in r["items"]:
            key = (r["reply_id"], it["idx"])
            for f in FIELDS:
                if f == "level_ok" and r["type"] != "jobs":
                    continue
                va = verdict(a[key], f) if key in a else "missing"
                vb = verdict(b[key], f) if key in b else "missing"
                vc = verdict(c[key], f) if key in c else None
                dis = va != vb
                final = va if not dis else (vc if vc in VALID else "disputed")
                out.append({"reply_id": r["reply_id"], "type": r["type"], "idx": it["idx"], "field": f, "a": va, "b": vb, "c": vc,
                            "disagree": dis, "final": final})
    return out


def rate(counts: Counter) -> dict:
    judged = counts["yes"] + counts["no"] + counts["unsure"]
    return {"yes": counts["yes"], "no": counts["no"], "unsure": counts["unsure"], "disputed": counts["disputed"],
            "yes_rate": round(counts["yes"] / judged, 4) if judged else None,
            "yes_rate_of_decided": round(counts["yes"] / (counts["yes"] + counts["no"]), 4) if counts["yes"] + counts["no"] else None}


def summarize(recs: list[dict]) -> dict:
    by: dict = defaultdict(lambda: defaultdict(Counter))
    dis, tot = Counter(), Counter()
    for r in recs:
        if r["a"] in ("missing", "invalid") or r["b"] in ("missing", "invalid"):
            tot["unanswered"] += 1
            continue
        if r["a"] == "na" and r["b"] == "na":
            continue
        for scope in ("all", r["type"]):
            by[scope][r["field"]][r["final"]] += 1
            tot[(scope, r["field"])] += 1
            if r["disagree"]:
                dis[(scope, r["field"])] += 1
    out = {"rates": {s: {f: rate(c) for f, c in fs.items()} for s, fs in by.items()},
           "disagreement": {s: {f: {"disagree": dis[(s, f)], "of": tot[(s, f)],
                                    "rate": round(dis[(s, f)] / tot[(s, f)], 4) if tot[(s, f)] else None}
                                for f in FIELDS if tot[(s, f)]} for s in by},
           "unanswered_fields": tot["unanswered"]}
    items = defaultdict(lambda: [False, True])  # (reply, idx) -> [any disagreement, seen]
    for r in recs:
        if r["a"] not in ("missing", "invalid") and r["b"] not in ("missing", "invalid"):
            items[(r["reply_id"], r["idx"])][0] |= r["disagree"]
    out["items_judged"] = len(items)
    out["items_with_any_disagreement"] = sum(1 for v in items.values() if v[0])
    out["item_disagreement_rate"] = round(out["items_with_any_disagreement"] / len(items), 4) if items else None
    return out


def write_adjudication(batch: str, batch_rows: list[dict], a: dict, b: dict, recs: list[dict], out_dir: str) -> int:
    disputed: dict = defaultdict(lambda: defaultdict(list))
    for r in recs:
        if r["disagree"] and r["c"] is None and "missing" not in (r["a"], r["b"]):
            disputed[r["reply_id"]][r["idx"]].append(r["field"])
    rows = []
    for br in batch_rows:
        if br["reply_id"] not in disputed:
            continue
        items = []
        for it in br["items"]:
            fields = disputed[br["reply_id"]].get(it["idx"])
            if not fields:
                continue
            key = (br["reply_id"], it["idx"])
            items.append({**it, "judge_fields": fields,
                          "judge_A": {f: {"v": verdict(a[key], f), "why": why(a[key], f)} for f in fields},
                          "judge_B": {f: {"v": verdict(b[key], f), "why": why(b[key], f)} for f in fields}})
        rows.append({"batch": batch, "reply_id": br["reply_id"], "type": br["type"], "ask": br["ask"], "items": items})
    path = os.path.join(out_dir, batch + ".jsonl")
    if rows:
        os.makedirs(out_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    elif os.path.isfile(path):
        os.remove(path)
    return sum(len(r["items"]) for r in rows)


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def render(run: str, summ: dict, nb: int, nans: int, queued: int) -> str:
    L = [f"# Relevance judge report: run `{run}`", "",
         f"Batches: {nb} ({nans} answered by both judges). Items judged: {summ['items_judged']}. "
         f"Items where A and B differed on any field: {summ['items_with_any_disagreement']} "
         f"({pct(summ['item_disagreement_rate'])}). Items queued for the adjudicator now: {queued}. "
         f"Unanswered fields: {summ['unanswered_fields']}.", "",
         "Yes-rate = yes / (yes + no + unsure) on the final verdict (A when A and B agree, else the adjudicator). "
         "Decided = yes / (yes + no). `disputed` = no adjudicator answer yet, left out of the rates.", ""]
    for scope in ["all", "jobs", "events", "recruiters"]:
        if scope not in summ["rates"]:
            continue
        L += [f"## {scope}", "", "| field | yes | no | unsure | disputed | yes-rate | decided | A/B disagreement |", "|---|---|---|---|---|---|---|---|"]
        for f in FIELDS:
            r = summ["rates"][scope].get(f)
            if not r:
                continue
            d = summ["disagreement"][scope].get(f, {})
            L.append(f"| {f} | {r['yes']} | {r['no']} | {r['unsure']} | {r['disputed']} | {pct(r['yes_rate'])} | "
                     f"{pct(r['yes_rate_of_decided'])} | {pct(d.get('rate'))} ({d.get('disagree', 0)}/{d.get('of', 0)}) |")
        L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="rc2")
    ap.add_argument("--batches", default="")
    ap.add_argument("--answers", default="")
    args = ap.parse_args()
    bdir = args.batches or os.path.join(HERE, "batches", args.run)
    adir = args.answers or os.path.join(HERE, "answers", args.run)
    out_dir = os.path.join(HERE, "adjudication", args.run)
    recs, queued, answered = [], 0, 0
    files = sorted(glob.glob(os.path.join(bdir, "batch_*.jsonl")))
    for f in files:
        name = os.path.basename(f)[:-6]
        rows = read_jsonl(f)
        a, b, c = (index(read_jsonl(os.path.join(adir, f"{name}.{j}.jsonl"))) for j in "ABC")
        if a and b:
            answered += 1
        r = merge_batch(rows, a, b, c)
        recs += r
        queued += write_adjudication(name, rows, a, b, r, out_dir) if a and b else 0
    summ = summarize(recs)
    with open(os.path.join(HERE, "REPORT.json"), "w", encoding="utf-8") as fh:
        json.dump({"run": args.run, "batches": len(files), "answered": answered, "queued_for_adjudicator": queued, **summ}, fh, indent=1)
    md = render(args.run, summ, len(files), answered, queued)
    with open(os.path.join(HERE, "REPORT.md"), "w", encoding="utf-8") as fh:
        fh.write(md + "\n")
    print(md)


if __name__ == "__main__":
    main()
