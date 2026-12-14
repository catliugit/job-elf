# QA sweep 14 Dec 2026: combined fix plan

Six testers (locations, sources, CV, events/recruiters, buttons/UX, privacy) + regression (699/701) + load test + daily check.
Full reports: `locations.md`, `ux.md` (this folder). CV, events, sources and privacy findings are summarised below.

## Round A: wrong answers (trust) — do first
1. Australia searches show US (WA) jobs: `places.in_country("Yakima, WA, United States","Australia")` is True. places.py:303-310.
2. Regions (Europe/Asia/North America) treated as a city -> false "none". Expand to countries (CONTINENT_COUNTRIES agent.py:1755, places.REMOTE_REGIONS).
3. Scotland/Wales -> "the UK" with England jobs as Top pick. places.py:100; keep nation filter (places.uk_nation).
4. Bare "remote" assumes UK; "Remote Europe" drops Europe. matcher.py:233-238.
5. "Jobs in Leeds" / "X jobs anywhere" drop the place. agent._intake_start ~1898, _ANYWHERE_RE 1805, _fix_remote 5847.
6. "London, Ontario" -> London UK and "Ontario" as a skill; "Perth" silently Australia.
7. Entry-level PM Dublin shown a Staff PM (regression freetext-038).
8. "more" after near-widen says "every good match in the UK" (false). _more_reply agent.py:1584.
9. Recruiter heading "Recruiters who hire for HIRE nurse jobs"; "which recruiters hire chefs in X" handled as a job search. extras._NOISE_RE, agent._extras_reply.
10. Care homes classed as NHS ("Ward managers at Aria Care"). extras.employer_kind.
11. "Careers page" links to arbeitnow job board. extras._AGGREGATORS.
12. Data analyst Prep asks software-engineer questions.

## Round B: CV reading
13. Title missed on 6/14 CVs (care worker, electrician, intl student, LinkedIn summary -> role "Open"). _cv_role skips a segment when parse_request finds a location in it.
14. Adding a CV can LOWER fit (title_only cap) -> CV must only ever raise fit.
15. Skills vocabulary tech-only: chef 0 skills, electrician only AutoCAD, "NHS" as a skill.
16. "why 1"/"prep 1"/"cover letter 1" after "more" act on job 4 (index relative to page).
17. "what skills am I missing for job 1?" -> dead end.
18. Check-a-job: "Missing: Medication" when CV says "medication administration"; company parsed as "Band 5".
19. Typed "Yes, Manchester" -> "I don't know Yes, Manchester as a place".

## Round C: buttons (UX 15%)
20. Results 19-21 buttons; "All N" 66 buttons / 40.9 KB card. 1 Apply per job, <=4 actions, page All N by 10.
21. Typed "change role"/"change city" saved as data. Typed "more" mid-intake wipes answers.
22. Side screens (Keep, Cancel, Keep my data) lose results: add "⬅️ My jobs" + "🏠 Start over" everywhere; Cancel inside edit must keep search.
23. Dismissing last job -> points to a "show weaker matches" button that isn't there; literal ** in card text (14 screens).
24. Inconsistent step counter and labels (Change search / Change place / New search / Start over).
25. Multi-pick + "⭐ My shortlist": ASI:One supports choice_grid{multi:true}, input multiselect/checkbox.
26. Add-CV and Check-a-job cards: use input{multiline} paste box.
27. Jobs not sorted by fit; ⚠️ used for neutral notes; deleted-data screen has 0 buttons.

## Round D: events
28. Only ~6/27 events relevant; 11 from one paid "Elevating Your Potential" series; electrician -> acting networking. events_live._score career bonus; no trades topic.
29. Eventbrite 429 after QA burst (shared IP). Needs backoff + longer cache.
30. Event times missing (day only); dates ISO; "More events" repeats; "Online events" text says Remote UK; all buttons say "Open event"; Who-to-contact up to 20 buttons.
31. Dublin/Berlin non-tech recruiters generic (no intl nursing/teaching/care/hospitality agencies).

## Round E: more jobs (sources) — no key, no sign-up only
32. Fix Accor slug: AccorHotel country=gb (301 UK jobs; current feed 0 UK).
33. Raise SR_MAX_PAGES for UK boards (+278 Aramark). Sodexo needs a country filter.
34. Pinpoint: Helping Hands 277, Home Instead 27, Marie Curie, NSPCC, Lush, POD.
35. Teamtailor RSS: White Stuff, JoJo Maman Bébé, Oatly, Popeyes. Recruitee: PureGym. University RSS: Lancaster, UCLan.
36. Workable XML board (56k+ jobs, stream parse) — big but heavy.
37. Wrong-type results: Next head-office for "retail assistant", M&S "register interest", FloQast sales for "accountant". Aggregator (Arbeitnow) outranks employer page.
38. No free feed exists for: DWP Find a Job, Civil Service Jobs, myjobscotland, NHS Scotland/Wales, HSC NI -> honest reply + link to those boards.
39. Check US Workday feeds obey JOB_ELF_UNPUBLISHED_SOURCES=off. Do NOT add German BA (needs key).

## Round F: speed + privacy
40. Load: fine to 10 concurrent (max 11s); 20 concurrent -> 7/20 over 15s; 40 -> 27/40. ~1.1s CPU per search, GIL-bound. e2-micro slower than the Mac. Pre-filter by place/role before scoring.
41. Privacy (all PASS): coach.fetch_job SSRF re-resolve gap (use ip.is_global, pin IP); forget-me leaves a history entry + late background writes + coach._CACHE; extras._LAST_FAILED shared across threads; gitignore agent*.log, *now.json; untrack agent.v2.log; MS_INGEST_KEY only 8 chars (check).

## Data points
- Daily check (20 searches): electrician Newcastle 0, teacher Belfast 0, junior designer London 1, data scientist Dublin 1.
- Salary missing on ~70% of shown jobs; fit % compressed 70-80%.
