# Job Elf agent eval · run `geo-gate-2` · 2026-12-15 01:20:55

**Scenario pass rate: 923/1000 = 92.3%** (a scenario passes only if every check on every turn passes) · 1539 turns · 6210s wall  _(GATE run: fixed stratified 1,000 subset)_

Latency per reply (with parallel workers): p50 0.52s · p95 1.69s · max 6.39s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| place_echo | 1147 | 79 | 93.6% |
| location | 406 | 5 | 98.8% |

Job-level accuracy (every shown job): level 100.0% of 939 · location 99.0% of 939 · role 100.0% of 939
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 10

## Top 15 failure clusters (check : root signature)

### 1. `place_echo` : `place_not_echoed:uk_county` · 12 failed replies in 11 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0699` say: “it support, Cornwall”
  - wanted one of ['cornwall', 'cornwall']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0767` say: “Veterinary nurse Lancashire”
  - wanted one of ['lancashire', 'lancashire']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **veterinary nurse** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, 
- `ae0872` say: “cashier positions in Greater Manchester”
  - wanted one of ['greater manchester', 'greater manchester']
  - reply: Job Elf · No live matches | _I read Manchester as Manchester, England. For Richmond, Virginia, send: cashier jobs in Richmond, Virginia._ No live **cashier** jobs in **Manchester** right now, and I won't pad your results with other jobs. The closest related jo

### 2. `place_echo` : `place_not_echoed:us_city` · 11 failed replies in 10 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0250` say: “auditor jobs”
  - wanted one of ['las vegas', 'las vegas']
  - reply: Job Elf · Where do you want to work? | Got it: **auditor** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0250` say: “what about office manager?”
  - wanted one of ['las vegas', 'las vegas']
  - reply: Job Elf · Where do you want to work? | Let's find out. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae2024` say: “acccount manager jobs Columbus”
  - wanted one of ['columbus', 'columbus']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *acccount* as *account*. Got it: **account manager** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one,

### 3. `place_echo` : `place_not_echoed:uk_nation` · 9 failed replies in 8 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0167` say: “it support in England”
  - wanted one of ['england', 'england']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae2701` say: “jobs in Wales”
  - wanted one of ['wales', 'wales']
  - reply: Job Elf · Which city? | Got it: United Kingdom. **Step 1 · City** · Which **city** in the UK? Tap one, or type any city. _Options: London, Manchester, Edinburgh, Bristol, Birmingham, Any city_
- `ae2814` say: “I want to work in Wales”
  - wanted one of ['wales', 'wales']
  - reply: Job Elf · Which city? | Got it: United Kingdom. **Step 1 · City** · Which **city** in the UK? Tap one, or type any city. _Options: London, Manchester, Edinburgh, Bristol, Birmingham, Any city_

### 4. `place_echo` : `place_not_echoed:ambiguous` · 7 failed replies in 7 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1178` say: “senior legal secretary in Dublin”
  - wanted one of ['dublin', 'dublin']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae1488` say: “Warehouse operative Hamilton”
  - wanted one of ['hamilton', 'hamilton']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **warehouse operative** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: U
- `ae1972` say: “jobs Hamilton”
  - wanted one of ['hamilton', 'hamilton']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 5. `place_echo` : `place_not_echoed:uk_town` · 6 failed replies in 6 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0804` say: “jobs Llanelli”
  - wanted one of ['llanelli', 'llanelli']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae2692` say: “I'm looking for seo specialist work in Perth, Scotland”
  - wanted one of ['perth', 'perth, scotland']
  - reply: Job Elf · Which job? | **Step 3 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Data analyst, Software engineer_
- `ae3531` say: “entry level intern in Chester”
  - wanted one of ['chester', 'chester']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 6. `place_echo` : `place_not_echoed:world_city` · 6 failed replies in 6 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1445` say: “jobs Nairobi”
  - wanted one of ['nairobi', 'nairobi']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae1792` say: “events near me”
  - wanted one of ['hong kong', 'hong kong']
  - reply: Job Elf · Cashier events online | Search links for meetups online (14 Dec to 13 Jan). ### Live search links (open in your browser) - [Luma: events discover (online)](https://luma.com/discover) - [Meetup: cashier meetups (online)](https://www.meetup.com/find/?k
- `ae1896` say: “entry level intern in Tokyo”
  - wanted one of ['tokyo', 'tokyo']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 7. `place_echo` : `place_not_echoed:postcode` · 5 failed replies in 3 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0146` say: “compliance officer jobs”
  - wanted one of ['g1', 'glasgow', 'g1 1xq']
  - reply: Job Elf · Where do you want to work? | Got it: **compliance officer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0146` say: “actually, restaurant manager jobs instead”
  - wanted one of ['g1', 'glasgow', 'g1 1xq']
  - reply: Job Elf · Where do you want to work? | Sorry, I don't know **restaurant manager jobs instead** as a place. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywher
- `ae0146` say: “actually, hgv driver jobs instead”
  - wanted one of ['g1', 'glasgow', 'g1 1xq']
  - reply: Job Elf · Where do you want to work? | Sorry, I don't know **hgv driver jobs instead** as a place. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other

### 8. `place_echo` : `place_not_echoed:us_state` · 5 failed replies in 5 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1032` say: “jobs California”
  - wanted one of ['california', 'california']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae1786` say: “jobs Massachusetts”
  - wanted one of ['massachusetts', 'massachusetts']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae1825` say: “support worker in North Carolina, sponsor my visa”
  - wanted one of ['north carolina', 'north carolina']
  - reply: Job Elf · Which job? | 🛂 Got it: I'll only show jobs at companies that sponsor UK visas. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Dat

### 9. `place_echo` : `place_not_echoed:uk_city` · 5 failed replies in 4 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1363` say: “pr officer jobs”
  - wanted one of ['brighton', 'brighton']
  - reply: Job Elf · Where do you want to work? | Got it: **pr officer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1859` say: “support worker, Leicester”
  - wanted one of ['leicester', 'leicester']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae2708` say: “jobs Leeds”
  - wanted one of ['leeds', 'leeds']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 10. `place_echo` : `place_not_echoed:country` · 4 failed replies in 4 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1088` say: “Ireland”
  - wanted one of ['ireland', 'ireland']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae3731` say: “what events are on this week?”
  - wanted one of ['ireland', 'ireland']
  - reply: Job Elf · Payroll administrator events online | Search links for meetups online (15 Dec to 22 Dec). ### Live search links (open in your browser) - [Luma: events discover (online)](https://luma.com/discover) - [Meetup: payroll administrator meetups (online)](ht
- `ae3750` say: “jobs France”
  - wanted one of ['france', 'france']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 11. `place_echo` : `place_not_echoed:continent` · 4 failed replies in 4 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1502` say: “tutor jobs in North America with visa sponsorship”
  - wanted one of ['north america', 'usa', 'canada']
  - reply: Job Elf · No visa sponsors in your tutor results | I found 1 tutor job, but its employer isn't on the UK visa sponsor list, so there are no visa sponsors to show. Tap **Show all employers** to see them anyway, or try a bigger city for sponsor jobs.
- `ae1503` say: “I want to work in South America”
  - wanted one of ['south america', 'latin america', 'latam']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae3358` say: “Europe”
  - wanted one of ['europe', 'european', 'eu']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 12. `location` : `region/us_state:same_country_other_region` · 3 failed replies in 2 scenarios
Likely root cause: widening/ring: agent._near_cities/_localize_ring, matcher.distance_adj (root causes #1-4, #26)
- `ae0264` say: “paralegal jobs in Georgia, USA”
  - 'Paralegal 4 | Consumer Protection Divisi' @ 'Seattle, WA, United States' [same_country_other_region]; 'Paralegal' @ 'San Diego, CA, United States' [same_country_other_region]; 'Paralegal II - Economic Crimes Unit' @ 'Se
  - reply: Job Elf · Your top 3 paralegal jobs in the US | ⚠️ _No live paralegal jobs in Georgia, USA right now, so here's all of the US. Check each job's location._ 🎯 **Your top 3 paralegal jobs in the US** **1. Paralegal 4 | Consumer Protection Division | Seattle** · S  JOBS: Paralegal 4 | Consumer Protectio
- `ae0264` say: “more”
  - 'Paralegal 1 - Medicaid Fraud & Abuse Div' @ 'Spokane, WA, United States' [same_country_other_region]; 'Paralegal II - Economic Crimes Unit (Int' @ 'Seattle, WA, United States' [same_country_other_region]
  - reply: Job Elf · More paralegal jobs | **Next 3 paralegal jobs in the US**: **4. Paralegal 1 - Medicaid Fraud & Abuse Division | Spokane, WA** · State of Washington · Spokane, WA, United States ✅ Good fit · **79% fit** · 💵 $57k–$77k · Posted 3 days ago · Closes in 6   JOBS: Paralegal 1 - Medicaid Fraud & A
- `ae0778` say: “healthcare assistant vacancies in Georgia, USA”
  - 'Per Diem Primary Care Nurse Practitioner' @ 'San Francisco, CA' [same_country_other_region]
  - reply: Job Elf · Your top 3 healthcare assistant jobs in the US | ⚠️ _No live healthcare assistant jobs in Georgia, USA right now, so here's all of the US. Check each job's location._ 🎯 **Your top 3 healthcare assistant jobs in the US** **1. Care Professional (Care A  JOBS: Care Professional (Care Assistan

### 13. `place_echo` : `place_not_echoed:ca_city` · 3 failed replies in 3 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae3468` say: “London, Ontario”
  - wanted one of ['london', 'london, ontario']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae4924` say: “compliance officer jobs”
  - wanted one of ['london', 'london, ontario']
  - reply: Job Elf · Where do you want to work? | Got it: **compliance officer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae4930` say: “management trainee - London, Ontario”
  - wanted one of ['london', 'london, ontario']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 14. `location` : `city/us_city:same_country_far(Nmi)` · 1 failed replies in 1 scenarios
Likely root cause: widening/ring: agent._near_cities/_localize_ring, matcher.distance_adj (root causes #1-4, #26)
- `ae0362` say: “barista vacancies in Cambridge, MA”
  - 'Barista - Specialty Coffee - Del Amo Fas' @ 'Torrance, CA, United States' [same_country_far(2600mi)]; 'Starbucks Barista (T1011)' @ 'Williamsville, NY, United States' [same_country_far(389mi)]
  - reply: Job Elf · Your top 3 barista jobs in the US | ⚠️ _Your barista jobs in Cambridge, MA come first; the rest are elsewhere in the US, so check each job's location._ 🎯 **Your top 3 barista jobs in the US** **1. Barista | Boston** · Blank Street · Boston, MA ✅ Good  JOBS: Barista | Boston @ Boston, MA ||

### 15. `place_echo` : `place_not_echoed:uk_country` · 1 failed replies in 1 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0999` say: “intren in United Kingdom”
  - wanted one of ['uk', 'united kingdom', 'britain']
  - reply: Job Elf · Which job? | **Step 2 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Data analyst, Software engineer_

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 50 | 42 | 84.0% |
| career_change | 40 | 40 | 100.0% |
| cv | 60 | 59 | 98.3% |
| events | 30 | 30 | 100.0% |
| followup | 170 | 143 | 84.1% |
| grad | 100 | 97 | 97.0% |
| intake | 60 | 36 | 60.0% |
| plain | 240 | 236 | 98.3% |
| recruiters | 30 | 30 | 100.0% |
| remote | 60 | 60 | 100.0% |
| senior | 40 | 38 | 95.0% |
| typo | 80 | 74 | 92.5% |
| visa | 40 | 38 | 95.0% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 63 | 55 | 87.3% | 100.0% |
| ca_city | 41 | 38 | 92.7% | 100.0% |
| continent | 63 | 59 | 93.7% | 100.0% |
| country | 63 | 57 | 90.5% | 100.0% |
| postcode | 63 | 59 | 93.7% | 100.0% |
| remote | 121 | 118 | 97.5% | 100.0% |
| uk_city | 94 | 89 | 94.7% | 96.8% |
| uk_country | 60 | 59 | 98.3% | 100.0% |
| uk_county | 59 | 47 | 79.7% | 100.0% |
| uk_nation | 59 | 51 | 86.4% | 100.0% |
| uk_town | 81 | 76 | 93.8% | 100.0% |
| us_city | 90 | 85 | 94.4% | 100.0% |
| us_state | 57 | 49 | 86.0% | 83.3% |
| world_city | 86 | 81 | 94.2% | 100.0% |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 55 | 51 | 92.7% |
| care | 51 | 45 | 88.2% |
| data | 42 | 39 | 92.9% |
| design | 50 | 45 | 90.0% |
| engineering | 38 | 37 | 97.4% |
| finance | 64 | 63 | 98.4% |
| grad | 54 | 48 | 88.9% |
| hospitality | 43 | 38 | 88.4% |
| legal | 47 | 42 | 89.4% |
| logistics | 39 | 37 | 94.9% |
| marketing | 72 | 67 | 93.1% |
| misc | 48 | 44 | 91.7% |
| nhs | 68 | 64 | 94.1% |
| office | 70 | 67 | 95.7% |
| retail | 30 | 25 | 83.3% |
| teaching | 67 | 60 | 89.6% |
| tech | 86 | 78 | 90.7% |
| trades | 76 | 73 | 96.1% |

## Diff against previous run

Previous: run `gate` at 2026-12-14 23:39:28. Scenario pass rate 100.0% -> 92.3%. Fixed 0 scenarios, newly failing 77.

| check | before | after |
|---|---:|---:|
| place_echo | n/a | 93.6% |
| location | n/a | 98.8% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| place_echo : place_not_echoed:uk_county | 0 | 12 |
| place_echo : place_not_echoed:us_city | 0 | 11 |
| place_echo : place_not_echoed:uk_nation | 0 | 9 |
| place_echo : place_not_echoed:ambiguous | 0 | 7 |
| place_echo : place_not_echoed:uk_town | 0 | 6 |
| place_echo : place_not_echoed:world_city | 0 | 6 |
| place_echo : place_not_echoed:postcode | 0 | 5 |
| place_echo : place_not_echoed:us_state | 0 | 5 |
| place_echo : place_not_echoed:uk_city | 0 | 5 |
| place_echo : place_not_echoed:continent | 0 | 4 |
| place_echo : place_not_echoed:country | 0 | 4 |
| place_echo : place_not_echoed:ca_city | 0 | 3 |
| location : region/us_state:same_country_other_region | 0 | 3 |
| location : city/uk_city:same_country_far(Nmi) | 0 | 1 |
| place_echo : place_not_echoed:uk_country | 0 | 1 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/geo-gate-2/results.jsonl`.
