# Job Elf agent eval · run `v36final3` · 2026-12-22 17:51:54

**Scenario pass rate: 988/1000 = 98.8%** (a scenario passes only if every check on every turn passes) · 1546 turns · 328s wall  _(GATE run: fixed stratified 1,000 subset)_

Latency per reply (with parallel workers): p50 0.51s · p95 1.64s · max 7.24s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| no_crash | 1546 | 0 | 100.0% |
| latency | 1661 | 0 | 100.0% |
| no_fallthrough | 1661 | 0 | 100.0% |
| understood | 1186 | 2 | 99.8% |
| place_echo | 1266 | 3 | 99.8% |
| location | 474 | 0 | 100.0% |
| role | 473 | 1 | 99.8% |
| level | 474 | 0 | 100.0% |
| gap_none | 474 | 0 | 100.0% |
| buttons | 1546 | 0 | 100.0% |
| recruiters_links | 51 | 0 | 100.0% |
| recruiters_match | 29 | 8 | 78.4% |

Job-level accuracy (every shown job): level 100.0% of 1055 · location 100.0% of 1055 · role 100.0% of 1055
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 5

## Top 15 failure clusters (check : root signature)

### 1. `recruiters_match` : `recruiter_link_wrong_role` · 6 failed replies in 6 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae1142` say: “recruiters for this”
  - 1/3 links lack role words: ['🏢 Adecco UK Colchester · Media ↗']
  - reply: Job Elf · Recruiters who hire for digital marketing executive jobs in Colchester | ### Recruiters who hire for digital marketing executive jobs in Colchester 3 marketing & creative agencies in or near Colchester. Pick one and call or send your CV. 1. [Reed · M
- `ae1529` say: “who to contact”
  - 1/3 links lack role words: ['🏢 Hays near Lancaster, England · Marketing ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for graphic designer jobs in Lancaster, England 3 marketing & creative agencies in or near Lancaster, England. Pick one and call or send your CV. - 🏢 **[Reed](https://www.reed.com/offices/ree
- `ae1909` say: “recruiters for this”
  - 3/5 links lack role words: ['🏢 Adecco UK Sheffield · IT ↗', '🏢 Hays Sheffield · IT & technology ↗', '🏢 Michael Page Sheffield · Technology ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for ux designer jobs in Sheffield 5 tech & IT agencies in or near Sheffield. Pick one and call or send your CV. - 🏢 **[Reed](https://www.reed.com/offices/reed-recruitment-sheffield)** · Marke

### 2. `recruiters_match` : `recruiter_link_wrong_city` · 2 failed replies in 2 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae0131` say: “which recruiters should I contact?”
  - 3/3 links lack 'remote': ['🏢 Pulse · Pharmacy ↗', '🏢 Your World Healthcare · Pharmacy ↗', '🏢 Sanctuary Personnel · Pharmacy ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for pharmacist jobs 3 pharmacy agencies. Pick one and call or send your CV. - 🏢 **[Pulse](https://www.pulsejobs.com/specialisms/healthcare-science/pharmacy-jobs/)** · Pharmacy desk, UK-wide t
- `ae2799` say: “which recruiters should I contact?”
  - 8/8 links lack 'remote': ['🏢 Hourglass Education (f · Teachers ↗', '🏢 Sanctuary Personnel · Education ↗', '🏢 Teaching Personnel · Teaching ↗']
  - reply: Job Elf · Recruiters who hire for tutor jobs | ### Recruiters who hire for tutor jobs 8 education & teaching agencies. Pick one and call or send your CV. 1. [Hourglass Education (formerly Engage Education) · Teachers desk, UK-wide team](https://www.hourglassed

### 3. `understood` : `asked_instead_of_search:continent` · 1 failed replies in 1 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae1099` say: “graduate analyst”
  - title='Job Elf · Which job?' text='**Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title.\n\n_Options: Data analyst, Business analyst, Financial'
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title. _Options: Data analyst, Business analyst, Financial analyst, Operations analyst, Risk analyst, Policy analyst, Any analyst job, S

### 4. `place_echo` : `place_not_echoed:continent` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1099` say: “graduate analyst”
  - wanted one of ['oceania', 'australia', 'pacific']
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **graduate analyst**. Which **job** is closest? Tap one, or type any job title. _Options: Data analyst, Business analyst, Financial analyst, Operations analyst, Risk analyst, Policy analyst, Any analyst job, S

### 5. `understood` : `asked_instead_of_search:uk_nation` · 1 failed replies in 1 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae3017` say: “Researcher”
  - title='Job Elf · Which job?' text='**Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title.\n\n_Options: Research assistant, Research associate, Researc'
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title. _Options: Research assistant, Research associate, Research scientist, User researcher, Market research analyst, Policy researcher, Any 

### 6. `place_echo` : `place_not_echoed:uk_nation` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3017` say: “Researcher”
  - wanted one of ['northern ireland', 'northern ireland']
  - reply: Job Elf · Which job? | **Step 2 · Job** · You said **Researcher**. Which **job** is closest? Tap one, or type any job title. _Options: Research assistant, Research associate, Research scientist, User researcher, Market research analyst, Policy researcher, Any 

### 7. `place_echo` : `place_not_echoed:us_state` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3447` say: “qa engnieer jobs in Teas”
  - wanted one of ['texas', 'texas']
  - reply: Job Elf · No live matches | _I read *engnieer* as *engineer*._ I couldn't find any live **qa engineer jobs in Teas** in my sources today, and I won't pad your results with jobs you can't take. Try a nearby city or a broader job title.

### 8. `role` : `role:hospitality/Hotel receptionist` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae3645` say: “hotel receptionist vacancies in Richmond”
  - 'Receptionist Part-Time 25 Hours per Week' @ Thornbury Road Centre for Health [sibling_specialism]
  - reply: Job Elf · No hotel receptionist jobs in Richmond today · closest: receptionist | ⚠️ _No live hotel receptionist jobs in Richmond right now, so these are the closest match: receptionist jobs in Richmond._ 🎯 **Your best match: receptionist job in Richmond** **1.  JOBS: Receptionist Part-Time 25 Hours 

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 50 | 50 | 100.0% |
| career_change | 40 | 40 | 100.0% |
| cv | 60 | 60 | 100.0% |
| events | 30 | 30 | 100.0% |
| followup | 170 | 163 | 95.9% |
| grad | 100 | 100 | 100.0% |
| intake | 60 | 58 | 96.7% |
| plain | 240 | 240 | 100.0% |
| recruiters | 30 | 28 | 93.3% |
| remote | 60 | 60 | 100.0% |
| senior | 40 | 40 | 100.0% |
| typo | 80 | 79 | 98.8% |
| visa | 40 | 40 | 100.0% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 63 | 62 | 98.4% | 100.0% |
| ca_city | 41 | 41 | 100.0% | 100.0% |
| continent | 63 | 62 | 98.4% | 100.0% |
| country | 63 | 63 | 100.0% | 100.0% |
| postcode | 63 | 63 | 100.0% | 100.0% |
| remote | 121 | 119 | 98.3% | 100.0% |
| uk_city | 94 | 92 | 97.9% | 100.0% |
| uk_country | 60 | 60 | 100.0% | 100.0% |
| uk_county | 59 | 59 | 100.0% | 100.0% |
| uk_nation | 59 | 58 | 98.3% | 100.0% |
| uk_town | 81 | 79 | 97.5% | 100.0% |
| us_city | 90 | 89 | 98.9% | 100.0% |
| us_state | 57 | 56 | 98.2% | 100.0% |
| world_city | 86 | 85 | 98.8% | 100.0% |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 55 | 55 | 100.0% |
| care | 51 | 51 | 100.0% |
| data | 42 | 42 | 100.0% |
| design | 50 | 48 | 96.0% |
| engineering | 38 | 37 | 97.4% |
| finance | 64 | 64 | 100.0% |
| grad | 54 | 52 | 96.3% |
| hospitality | 43 | 42 | 97.7% |
| legal | 47 | 47 | 100.0% |
| logistics | 39 | 39 | 100.0% |
| marketing | 72 | 71 | 98.6% |
| misc | 48 | 47 | 97.9% |
| nhs | 68 | 68 | 100.0% |
| office | 70 | 70 | 100.0% |
| retail | 30 | 29 | 96.7% |
| teaching | 67 | 66 | 98.5% |
| tech | 86 | 84 | 97.7% |
| trades | 76 | 76 | 100.0% |

## Diff against previous run

Previous: run `v36final2` at 2026-12-22 17:46:10. Scenario pass rate 98.8% -> 98.8%. Fixed 0 scenarios, newly failing 0.

| check | before | after |
|---|---:|---:|
| no_crash | 100.0% | 100.0% |
| latency | 100.0% | 100.0% |
| no_fallthrough | 100.0% | 100.0% |
| understood | 99.8% | 99.8% |
| place_echo | 99.8% | 99.8% |
| location | 100.0% | 100.0% |
| role | 99.8% | 99.8% |
| level | 100.0% | 100.0% |
| gap_none | 100.0% | 100.0% |
| buttons | 100.0% | 100.0% |
| recruiters_links | 100.0% | 100.0% |
| recruiters_match | 78.4% | 78.4% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| place_echo : place_not_echoed:uk_nation | 1 | 1 |
| understood : asked_instead_of_search:uk_nation | 1 | 1 |
| place_echo : place_not_echoed:continent | 1 | 1 |
| recruiters_match : recruiter_link_wrong_city | 2 | 2 |
| place_echo : place_not_echoed:us_state | 1 | 1 |
| understood : asked_instead_of_search:continent | 1 | 1 |
| role : role:hospitality/Hotel receptionist | 1 | 1 |
| recruiters_match : recruiter_link_wrong_role | 6 | 6 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/v36final3/results.jsonl`.
