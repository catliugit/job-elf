# Job Elf regression run · 2026-12-14 23:21:46

**1/1 scenarios passed** · 1 turns · 21/21 checks passed (0 failed) · 5s wall · seed 20261213

Latency per reply: p50 1.7s · p95 1.7s · max 1.7s (limit 12s)

Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`

## By check

| check | pass | fail | fail % |
|---|---:|---:|---:|
| no_crash | 1 | 0 | 0.0% |
| identity | 1 | 0 | 0.0% |
| latency | 1 | 0 | 0.0% |
| card_valid | 1 | 0 | 0.0% |
| understood | 1 | 0 | 0.0% |
| role_family | 3 | 0 | 0.0% |
| location | 3 | 0 | 0.0% |
| level | 3 | 0 | 0.0% |
| one_per_company | 1 | 0 | 0.0% |
| fit_cap | 3 | 0 | 0.0% |
| currency | 3 | 0 | 0.0% |

## By scenario family

| family | scenarios | passed | failed checks / checks |
|---|---:|---:|---:|
| nontech_role | 1 | 1 | 0 / 21 |

## Failure groups (check : bucket)

| group | failed checks | scenarios | example |
|---|---:|---:|---|

Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.
