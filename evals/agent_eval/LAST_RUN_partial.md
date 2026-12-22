# Job Elf agent eval · run `v36fix` · 2026-12-22 17:15:53

**Scenario pass rate: 3/7 = 42.9%** (a scenario passes only if every check on every turn passes) · 15 turns · 11s wall  _(PARTIAL run: sample/only/shard)_

Latency per reply (with parallel workers): p50 0.56s · p95 1.85s · max 1.85s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| no_crash | 15 | 0 | 100.0% |
| latency | 15 | 0 | 100.0% |
| no_fallthrough | 15 | 0 | 100.0% |
| understood | 11 | 2 | 84.6% |
| place_echo | 10 | 3 | 76.9% |
| location | 1 | 0 | 100.0% |
| role | 0 | 1 | 0.0% |
| level | 1 | 0 | 100.0% |
| gap_none | 1 | 0 | 100.0% |
| buttons | 15 | 0 | 100.0% |

Job-level accuracy (every shown job): level 100.0% of 1 · location 100.0% of 1 · role 100.0% of 1
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 0

## Top 15 failure clusters (check : root signature)

### 1. `understood` : `asked_instead_of_search:continent` · 1 failed replies in 1 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae1099` say: “graduate analyst”
  - title='Job Elf · Which job?' text='**Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title.\n\n_Options: Data analyst, Business analyst, Financial'
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title. _Options: Data analyst, Business analyst, Financial analyst, Operations analyst, Risk analyst, Policy analyst, Any analyst job, S

### 2. `place_echo` : `place_not_echoed:continent` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1099` say: “graduate analyst”
  - wanted one of ['oceania', 'australia', 'pacific']
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title. _Options: Data analyst, Business analyst, Financial analyst, Operations analyst, Risk analyst, Policy analyst, Any analyst job, S

### 3. `understood` : `asked_instead_of_search:uk_nation` · 1 failed replies in 1 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae3017` say: “Researcher”
  - title='Job Elf · Which job?' text='**Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title.\n\n_Options: Research assistant, Research associate, Researc'
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title. _Options: Research assistant, Research associate, Research scientist, User researcher, Market research analyst, Policy researcher, Any 

### 4. `place_echo` : `place_not_echoed:uk_nation` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3017` say: “Researcher”
  - wanted one of ['northern ireland', 'northern ireland']
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title. _Options: Research assistant, Research associate, Research scientist, User researcher, Market research analyst, Policy researcher, Any 

### 5. `place_echo` : `place_not_echoed:us_state` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3447` say: “qa engnieer jobs in Teas”
  - wanted one of ['texas', 'texas']
  - reply: Job Elf · No live matches | _I read *engnieer* as *engineer*._ I couldn't find any live **qa engineer jobs in Teas** in my sources today, and I won't pad your results with jobs you can't take. Try a nearby city or a broader job title.

### 6. `role` : `role:hospitality/Hotel receptionist` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae3645` say: “hotel receptionist vacancies in Richmond”
  - 'Receptionist Part-Time 25 Hours per Week' @ Thornbury Road Centre for Health [sibling_specialism]
  - reply: Job Elf · No hotel receptionist jobs in Richmond today · closest: receptionist | ⚠️ _No live hotel receptionist jobs in Richmond right now, so these are the closest match: receptionist jobs in Richmond._ 🎯 **Your best match: receptionist job in Richmond** **1.  JOBS: Receptionist Part-Time 25 Hours 

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| followup | 2 | 1 | 50.0% |
| intake | 2 | 0 | 0.0% |
| typo | 3 | 2 | 66.7% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 1 | 0 | 0.0% | 100.0% |
| continent | 2 | 1 | 50.0% | n/a |
| remote | 1 | 1 | 100.0% | n/a |
| uk_nation | 1 | 0 | 0.0% | n/a |
| us_state | 2 | 1 | 50.0% | n/a |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| design | 1 | 1 | 100.0% |
| grad | 1 | 0 | 0.0% |
| hospitality | 1 | 0 | 0.0% |
| misc | 1 | 0 | 0.0% |
| tech | 1 | 0 | 0.0% |
| trades | 2 | 2 | 100.0% |

## Diff against previous run

Previous: run `v36fix` at 2026-12-22 17:15:27. Scenario pass rate 46.2% -> 42.9%. Fixed 3 scenarios, newly failing 0.

| check | before | after |
|---|---:|---:|
| no_crash | 100.0% | 100.0% |
| latency | 100.0% | 100.0% |
| no_fallthrough | 100.0% | 100.0% |
| understood | 77.3% | 84.6% |
| place_echo | 81.8% | 76.9% |
| location | 100.0% | 100.0% |
| role | 0.0% | 0.0% |
| level | 100.0% | 100.0% |
| gap_none | 100.0% | 100.0% |
| buttons | 100.0% | 100.0% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| understood : asked_instead_of_search:continent | 2 | 1 |
| place_echo : place_not_echoed:remote | 1 | 0 |
| understood : asked_instead_of_search:us_state | 1 | 0 |
| understood : asked_instead_of_search:remote | 1 | 0 |
| role : role:hospitality/Hotel receptionist | 1 | 1 |
| place_echo : place_not_echoed:continent | 1 | 1 |
| understood : asked_instead_of_search:uk_nation | 1 | 1 |
| place_echo : place_not_echoed:uk_nation | 1 | 1 |
| place_echo : place_not_echoed:us_state | 1 | 1 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/v36fix/results.jsonl`.
