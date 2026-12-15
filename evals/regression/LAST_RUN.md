# Job Elf regression run · 2026-12-15 11:29:43

**699/701 scenarios passed** · 1803 turns · 17401/17403 checks passed (2 failed) · 184s wall · seed 20261213

Latency per reply: p50 0.01s · p95 1.02s · max 5.21s (limit 12s)

Run: `cd /Users/catliu/code/job-elf && .venv/bin/python -I evals/regression/run_regression.py`

## By check

| check | pass | fail | fail % |
|---|---:|---:|---:|
| no_crash | 1803 | 0 | 0.0% |
| identity | 1803 | 0 | 0.0% |
| latency | 1803 | 0 | 0.0% |
| card_valid | 1803 | 0 | 0.0% |
| on_topic | 301 | 0 | 0.0% |
| understood | 800 | 0 | 0.0% |
| role_family | 1371 | 0 | 0.0% |
| location | 1371 | 0 | 0.0% |
| level | 1371 | 0 | 0.0% |
| one_per_company | 555 | 0 | 0.0% |
| more_no_repeat | 176 | 0 | 0.0% |
| fit_cap | 1371 | 0 | 0.0% |
| why_skills | 79 | 0 | 0.0% |
| currency | 1371 | 0 | 0.0% |
| honest_none | 655 | 2 | 0.3% |
| sponsors_rule | 42 | 0 | 0.0% |
| top10_rule | 18 | 0 | 0.0% |
| state_kept | 339 | 0 | 0.0% |
| intake_kept | 20 | 0 | 0.0% |
| stale_safe | 27 | 0 | 0.0% |
| malformed_safe | 20 | 0 | 0.0% |

## By scenario family

| family | scenarios | passed | failed checks / checks |
|---|---:|---:|---:|
| bare_title | 4 | 4 | 0 / 28 |
| buttons | 55 | 55 | 0 / 2551 |
| change_city | 15 | 15 | 0 / 470 |
| change_remote | 15 | 15 | 0 / 514 |
| change_role | 15 | 15 | 0 / 469 |
| check_job | 15 | 15 | 0 / 158 |
| cv_long | 15 | 15 | 0 / 397 |
| cv_short | 15 | 15 | 0 / 431 |
| events | 18 | 18 | 0 / 388 |
| filler | 35 | 35 | 0 / 476 |
| followup_kept | 5 | 5 | 0 / 135 |
| forget_me | 11 | 11 | 0 / 414 |
| freetext | 95 | 95 | 0 / 1091 |
| malformed_tap | 20 | 19 | 1 / 356 |
| midflow_intake | 20 | 20 | 0 / 906 |
| midflow_results | 20 | 19 | 1 / 523 |
| more_x3 | 40 | 40 | 0 / 1732 |
| no_search_cmd | 4 | 4 | 0 / 28 |
| nontech_role | 58 | 58 | 0 / 766 |
| not_for_me | 19 | 19 | 0 / 1161 |
| offtopic | 15 | 15 | 0 / 75 |
| people | 18 | 18 | 0 / 409 |
| preferences | 13 | 13 | 0 / 380 |
| prep_me | 9 | 9 | 0 / 219 |
| returning | 12 | 12 | 0 / 307 |
| sponsors | 35 | 35 | 0 / 892 |
| stale_chain | 1 | 1 | 0 / 49 |
| stale_tap | 25 | 25 | 0 / 293 |
| top10 | 30 | 30 | 0 / 995 |
| typo | 35 | 35 | 0 / 413 |
| why_fit | 14 | 14 | 0 / 377 |

## Failure groups (check : bucket)

| group | failed checks | scenarios | example |
|---|---:|---:|---|
| honest_none:index has matches | 2 | 2 | `malformed_tap-010` “Senior doctor jobs remote in the UK” → says none, but index has: ['Senior Recruitment Consultant - Doctors Division @ Remote (United Kingdom)'] |

Every failed check with its transcript: `LAST_RUN_failures.json`. Summary JSON: `LAST_RUN.json`.
