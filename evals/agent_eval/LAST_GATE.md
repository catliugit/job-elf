# Job Elf agent eval · run `ra-role-after4` · 2026-12-15 11:44:48

**Scenario pass rate: 991/1000 = 99.1%** (a scenario passes only if every check on every turn passes) · 1546 turns · 285s wall  _(GATE run: fixed stratified 1,000 subset)_

Latency per reply (with parallel workers): p50 0.47s · p95 1.4s · max 6.35s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| no_crash | 1546 | 0 | 100.0% |
| latency | 1664 | 0 | 100.0% |
| no_fallthrough | 1664 | 0 | 100.0% |
| understood | 1194 | 0 | 100.0% |
| place_echo | 1274 | 1 | 99.9% |
| location | 488 | 1 | 99.8% |
| role | 488 | 1 | 99.8% |
| level | 489 | 0 | 100.0% |
| gap_none | 489 | 0 | 100.0% |
| buttons | 1546 | 0 | 100.0% |
| recruiters_links | 41 | 0 | 100.0% |
| recruiters_match | 20 | 6 | 76.9% |
| events_date | 1 | 0 | 100.0% |
| events_link | 1 | 0 | 100.0% |
| events_time | 1 | 0 | 100.0% |
| events_where | 1 | 0 | 100.0% |
| events_relevance | 1 | 0 | 100.0% |
| events_dupes | 1 | 0 | 100.0% |

Job-level accuracy (every shown job): level 100.0% of 1121 · location 99.9% of 1121 · role 100.0% of 1121
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 7

## Top 15 failure clusters (check : root signature)

### 1. `recruiters_match` : `recruiter_link_wrong_role` · 3 failed replies in 3 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae1529` say: “who to contact”
  - 1/1 links lack role words: ['🏢 Hays near Lancaster,  · Marketing ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for graphic designer jobs in Lancaster, England Only 1 verified marketing & creative agency in or near Lancaster, England. - 🏢 **[Hays](https://www.hays.co.uk/jobs/marketing)** · Marketing & 
- `ae1909` say: “recruiters for this”
  - 2/2 links lack role words: ['🏢 Hays Sheffield · Marketing ↗', '🏢 Pertemps Sheffield · Marketing ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for ux designer jobs in Sheffield Only 2 verified tech & IT agencies in or near Sheffield. - 🏢 **[Hays](https://www.hays.co.uk/jobs/marketing)** · Marketing & digital desk, Sheffield office ·
- `ae4648` say: “which recruiters should I contact?”
  - 4/4 links lack role words: ['🏢 Sellick Partnership Liverpool · Digital Technology ↗', '🏢 Michael Page Liverpool · Technology ↗', '🏢 Hays Liverpool · IT ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for developer jobs in Liverpool 4 tech & IT agencies in or near Liverpool. Pick one and call or send your CV. - 🏢 **[Sellick Partnership](https://www.sellickpartnership.co.uk/contact/liverpoo

### 2. `recruiters_match` : `recruiter_link_wrong_city` · 2 failed replies in 2 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae0131` say: “which recruiters should I contact?”
  - 5/5 links lack 'remote': ['🏢 Pulse · Nursing ↗', '🏢 Medacs Healthcare · Nurses ↗', '🏢 Your World Healthcare · Nursing ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for pharmacist jobs 8 health & nursing agencies. Pick one and call or send your CV. - 🏢 **[Pulse](https://www.pulsejobs.com/get-in-touch/)** · Nursing desk, UK-wide team · 0333 577 3410 - 🏢 *
- `ae2799` say: “which recruiters should I contact?”
  - 8/8 links lack 'remote': ['🏢 Hourglass Education (f · Teachers ↗', '🏢 Sanctuary Personnel · Education ↗', '🏢 Teaching Personnel · Teaching ↗']
  - reply: Job Elf · Recruiters who hire for tutor jobs | ### Recruiters who hire for tutor jobs 8 education & teaching agencies. Pick one and call or send your CV. 1. [Hourglass Education (formerly Engage Education) · Teachers desk, UK-wide team](https://www.hourglassed

### 3. `recruiters_match` : `recruiter_desk_wrong_field` · 1 failed replies in 1 scenarios
Likely root cause: extras.py role_recruiters link builder (city/role terms)
- `ae1207` say: “recruiters”
  - 1/5 desks do not cover Social worker: ['🏢 Newcross Healthcare London · Support workers ↗']
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for social worker jobs in London 5 social care & support work agencies in or near London. Pick one and call or send your CV. - 🏢 **[Newcross Healthcare](https://www.newcrosshealthcare.com/loc

### 4. `place_echo` : `place_not_echoed:us_state` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3447` say: “qa engnieer jobs in Teas”
  - wanted one of ['texas', 'texas']
  - reply: Job Elf · No live matches | _I read *engnieer* as *engineer*._ I couldn't find any live **qa engineer jobs in Teas** in my sources today, and I won't pad your results with jobs you can't take. Try a nearby city or a broader job title.

### 5. `role` : `role:hospitality/Hotel receptionist` · 1 failed replies in 1 scenarios
Likely root cause: matcher.py role/title matching (role synonyms, fit_tier) and sources.search_index title filter
- `ae3645` say: “hotel receptionist vacancies in Richmond”
  - 'Receptionist Part-Time 25 Hours per Week' @ Thornbury Road Centre for Health [sibling_specialism]
  - reply: Job Elf · No hotel receptionist jobs in Richmond today · closest: receptionist | ⚠️ _No live hotel receptionist jobs in Richmond right now, so these are the closest match: receptionist jobs in Richmond._ 🎯 **Your best match: receptionist job in Richmond** **1.  JOBS: Receptionist Part-Time 25 Hours 

### 6. `location` : `remote/remote:remote_wrong_scope ['US']->CA` · 1 failed replies in 1 scenarios
Likely root cause: remote jobs passing on-site filters or wrong remote scope: places.remote_open_to (root cause #5, #14, #15)
- `ae4851` say: “marketing manager”
  - 'Field Marketing Manager, West' @ 'Remote (USA)' [remote_wrong_scope ['US']->CA]
  - reply: Job Elf · Your top 3 marketing manager jobs anywhere (incl. remote) | 🎯 **Your top 3 marketing manager jobs anywhere (incl. remote)** **1. Growth Marketing Manager** · Eight Sleep · Remote Global +3 more ✅ Good fit · **74% fit** · Salary not listed · Posted 2   JOBS: Growth Marketing Manager @ Remot

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 50 | 50 | 100.0% |
| career_change | 40 | 40 | 100.0% |
| cv | 60 | 60 | 100.0% |
| events | 30 | 30 | 100.0% |
| followup | 170 | 165 | 97.1% |
| grad | 100 | 100 | 100.0% |
| intake | 60 | 59 | 98.3% |
| plain | 240 | 240 | 100.0% |
| recruiters | 30 | 28 | 93.3% |
| remote | 60 | 60 | 100.0% |
| senior | 40 | 40 | 100.0% |
| typo | 80 | 79 | 98.8% |
| visa | 40 | 40 | 100.0% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 63 | 61 | 96.8% | 100.0% |
| ca_city | 41 | 41 | 100.0% | 100.0% |
| continent | 63 | 63 | 100.0% | 100.0% |
| country | 63 | 63 | 100.0% | 100.0% |
| postcode | 63 | 63 | 100.0% | 100.0% |
| remote | 121 | 118 | 97.5% | 98.2% |
| uk_city | 94 | 92 | 97.9% | 100.0% |
| uk_country | 60 | 60 | 100.0% | 100.0% |
| uk_county | 59 | 59 | 100.0% | 100.0% |
| uk_nation | 59 | 59 | 100.0% | 100.0% |
| uk_town | 81 | 80 | 98.8% | 100.0% |
| us_city | 90 | 90 | 100.0% | 100.0% |
| us_state | 57 | 56 | 98.2% | 100.0% |
| world_city | 86 | 86 | 100.0% | 100.0% |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 55 | 55 | 100.0% |
| care | 51 | 51 | 100.0% |
| data | 42 | 42 | 100.0% |
| design | 50 | 48 | 96.0% |
| engineering | 38 | 38 | 100.0% |
| finance | 64 | 64 | 100.0% |
| grad | 54 | 53 | 98.1% |
| hospitality | 43 | 42 | 97.7% |
| legal | 47 | 47 | 100.0% |
| logistics | 39 | 39 | 100.0% |
| marketing | 72 | 71 | 98.6% |
| misc | 48 | 48 | 100.0% |
| nhs | 68 | 67 | 98.5% |
| office | 70 | 70 | 100.0% |
| retail | 30 | 29 | 96.7% |
| teaching | 67 | 66 | 98.5% |
| tech | 86 | 85 | 98.8% |
| trades | 76 | 76 | 100.0% |

## Diff against previous run

Previous: run `ra-role-after3` at 2026-12-15 11:36:03. Scenario pass rate 98.8% -> 99.1%. Fixed 4 scenarios, newly failing 1.

| check | before | after |
|---|---:|---:|
| no_crash | 100.0% | 100.0% |
| latency | 100.0% | 100.0% |
| no_fallthrough | 100.0% | 100.0% |
| understood | 100.0% | 100.0% |
| place_echo | 99.9% | 99.9% |
| location | 99.8% | 99.8% |
| role | 99.2% | 99.8% |
| level | 100.0% | 100.0% |
| gap_none | 100.0% | 100.0% |
| buttons | 100.0% | 100.0% |
| recruiters_links | 100.0% | 100.0% |
| recruiters_match | 76.9% | 76.9% |
| events_date | 100.0% | 100.0% |
| events_link | 100.0% | 100.0% |
| events_time | 100.0% | 100.0% |
| events_where | 100.0% | 100.0% |
| events_relevance | 100.0% | 100.0% |
| events_dupes | 100.0% | 100.0% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| role : role:teaching/Maths teacher | 2 | 0 |
| role : role:teaching/Science teacher | 1 | 0 |
| location : remote/remote:remote_wrong_scope ['AL', 'AD', 'AT', 'BY']->CA | 1 | 0 |
| role : role:hospitality/Hotel receptionist | 0 | 1 |
| role : role:teaching/Primary teacher | 1 | 0 |
| location : remote/remote:remote_wrong_scope ['US']->CA | 0 | 1 |
| recruiters_match : recruiter_link_wrong_city | 2 | 2 |
| place_echo : place_not_echoed:us_state | 1 | 1 |
| recruiters_match : recruiter_link_wrong_role | 3 | 3 |
| recruiters_match : recruiter_desk_wrong_field | 1 | 1 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/ra-role-after4/results.jsonl`.
