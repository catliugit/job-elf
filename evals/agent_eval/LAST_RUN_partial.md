# Job Elf agent eval · run `push-rec-ids2` · 2026-12-15 12:40:20

**Scenario pass rate: 5/6 = 83.3%** (a scenario passes only if every check on every turn passes) · 17 turns · 16s wall  _(PARTIAL run: sample/only/shard)_

Latency per reply (with parallel workers): p50 0.09s · p95 6.31s · max 6.31s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| recruiters_links | 6 | 0 | 100.0% |
| recruiters_match | 5 | 1 | 83.3% |

Job-level accuracy (every shown job): level 100.0% of 14 · location 100.0% of 14 · role 100.0% of 14
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 0

## Top 15 failure clusters (check : root signature)

### 1. `recruiters_match` : `recruiter_link_wrong_role` · 1 failed replies in 1 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae1909` say: “recruiters for this”
  - 3/5 links lack role words: ['🏢 Adecco UK Sheffield · IT ↗', '🏢 Hays Sheffield · IT & technology ↗', '🏢 Michael Page Sheffield · Technology ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for ux designer jobs in Sheffield 5 tech & IT agencies in or near Sheffield. Pick one and call or send your CV. - 🏢 **[Reed](https://www.reed.com/offices/reed-recruitment-sheffield)** · Marke

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| followup | 3 | 3 | 100.0% |
| recruiters | 3 | 2 | 66.7% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 1 | 1 | 100.0% | n/a |
| uk_city | 3 | 2 | 66.7% | n/a |
| uk_country | 1 | 1 | 100.0% | n/a |
| us_city | 1 | 1 | 100.0% | n/a |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| care | 1 | 1 | 100.0% |
| design | 1 | 0 | 0.0% |
| finance | 1 | 1 | 100.0% |
| nhs | 1 | 1 | 100.0% |
| teaching | 1 | 1 | 100.0% |
| tech | 1 | 1 | 100.0% |

## Diff against previous run

Previous: run `push-rec-sample2` at 2026-12-15 12:39:46. Scenario pass rate 99.3% -> 83.3%. Fixed 2 scenarios, newly failing 1.

| check | before | after |
|---|---:|---:|
| recruiters_links | 100.0% | 100.0% |
| recruiters_match | 86.7% | 83.3% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| recruiters_match : recruiter_link_wrong_role | 2 | 1 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/push-rec-ids2/results.jsonl`.
