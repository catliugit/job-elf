# Job Elf agent eval · run `rec-after` · 2026-12-15 07:42:57

**Scenario pass rate: 300/300 = 100.0%** (a scenario passes only if every check on every turn passes) · 460 turns · 0s wall  _(PARTIAL run: sample/only/shard)_

Latency per reply (with parallel workers): p50 0.44s · p95 1.17s · max 3.82s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| buttons | 460 | 0 | 100.0% |
| recruiters_links | 18 | 0 | 100.0% |
| recruiters_match | 7 | 0 | 100.0% |

Job-level accuracy (every shown job): level 100.0% of 333 · location 99.1% of 333 · role 98.5% of 333
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 5

## Top 15 failure clusters (check : root signature)

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 15 | 15 | 100.0% |
| career_change | 12 | 12 | 100.0% |
| cv | 18 | 18 | 100.0% |
| events | 9 | 9 | 100.0% |
| followup | 51 | 51 | 100.0% |
| grad | 30 | 30 | 100.0% |
| intake | 18 | 18 | 100.0% |
| plain | 72 | 72 | 100.0% |
| recruiters | 9 | 9 | 100.0% |
| remote | 18 | 18 | 100.0% |
| senior | 12 | 12 | 100.0% |
| typo | 24 | 24 | 100.0% |
| visa | 12 | 12 | 100.0% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 40 | 40 | 100.0% | n/a |
| ca_city | 4 | 4 | 100.0% | n/a |
| continent | 5 | 5 | 100.0% | n/a |
| country | 10 | 10 | 100.0% | n/a |
| postcode | 9 | 9 | 100.0% | n/a |
| remote | 31 | 31 | 100.0% | n/a |
| uk_city | 73 | 73 | 100.0% | n/a |
| uk_country | 5 | 5 | 100.0% | n/a |
| uk_county | 6 | 6 | 100.0% | n/a |
| uk_nation | 5 | 5 | 100.0% | n/a |
| uk_town | 20 | 20 | 100.0% | n/a |
| us_city | 48 | 48 | 100.0% | n/a |
| us_state | 10 | 10 | 100.0% | n/a |
| world_city | 34 | 34 | 100.0% | n/a |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 13 | 13 | 100.0% |
| care | 11 | 11 | 100.0% |
| data | 19 | 19 | 100.0% |
| design | 13 | 13 | 100.0% |
| engineering | 13 | 13 | 100.0% |
| finance | 26 | 26 | 100.0% |
| grad | 14 | 14 | 100.0% |
| hospitality | 12 | 12 | 100.0% |
| legal | 14 | 14 | 100.0% |
| logistics | 16 | 16 | 100.0% |
| marketing | 17 | 17 | 100.0% |
| misc | 18 | 18 | 100.0% |
| nhs | 16 | 16 | 100.0% |
| office | 13 | 13 | 100.0% |
| retail | 17 | 17 | 100.0% |
| teaching | 20 | 20 | 100.0% |
| tech | 31 | 31 | 100.0% |
| trades | 17 | 17 | 100.0% |

## Diff against previous run

Previous: run `rec-after` at 2026-12-15 07:42:36. Scenario pass rate 100.0% -> 100.0%. Fixed 0 scenarios, newly failing 0.

| check | before | after |
|---|---:|---:|
| buttons | 100.0% | 100.0% |
| recruiters_links | 100.0% | 100.0% |
| recruiters_match | 100.0% | 100.0% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/rec-after/results.jsonl`.
