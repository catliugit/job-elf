# Job Elf agent eval · run `geo-after2` · 2026-12-14 23:21:28

**Scenario pass rate: 532/600 = 88.7%** (a scenario passes only if every check on every turn passes) · 942 turns · 201s wall  _(PARTIAL run: sample/only/shard)_

Latency per reply (with parallel workers): p50 0.54s · p95 1.67s · max 6.06s; 0 slow replies passed when re-timed alone. Location answer key: /Users/catliu/code/job-elf/evals/location_truth.json (11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| understood | 653 | 52 | 92.6% |
| place_echo | 723 | 46 | 94.0% |
| location | 345 | 11 | 96.9% |

Job-level accuracy (every shown job): level 99.7% of 761 · location 98.3% of 761 · role 96.6% of 761
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 11

## Top 15 failure clusters (check : root signature)

### 1. `understood` : `asked_instead_of_search:world_city` · 10 failed replies in 9 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0888` say: “I need visa sponsorship, apprentice in Zurich”
  - title='Job Elf · Which job?' text="🛂 Got it. The visa sponsor list I check is the UK's, so in Zurich I can't filter by sponsor: check each ad for visa support.\n\n**Step 1 · Job** · What **job** ar"
  - reply: Job Elf · Which job? | 🛂 Got it. The visa sponsor list I check is the UK's, so in Zurich I can't filter by sponsor: check each ad for visa support. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, C
- `ae1408` say: “dental nurse jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **dental nurse** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, A'
  - reply: Job Elf · Where do you want to work? | Got it: **dental nurse** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1622` say: “show me cloud engineer roles”
  - title='Job Elf · Where do you want to work?' text='Got it: **cloud engineer** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada,'
  - reply: Job Elf · Where do you want to work? | Got it: **cloud engineer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 2. `place_echo` : `place_not_echoed:us_city` · 9 failed replies in 8 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae2447` say: “interior designer jobs”
  - wanted one of ['nashville', 'nashville']
  - reply: Job Elf · Where do you want to work? | Got it: **interior designer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae2796` say: “show me lawyer roles”
  - wanted one of ['nashville', 'nashville']
  - reply: Job Elf · Where do you want to work? | Got it: **lawyer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae2796` say: “more jobs”
  - wanted one of ['nashville', 'nashville']
  - reply: Job Elf · More business analyst jobs | **Next 3 business analyst jobs in the US**: **4. Business Analyst - MDM & Data Governance** · Marlabs Inc. · Remote (United States) ✅ Good fit · **73% fit** · Salary not listed · Posted 3 days ago · _Job title matches you  JOBS: Business Analyst - MDM & Data Go

### 3. `place_echo` : `place_not_echoed:world_city` · 8 failed replies in 7 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1408` say: “dental nurse jobs”
  - wanted one of ['sao paulo', 'sao paulo', 'sao paulo']
  - reply: Job Elf · Where do you want to work? | Got it: **dental nurse** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1622` say: “show me cloud engineer roles”
  - wanted one of ['milan', 'milano', 'milan']
  - reply: Job Elf · Where do you want to work? | Got it: **cloud engineer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1896` say: “entry level intern in Tokyo”
  - wanted one of ['tokyo', 'tokyo']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 4. `place_echo` : `place_not_echoed:uk_city` · 7 failed replies in 6 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0607` say: “picker packer jobs”
  - wanted one of ['birmingham', 'birmingham']
  - reply: Job Elf · Where do you want to work? | Got it: **picker packer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0615` say: “it support jobs”
  - wanted one of ['coventry', 'coventry']
  - reply: Job Elf · Where do you want to work? | Got it: **it support** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0766` say: “Liverpool”
  - wanted one of ['liverpool', 'liverpool']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 5. `place_echo` : `place_not_echoed:ambiguous` · 7 failed replies in 7 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0730` say: “Georgia”
  - wanted one of ['georgia', 'georgia']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0764` say: “intern - Richmond”
  - wanted one of ['richmond', 'richmond']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae2073` say: “architect, Columbia”
  - wanted one of ['columbia', 'columbia']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **architect** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, Ind

### 6. `understood` : `asked_instead_of_search:us_city` · 5 failed replies in 5 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0118` say: “I need visa sponsorship, management trainee in Austin”
  - title='Job Elf · Which job?' text="🛂 Got it. The visa sponsor list I check is the UK's, so in Austin I can't filter by sponsor: check each ad for visa support.\n\n**Step 1 · Job** · What **job** ar"
  - reply: Job Elf · Which job? | 🛂 Got it. The visa sponsor list I check is the UK's, so in Austin I can't filter by sponsor: check each ad for visa support. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, C
- `ae2447` say: “interior designer jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **interior designer** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Cana'
  - reply: Job Elf · Where do you want to work? | Got it: **interior designer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae2796` say: “show me lawyer roles”
  - title='Job Elf · Where do you want to work?' text='Got it: **lawyer** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Austral'
  - reply: Job Elf · Where do you want to work? | Got it: **lawyer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 7. `place_echo` : `place_not_echoed:us_state` · 5 failed replies in 5 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae1604` say: “jobs Georgia, USA”
  - wanted one of ['georgia', 'georgia, usa']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae1708` say: “kitchen porter jobs”
  - wanted one of ['florida', 'florida']
  - reply: Job Elf · Where do you want to work? | Got it: **kitchen porter** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1825` say: “support worker in North Carolina, sponsor my visa”
  - wanted one of ['north carolina', 'north carolina']
  - reply: Job Elf · Which job? | 🛂 Got it: I'll only show jobs at companies that sponsor UK visas. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Dat

### 8. `understood` : `asked_instead_of_search:uk_city` · 4 failed replies in 4 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0607` say: “picker packer jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **picker packer** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, '
  - reply: Job Elf · Where do you want to work? | Got it: **picker packer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0615` say: “it support jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **it support** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Aus'
  - reply: Job Elf · Where do you want to work? | Got it: **it support** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1330` say: “solicitor jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **solicitor** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Aust'
  - reply: Job Elf · Where do you want to work? | Got it: **solicitor** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 9. `understood` : `place_not_understood:ambiguous` · 4 failed replies in 4 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0730` say: “Georgia”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? "
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae2813` say: “I want to work in Kent”
  - title='Job Elf · Where do you want to work?' text='Got it: Kent.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada'
  - reply: Job Elf · Where do you want to work? | Got it: Kent. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae2878` say: “jobs Dublin”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? "
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 10. `understood` : `asked_instead_of_search:us_state` · 4 failed replies in 4 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae1708` say: “kitchen porter jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **kitchen porter** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada,'
  - reply: Job Elf · Where do you want to work? | Got it: **kitchen porter** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1825` say: “support worker in North Carolina, sponsor my visa”
  - title='Job Elf · Which job?' text="🛂 Got it: I'll only show jobs at companies that sponsor UK visas.\n\n**Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title.\n\n_Option"
  - reply: Job Elf · Which job? | 🛂 Got it: I'll only show jobs at companies that sponsor UK visas. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Dat
- `ae2471` say: “pr officer jobs”
  - title='Job Elf · Where do you want to work?' text='Got it: **pr officer** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Aus'
  - reply: Job Elf · Where do you want to work? | Got it: **pr officer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 11. `understood` : `asked_instead_of_search:remote` · 3 failed replies in 3 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0131` say: “what about pharmacist?”
  - title='Job Elf · Where do you want to work?' text='Got it: **pharmacist** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Aus'
  - reply: Job Elf · Where do you want to work? | Got it: **pharmacist** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae1262` say: “itern in remote in the UK”
  - title='Job Elf · Where do you want to work?' text="I only understand English job titles for now. What's the job in English (for example *nurse*, *chef* or *shop assistant*)? I'll search.\n\n**Step 1 · Place** · Fi"
  - reply: Job Elf · Where do you want to work? | I only understand English job titles for now. What's the job in English (for example *nurse*, *chef* or *shop assistant*)? I'll search. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _
- `ae3453` say: “residential care worker remote UK”
  - title='Job Elf · Where do you want to work?' text="I only understand English job titles for now. What's the job in English (for example *nurse*, *chef* or *shop assistant*)? I'll search.\n\n**Step 1 · Place** · Fi"
  - reply: Job Elf · Where do you want to work? | I only understand English job titles for now. What's the job in English (for example *nurse*, *chef* or *shop assistant*)? I'll search. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _

### 12. `place_echo` : `place_not_echoed:uk_nation` · 3 failed replies in 3 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0466` say: “mobile developer jobs”
  - wanted one of ['northern ireland', 'northern ireland']
  - reply: Job Elf · Where do you want to work? | Got it: **mobile developer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae3071` say: “events”
  - wanted one of ['scotland', 'scotland']
  - reply: Job Elf · Delivery driver events online | Search links for meetups online (14 Dec to 13 Jan). ### Live search links (open in your browser) - [Luma: events discover (online)](https://luma.com/discover) - [Meetup: delivery driver meetups (online)](https://www.me
- `ae3672` say: “looking for work in England”
  - wanted one of ['england', 'england']
  - reply: Job Elf · Which city? | Got it: United Kingdom. **Step 1 · City** · Which **city** in the UK? Tap one, or type any city. _Options: London, Manchester, Edinburgh, Bristol, Birmingham, Any city_

### 13. `understood` : `intake_no_role_question:country` · 3 failed replies in 3 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae1877` say: “looking for work in South Africa”
  - title='Job Elf · Which city?' text='Got it: South Africa.\n\n**Step 1 · City** · Which **city** in South Africa? Tap one, or type any city.\n\n_Options: Cape Town, Johannesburg, An'
  - reply: Job Elf · Which city? | Got it: South Africa. **Step 1 · City** · Which **city** in South Africa? Tap one, or type any city. _Options: Cape Town, Johannesburg, Any city_
- `ae3030` say: “jobs in the Netherlands”
  - title='Job Elf · Which city?' text='Got it: Netherlands.\n\n**Step 1 · City** · Which **city** in the Netherlands? Tap one, or type any city.\n\n_Options: Amsterdam, Rotterdam, Utr'
  - reply: Job Elf · Which city? | Got it: Netherlands. **Step 1 · City** · Which **city** in the Netherlands? Tap one, or type any city. _Options: Amsterdam, Rotterdam, Utrecht, Any city_
- `ae3084` say: “jobs in South Africa”
  - title='Job Elf · Which city?' text='Got it: South Africa.\n\n**Step 1 · City** · Which **city** in South Africa? Tap one, or type any city.\n\n_Options: Cape Town, Johannesburg, An'
  - reply: Job Elf · Which city? | Got it: South Africa. **Step 1 · City** · Which **city** in South Africa? Tap one, or type any city. _Options: Cape Town, Johannesburg, Any city_

### 14. `location` : `city/uk_town:same_country_far(Nmi)` · 3 failed replies in 3 scenarios
Likely root cause: widening/ring: agent._near_cities/_localize_ring, matcher.distance_adj (root causes #1-4, #26)
- `ae2032` say: “senior english teacher in Newport, Wales”
  - 'Teacher of RE' @ 'Newport, PO30 5QT, United Kingdom' [same_country_far(96mi)]
  - reply: Job Elf · No english teacher jobs in Newport, Wales today · closest: teacher | ⚠️ _No live english teacher jobs in Newport, Wales right now, so these are the closest match: teacher jobs in Newport, Wales._ 🎯 **Your best match: teacher job in Newport, Wales** *  JOBS: Teacher of RE @ Newport, PO30 5Q
- `ae3790` say: “receptionist job near Newport, Wales”
  - 'Receptionist/ Admin Assistant' @ 'Newport, PO30 5QT, United Kingdom' [same_country_far(96mi)]
  - reply: Job Elf · Your best match: receptionist job in Newport, Wales | 🎯 **Your best match: receptionist job in Newport, Wales** **1. Receptionist/ Admin Assistant** · Christ The King College · Newport, PO30 5QT, United Kingdom ✅ Good fit · **79% fit** · 💷 £12k a yea  JOBS: Receptionist/ Admin Assistant @ 
- `ae4265` say: “payroll admnistrator jobs in Coclhester”
  - 'Trust Finance and Payroll Officer' @ 'Macclesfield, SK11 8JF, United Kingdom' [same_country_far(158mi)]
  - reply: Job Elf · No payroll administrator jobs in Chester today · closest: payroll officer | ⚠️ _I read *admnistrator* as *administrator*, *Coclhester* as *Chester*. No live payroll administrator jobs in Chester right now, so here are payroll officer jobs within 50 m  JOBS: Trust Finance and Payroll Office

### 15. `understood` : `place_not_understood:us_city` · 3 failed replies in 3 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae2797` say: “San Francisco”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? "
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae3832` say: “Cambridge, MA”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? "
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae4262` say: “Boston”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? "
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 30 | 27 | 90.0% |
| career_change | 24 | 24 | 100.0% |
| cv | 36 | 36 | 100.0% |
| events | 18 | 17 | 94.4% |
| followup | 102 | 79 | 77.5% |
| grad | 60 | 57 | 95.0% |
| intake | 36 | 15 | 41.7% |
| plain | 144 | 142 | 98.6% |
| recruiters | 18 | 18 | 100.0% |
| remote | 36 | 35 | 97.2% |
| senior | 24 | 22 | 91.7% |
| typo | 48 | 42 | 87.5% |
| visa | 24 | 18 | 75.0% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 55 | 45 | 81.8% | 97.6% |
| ca_city | 4 | 3 | 75.0% | 100.0% |
| continent | 8 | 8 | 100.0% | 100.0% |
| country | 30 | 24 | 80.0% | 100.0% |
| postcode | 29 | 29 | 100.0% | 100.0% |
| remote | 70 | 65 | 92.9% | 100.0% |
| uk_city | 142 | 135 | 95.1% | 98.3% |
| uk_country | 5 | 4 | 80.0% | 100.0% |
| uk_county | 12 | 12 | 100.0% | n/a |
| uk_nation | 17 | 14 | 82.4% | 100.0% |
| uk_town | 52 | 43 | 82.7% | 85.7% |
| us_city | 78 | 71 | 91.0% | 100.0% |
| us_state | 28 | 19 | 67.9% | 77.8% |
| world_city | 70 | 60 | 85.7% | 95.0% |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 29 | 24 | 82.8% |
| care | 31 | 26 | 83.9% |
| data | 24 | 20 | 83.3% |
| design | 29 | 24 | 82.8% |
| engineering | 28 | 26 | 92.9% |
| finance | 38 | 34 | 89.5% |
| grad | 34 | 24 | 70.6% |
| hospitality | 25 | 24 | 96.0% |
| legal | 21 | 21 | 100.0% |
| logistics | 26 | 21 | 80.8% |
| marketing | 42 | 39 | 92.9% |
| misc | 29 | 29 | 100.0% |
| nhs | 41 | 40 | 97.6% |
| office | 45 | 40 | 88.9% |
| retail | 23 | 20 | 87.0% |
| teaching | 35 | 29 | 82.9% |
| tech | 56 | 51 | 91.1% |
| trades | 44 | 40 | 90.9% |

## Diff against previous run

Previous: run `events-wiring` at 2026-12-14 23:13:26. Scenario pass rate 82.5% -> 88.7%. Fixed 31 scenarios, newly failing 64.

| check | before | after |
|---|---:|---:|
| understood | 92.2% | 92.6% |
| place_echo | 92.3% | 94.0% |
| location | 97.4% | 96.9% |

Biggest cluster movements:

| check : signature | before | after |
|---|---:|---:|
| recruiters_links : search_page_links:google_search+linkedin_search | 8 | 0 |
| place_echo : place_not_echoed:us_city | 1 | 9 |
| understood : asked_instead_of_search:world_city | 3 | 10 |
| place_echo : place_not_echoed:world_city | 2 | 8 |
| place_echo : place_not_echoed:us_state | 0 | 5 |
| understood : asked_instead_of_search:us_state | 0 | 4 |
| understood : asked_instead_of_search:us_city | 1 | 5 |
| place_echo : place_not_echoed:uk_town | 0 | 3 |
| understood : asked_instead_of_search:remote | 0 | 3 |
| location : city/uk_town:same_country_far(Nmi) | 0 | 3 |
| understood : place_not_understood:us_city | 0 | 3 |
| understood : asked_instead_of_search:uk_city | 2 | 4 |
| place_echo : place_not_echoed:country | 0 | 2 |
| understood : place_not_understood:us_state | 0 | 2 |
| no_fallthrough : generic_assistant_text | 2 | 0 |

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/geo-after2/results.jsonl`.
