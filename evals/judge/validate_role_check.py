"""Score the checker's strict role rule against the judges' final role verdicts (jobs only).

    .venv/bin/python -I evals/judge/validate_role_check.py [--run rc2] [--judge-dir DIR]

Positive = judges said role_relevant "no" (A and B agree, or C decided). Reports recall (judge-no the rule flags),
precision (flagged items the judges also said no), and the judge-yes items it wrongly flags. The old rule (family regex
only) is shown for comparison. The rules were written from the rc2 verdicts, so these numbers are in-sample.
"""
import argparse
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import agent_eval_checks as C  # noqa: E402
import agent_eval_data as D  # noqa: E402
import merge as M  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="rc2")
    ap.add_argument("--judge-dir", default=HERE)
    args = ap.parse_args()
    remote_says = {p["say"] for p in D.PLACES if p["kind"] == "remote"}
    counts = {"old": {}, "new": {}}
    fps, misses = [], []
    for f in sorted(glob.glob(os.path.join(args.judge_dir, "batches", args.run, "batch_*.jsonl"))):
        name = os.path.basename(f)[:-6]
        rows = M.read_jsonl(f)
        a, b, c = (M.index(M.read_jsonl(os.path.join(args.judge_dir, "answers", args.run, f"{name}.{j}.jsonl"))) for j in "ABC")
        by = {r["reply_id"]: r for r in rows}
        for x in M.merge_batch(rows, a, b, c):
            if x["field"] != "role_relevant" or x["type"] != "jobs" or x["final"] not in ("yes", "no", "unsure"):
                continue
            r = by[x["reply_id"]]
            it = next(i for i in r["items"] if i["idx"] == x["idx"])
            role = D.ROLES[r["ask"]["role_wanted"]]
            job = {"title": it["title"], "company": it["company"], "loc": it["location"]}
            old = not re.search(role["family"], job["title"], re.I)
            new_ok, sig, det = C.check_role(role, [job], remote_asked=r["ask"]["place_wanted"] in remote_says)
            for k, flagged in (("old", old), ("new", not new_ok)):
                counts[k][(x["final"], flagged)] = counts[k].get((x["final"], flagged), 0) + 1
            if not new_ok and x["final"] == "yes":
                fps.append(f"{x['reply_id']} {role['role']}: {job['title'][:60]} [{det[-40:]}]")
            if new_ok and x["final"] == "no":
                misses.append(f"{x['reply_id']} {role['role']}: {job['title'][:60]}")
    for k in ("old", "new"):
        c = counts[k]
        tp, fn, fp, tn = c.get(("no", True), 0), c.get(("no", False), 0), c.get(("yes", True), 0), c.get(("yes", False), 0)
        print(f"{k}: recall {tp}/{tp + fn} = {100 * tp / max(1, tp + fn):.1f}%  precision {tp}/{tp + fp} = {100 * tp / max(1, tp + fp):.1f}%  "
              f"unsure flagged {c.get(('unsure', True), 0)}/{c.get(('unsure', True), 0) + c.get(('unsure', False), 0)}")
    print("judge-yes flagged:", *fps, sep="\n  ")
    print("judge-no missed:", *misses, sep="\n  ")


if __name__ == "__main__":
    main()
