# Ship Log (`SHIP-LOG.md`)

Public build history (may be summarized for Wrapped). Log every deployed version that real users can try. Keep entries factual and concise. Never include raw PII, external links from peer feedback, or private sponsor tech bugs (Linq, Fetch.ai/Agentverse/ASI:One, Nebius Token Factory, Shelled AI bugs go only in private `sponsor_feedback`).

## v1 (YYYY-MM-DD)

- **Working public URL:** [https://...]
- **What shipped:** [Smallest working end-to-end slice]
- **User or peer signal:** [Initial hypothesis or paraphrased first test observation]
- **Verification:** [Smoke tests run + incognito 30-second test result]
- **Telemetry check:** [`/u.js` or server-side hashed `/api/v1/public/users` confirmed live on `/ms/build`]
- **Journey note (optional, for Wrapped):** [1 honest sentence on a product lesson or non-sponsor build hurdle; never sponsor bugs]

## v2 (YYYY-MM-DD)

- **Working public URL:** [https://...]
- **What shipped:** [Concrete improvement driven by real feedback]
- **User or peer signal:** [Paraphrased struggle from real users or peer testers in v1]
- **Verification:** [Checks run + confirmed live in incognito]
- **Journey note (optional, for Wrapped):** [1 honest sentence on what changed your thinking; never sponsor bugs]

## v2 (2026-12-13)

- **Working public URL:** Agentverse profile for job-elf (agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a)
- **What shipped:** Fixes from a QA round with 8 simulated job-seeker personas (button flows and free text): small talk is no longer saved as a job title; junior searches exclude senior roles; role matching requires the role in one title segment (no more "Product designer" matching accounting roles); "in the UK" is understood; remote searches respect the named country; one job per company per page; correct currency icons; role-appropriate suggestions when nothing matches; visa-sponsor filter can be asked for mid-intake.
- **User or peer signal:** Demo-day feedback plus simulated persona testing; failing checks fell from 51 issues to 10 of ~8,500 checks.
- **Verification:** 371 unit tests and 7 smoke tests pass; local live search "Junior graphic designer jobs in London" returns 3 London junior/brand design roles in under 1s.
- **Telemetry check:** server-side hashed users ping unchanged.

## v3 (2026-12-14)

- **Working public URL:** Agentverse profile for job-elf (agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a)
- **What shipped:** Works for non-tech job seekers and acts more like a career coach. New free, no-key UK job sources (NHS Jobs, Teaching Vacancies, big retail, supermarket and hospitality employers), so nurse, carer, teacher and shop searches now return real local jobs with pay, posted date and closing date. Real upcoming events (Luma, Eventbrite, Meetup) instead of only search links. "Who to contact" per job with a short message to copy. New in chat: "Why this %" breakdown, "Not for me" with reasons, an editable "What I'm using" card with "Forget me", "New since your last visit", "Check a job for me", "Prep me" interview questions, and a typical-pay line. Product-designer review: shorter replies, true top 3, buttons that fit the situation, Back button, country-first questions.
- **User or peer signal:** Demo-day feedback ("only works for tech jobs") plus simulated testing: 3 product-designer reviews, 8 non-tech personas, recruiter, events and adversarial testers over 5 test-and-fix rounds.
- **Verification:** 751 unit tests and 7 smoke tests pass; regression suite 700/701 scenarios (15,828/15,829 checks). The 1 failure is a strict check on today's data: no maths teacher jobs in Manchester today. Before/after on 15 requests: nurse Birmingham, care assistant Leeds and primary teacher Leeds went from no results to real local jobs.
- **Telemetry check:** server-side hashed users ping unchanged.
- **Journey note (optional, for Wrapped):** The first users we imagined were tech people; the moment we tested as a nurse and a teacher, the agent had nothing to say. Adding free public job feeds mattered more than any clever feature.

## v3.1 (2026-12-14)

- **What shipped:** Fixes from the builder's own test in ASI:One ("admin in New York showed California, and my features were gone"): similar job titles in the same city come before the same title country-wide (admin, receptionist, office, customer service, bookkeeping, HR, operations families); the searched city is shown first on multi-city jobs; Events near me, Who to contact and quick recruiter/event links are visible on every results card again; "Top 10 (70%+ fit)" is back when there are more than 3 good matches, else "Show close matches".
- **Verification:** 754 unit tests and 7 smoke tests pass; regression 700/701 (same data-dependent maths-teacher check as v3).

## v3.6 (2026-12-22)

- **Working public URL:** Agentverse profile for job-elf (agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a)
- **What shipped:** Typing works as well as tapping. "I'm looking for scientist or graphic design roles" now shows the closest job buttons first, then the other questions; "idk" asks what you enjoy and suggests jobs from there. Pasted CVs are read for the job, town and level. Doctors, pharmacists and social workers get agencies that hire for their profession, and trades get construction and trade desks only.
- **User or peer signal:** A user typed what they wanted instead of tapping a button, and the agent didn't search properly for it.
- **Verification:** 1,634 unit tests pass; 180 made-up CVs: 179 pass every check (on the first 100, the previous version passed 3); regression 699/701 (the other 2 also fail on v3.5 with today's jobs); 1,000-conversation test 988/1000, same as v3.5; independent code review.
