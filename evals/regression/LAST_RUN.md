# Job Elf regression run · 2026-12-22 17:50:50

**699/701 scenarios passed** · 1803 turns · 16864/16866 checks passed (2 failed) · 267s wall · seed 20261213

Latency per reply: p50 0.02s · p95 1.53s · max 7.25s (limit 12s)

Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`

## By check

| check | pass | fail | fail % |
|---|---:|---:|---:|
| no_crash | 1803 | 0 | 0.0% |
| identity | 1803 | 0 | 0.0% |
| latency | 1803 | 0 | 0.0% |
| card_valid | 1803 | 0 | 0.0% |
| on_topic | 301 | 0 | 0.0% |
| understood | 792 | 0 | 0.0% |
| role_family | 1269 | 0 | 0.0% |
| location | 1269 | 0 | 0.0% |
| level | 1269 | 0 | 0.0% |
| one_per_company | 528 | 0 | 0.0% |
| more_no_repeat | 148 | 0 | 0.0% |
| fit_cap | 1269 | 0 | 0.0% |
| why_skills | 71 | 0 | 0.0% |
| currency | 1269 | 0 | 0.0% |
| honest_none | 700 | 2 | 0.3% |
| sponsors_rule | 34 | 0 | 0.0% |
| top10_rule | 17 | 0 | 0.0% |
| state_kept | 347 | 0 | 0.0% |
| intake_kept | 20 | 0 | 0.0% |
| stale_safe | 27 | 0 | 0.0% |
| malformed_safe | 20 | 0 | 0.0% |

## By scenario family

| family | scenarios | passed | failed checks / checks |
|---|---:|---:|---:|
| bare_title | 4 | 4 | 0 / 28 |
| buttons | 55 | 55 | 0 / 2523 |
| change_city | 15 | 15 | 0 / 438 |
| change_remote | 15 | 15 | 0 / 512 |
| change_role | 15 | 15 | 0 / 451 |
| check_job | 15 | 15 | 0 / 158 |
| cv_long | 15 | 15 | 0 / 398 |
| cv_short | 15 | 15 | 0 / 421 |
| events | 18 | 18 | 0 / 383 |
| filler | 35 | 35 | 0 / 445 |
| followup_kept | 5 | 5 | 0 / 135 |
| forget_me | 11 | 11 | 0 / 414 |
| freetext | 95 | 95 | 0 / 1050 |
| malformed_tap | 20 | 20 | 0 / 356 |
| midflow_intake | 20 | 20 | 0 / 893 |
| midflow_results | 20 | 20 | 0 / 510 |
| more_x3 | 40 | 40 | 0 / 1644 |
| no_search_cmd | 4 | 4 | 0 / 28 |
| nontech_role | 58 | 57 | 1 / 720 |
| not_for_me | 19 | 19 | 0 / 1144 |
| offtopic | 15 | 15 | 0 / 75 |
| people | 18 | 18 | 0 / 404 |
| preferences | 13 | 13 | 0 / 380 |
| prep_me | 9 | 9 | 0 / 219 |
| returning | 12 | 12 | 0 / 302 |
| sponsors | 35 | 35 | 0 / 844 |
| stale_chain | 1 | 1 | 0 / 49 |
| stale_tap | 25 | 25 | 0 / 293 |
| top10 | 30 | 29 | 1 / 877 |
| typo | 35 | 35 | 0 / 395 |
| why_fit | 14 | 14 | 0 / 377 |

## Failure groups (check : bucket)

| group | failed checks | scenarios | example |
|---|---:|---:|---|
| honest_none:70% claim | 2 | 2 | `nontech_role-051` “physics teacher jobs in Bristol” → says none reach 70%, but exact-title level-ok jobs here: ['Teacher of RE and Geography @ Malvern, WR14 1WD, United Kingdom', 'EYFS & Year 1  |

Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.
