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
