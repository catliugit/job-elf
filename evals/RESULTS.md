# Ranking evals: quick-match path (Nebius LLM out of credits, so keyword ranking is what users see)

Run: `.venv/bin/python evals/run_evals.py` (12 queries in `evals/queries.txt`, real sources plus the cached index in `data/`, same `parse_request -> find_matches` path as the agent; Adzuna keys are not set locally).
The numbers count failures in the top 3 across all 12 queries. Lower is better.

| check        | run 0 (HEAD) | run 1: parse + location + calibration | run 2: React/TS split, no-UK-bias, widen | run 3: "snr" + recency |
|--------------|-----:|-----:|-----:|-----:|
| empty        | 4 | 0 | 0 | 0 |
| duplicate    | 1 | 2 | 2 | 2 |
| seniority    | 1 | 2 | 2 | 1 |
| location     | 7 | 3 | 3 | 4 |
| title        | 0 | 0 | 0 | 0 |
| why          | 0* | 0 | 0 | 0 |
| calibration  | 14 | 0 | 0 | 0 |
| latency >3s  | 0 | 0 | 0 | 0 |
| **total**    | **27** | **7** | **7** | **7** |
| results shown | 21/36 | 32/36 | 32/36 | 32/36 |

\* At HEAD the "why" check could never fire: skills were folded into the role ("data analyst SQL Python"), so the parsed skill list was empty.

## Fixes
1. **Parsing**: words after the last job noun become skills ("data analyst London SQL Python" gives role "data analyst" and skills SQL, Python). World cities (Berlin, Paris and others) count as locations. "customer success" now parses as a role. Together these fixed the 4 empty queries.
2. **Calibration** (`keyword_score`): 20 + 50*title + 25*skills (or 10*title when no skills are given) +/- level, location and recency, capped at 92. A title-only match lands at about 65-86. It used to be 99 for any exact title.
3. **Seniority**: junior/entry queries take -20 for senior/lead/principal/head/staff/manager titles and +5 for junior titles. Senior queries take -15 for junior titles.
4. **Location**: +6 for the city, 0 for remote, -6 for the same country, -15 elsewhere. A remote query gets -12 for non-remote jobs.
5. **Company dedupe**: `next_unseen` picks one job per company stem first ("Whalar" equals "Whalar Group"; Ltd/Group/Inc/UK/Limited/GmbH are stripped), then fills.
6. **Why lines**: these list the user's skills found in the title and description, title fit, level note ("junior-friendly") and location note ("in London" / "remote").
7. **No location** gives "anywhere + remote" and no UK filter on the index. UK-wide is kept only as the retry when a UK city has no hits.
8. **Recency**: +3 for jobs posted in the last 7 days, -3 for jobs older than 30 days. **Generic titles** ("general application", one-word titles) take -10.

## What's left (limited by the candidate pool, not the ranking)
The remaining failures happen because the source pool has no better candidate. For example, "nurse London" has only a US nurse role in the index. Retail assistant jobs in Manchester come from only two companies, so the list falls back to repeats. "Graduate finance analyst London" has just 3 London hits, so the senior one ranks 3rd with a -20 penalty. With Adzuna keys set, the pool, and these numbers, should improve.
