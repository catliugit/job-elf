# Job Elf regression run · 2026-12-14 07:10:54

**700/701 scenarios passed** · 1803 turns · 15813/15814 checks passed (1 failed) · 93s wall · seed 20261213

Latency per reply: p50 0.01s · p95 1.22s · max 6.01s (limit 12s)

Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`

## By check

| check | pass | fail | fail % |
|---|---:|---:|---:|
| no_crash | 1803 | 0 | 0.0% |
| identity | 1803 | 0 | 0.0% |
| latency | 1803 | 0 | 0.0% |
| card_valid | 1803 | 0 | 0.0% |
| on_topic | 301 | 0 | 0.0% |
| understood | 775 | 0 | 0.0% |
| role_family | 1069 | 0 | 0.0% |
| location | 1069 | 0 | 0.0% |
| level | 1069 | 0 | 0.0% |
| one_per_company | 477 | 0 | 0.0% |
| more_no_repeat | 91 | 0 | 0.0% |
| fit_cap | 1069 | 0 | 0.0% |
| why_skills | 54 | 0 | 0.0% |
| currency | 1069 | 0 | 0.0% |
| honest_none | 777 | 1 | 0.1% |
| sponsors_rule | 32 | 0 | 0.0% |
| top10_rule | 17 | 0 | 0.0% |
| state_kept | 363 | 0 | 0.0% |
| intake_kept | 20 | 0 | 0.0% |
| stale_safe | 27 | 0 | 0.0% |
| malformed_safe | 20 | 0 | 0.0% |

## By scenario family

| family | scenarios | passed | failed checks / checks |
|---|---:|---:|---:|
| bare_title | 4 | 4 | 0 / 28 |
| buttons | 55 | 55 | 0 / 2472 |
| change_city | 15 | 15 | 0 / 410 |
| change_remote | 15 | 15 | 0 / 399 |
| change_role | 15 | 15 | 0 / 453 |
| check_job | 15 | 15 | 0 / 157 |
| cv_long | 15 | 15 | 0 / 339 |
| cv_short | 15 | 15 | 0 / 343 |
| events | 18 | 18 | 0 / 336 |
| filler | 35 | 35 | 0 / 399 |
| followup_kept | 5 | 5 | 0 / 135 |
| forget_me | 11 | 11 | 0 / 379 |
| freetext | 95 | 95 | 0 / 1015 |
| malformed_tap | 20 | 20 | 0 / 336 |
| midflow_intake | 20 | 20 | 0 / 906 |
| midflow_results | 20 | 20 | 0 / 480 |
| more_x3 | 40 | 40 | 0 / 1474 |
| no_search_cmd | 4 | 4 | 0 / 28 |
| nontech_role | 58 | 57 | 1 / 671 |
| not_for_me | 19 | 19 | 0 / 1037 |
| offtopic | 15 | 15 | 0 / 75 |
| people | 18 | 18 | 0 / 375 |
| preferences | 13 | 13 | 0 / 372 |
| prep_me | 9 | 9 | 0 / 219 |
| returning | 12 | 12 | 0 / 302 |
| sponsors | 35 | 35 | 0 / 804 |
| stale_chain | 1 | 1 | 0 / 49 |
| stale_tap | 25 | 25 | 0 / 293 |
| top10 | 30 | 30 | 0 / 749 |
| typo | 35 | 35 | 0 / 402 |
| why_fit | 14 | 14 | 0 / 377 |

## Failure groups (check : bucket)

| group | failed checks | scenarios | example |
|---|---:|---:|---|
| honest_none:70% claim | 1 | 1 | `nontech_role-039` “secondary maths teacher jobs in Manchester” → says none reach 70%, but exact-title level-ok jobs here: ['Teacher of Science (Temporary) @ Wetherby, Leeds LS22 6JS, United Kingdom', 'Teac |

Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.
