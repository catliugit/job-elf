# Job Elf agent eval · run `gate` · 2026-12-14 23:16:10

**Scenario pass rate: 987/1000 = 98.7%** (a scenario passes only if every check on every turn passes) · 1546 turns · 272s wall  _(GATE run: fixed stratified 1,000 subset)_

Latency per reply (with parallel workers): p50 0.47s · p95 1.4s · max 5.78s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| role | 546 | 13 | 97.7% |

Job-level accuracy (every shown job): level 100.0% of 1195 · location 97.6% of 1195 · role 98.1% of 1195
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 15

## Top 15 failure clusters (check : root signature)

### 1. `role` : `role:trades/Bricklayer` · 3 failed replies in 3 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae0735` say: “bricklayer vacancies in London, Ontario”
  - 'Labour Relations Lawyer' @ City of Calgary
  - reply: Job Elf · No bricklayer jobs in London, Ontario today · closest: labourer | ⚠️ _No live bricklayer jobs in London, Ontario right now, so these are the closest match: labourer jobs in Canada._ 🎯 **Your top 2 labourer jobs in Canada** **1. Labour Relations Lawye  JOBS: Labour Relations Lawyer @ Calgar
- `ae3294` say: “bricklayer jobs in England”
  - 'Senior Labour Relations Partner' @ OpenAI
  - reply: Job Elf · No bricklayer jobs in England today · closest: labourer | ⚠️ _No strong bricklayer jobs in England right now, so these are the closest match: labourer jobs in England._ 🎯 **Your best match: labourer job in England** **1. Senior Labour Relations Partn  JOBS: Senior Labour Relations Partner 
- `ae3388` say: “briclayer in the UK”
  - 'Senior Labour Relations Partner' @ OpenAI
  - reply: Job Elf · No bricklayer jobs in the UK today · closest: labourer | ⚠️ _I read *briclayer* as *bricklayer*. No strong bricklayer jobs in the UK right now, so these are the closest match: labourer jobs in the UK._ 🎯 **Your best match: labourer job in the UK** **  JOBS: Senior Labour Relations Partner 

### 2. `role` : `role:retail/Visual merchandiser` · 2 failed replies in 2 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae2054` say: “visual merchandiser jobs, remote UK”
  - 'Sales Associate - San Francisco/Los Angeles' @ Instacart; 'Senior Sales Associate' @ Parsley Health; 'Sales Associate - New York' @ Instacart
  - reply: Job Elf · No visual merchandiser jobs in the UK today · closest: retail assistant | ⚠️ _No strong remote visual merchandiser matches right now, so here are remote retail assistant jobs._ 🎯 **Your top 3 remote retail assistant jobs open to the UK** **1. Sales A  JOBS: Sales Associate - San Francisco/
- `ae4886` say: “Visual merchandiser”
  - 'Joules Short-term Temporary Sales Assistant - Bristol Cribbs' @ Next; 'Customer Assistant - Market Street & Cafe' @ Morrisons; 'Customer Advisor - 18 Hours' @ JoJo Maman Bébé
  - reply: Job Elf · No visual merchandiser jobs in Bristol today · closest: retail assistant | ⚠️ _No live visual merchandiser jobs in Bristol right now, so these are the closest match: retail assistant jobs in Bristol._ 🎯 **Your top 3 retail assistant jobs in Bristol**  JOBS: Joules Short-term Temporary Sale

### 3. `role` : `role:office/Personal assistant` · 2 failed replies in 2 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae2480` say: “personal assistant job near Seattle”
  - 'Clinical Administrative Assistant/Front Desk Coordinator - FLEX - Downtown Seattle' @ One Medical
  - reply: Job Elf · No personal assistant jobs in Seattle today · closest: administrative assistant | ⚠️ _No live personal assistant jobs in Seattle right now, so these are the closest match: administrative assistant jobs in Seattle._ 🎯 **Your best match: administrative  JOBS: Clinical Administrative Assistan
- `ae4319` say: “personal assistant jobs in Cheltenham”
  - 'Receptionist/Administration Assistant' @ Herefordshire and Worcestershire Health and Care NHS Trust; 'School Administrative Assistant' @ Kings Norton Girls' School; 'Assistant Patient Pathway Administrator' @ Oxford Uni
  - reply: Job Elf · No personal assistant jobs in Cheltenham today · closest: administrative assistant | ⚠️ _No live personal assistant jobs in Cheltenham right now, so here are administrative assistant jobs within 50 miles: Worcester, Birmingham, Oxford._ 🎯 **Your top   JOBS: Receptionist/Administration Assi

### 4. `role` : `role:office/Office manager` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae0018` say: “Find me office manager roles in Madrid”
  - 'Executive Assistant' @ Celonis
  - reply: Job Elf · No office manager jobs in Madrid today · closest: executive assistant | ⚠️ _No live office manager jobs in Madrid right now, so these are the closest match: executive assistant jobs in Madrid._ 🎯 **Your best match: executive assistant job in Madrid**  JOBS: Executive Assistant @ Madrid, Sp

### 5. `role` : `role:nhs/Medical receptionist` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae0567` say: “looking for a medical receptionist job in Perth, Scotland”
  - 'Front Desk Agent' @ Accor
  - reply: Job Elf · No medical receptionist jobs in Perth, Scotland today · closest: front desk | ⚠️ _No live medical receptionist jobs in Perth, Scotland right now, so these are the closest match: front desk jobs in Scotland._ 🎯 **Your best match: front desk job in Sco  JOBS: Front Desk Agent @ St Andrews, S

### 6. `role` : `role:nhs/Nurse` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae1676` say: “I need visa sponsorship, nurse in Scotland”
  - 'Care Assistant - Care Home' @ Barchester Healthcare; 'Community Care Assistant' @ Home Instead; 'Care Assistant' @ Home Instead
  - reply: Job Elf · Your 3 healthcare assistant jobs at UK visa sponsors | ⚠️ _No strong nurse jobs in Scotland right now, so these are the closest match: healthcare assistant jobs in Scotland._ 🎯 **Your 3 healthcare assistant jobs at UK visa sponsors** **1. Care Assist  JOBS: Care Assistant - Care Home @ Por

### 7. `role` : `role:hospitality/Hotel receptionist` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae2819` say: “what about in Melbourne?”
  - 'Boardroom Waiter | Mon-Fri | Full-time | Melbourne, VIC' @ Sodexo
  - reply: Job Elf · No bartender jobs in Melbourne today · closest: waiter | ⚠️ _No live bartender jobs in Melbourne right now, so these are the closest match: waiter jobs in Melbourne._ 🎯 **Your best match: waiter job in Melbourne** **1. Boardroom Waiter | Mon-Fri | Fu  JOBS: Boardroom Waiter | Mon-Fri | Ful

### 8. `role` : `role:care/Social worker` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae3228` say: “I'm looking for social worker work in Exeter”
  - 'Support Worker' @ Devon Partnership NHS Trust; 'Clinical Support Worker' @ Royal Devon University Healthcare NHS Foundation Trust; 'Senior AHP Support Worker (Surgery) (Rehabilitation)' @ Royal Devon University Healthca
  - reply: Job Elf · No social worker jobs in Exeter today · closest: support worker | ⚠️ _No live social worker jobs in Exeter right now, so these are the closest match: support worker jobs in Exeter._ 🎯 **Your top 3 support worker jobs in Exeter** **1. Support Worker**  JOBS: Support Worker @ Exeter, EX2 5AF

### 9. `role` : `role:teaching/Tutor` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae3487` say: “tutor jobs in Asia”
  - 'Associate TA Partner' @ Palmetto Clean Technology
  - reply: Job Elf · No tutor jobs in Asia today · closest: teaching assistant | ⚠️ _No live tutor jobs in Asia right now, so these are the closest match: teaching assistant jobs in Asia._ 🎯 **Your best match: teaching assistant job in Asia** **1. Associate TA Partner**   JOBS: Associate TA Partner @ Remote (P

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 50 | 50 | 100.0% |
| career_change | 40 | 40 | 100.0% |
| cv | 60 | 59 | 98.3% |
| events | 30 | 29 | 96.7% |
| followup | 170 | 168 | 98.8% |
| grad | 100 | 100 | 100.0% |
| intake | 60 | 59 | 98.3% |
| plain | 240 | 235 | 97.9% |
| recruiters | 30 | 30 | 100.0% |
| remote | 60 | 59 | 98.3% |
| senior | 40 | 40 | 100.0% |
| typo | 80 | 79 | 98.8% |
| visa | 40 | 39 | 97.5% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 63 | 63 | 100.0% | n/a |
| ca_city | 41 | 40 | 97.6% | n/a |
| continent | 63 | 62 | 98.4% | n/a |
| country | 63 | 63 | 100.0% | n/a |
| postcode | 63 | 61 | 96.8% | n/a |
| remote | 121 | 120 | 99.2% | n/a |
| uk_city | 94 | 93 | 98.9% | n/a |
| uk_country | 60 | 59 | 98.3% | n/a |
| uk_county | 59 | 59 | 100.0% | n/a |
| uk_nation | 59 | 57 | 96.6% | n/a |
| uk_town | 81 | 79 | 97.5% | n/a |
| us_city | 90 | 89 | 98.9% | n/a |
| us_state | 57 | 57 | 100.0% | n/a |
| world_city | 86 | 85 | 98.8% | n/a |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 55 | 55 | 100.0% |
| care | 51 | 50 | 98.0% |
| data | 42 | 42 | 100.0% |
| design | 50 | 50 | 100.0% |
| engineering | 38 | 38 | 100.0% |
| finance | 64 | 64 | 100.0% |
| grad | 54 | 54 | 100.0% |
| hospitality | 43 | 42 | 97.7% |
| legal | 47 | 47 | 100.0% |
| logistics | 39 | 39 | 100.0% |
| marketing | 72 | 72 | 100.0% |
| misc | 48 | 48 | 100.0% |
| nhs | 68 | 66 | 97.1% |
| office | 70 | 67 | 95.7% |
| retail | 30 | 28 | 93.3% |
| teaching | 67 | 66 | 98.5% |
| tech | 86 | 86 | 100.0% |
| trades | 76 | 73 | 96.1% |

## Diff against previous run

No previous run to compare with (this is the baseline).

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/gate/results.jsonl`.
