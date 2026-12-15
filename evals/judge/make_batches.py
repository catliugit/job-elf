"""Build blind LLM-judge batches from an agent-eval run. No API calls.

    .venv/bin/python -I evals/judge/make_batches.py --run rc2 [--n 600] [--batch-size 25] [--out evals/judge/batches/<run>]

Pool: every reply in the run that showed something judgeable (jobs, events or recruiter links). Strata: item type x role
group x place category, round-robin so every stratum is represented, seed fixed so reruns pick the same replies.
Each batch file is JSONL, one reply per line, holding ONLY what a person sees and asked for: the words the user said
(up to that turn), the place and role wanted, experience level, and each shown item (job title/company/location, event
title/time/where, recruiter agency/desk/town label). No agent reasoning text, fit badges, "why" lines or check results,
so judges stay blind.

Results saved before the runner recorded events and recruiter items hold none, so scenarios with an events or
recruiters turn are replayed in-process (single process, same boot as the eval) to capture them. Judging that replay
reflects the code in this worktree now.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.dirname(HERE)
sys.path.insert(0, EVALS)

SEED = 600
ITEM_TYPES = ("jobs", "events", "recruiters")


def load_results(run: str) -> dict[str, dict]:
    path = os.path.join(EVALS, "agent_eval", "runs", run, "results.jsonl")
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            out[r["id"]] = r
    return out


def needs_replay(r: dict) -> bool:
    return any(t.get("kind") in ("events", "recruiters") and "md_links" not in t for t in r["turns"])


def replay(ids: list[str], scns: dict[str, dict]) -> dict[str, dict]:
    import agent_eval as AE  # boots the same in-process agent the eval uses
    AE.boot()
    out = {}
    for i in ids:
        out[i] = AE.run_scenario(scns[i])
    return out


# a link that only opens a search page, not a listing
SEARCH_LABEL_RE = re.compile(r"^(?:luma|meetup|eventbrite|linkedin|google|indeed|search)\b[^|]{0,30}[:·]|search (?:on|for)|browse", re.I)


def md_items(t: dict) -> list[dict]:
    """Recruiter agencies/desks and events listed as markdown links in the reply text (the card may not carry them)."""
    out = []
    for m in t.get("md_links") or []:
        label = re.sub(r"\s+", " ", m["label"]).strip()
        if SEARCH_LABEL_RE.search(label) or re.fullmatch(r"(?:call|email|website|open|apply|see)\b.*", label, re.I):
            continue
        out.append(label)
    return out


def item_type(t: dict) -> str | None:
    if t.get("events"):
        return "events"
    if t.get("kind") == "events" and md_items(t) and not re.search(r"No open event listings", t.get("text", "")):
        return "events"
    if t.get("kind") == "recruiters" and (t.get("recruiters") or md_items(t)) and not t.get("jobs"):
        return "recruiters"
    if t.get("jobs"):
        return "jobs"
    return None


def items_of(t: dict, kind: str) -> list[dict]:
    if kind == "jobs":
        return [{"title": j["t"], "company": j["c"], "location": j["l"]} for j in t["jobs"]]
    if kind == "events":
        if t.get("events"):
            return [{"title": e["t"], "when": e["when"], "where": e["where"]} for e in t["events"]]
        return [{"title": x, "when": "", "where": ""} for x in md_items(t)]
    labels = [r["label"] for r in t.get("recruiters") or []] or md_items(t)
    return [{"agency_desk_town": x} for x in dict.fromkeys(labels)]


def build_pool(results: dict[str, dict], scns: dict[str, dict], places: dict[str, dict]) -> list[dict]:
    pool = []
    for sid in sorted(results):
        r, s = results[sid], scns[sid]
        said: list[str] = []
        role, place, level = s["role"], s["place"], s.get("level")
        for ti, t in enumerate(r["turns"]):
            said.append(t["say"])
            upd = (s["turns"][ti].get("intent") or {}) if ti < len(s["turns"]) else {}
            role, place, level = upd.get("role", role), upd.get("place", place), upd.get("level") or level
            kind = item_type(t)
            if not kind:
                continue
            pool.append({
                "reply_id": f"{sid}:{ti}", "type": kind, "stratum": [kind, s["group"], s["place_cat"]],
                "ask": {"user_said": list(said), "place_wanted": places[place]["say"],
                        "role_wanted": role, "level": level or "not stated", "has_cv": bool(s["cv"])},
                "items": items_of(t, kind)})
    return pool


def pick(pool: list[dict], n: int) -> list[dict]:
    """One reply per scenario first (diversity), stratified round-robin; second turns only if the pool runs short."""
    rng = random.Random(SEED)
    chosen: list[dict] = []
    rest = list(pool)
    for round_ in range(2):
        strata: dict = defaultdict(list)
        seen = {c["reply_id"].split(":")[0] for c in chosen}
        for p in rest:
            if round_ == 0 or True:
                if round_ == 0 and p["reply_id"].split(":")[0] in seen:
                    continue
                strata[tuple(p["stratum"])].append(p)
        keys = sorted(strata)
        rng.shuffle(keys)
        for v in strata.values():
            rng.shuffle(v)
        taken_scn = set(seen)
        while len(chosen) < n and any(strata.values()):
            for k in keys:
                while strata[k] and round_ == 0 and strata[k][-1]["reply_id"].split(":")[0] in taken_scn:
                    strata[k].pop()
                if strata[k] and len(chosen) < n:
                    p = strata[k].pop()
                    chosen.append(p)
                    taken_scn.add(p["reply_id"].split(":")[0])
        chosen_ids = {c["reply_id"] for c in chosen}
        rest = [p for p in rest if p["reply_id"] not in chosen_ids]
        if len(chosen) >= n:
            break
    return sorted(chosen, key=lambda p: p["reply_id"])


def write_batches(chosen: list[dict], out: str, size: int) -> list[str]:
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        if f.startswith("batch_") and f.endswith(".jsonl"):
            os.remove(os.path.join(out, f))
    rng = random.Random(SEED + 1)
    order = list(chosen)
    rng.shuffle(order)  # mix types so no batch is all one kind; ids stay stable
    files = []
    for bi in range(0, len(order), size):
        name = f"batch_{bi // size + 1:03d}"
        path = os.path.join(out, name + ".jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for p in order[bi:bi + size]:
                row = {"batch": name, "reply_id": p["reply_id"], "type": p["type"], "ask": p["ask"],
                       "items": [{"idx": k, **it} for k, it in enumerate(p["items"])]}
                fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        files.append(path)
    return files


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="rc2")
    ap.add_argument("--n", type=int, default=600)
    ap.add_argument("--batch-size", type=int, default=25)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-replay", action="store_true", help="skip replaying events/recruiters scenarios (their items are then missing)")
    args = ap.parse_args()
    import agent_eval_data as D
    import agent_eval_scenarios as S
    scns = {s["id"]: s for s in S.load()}
    places = {p["key"]: p for p in D.PLACES}
    results = load_results(args.run)
    stale = [i for i, r in results.items() if needs_replay(r)]
    if stale and not args.no_replay:
        print(f"replaying {len(stale)} scenarios with events/recruiters turns to capture their items ...", flush=True)
        results.update(replay(stale, scns))
    pool = build_pool(results, scns, places)
    chosen = pick(pool, args.n)
    out = args.out or os.path.join(HERE, "batches", args.run)
    files = write_batches(chosen, out, args.batch_size)
    meta = {"run": args.run, "seed": SEED, "pool": len(pool), "pool_by_type": dict(Counter(p["type"] for p in pool)),
            "replies": len(chosen), "by_type": dict(Counter(p["type"] for p in chosen)), "batch_size": args.batch_size,
            "batches": len(files), "items": sum(len(p["items"]) for p in chosen)}
    with open(os.path.join(out, "MANIFEST.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
