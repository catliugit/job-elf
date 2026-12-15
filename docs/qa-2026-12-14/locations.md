# Job Elf QA: location correctness and job volume

Tester: qa-locations · Date: 2026-12-14 · Mode: in-process (`agent.route_message`), snapshot index `data/index_cache.json` read-only, no network identity, no repo edits.
Scripts: `boot.py`, `run.py` (one-line + guided), `probe4.py`-`probe7.py` (index checks, follow-ups, edge cases). Raw output: `results.json`, `resultsG.json`, `probe5.out`.

## Headline numbers

| Metric | Value |
|---|---|
| Searches run | 86 (48 one-line, 16 full guided button flows, 22 follow-up/edge probes) |
| Main-table searches showing a full top 3 | 35 / 64 (55%) |
| Showing only 1-2 jobs | 17 / 64 (27%) |
| Showing 0 jobs | 12 / 64 (19%): 6 honest "none", 3 **false** "none", 3 "none reach 70%" |
| Jobs shown with a fit % | 128 / 128 (range 70-83%, almost all 73-80%; "weaker" cards show 66%) |
| Jobs shown with a salary | 38 / 128 (30%); nearly all from NHS Jobs, Teaching Vacancies, NYC Jobs, Jobicy/Himalayas |
| Jobs shown in the wrong country | 3 per Australia search (Sydney, Perth, Perth Australia, guided Sydney) = 100% of shown jobs |
| Latency | median 1.1 s, max 8.0 s (Belfast retail), all under the 12 s regression ceiling |
| Index | 304 feeds, 40,851 jobs, 0 empty feeds, 0 configured-but-missing feeds; oldest feed 11.6 h (Calgary/Edmonton open data), uni feeds 10.7 h |

### Index size by feed family
greenhouse 10,896 · teaching (Teaching Vacancies, England only) 4,901 · nhs (NHS Jobs, England+Wales) 4,777 · ashby 4,758 · greenhouse-us 2,717 · smartrecruiters 2,540 · smartrecruiters-uk 1,888 · nyc-jobs 1,410 · wwr 1,133 · himalayas-search 708 · ashby-us 637 · arbeitnow 600 · jobicy-more 549 · lever 537 · neogov 500 · uni 396 · oracle 365 · recruitee 214 · hn 208 · workday-us 173 · lever-us 165 · workable 135 · smartrecruiters-us 116 · remoteok 100 · amazon 76 · opendata 75 · teamtailor 71 · himalayas 60 · jobicy 50 · workday 40 · workingnomads 37 · remotive 12 · pinpoint 7.

Thin feeds (<=2 jobs): greenhouse:gymshark, recruitee:hometouch, workable:lantum, ashby:juro, greenhouse:ovoenergy, workable:thirdspacelearning, ashby:tractable, teamtailor:pizzapilgrims, uni:gre, uni:kent, uni:uel. `agent.log` shows `Lever · Zopa` timing out on refresh (190/191 ok); the snapshot still holds its last good copy.

Coverage holes found by scanning the index directly:
- **Nigeria / Lagos: 0 jobs of any kind.** Kenya+South Africa+Egypt+Nigeria together: 17.
- **Scotland: 0 teacher and 0 nurse jobs** (289 jobs total in Scotland, almost all tech).
- **Australia: 0 nurse jobs** (526 jobs total).
- **Greater Manchester: 0 data analyst jobs**; Birmingham: 1 software developer.
- Sources shown to users in this run: NHS Jobs 21, Himalayas 15, Jobicy 8, Greenhouse·Stripe 6, Teaching Vacancies 6, then a long tail of single-company ATS boards. Remote aggregators (Himalayas/Jobicy) fill most UK widened results.

## Results table (one row per search)

Echo = does the reply name the user's place back. Shown = jobs on the first card. 70%+ = jobs in the ranked list at 70%+. Salary = jobs on the card with a salary.

| ID | Query | Echo | Shown | 70%+ ranked | Locations shown | Fit % | Salary | Sources | Latency | Widened note | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| L01 | Data analyst jobs in London | yes | 3 | 8 | London; London, NW3 2QG, United Kingdom; London, United Kingdom | 79/79/79 | 1/3 | Greenhouse · WPP, NHS Jobs, SmartRecruiters · Wise | 1.4s |  | OK |
| L02 | Data analyst jobs in Manchester | yes | 1 | 1 | Shirebrook, England, United Kingdom (~46mi) | 70 | 0/1 | SmartRecruiters · Frasers Group | 2.6s | yes: No live data analyst jobs in Manchester right now, so here are jobs wi | Only 1 job (senior, 46 mi away). 0 data analyst jobs in Greater Manchester in index; 30+ remote-UK ones not offered until user taps a button. Widen honestly labelled. |
| L03 | Software engineer jobs in Birmingham | yes | 2 | 2 | Nottingham, United Kingdom (~44mi); Nottingham, United Kingdom (~44mi) | 73/70 | 0/2 | SmartRecruiters · Experian | 1.4s | yes: No live software engineer jobs in Birmingham right now, so here are jo | Only 2 jobs (Nottingham, 44 mi). Index has 1 Birmingham SW dev (Aston Uni) not surfaced. Widen labelled. |
| L04 | Nurse jobs in Leeds | yes | 3 | 22 | Leeds, LS1 3EB, United Kingdom; Leeds, LS15 8GB, United Kingdom; Leeds, LS9 7TF, United Kingdom | 80/80/80 | 3/3 | NHS Jobs | 0.8s |  | OK |
| L05 | Teacher jobs in Glasgow | yes | 0 | 0 | - | - | 0/0 | - | 3.3s | none-reply | 0 shown. Scotland has no teacher feed; nearest weak match 129 mi (Durham). Honest + link to board. |
| L06 | Accountant jobs in Edinburgh | yes | 3 | 27 | Remote (United Kingdom); Remote (United Kingdom); Remote (UK) | 74/74/74 | 1/3 | Himalayas, Jobicy | 7.3s | yes: No live accountant jobs in Edinburgh right now, so here's all of the U | Widened to all UK silently-ish (labelled). Top 3 are all Remote (UK) jobs, not Edinburgh. |
| L07 | Marketing jobs in Bristol | yes | 1 | 1 | Bath, United Kingdom (~11mi) | 76 | 1/1 | University of Bath (jobs feed) | 1.2s | yes: No live marketing jobs in Bristol right now, so here are jobs within 5 | Only 1 job (Bath, 11 mi). Labelled. |
| L08 | Care worker jobs in Cardiff | yes | 3 | 23 | Bristol, BS5 8AU, United Kingdom (~25mi); Bristol, BS14 0AU, United Kingdom (~25mi); Bristol, BS2 0UQ, United Kingdom (~25mi) | 77/76/76 | 3/3 | NHS Jobs | 1.8s | yes: No live care worker jobs in Cardiff right now, so here are jobs within | All 3 in Bristol (25 mi), across the Severn: labelled. Wales care jobs missing. |
| L09 | Retail assistant jobs in Belfast | yes | 1 | 1 | Ballymena, United Kingdom (~23mi) | 76 | 0/1 | SmartRecruiters · Primark | 8.0s | yes: No live retail assistant jobs in Belfast right now, so here are jobs w | Only 1 job (Ballymena 23 mi). Labelled. |
| L10 | Electrician jobs in Newcastle | yes | 0 | 0 | - | - | 0/0 | - | 3.2s | none-reply | 0 shown; nearest 101 mi. Honest. |
| L11 | Chef jobs in Hereford | yes | 1 | 1 | Hereford, Herefordshire, United Kingdom | 73 | 0/1 | SmartRecruiters · Greene King | 0.9s |  | 1 job, posted 2 months ago (stale?). |
| L12 | Nurse jobs in Inverness | yes | 0 | 0 | - | - | 0/0 | - | 5.4s | none-reply | 0 shown; nearest 275 mi (Leeds). Honest; NHS Scotland not covered. |
| L13 | Product manager jobs in the UK | yes | 3 | 70 | London; London; Remote (United Kingdom) | 80/80/80 | 0/3 | Arbeitnow, Greenhouse · Trustpilot, Himalayas | 1.3s |  | OK |
| L14 | Software engineer jobs in Ireland | yes | 3 | 9 | Ireland; Remote (United Kingdom, Australia, Canada, Ireland); Dublin | 79/79/79 | 1/3 | Greenhouse · Elastic, Greenhouse · Stripe, Himalayas | 1.0s |  | OK |
| L15 | Data analyst jobs in Germany | yes | 3 | 4 | Ratingen, Nordrhein-Westfalen, Germany; Berlin; Remote (United Kingdom, Germany) | 80/80/76 | 0/3 | Arbeitnow, Himalayas | 0.6s |  | OK |
| L16 | Nurse jobs in the USA | yes | 3 | 14 | Chicago, IL, United States; New York, NY, United States; Chicago, IL | 80/80/79 | 0/3 | CVS Health careers, Greenhouse · One Medical, University of Chicago careers | 1.2s |  | OK |
| L17 | Software engineer jobs in Canada | yes | 3 | 29 | Remote (Canada, USA); Toronto, Canada; Canada - Remote (ON, AB, BC, or NS Only) | 80/80/80 | 1/3 | Greenhouse · Instacart, Greenhouse · Lyft, Jobicy | 1.0s |  | #1 is Remote (Canada, USA) with US pay: fine, labelled. |
| L18 | Accountant jobs in Australia | yes | 3 | 5 | Sydney, Australia; Remote (United Kingdom, Australia, Belgium, Brazil); Remote (United Kingdom, Australia, Canada, United States) | 80/79/79 | 0/3 | Greenhouse · Anthropic, Himalayas | 0.7s |  | OK |
| L19 | Software engineer jobs in India | yes | 3 | 7 | bangalore, India; Pune; Hyderabad | 80/80/79 | 0/3 | Greenhouse · Deliveroo, Lever · FloQast, SmartRecruiters · Bosch | 1.1s |  | OK |
| L20 | Data analyst jobs in Nigeria | yes | 0 | 0 | - | - | 0/0 | - | 2.9s | none-reply | 0. Index has 0 Nigeria jobs at all. Honest reply. |
| L21 | Product manager jobs in Singapore | yes | 3 | 5 | Remote (Hong Kong, Singapore); Singapore, Singapore; Singapore | 80/76/76 | 0/3 | Greenhouse · Stripe, Jobicy, SmartRecruiters · Wise | 0.9s |  | OK |
| L22 | Data analyst jobs in New York | yes | 3 | 5 | New York, NY; Brooklyn, New York, NY, United States; Queens, New York, NY, United States | 76/76/76 | 2/3 | Lever · Ro, NYC Jobs | 0.7s |  | OK. NYC gov jobs carry salaries. |
| L23 | Software engineer jobs in Berlin | yes | 3 | 3 | Berlin, Germany; Berlin, Germany; Berlin | 79/76/76 | 0/3 | Ashby · Doctolib, Greenhouse · Coinbase, Greenhouse · SumUp | 0.9s |  | OK |
| L24 | Marketing jobs in Dublin | yes | 3 | 4 | Dublin, Ireland; Dublin, Ireland; Dublin, Ireland; Paris, France | 79/76/73 | 0/3 | Ashby · OpenAI, Greenhouse · Datadog, Greenhouse · MongoDB | 0.6s |  | OK |
| L25 | Data analyst jobs in Toronto | yes | 1 | 1 | Toronto | 73 | 0/1 | Greenhouse · Stripe | 0.7s |  | Only 1 (an intern role, 2 months old) though index has more Toronto data jobs. |
| L26 | Nurse jobs in Sydney | yes | 3 | 4 | Yakima, WA, United States; Kent, WA, United States; Kirkland, WA | 79/76/76 | 2/3 | Greenhouse · One Medical, King County (governmentjobs.com), State of Washington (governmentjobs.com) | 3.0s | yes: No live nurse jobs in Sydney right now, so here's all of Australia. Ch | WRONG COUNTRY: "all of Australia" shows 3 Washington-state US jobs (Yakima WA, Kent WA, Kirkland WA). WA read as Western Australia. |
| L27 | Software engineer jobs in Bangalore | yes | 3 | 4 | bangalore, India; Bangalore, India; bangalore, India | 80/76/80 | 0/3 | Greenhouse · Celonis, SmartRecruiters · Bosch | 1.0s |  | OK |
| L28 | Product manager jobs in Europe | yes | 1 | 1 | REMOTE (Americas & Europe) | 76 | 0/1 | Hacker News | 0.9s |  | Europe treated as a literal city string: 1 job (HN "REMOTE (Americas & Europe)"). Index has ~200 PM jobs in European countries. |
| L29 | Software engineer jobs in North America | yes | 0 | 0 | - | - | 0/0 | - | 2.0s | none-reply | FALSE "none": says no SW engineer jobs in North America; index has 1,200+ in US/Canada. |
| L30 | Data analyst jobs in Asia | yes | 0 | 0 | - | - | 0/0 | - | 2.5s | none-reply | FALSE "none": index has 8 data analyst jobs in Singapore/India/Philippines. |
| L31 | Marketing jobs anywhere | no | 0 | 0 | - | - | 0/0 | - | 0.0s | none-reply | "anywhere" in one-liner not understood: restarts intake asking for place. |
| L32 | Software engineer remote | partial | 3 | 36 | Remote (Anywhere); Remote job; Remote (Worldwide) | 79/79/79 | 0/3 | Arbeitnow, Jobicy, We Work Remotely | 1.9s |  | "remote" with no country silently became "open to the UK". |
| L33 | Data analyst remote UK | yes | 3 | 33 | Remote (United Kingdom, Bulgaria, Hungary, Slovakia); Remote (United Kingdom); Remote (United Kingdom, Australia, Canada, United States) | 79/78/78 | 1/3 | Himalayas | 0.8s |  | OK |
| L34 | Teacher jobs in London | yes | 3 | 30 | London, NW4 1NA, United Kingdom; London, SE5 0UB, United Kingdom; London, NW10 1LB, United Kingdom | 79/79/79 | 3/3 | Teaching Vacancies | 0.8s |  | OK |
| L35 | Chef jobs in Manchester | yes | 2 | 2 | Salford, Greater Manchester, United Kingdom; Manchester, Greater Manchester, United Kingdom | 80/73 | 0/2 | SmartRecruiters · Greene King | 0.6s |  | OK |
| L36 | Retail assistant jobs in London | yes | 3 | 5 | London, United Kingdom; London, England, United Kingdom; London | 80/79/76 | 0/3 | Greenhouse · Alo Yoga, Greenhouse · Blockchain.com, Next careers | 1.4s |  | #3 is "Institutional Sales Associate, Crypto" at 76% for retail assistant (role, not location). |
| L37 | Care worker jobs in Birmingham | yes | 3 | 9 | Edgbaston, Birmingham, B15 2FG, United Kingdom; Birmingham, B24 8BL, United Kingdom; Birmingham, B5 7LX, United Kingdom | 80/79/79 | 2/3 | NHS Jobs, Teaching Vacancies | 1.2s |  | OK |
| L38 | Accountant jobs in Leeds | yes | 1 | 1 | Leeds, United Kingdom | 76 | 0/1 | Workable · Pharmacy2U | 0.8s |  | Only 1 job although n_jobs=78 candidates. |
| L39 | Electrician jobs in the UK | yes | 3 | 3 | Romsey, SO51 8ZB, United Kingdom; Sheffield, S4 7UR, United Kingdom; Oldham, OL1 2JH, United Kingdom | 79/76/76 | 2/3 | NHS Jobs, Teaching Vacancies | 0.6s |  | OK |
| L40 | Teacher jobs in New York | yes | 2 | 2 | New York; New York | 79/76 | 0/2 | Greenhouse · Achievement First | 0.8s |  | 2 jobs, both Achievement First (one employer). |
| L41 | Nurse jobs in Ireland | yes | 0 | 0 | - | - | 0/0 | - | 2.5s | none-reply | 0; honest with link to the right board (HSE). |
| L42 | Chef jobs in Germany | yes | 0 | 0 | - | - | 0/0 | - | 3.1s | none-reply | 0 strong; suggests "Try: sales assistant" for a chef (odd related-role). |
| L43 | Marketing jobs in Lagos | yes | 0 | 0 | - | - | 0/0 | - | 0.5s | none-reply | 0; honest (Nigeria has 0 jobs in index). |
| L44 | Software engineer jobs in Edinburgh | yes | 3 | 4 | Edinburgh, Scotland, United Kingdom; Edinburgh; Edinburgh | 79/76/76 | 0/3 | Greenhouse · FanDuel, Greenhouse · Trustpilot | 0.7s |  | OK |
| L45 | Product manager jobs in Belfast | yes | 3 | 35 | Remote (United Kingdom); Remote (United Kingdom, Germany, Poland, Romania); Remote (UAE, UK) | 74/74/74 | 0/3 | Himalayas, Jobicy | 1.7s | yes: No live product manager jobs in Belfast right now, so here's all of th | Widened to all UK, top 3 all Remote (UK); labelled. |
| L46 | data analyst in manchester | yes | 1 | 1 | Shirebrook, England, United Kingdom (~46mi) | 70 | 0/1 | SmartRecruiters · Frasers Group | 3.0s | yes: No live data analyst jobs in Manchester right now, so here are jobs wi | Same as L02. |
| L47 | Customer service jobs in Sheffield | yes | 2 | 2 | Leeds, UK (~29mi); UK - Manchester (~32mi) | 73/70 | 0/2 | Ashby · Airwallex, Greenhouse · GoCardless | 6.2s | yes: No live customer service jobs in Sheffield right now, so here are cust | Silently swapped role to "customer success" (note does say it). |
| L48 | Pharmacist jobs in Liverpool | yes | 2 | 2 | Liverpool, L9 7AL, United Kingdom; Flexible across the North West Region, Liverpool L3 4BL, United Kingdom | 79/76 | 2/2 | NHS Jobs | 0.9s |  | OK |
| G01 | hi > UK > Manchester > Data analyst > 0-1 > Show my jobs | yes | 1 | 1 | Shirebrook, England, United Kingdom (~46mi) | 72 | 0/1 | SmartRecruiters · Frasers Group | 2.5s | yes: No live data analyst jobs in Manchester right now, so here are jobs wi | Only 1 job, 46 mi. Same as L02. |
| G02 | hi > UK > London > Nurse > 2-4 > Show my jobs | yes | 3 | 36 | Sydenham, London SE26 6DZ, United Kingdom; London, SE14 6LD, United Kingdom; London, W10 6DZ, United Kingdom | 80/80/80 | 3/3 | NHS Jobs | 0.6s |  | OK |
| G03 | hi > US > New York > Software engineer > 2-4 > Show my jobs | yes | 3 | 14 | New York, NY (HQ); New York City, NY; New York City | 79/79/79 | 1/3 | Ashby · Ramp, Greenhouse · MongoDB, Greenhouse · Reddit | 0.8s |  | OK |
| G04 | hi > Germany > Berlin > Software engineer > 5+ > Show my jobs | yes | 3 | 3 | Berlin, Germany; Berlin, Germany; Berlin | 83/80/80 | 0/3 | Ashby · Doctolib, Greenhouse · Coinbase, Greenhouse · SumUp | 0.5s |  | OK |
| G05 | hi > India > Bangalore > Software engineer > 0-1 > Show my jobs | yes | 3 | 5 | bangalore, India; Bangalore; Bangalore, India | 80/78/73 | 0/3 | Greenhouse · GitLab, Greenhouse · Stripe, SmartRecruiters · Bosch | 0.5s |  | OK |
| G06 | hi > Canada > Toronto > Accountant > 2-4 > Show my jobs | yes | 3 | 3 | Remote (United Kingdom, Australia, Canada, United States); Remote (United Kingdom, Australia, Canada, Ireland); Remote (United Kingdom, Australia, Canada, Ireland) | 79/76/76 | 2/3 | Himalayas | 2.6s | yes: No strong accountant jobs in Toronto right now, so here's all of Canad | Says "No strong accountant jobs in Toronto" though typed one-liner (X20) finds a Toronto Senior Accountant; with 2-4 yrs it is demoted. Widened shows 3 remote multi-country jobs. Labelled. |
| G07 | hi > Australia > Sydney > Nurse > 2-4 > Show my jobs | yes | 3 | 4 | Yakima, WA, United States; Kent, WA, United States; Kirkland, WA | 79/76/76 | 2/3 | Greenhouse · One Medical, King County (governmentjobs.com), State of Washington (governmentjobs.com) | 2.3s | yes: No live nurse jobs in Sydney right now, so here's all of Australia. Ch | WRONG COUNTRY: same as L26 (US WA jobs for Sydney/Australia). |
| G08 | hi > Remote > Product manager > 2-4 > Show my jobs | partial | 3 | 31 | Remote (Anywhere); Remote (Hong Kong, Singapore); SF, NY, Seattle, Remote | 74/74/74 | 0/3 | Greenhouse · Stripe, Jobicy | 1.2s |  | "Anywhere" pool includes Remote (Hong Kong, Singapore) and a Product *Marketing* Manager. |
| G09 | hi > UK > Glasgow > Teacher > 0-1 > Show my jobs | yes | 0 | 0 | - | - | 0/0 | - | 2.5s | none-reply | Same as L05. |
| G10 | hi > Other country > Africa > Nigeria > Any city > Data analyst > 0-1 > Show my jobs | yes | 0 | 0 | - | - | 0/0 | - | 1.3s | none-reply | Same as L20. |
| G11 | hi > UK > Hereford > Chef > 0-1 > Show my jobs | yes | 1 | 1 | Hereford, Herefordshire, United Kingdom | 73 | 0/1 | SmartRecruiters · Greene King | 0.4s |  | OK |
| G12 | hi > UK > Cardiff > Retail assistant > 0-1 > Show my jobs | yes | 2 | 2 | Bath, Avon, United Kingdom (~36mi); Gloucester, Gloucestershire, United Kingdom (~48mi) | 74/74 | 0/2 | Morrisons careers | 5.8s | yes: No live retail assistant jobs in Cardiff right now, so here are jobs w | Only 2 (Bath 36 mi, Gloucester 48 mi) for Cardiff; Morrisons "Customer Assistant". |
| G13 | hi > Other country > Europe > Ireland > Dublin > Marketing > Marketing manager > 2-4 > Show my jobs | yes | 1 | 1 | Dublin, Ireland; Paris, France | 73 | 0/1 | Greenhouse · Datadog | 0.6s |  | Only 1 job; index n_jobs=74. |
| G14 | hi > Other country > Asia > Singapore > Any city > Product manager > 2-4 > Show my jobs | yes | 3 | 4 | Remote (Hong Kong, Singapore); Singapore, Singapore; Singapore | 80/76/76 | 0/3 | Greenhouse · Stripe, Jobicy, SmartRecruiters · Wise | 0.6s |  | #1 is "Remote (Hong Kong, Singapore)": fine. |
| G15 | hi > UK > Any city > Electrician > 2-4 > Show my jobs | yes | 3 | 3 | Romsey, SO51 8ZB, United Kingdom; Sheffield, S4 7UR, United Kingdom; Oldham, OL1 2JH, United Kingdom | 79/76/76 | 2/3 | NHS Jobs, Teaching Vacancies | 0.8s |  | OK |
| G16 | hi > UK > Leeds > Care assistant > 0-1 > Show my jobs | yes | 3 | 4 | Leeds, LS16 6NB, United Kingdom; Leeds, LS25 7JN, United Kingdom; Leeds, LS18 4EJ, United Kingdom | 79/76/76 | 3/3 | NHS Jobs | 0.8s |  | OK |
### Follow-up and edge probes (from `probe5.out`)

| ID | Steps | What happened | Verdict |
|---|---|---|---|
| X01 | Data analyst in Manchester > tap "All of the UK" | 3 Remote (UK) jobs, 74%/73%/73%, note "Showing jobs across all of the UK" | Works, but should have been offered up front |
| X02 | same > "Remote only" | 3 remote-UK data analyst jobs | Works |
| X03 | Teacher in Glasgow > "Show weaker" | 3 England schools 314-349 miles away at 66%, distance shown | Honest |
| X04 | Nurse jobs in Perth | Picked Perth, Australia (not Perth, Scotland), no "did you mean"; then 3 **US Washington** jobs as "all of Australia" | Wrong country |
| X05 | Nurse jobs in Perth, Australia | Same 3 US WA jobs | Wrong country |
| X06 | Software engineer jobs in Europe | 2 jobs; "Europe" matched as literal text in the location | Index has ~180 SWE jobs in European countries |
| X07 | Data analyst jobs anywhere | Intake restarts: "where do you want to work?" | "anywhere" ignored |
| X08 | remote data analyst | "open to the UK" without asking | UK assumed |
| X09 | Teacher jobs in Scotland | Header "top 3 teacher jobs **in the UK**", all three in England (Purfleet, Northolt, Norfolk) at 80% "Top pick", **no widened note** | Silent wrong place |
| X10 | Nurse jobs in Wales | Macclesfield, Oldham, London at 80% "Top pick", no note | Silent wrong place |
| X11 | Software engineer jobs in the US | NY + Remote (Canada, USA) + Remote (USA) | OK |
| X12 | Software engineer jobs in London, Ontario | London UK jobs; "Ontario" treated as a skill ("I couldn't see Ontario in the ad") | Wrong city |
| X13 | Nurse jobs in Washington | "I read Washington as Washington DC", widened to all US (Chicago, NY) | Honest, though a state reading would find WA jobs |
| X14 | Data analyst in Manchester > "more" | "That's every good match for data analyst jobs **in the UK** right now" after showing 1 job | False: X01 shows 30+ UK matches |
| X15 | Software engineer in Birmingham > "All of the UK" | 3 jobs: 2 Remote (UK, + many countries), 1 "United Kingdom" (M&S) | OK, labelled |
| X16 | guided > Other country > North America | Offers US/Canada/Mexico buttons | Works |
| X17 | guided Remote/anywhere > Data analyst > 0-1 | #1 "Remote (Japan - Remote)" needs Japanese, #3 "Remote (Philippines)" | Country-locked remote jobs shown for "anywhere"; badge says "Only for" |
| X18 | Jobs in Leeds | Intake asks "Where do you want to work?" and drops Leeds | Place lost |
| X19 | Software engineer jobs in San Francisco | 3 SF jobs with $ salaries | Good |
| X20 | Accountant jobs in Toronto | 1 job (Senior Accountant, HelloFresh, Toronto) | OK but thin |
| X21 | Software engineer jobs in Remote Europe | "remote ... open to the UK" | Europe dropped |
| X22 | Data analyst jobs in Asia > "Remote only" | False "none", then 2 worldwide remote jobs | Region search broken |

## Ranked problems (most visible to a judge or job seeker first)

### 1. Australia searches show US jobs (Washington state) as "all of Australia"
- Reproduce: `Nurse jobs in Sydney`, `Nurse jobs in Perth`, guided `UK... Australia > Sydney > Nurse`.
- Happened: "No live nurse jobs in Sydney right now, so here's all of Australia" then Yakima, WA, United States / Kent, WA, United States / Kirkland, WA, with "US pay range" badges. 100% of shown jobs are in the wrong country.
- Should: reject "WA" when the string also names another country, or when the town is not Australian. Australia has 0 nurse jobs in the index, so the honest answer is "none + link to Seek/NSW Health".
- Likely code: `places.py:303-310` (`in_country`, `_REGION_CODES` loop). The WA guard only checks for a known US city in `CITY_COUNTRY`; Yakima/Kent/Kirkland aren't in it, and the explicit "United States" in the same string is ignored. Confirmed: `places.in_country("Yakima, WA, United States", "Australia") == True`.

### 2. Region names (Europe, Asia, North America) return false "none" or 1-2 jobs
- Reproduce: `Software engineer jobs in North America`, `Data analyst jobs in Asia`, `Product manager jobs in Europe`, `Software engineer jobs in Europe`.
- Happened: "I couldn't find any live software engineer jobs in North America ... I won't pad your results" while the index holds 1,200+ US/Canada SWE jobs. Asia: false none (8 exist in SG/IN/PH). Europe: 1-2 jobs whose location text literally contains "Europe".
- Should: expand a region to its countries (the intake already has `CONTINENT_COUNTRIES` at `agent.py:1755` and `places.REMOTE_REGIONS`) and search all of them, or ask "which country?".
- Likely code: `matcher.parse_request` / `places.in_place` (`places.py:314`) treat "Europe" as a city (`state.city = "Europe"`), so `in_city` does a literal match.

### 3. "Scotland" and "Wales" silently become "the UK" with England jobs labelled Top pick
- Reproduce: `Teacher jobs in Scotland`, `Nurse jobs in Wales`.
- Happened: "Your top 3 teacher jobs in the UK", all in England (Purfleet, Northolt, Wells-next-the-Sea) at 80% Top pick; no widened warning. Contrast: `Teacher jobs in Glasgow` correctly says none + explains England-only coverage.
- Should: keep the nation as the place filter (`places.uk_nation` exists), and if empty use the same honest "my school/NHS sources cover England" reply.
- Likely code: `places.py:100` maps scotland/wales -> "united kingdom" in canonical_country; the parsed location becomes "the UK".

### 4. Big UK cities return 1-2 jobs for common roles
- Reproduce: `Data analyst jobs in Manchester` (also guided), `Software engineer jobs in Birmingham`, `Marketing jobs in Bristol`, `Accountant jobs in Leeds`, `Retail assistant jobs in Belfast`, `Data analyst jobs in Toronto`.
- Happened: Manchester data analyst = one Senior role in Shirebrook, 46 miles away. Then `more` says "That's every good match for data analyst jobs in the UK" (false; "All of the UK" gives 30+). 17/64 searches show only 1-2 jobs, mostly UK cities #2-#5.
- Should: when the near-city ring has fewer than 3, top up automatically with remote jobs open to that country (the Remote-only tap already finds them), and fix the "more" wording to say "near Manchester" and offer "All of the UK".
- Likely code: the near-widen path in `agent._search_reply` (`agent.py:668+`, sets `near=50`) and `_more_reply` (`agent.py:1584`, uses `state['location']` = "the UK" while the search was really "within 50 miles"). Root cause is index coverage: 0 Manchester data analyst jobs and 1 Birmingham SW dev among 40,851. Large UK general boards (Adzuna/Reed/Find a Job) are absent.

### 5. "anywhere" and place-only one-liners are ignored
- Reproduce: `Marketing jobs anywhere`, `Data analyst jobs anywhere`, `Jobs in Leeds`.
- Happened: the intake restarts at "Step 1 · Where do you want to work?". For "anywhere" it keeps the role but drops the place. For "Jobs in Leeds" it drops Leeds and asks where.
- Should: "anywhere" = the Remote/anywhere search (same as the button). "Jobs in Leeds" should pre-fill Leeds and ask for the job.
- Likely code: the one-liner-to-intake hand-off (`agent._intake_start` ~`agent.py:1898`, `_ANYWHERE_RE` `agent.py:1805`); `_fix_remote` (`agent.py:5847`) only handles "anywhere" when "remote" is also present.

### 6. Bare "remote" and "Remote Europe" assume the UK
- Reproduce: `Software engineer remote`, `remote data analyst`, `Software engineer jobs in Remote Europe`.
- Happened: "Your top 3 remote software engineer jobs open to the UK". Europe is dropped. A US/Indian user is never asked.
- Should: no country -> worldwide remote (or ask once); "Remote Europe" -> remote open to European countries (`REMOTE_REGIONS['europe']`).
- Likely code: `matcher.py:233-238` (`_find_location`: "no country -> UK").

### 7. Salary missing on 70% of shown jobs; fit % compressed into 70-80%
- 90 of 128 shown jobs say "Salary not listed" (all Greenhouse/Ashby/SmartRecruiters tech jobs in UK/EU). Fit % sits at 73-80% for almost everything, so it barely ranks anything (L01: three different London jobs all 79%; a senior and an intern both "Good fit"). With no CV and no level, a 46-mile Senior job is still "Good fit 70%".
- Likely code: `matcher.fit_breakdown` caps; salary is only what the ATS gives (no estimate).

### 8. Small mislocations and odd place reads
- `Software engineer jobs in London, Ontario` -> London UK jobs; "Ontario" is treated as a skill ("I couldn't see Ontario in the ad").
- `Nurse jobs in Perth` -> Australia picked silently (Perth, Scotland exists); no "did you mean".
- `Accountant jobs in Edinburgh`, `Product manager jobs in Belfast` -> widened to all UK, and all 3 shown are fully remote jobs. They're labelled, but the user sees nothing local.
- `Chef jobs in Hereford` -> the only job was posted 2 months ago; `Data analyst jobs in Toronto` -> an intern role from 2 months ago.
- Guided "Remote / anywhere" shows country-locked remote jobs ("Remote (Japan)", needs Japanese; "Remote (Philippines)"). They're badged "Only for", but they're poor picks for an "anywhere" user.
- `Chef jobs in Germany` suggests "Try: sales assistant".

### 9. Honest but empty: whole countries and sectors
- Nigeria (any role, any city): 0 jobs in the index. The reply is honest but offers no local board link (Ireland nurse does link HSE).
- Scotland/Inverness nurse, Glasgow teacher, Newcastle electrician: 0 near; replies are honest and give distance to the nearest weak match.

## What works well
1. **Honest widening.** Every time the agent moves beyond the asked city it says so first ("No live X in Cardiff right now, so here are jobs within 50 miles: Bristol"), and puts "~25 miles away" on each job. A Scottish city search explains the England-only NHS/school coverage and links the right board.
2. **Strong where the data exists.** London, Leeds, Birmingham (care), New York, San Francisco, Berlin, Bangalore, Dublin, Singapore, the US and Canada all give 3 on-target local jobs with a fit %, posting age and a direct apply link. NHS/Teaching/NYC jobs carry real salaries.
3. **Fast and robust.** Median 1.1 s, max 8 s, no crashes in 86 conversations. The guided flow (region > country > city > job > years > Show my jobs) never dead-ended, and the follow-up buttons ("All of the UK", "Remote only", "Show weaker") all did what they said.
