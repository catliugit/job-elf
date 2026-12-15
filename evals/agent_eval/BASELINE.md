# Job Elf agent eval · run `baseline` · 2026-12-14 22:34:57

**Scenario pass rate: 2666/5000 = 53.3%** (a scenario passes only if every check on every turn passes) · 7731 turns · 4271s wall

Latency per reply (with parallel workers): p50 1.02s · p95 7.17s · max 31.68s; 38 slow replies passed when re-timed alone. Location answer key: /private/tmp/claude-501/s/901058814574/scratchpad/loc-truth (12 label files, 11685 strings)

## Per-check pass rates (one record per applicable reply)

| check | pass | fail | pass rate |
|---|---:|---:|---:|
| no_crash | 7731 | 0 | 100.0% |
| latency | 8026 | 0 | 100.0% |
| no_fallthrough | 8000 | 26 | 99.7% |
| understood | 5110 | 721 | 87.6% |
| place_echo | 5504 | 711 | 88.6% |
| location | 2469 | 158 | 94.0% |
| role | 2520 | 107 | 95.9% |
| level | 2625 | 2 | 99.9% |
| gap_none | 1246 | 1381 | 47.4% |
| buttons | 7531 | 200 | 97.4% |
| recruiters_links | 0 | 298 | 0.0% |
| recruiters_match | 247 | 28 | 89.8% |

Job-level accuracy (every shown job): level 100.0% of 5401 · location 95.0% of 5401 · role 96.6% of 5401
Jobs with unverifiable location (no coordinates or unknown place; counted as pass): 10

## Top 15 failure clusters (check : root signature)

### 1. `gap_none` : `gap_none_without_cv` · 1381 failed replies in 1304 scenarios
Likely root cause: matcher.py/cards.py skill-gap text for users with no CV
- `ae0004` say: “switching careers: graduate analyst jobs in Copenhagen, I was a barista”
  - Biggest gap: none shown with no CV
  - reply: Job Elf · Your best match: analyst job in Copenhagen | 🎯 **Your best match: analyst job in Copenhagen** **1. Data Analyst - Trust** · Trustpilot · Copenhagen ✅ Good fit · **76% fit** · Salary not listed · Posted 13 days ago · _Job title matches your search_ ·   JOBS: Data Analyst - Trust @ Copenhage
- `ae0010` say: “recent graduate, want a junior developer job in the UK”
  - Biggest gap: none shown with no CV
  - reply: Job Elf · Your top 3 developer jobs in the UK | 🎯 **Your top 3 developer jobs in the UK** **1. RLT Junior Software Developer (Fixed-Term, Optional Apprenticeship)** · River Learning Trust · Oxford, OX4 4SF, United Kingdom 🌟 Top pick · **84% fit** · 💷 £33k · Po  JOBS: RLT Junior Software Developer (F
- `ae0011` say: “mobile developer jobs remote Europe”
  - Biggest gap: none shown with no CV
  - reply: Job Elf · Your best match: remote mobile developer job open to Europe | 🎯 **Your best match: remote mobile developer job open to Europe** **1. Senior Ruby Developer; Senior Mobile Developer** · Perry Street Software · Remote (EU/LatAm/US) ✅ Good fit · **75% fi  JOBS: Senior Ruby Developer; Senior Mo

### 2. `recruiters_links` : `search_page_links:google_search+linkedin_search` · 298 failed replies in 288 scenarios
Likely root cause: extras.py contacts_for_jobs / role_recruiters (links are search pages, not people or agency pages)
- `ae0042` say: “which recruiters should I contact?”
  - 6 search-page links, e.g. '👥 Taxi advisor recruiters ↗' -> https://www.linkedin.com/search/results/people/?keywords=%22recruitment%20consultant%22%20
  - reply: Job Elf · Recruiters who hire for taxi advisor jobs in Aberdeen | ### Recruiters who hire for taxi advisor jobs in Aberdeen Specialist agencies and in-house recruiters for this kind of job, at any employer. Send one a short note with your CV. - 👥 [Taxi advisor
- `ae0045` say: “recruiters”
  - 7 search-page links, e.g. '👥 Legal recruiters ↗' -> https://www.linkedin.com/search/results/people/?keywords=%22recruitment%20consultant%22%20
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for solicitor jobs in Manchester Specialist agencies and in-house recruiters for this kind of job, at any employer. Send one a short note with your CV. - 👥 [Legal recruiters · Manchester](htt
- `ae0080` say: “recruiters”
  - 12 search-page links, e.g. '👥 Education recruiters ↗' -> https://www.linkedin.com/search/results/people/?keywords=%22education%20recruitment%20cons
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for science teacher jobs in Cardiff Specialist agencies and in-house recruiters for this kind of job, at any employer. Send one a short note with your CV. - 👥 [Education recruiters · Cardiff]

### 3. `buttons` : `too_many_buttons` · 200 failed replies in 181 scenarios
Likely root cause: cards.py button_rows / QUICK_ACTIONS (cap per card)
- `ae0060` say: “lawyer jobs in Luton”
  - 13 buttons (max 12): See 3 more good ma, 🏆 All 14 good matc, 🔭 All of the UK, 🛂 Visa sponsors on, 🏠 Remote only, Change search, 📅 Events near me, 👥 Who to contact, 👥 Legal recruiters, 🏢 Hays, 📅 Luma: events dis, ⚙️ What 
  - reply: Job Elf · No lawyer jobs in Luton today · closest: counsel | ⚠️ _No live lawyer jobs in Luton right now, so here are counsel jobs within 50 miles: London._ 🎯 **Your top 3 counsel jobs near Luton** **1. Counsel, Commercial Technology** · Cohere · United Kingdom
- `ae0080` say: “recruiters”
  - 16 buttons (max 12): 👥 Education recrui, 👥 Teacher recruite, 🏢 Tradewind ↗, 🏢 Protocol Educati, 🏢 Hays Education ↗, 🏢 Engage Education, 📄 Contact in the a, 🏢 Careers page ↗, Headteachers ↗, School business ma, 📄 Contact 
  - reply: Job Elf · Who to contact for your top jobs | ### Recruiters who hire for science teacher jobs in Cardiff Specialist agencies and in-house recruiters for this kind of job, at any employer. Send one a short note with your CV. - 👥 [Education recruiters · Cardiff]
- `ae0089` say: “management trainee jobs in Cambridge”
  - 13 buttons (max 12): See 3 more good ma, 🏆 All 10 good matc, 🔭 All of the UK, 🛂 Visa sponsors on, 🏠 Remote only, Change search, 📅 Events near me, 👥 Who to contact, 👥 Management recru, 🏢 Hays, 📅 Luma: events dis, ⚙️ What 
  - reply: Job Elf · Your top 3 management jobs near Cambridge | ⚠️ _No live management jobs in Cambridge right now, so here are jobs within 50 miles: London, Bury St Edmunds, Milton Keynes._ 🎯 **Your top 3 management jobs near Cambridge** **1. Management Trainee - East 

### 4. `place_echo` : `place_not_echoed:us_city` · 153 failed replies in 134 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0046` say: “healthcare assistant jobs in Las Veegas”
  - wanted one of ['las vegas', 'las vegas']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *Las* as *lash*. Got it: **healthcare assistant** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or
- `ae0145` say: “occupational theerapist jobs Las Vegas”
  - wanted one of ['las vegas', 'las vegas']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *theerapist* as *therapist*, *Las* as *lash*. Got it: **occupational therapist** jobs. **Step 1 · Place** · First, **where** d
- `ae0162` say: “mobile developer vacancies in Los Angeles”
  - wanted one of ['los angeles', 'los angeles']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *Los* as *loss*. Got it: **mobile developer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or typ

### 5. `place_echo` : `place_not_echoed:uk_city` · 123 failed replies in 112 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0089` say: “what about pharmacist?”
  - wanted one of ['cambridge', 'cambridge']
  - reply: Job Elf · Still here when you need me | Ha, I'm only good at jobs 🧝. Your **management** search is still here.
- `ae0119` say: “what about recruitment consultant?”
  - wanted one of ['coventry', 'coventry']
  - reply: Job Elf · Still here when you need me | Ha, I'm only good at jobs 🧝. Your **paramedic** search is still here.
- `ae0306` say: “try paralegal instead”
  - wanted one of ['reading', 'reading']
  - reply: Job Elf · Where do you want to work? | Got it: **try paralegal** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 6. `understood` : `asked_instead_of_search:us_city` · 110 failed replies in 104 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0046` say: “healthcare assistant jobs in Las Veegas”
  - title='Job Elf · Where do you want to work?' text="👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *Las* as *lash*. Got it: **healthcare assistant** jobs.\n\n**Step 1"
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *Las* as *lash*. Got it: **healthcare assistant** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or
- `ae0118` say: “I need visa sponsorship, management trainee in Austin”
  - title='Job Elf · Which job?' text="🛂 Got it. The visa sponsor list I check is the UK's, so in Austin I can't filter by sponsor: check each ad for visa support.\n\n**Step 1 · Job** · What **job** ar"
  - reply: Job Elf · Which job? | 🛂 Got it. The visa sponsor list I check is the UK's, so in Austin I can't filter by sponsor: check each ad for visa support. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, C
- `ae0145` say: “occupational theerapist jobs Las Vegas”
  - title='Job Elf · Where do you want to work?' text="👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *theerapist* as *therapist*, *Las* as *lash*. Got it: **occupatio"
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *theerapist* as *therapist*, *Las* as *lash*. Got it: **occupational therapist** jobs. **Step 1 · Place** · First, **where** d

### 7. `place_echo` : `place_not_echoed:postcode` · 105 failed replies in 91 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0017` say: “junior apprentice jobs in 10001”
  - wanted one of ['10001', 'new york', '10001']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **apprentice** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, In
- `ae0099` say: “any data analyst jobs in 94103?”
  - wanted one of ['94103', 'san francisco', '94103']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **data analyst** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, 
- `ae0108` say: “I'm looking for frontend developer work in 78701”
  - wanted one of ['78701', 'austin', '78701']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **frontend developer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK

### 8. `understood` : `asked_instead_of_search:uk_city` · 83 failed replies in 77 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0306` say: “try paralegal instead”
  - title='Job Elf · Where do you want to work?' text='Got it: **try paralegal** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, '
  - reply: Job Elf · Where do you want to work? | Got it: **try paralegal** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0347` say: “support worker in Southampton, sponsor my visa”
  - title='Job Elf · Which job?' text="🛂 Got it: I'll only show jobs at companies that sponsor UK visas.\n\n**Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title.\n\n_Option"
  - reply: Job Elf · Which job? | 🛂 Got it: I'll only show jobs at companies that sponsor UK visas. **Step 1 · Job** · What **job** are you looking for? Tap one, or type any job title. _Options: Nurse, Teacher, Care assistant, Retail assistant, Chef, Admin assistant, Dat
- `ae0349` say: “try welder instead”
  - title='Job Elf · Where do you want to work?' text='Got it: **try welder** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada, Aus'
  - reply: Job Elf · Where do you want to work? | Got it: **try welder** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_

### 9. `understood` : `asked_instead_of_search:postcode` · 77 failed replies in 70 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0017` say: “junior apprentice jobs in 10001”
  - title='Job Elf · Where do you want to work?' text="👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **apprentice** jobs.\n\n**Step 1 · Place** · First, **where** do y"
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **apprentice** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, In
- `ae0099` say: “any data analyst jobs in 94103?”
  - title='Job Elf · Where do you want to work?' text="👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **data analyst** jobs.\n\n**Step 1 · Place** · First, **where** do"
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **data analyst** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, 
- `ae0108` say: “I'm looking for frontend developer work in 78701”
  - title='Job Elf · Where do you want to work?' text="👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **frontend developer** jobs.\n\n**Step 1 · Place** · First, **wher"
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **frontend developer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK

### 10. `place_echo` : `place_not_echoed:ambiguous` · 68 failed replies in 62 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0120` say: “primry teacher jobs Nwport”
  - wanted one of ['newport', 'newport']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. Got it: **primry teacher** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US
- `ae0314` say: “jobs Richmond”
  - wanted one of ['richmond', 'richmond']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0486` say: “Bristol”
  - wanted one of ['bristol', 'bristol']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 11. `place_echo` : `place_not_echoed:uk_town` · 49 failed replies in 48 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0436` say: “quantity surveyors Lancaster”
  - wanted one of ['lancaster', 'lancaster']
  - reply: Job Elf · Where do you want to work? | 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. I read *surveyors* as *surveyor*. Got it: **quantity surveyor** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap 
- `ae0532` say: “tax advissor in Lllanelli”
  - wanted one of ['llanelli', 'llanelli']
  - reply: Job Elf · No live matches | _I read *tax* as *taxi*, *advissor* as *advisor*._ I couldn't find any live **taxi advisor jobs in Lllanelli** in my sources today, and I won't pad your results with jobs you can't take. Try a nearby city or a broader job title.
- `ae0533` say: “Ipswich”
  - wanted one of ['ipswich', 'ipswich']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 12. `place_echo` : `place_not_echoed:world_city` · 46 failed replies in 43 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0035` say: “any events?”
  - wanted one of ['hong kong', 'hong kong']
  - reply: Job Elf · Project manager events online | Search links for meetups online (14 Dec to 13 Jan). ### Live search links (open in your browser) - [Luma: events discover (online)](https://luma.com/discover) - [Meetup: project manager meetups (online)](https://www.me
- `ae0144` say: “try logistics coordinator instead”
  - wanted one of ['brussels', 'brussels']
  - reply: Job Elf · Where do you want to work? | Got it: **try logistics coordinator** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0276` say: “Vienna”
  - wanted one of ['vienna', 'wien', 'vienna']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 13. `place_echo` : `place_not_echoed:us_state` · 44 failed replies in 43 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0187` say: “jobs Colorado”
  - wanted one of ['colorado', 'colorado']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0190` say: “jobs Texas”
  - wanted one of ['texas', 'texas']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0264` say: “what about mechanical engineer?”
  - wanted one of ['georgia', 'georgia, usa']
  - reply: Job Elf · Where do you want to work? | I read *mechanical* as *mechanic*. Got it: **what about mechanic engineer** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Re

### 14. `understood` : `asked_instead_of_search:world_city` · 41 failed replies in 39 scenarios
Likely root cause: agent.py intent parsing (_find_location / role+place extraction) and route_message
- `ae0144` say: “try logistics coordinator instead”
  - title='Job Elf · Where do you want to work?' text='Got it: **try logistics coordinator** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germa'
  - reply: Job Elf · Where do you want to work? | Got it: **try logistics coordinator** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0447` say: “show me shop assistant roles”
  - title='Job Elf · Where do you want to work?' text='Got it: **shop assistant** jobs.\n\n**Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city.\n\n_Options: UK, US, India, Germany, Canada,'
  - reply: Job Elf · Where do you want to work? | Got it: **shop assistant** jobs. **Step 1 · Place** · First, **where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Remote / anywhere, Other country_
- `ae0686` say: “Illustrator Sydney”
  - title='Job Elf · Where do you want to work?' text="**Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a c"
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem

### 15. `place_echo` : `place_not_echoed:uk_nation` · 33 failed replies in 31 scenarios
Likely root cause: agent.py reply text/title builders (cards.py headings) that name the searched place
- `ae0093` say: “England”
  - wanted one of ['england', 'england']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0167` say: “it support in England”
  - wanted one of ['england', 'england']
  - reply: Job Elf · Where do you want to work? | **Step 1 · Place** · 👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. **Where** do you want to work? Tap one, or type a city. _Options: UK, US, India, Germany, Canada, Australia, Rem
- `ae0303` say: “data engineers England”
  - wanted one of ['england', 'england']
  - reply: Job Elf · Your top 3 data engineer jobs in the UK | ⚠️ _I read *engineers* as *engineer*._ 🎯 **Your top 3 data engineer jobs in the UK** **1. Data Centre Engineer** · Hargreaves Lansdown · Bristol 🌟 Top pick · **80% fit** · Salary not listed · Posted today · _  JOBS: Data Centre Engineer @ Bristol |

## Scenario pass rate by style

| style | scenarios | passed | rate |
|---|---:|---:|---:|
| bare | 250 | 112 | 44.8% |
| career_change | 200 | 141 | 70.5% |
| cv | 300 | 239 | 79.7% |
| events | 150 | 102 | 68.0% |
| followup | 850 | 236 | 27.8% |
| grad | 500 | 271 | 54.2% |
| intake | 300 | 88 | 29.3% |
| plain | 1200 | 758 | 63.2% |
| recruiters | 150 | 23 | 15.3% |
| remote | 300 | 211 | 70.3% |
| senior | 200 | 126 | 63.0% |
| typo | 400 | 216 | 54.0% |
| visa | 200 | 143 | 71.5% |

## Scenario pass rate by place category

| place category | scenarios | passed | rate | location-check pass |
|---|---:|---:|---:|---:|
| ambiguous | 490 | 250 | 51.0% | 81.3% |
| ca_city | 41 | 19 | 46.3% | 90.9% |
| continent | 82 | 34 | 41.5% | 97.4% |
| country | 244 | 145 | 59.4% | 93.7% |
| postcode | 204 | 100 | 49.0% | 92.9% |
| remote | 545 | 310 | 56.9% | 96.2% |
| uk_city | 1205 | 601 | 49.9% | 95.9% |
| uk_country | 81 | 9 | 11.1% | 97.2% |
| uk_county | 122 | 67 | 54.9% | 76.5% |
| uk_nation | 124 | 55 | 44.4% | 88.9% |
| uk_town | 386 | 205 | 53.1% | 91.9% |
| us_city | 670 | 346 | 51.6% | 98.4% |
| us_state | 204 | 110 | 53.9% | 92.6% |
| world_city | 602 | 415 | 68.9% | 98.4% |

## Scenario pass rate by role group

| group | scenarios | passed | rate |
|---|---:|---:|---:|
| business | 257 | 82 | 31.9% |
| care | 212 | 109 | 51.4% |
| data | 208 | 97 | 46.6% |
| design | 253 | 145 | 57.3% |
| engineering | 194 | 109 | 56.2% |
| finance | 309 | 177 | 57.3% |
| grad | 286 | 109 | 38.1% |
| hospitality | 247 | 154 | 62.3% |
| legal | 218 | 128 | 58.7% |
| logistics | 217 | 116 | 53.5% |
| marketing | 361 | 188 | 52.1% |
| misc | 248 | 142 | 57.3% |
| nhs | 346 | 203 | 58.7% |
| office | 362 | 182 | 50.3% |
| retail | 188 | 70 | 37.2% |
| teaching | 348 | 206 | 59.2% |
| tech | 431 | 215 | 49.9% |
| trades | 315 | 234 | 74.3% |

## Diff against previous run

No previous run to compare with (this is the baseline).

Run: `cd ~/code/job-elf && .venv/bin/python -I evals/agent_eval.py --run NAME` (resumable). Raw per-scenario results: `evals/agent_eval/runs/baseline/results.jsonl`.
