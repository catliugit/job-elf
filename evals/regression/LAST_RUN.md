# Job Elf regression run · 2026-12-15 03:02:28

**683/701 scenarios passed** · 1803 turns · 17271/17289 checks passed (18 failed) · 8976s wall · seed 20261213

Latency per reply: p50 0.01s · p95 1.62s · max 6.05s (limit 12s)

Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`

## By check

| check | pass | fail | fail % |
|---|---:|---:|---:|
| no_crash | 1786 | 17 | 0.9% |
| identity | 1786 | 0 | 0.0% |
| latency | 1786 | 0 | 0.0% |
| card_valid | 1786 | 0 | 0.0% |
| on_topic | 284 | 0 | 0.0% |
| understood | 798 | 0 | 0.0% |
| role_family | 1372 | 0 | 0.0% |
| location | 1372 | 0 | 0.0% |
| level | 1372 | 0 | 0.0% |
| one_per_company | 553 | 0 | 0.0% |
| more_no_repeat | 173 | 0 | 0.0% |
| fit_cap | 1372 | 0 | 0.0% |
| why_skills | 79 | 0 | 0.0% |
| currency | 1372 | 0 | 0.0% |
| honest_none | 657 | 1 | 0.2% |
| sponsors_rule | 43 | 0 | 0.0% |
| top10_rule | 18 | 0 | 0.0% |
| state_kept | 324 | 0 | 0.0% |
| intake_kept | 20 | 0 | 0.0% |
| stale_safe | 27 | 0 | 0.0% |
| malformed_safe | 20 | 0 | 0.0% |

## By scenario family

| family | scenarios | passed | failed checks / checks |
|---|---:|---:|---:|
| bare_title | 4 | 4 | 0 / 28 |
| buttons | 55 | 55 | 0 / 2530 |
| change_city | 15 | 15 | 0 / 480 |
| change_remote | 15 | 15 | 0 / 540 |
| change_role | 15 | 15 | 0 / 469 |
| check_job | 15 | 15 | 0 / 157 |
| cv_long | 15 | 15 | 0 / 367 |
| cv_short | 15 | 15 | 0 / 439 |
| events | 18 | 18 | 0 / 373 |
| filler | 35 | 35 | 0 / 496 |
| followup_kept | 5 | 3 | 2 / 121 |
| forget_me | 11 | 11 | 0 / 414 |
| freetext | 95 | 95 | 0 / 1097 |
| malformed_tap | 20 | 20 | 0 / 360 |
| midflow_intake | 20 | 20 | 0 / 916 |
| midflow_results | 20 | 20 | 0 / 528 |
| more_x3 | 40 | 40 | 0 / 1718 |
| no_search_cmd | 4 | 4 | 0 / 28 |
| nontech_role | 58 | 57 | 1 / 724 |
| not_for_me | 19 | 19 | 0 / 1161 |
| offtopic | 15 | 15 | 0 / 75 |
| people | 18 | 3 | 15 / 299 |
| preferences | 13 | 13 | 0 / 380 |
| prep_me | 9 | 9 | 0 / 219 |
| returning | 12 | 12 | 0 / 302 |
| sponsors | 35 | 35 | 0 / 925 |
| stale_chain | 1 | 1 | 0 / 49 |
| stale_tap | 25 | 25 | 0 / 293 |
| top10 | 30 | 30 | 0 / 1005 |
| typo | 35 | 35 | 0 / 419 |
| why_fit | 14 | 14 | 0 / 377 |

## Failure groups (check : bucket)

| group | failed checks | scenarios | example |
|---|---:|---:|---|
| no_crash:NameError: name '_TITLE_NOISE_RE' is not defined | | 17 | 17 | `followup_kept-003` “contacts for job 2” → NameError: name '_TITLE_NOISE_RE' is not defined / ^^^^
  File "/Users/catliu/code/job-elf/agent.py", line 5238, in route_message
    return |
| honest_none:70% claim | 1 | 1 | `nontech_role-051` “physics teacher jobs in Bristol” → says none reach 70%, but exact-title level-ok jobs here: ['Teacher of RE and Geography @ Malvern, WR14 1WD, United Kingdom', 'EYFS & Year 1  |

Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.
