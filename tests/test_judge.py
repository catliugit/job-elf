"""Tests for evals/judge (batch building and judge merging). Run: .venv/bin/python tests/test_judge.py"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals", "judge"))
sys.path.insert(0, os.path.join(ROOT, "evals"))
import make_batches as MB  # noqa: E402
import merge as M  # noqa: E402


def v(x, w="r"):
    return {"v": x, "why": w}


def ans(rid, idx, loc, role, lvl="yes"):
    return {"reply_id": rid, "items": [{"idx": idx, "location_ok": v(loc), "role_relevant": v(role), "level_ok": v(lvl)}]}


ROW = {"reply_id": "ae1:0", "type": "jobs", "ask": {}, "items": [{"idx": 0, "title": "t"}]}


class Batches(unittest.TestCase):
    def pool(self):
        res = {"ae1": {"turns": [{"say": "nurse in Leeds", "kind": "search", "jobs": [{"t": "Nurse", "c": "NHS", "l": "Leeds", "u": "x"}]},
                                 {"say": "recruiters", "kind": "recruiters", "title": "", "text": "", "recruiters": [{"label": "Pulse", "u": "u"}]}]}}
        scn = {"ae1": {"id": "ae1", "role": "Nurse", "place": "leeds", "group": "health", "place_cat": "uk_city", "level": None, "cv": False,
                       "turns": [{"kind": "search"}, {"kind": "recruiters"}]}}
        return MB.build_pool(res, scn, {"leeds": {"say": "Leeds"}})

    def test_items_carry_no_agent_reasoning_fields(self):
        keys = {k for p in self.pool() for it in p["items"] for k in it}
        self.assertFalse(keys & {"why", "badges", "fit", "u", "url"})

    def test_each_turn_with_items_becomes_one_reply_with_its_type(self):
        self.assertEqual([p["type"] for p in self.pool()], ["jobs", "recruiters"])

    def test_pick_is_deterministic(self):
        p = self.pool() * 1
        self.assertEqual(MB.pick(p, 5), MB.pick(p, 5))

    def test_batches_hold_at_most_the_batch_size(self):
        pool = [{"reply_id": f"s{i}:0", "type": "jobs", "stratum": ["jobs", "g", "c"], "ask": {}, "items": [{"title": "t"}]} for i in range(30)]
        with tempfile.TemporaryDirectory() as d:
            files = MB.write_batches(pool, d, 25)
            sizes = [sum(1 for _ in open(f)) for f in files]
        self.assertEqual(sizes, [25, 5])


class Merge(unittest.TestCase):
    def run_merge(self, a, b, c=None):
        return M.merge_batch([ROW], M.index([a]), M.index([b]), M.index([c] if c else []))

    def test_agreement_is_not_flagged(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "no"), ans("ae1:0", 0, "yes", "no"))
        self.assertFalse(any(x["disagree"] for x in r))

    def test_yes_versus_unsure_counts_as_disagreement(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "yes"), ans("ae1:0", 0, "unsure", "yes"))
        self.assertEqual([x["field"] for x in r if x["disagree"]], ["location_ok"])

    def test_adjudicator_settles_a_disagreement(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "yes"), ans("ae1:0", 0, "no", "yes"), ans("ae1:0", 0, "no", "yes"))
        self.assertEqual({x["field"]: x["final"] for x in r}["location_ok"], "no")

    def test_unadjudicated_disagreement_is_left_out_of_rates(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "yes"), ans("ae1:0", 0, "no", "yes"))
        s = M.summarize(r)
        self.assertEqual(s["rates"]["all"]["location_ok"]["disputed"], 1)
        self.assertIsNone(s["rates"]["all"]["location_ok"]["yes_rate"])

    def test_disagreement_rate_counts_items(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "yes"), ans("ae1:0", 0, "no", "yes"))
        s = M.summarize(r)
        self.assertEqual((s["items_judged"], s["items_with_any_disagreement"]), (1, 1))

    def test_adjudication_file_holds_only_disputed_items_with_both_verdicts(self):
        a, b = ans("ae1:0", 0, "yes", "yes"), ans("ae1:0", 0, "no", "yes")
        recs = self.run_merge(a, b)
        with tempfile.TemporaryDirectory() as d:
            n = M.write_adjudication("batch_001", [ROW], M.index([a]), M.index([b]), recs, d)
            body = open(os.path.join(d, "batch_001.jsonl")).read()
        self.assertEqual(n, 1)
        self.assertIn('"judge_A"', body)
        self.assertIn('"judge_B"', body)

    def test_events_and_recruiters_have_no_level_field_judged(self):
        row = {**ROW, "type": "events"}
        r = M.merge_batch([row], M.index([ans("ae1:0", 0, "yes", "yes", "na")]), M.index([ans("ae1:0", 0, "yes", "yes", "na")]), {})
        self.assertNotIn("level_ok", {x["field"] for x in r})

    def test_missing_judge_answers_are_reported_not_counted(self):
        r = self.run_merge(ans("ae1:0", 0, "yes", "yes"), {"reply_id": "other", "items": []})
        self.assertEqual(M.summarize(r)["unanswered_fields"], 3)


if __name__ == "__main__":
    unittest.main()
