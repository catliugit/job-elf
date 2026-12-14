# Job Elf launch-readiness programme (started 14 Dec 2026)

A 3-month pre-launch programme compressed into the hackathon week. Each item: owner, status, evidence.
Rule: builders and reviewers are separate; nothing ships without unit + regression + golden tests + an independent review.

## Wave 1 (now, parallel, no file conflicts)
| # | Work | Owner | Files |
|---|---|---|---|
| 1 | Seattle fixes (recall, false match, templates, widening ladder, salary-gap) | round-a | places/matcher/agent/extras |
| 2 | ALL sources: Workable XML daily, more boards on known ATS, new open ATS (BambooHR, Breezy, Personio, Recruitee...), JSON-LD careers pages | sources builder | sources*.py (new module), data/companies.json |
| 3 | Test infrastructure: golden location tests (independent answers), fuzz tests, chaos tests (source down, Agentverse down, slow network), latency budgets | test builder | tests/ (new files only) |
| 4 | Legal + data audit: ToS/licence per source, attribution (GeoNames CC-BY, OGL), privacy notice text, what-we-keep page | reviewer (read-only) | report |
| 5 | Product review: first-30-seconds test, copy, positioning vs LinkedIn agents, judge criteria scorecard | reviewer (read-only) | report |

## Wave 2 (after round-a): location
6. Town list (GeoNames) normalisation at ingest, one geo checker, widening ladder city -> ring -> state/nation -> country, Relocation tier, golden tests green. AGENTS.md location rules (Cat to approve).

## Wave 3: product rounds
7. Round C buttons/UX (<=8 buttons, Back/Start over everywhere, multi-pick shortlist, paste boxes).
8. Round B CV reading (non-tech roles, CV only raises fit, follow-ups refer to the right job).
9. "Met 4/5 requirements" (rule-based, no LLM) + funnel line ("41,487 scanned · N near you · N read · N strong").
10. Round D events/recruiters relevance + times. (11. Daily picks: dropped by Cat.)
12. Round F speed (pre-filter; 20 concurrent < 15s on e2-micro) + 4 privacy clean-ups.

## Wave 4: full test battery before prod
13. Unit + regression + golden + fuzz + chaos + load (1/5/10/20/40 users) + privacy re-check.
14. Synthetic beta: 40 personas (ages, jobs, countries, typos, CVs) multi-turn, judged by a separate reviewer.
15. Independent code review of everything shipped.
16. Staging vs prod: laptop = staging, Google server = prod; release checklist, git tag per release, rollback = previous tag.

## Wave 5: launch + things that need time
17. Google server deploy, 24-72h soak test with watchdog, daily check cron, health log.
18. Manual ASI:One script on laptop + phone (Cat). 19. 5-10 real beta users + feedback form (Cat shares).
20. Metrics: users, searches, shortlists, applies (hashed IDs); README, Agentverse profile, demo video, SHIP-LOG, Merry Shipmas versions.

## Cannot be compressed (be honest)
- Soak/uptime confidence needs days of running. Real-user behaviour and retention need weeks. Trend metrics need time.
- Job-source reliability only shows over days (daily check catches breakage).

## Decisions
- No Nebius (Cat, 14 Dec): all scoring rule-based; Nebius power-up skipped.
- Sources: free, no key, no sign-up only.
- No daily picks / no email / no SMS (Cat, 14 Dec): item 11 dropped.
- No application tracker for now (Cat, 14 Dec).

## Added from product review (14 Dec) — Round P "first message"
P1. Parse the whole first sentence: keep role + place + skills when it also mentions visa/student ("...student in London, need visa sponsor. Software engineer, Python").
P2. Career change "X to Y" / "move into Y" -> role Y; never read "Career" as "carer".
P3. CV pasted on the results screen adds to the search (no restart).
P4. "graduate"/"grad scheme"/"just graduated" -> entry-level filter, not a title; check Manchester graduate jobs vs index.
P5. Honest no-CV fit: no "Biggest gap: none"/"ticks your boxes" without a CV; show "Title match" and "Add your CV to see your gaps"; unknown level never labels senior roles Top pick.
P6. Small talk: "thanks" -> "Anytime! Want to look for more?"; deflection "I can only answer that once..." -> "Let's find out. Where do you want to work?"
P7. Apply labels "Apply at {company}" (no truncation). README "Try it" steps must match real buttons.
Pitch (product review): "Live local jobs for everyone (nurses, carers, teachers and grads too), ranked and honest, in one chat, no login." Demo: nurse one-liner -> international student sponsor filter -> Why % and Prep.

## Added from Cat (14 Dec evening)
R1. Recruiters = real named list by CITY + ROLE (agencies/branches with direct specialism job pages), choosable; no LinkedIn search as the main item. (recruiters-builder: recruiters.py + data/recruiters.json; integration after location round)
R2. Events: Luma + Meetup (link only, API needs OAuth) + ~20 more free sources; relevant to role + city, times shown. (events-builder: events_live.py, events_sources.py)
R3. CV: offer "upload or copy-paste"; test both. Check ASI:One file attachments (chat ResourceContent) + card multiline paste box. (after location round; agent.py/cards.py)
R4. Matching vs the job DESCRIPTION: requirements, years of experience, skills, role — "met 4/5" rule-based. (after location round; matcher.py)
- Grey sources OFF (Cat, 14 Dec): Eventbrite + Luma reading, NEOGOV, unpublished big-employer feeds. Links to Eventbrite/Luma/Meetup searches stay. 'via {source}' attribution required on cards.

## Location programme (Cat, 14 Dec ~21:10): "1000 tests, iterate until location works"
L1. Answer key: 12 parallel labellers hand-label all 11,685 unique location strings (scratchpad/loc-truth/labels_*.json), independent of project code.
L2. evals/location_eval.py: parser accuracy vs answer key + 1,000+ searches (place x role) scored for precision (shown jobs in the right place), recall (nearby jobs missed), honest widen labels, distances/Relocation, latency.
L3. Loop: geo-builder phase 2 integration -> eval -> fix top failure cluster -> eval -> independent review; repeat until precision >= 99%, recall >= 95%.
Live agent now runs from ~/code/job-elf-live (git worktree at the release commit); builders work in ~/code/job-elf. Release = commit -> clean-copy tests -> review -> move live worktree to the new commit -> restart.

## 14 Dec night: Cat's accuracy push
- Recruiters: exact role family + chosen city only. Show a pickable list (3–8) that links to agency desk/team pages listing real consultants. No search pages; no scraped LinkedIn profiles. evals/recruiter_eval.py: 1,000+ checks, target ≥99%.
- Events: next 7 days, role + city relevant. Hundreds of verified free iCal/RSS feeds (Luma calendars, unis, libraries, councils, professional bodies). evals/events_eval.py: 1,000+ checks, target ≥99%.
- Whole agent: evals/agent_eval.py, 5,000 seeded scenarios with deterministic checks (location, role, level, recruiters, events, latency, buttons). Fix→test loop to ≥99% per check.
