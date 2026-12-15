# Job Elf research: events (A) and recruiters (B), Dec 2026

Items marked (unverified) rest on third-party sources. No endpoint was tested live.

## A) Events sources

| Source | Status | Auth / limits | Fit for an agent |
|---|---|---|---|
| Eventbrite API | Public event search (/v3/events/search) shut down Dec 2019 to Feb 2020. API now only returns events tied to your own organisation. Per-organiser /v3/organizations/{id}/events/ needs that org's token. | OAuth token | No for discovery. Do not scrape. |
| Meetup GraphQL (https://api.meetup.com/gql-ext) | Only active Meetup Pro subscribers can create OAuth clients; Meetup can deny or revoke. Access ends when Pro lapses. | OAuth 2.0 + Pro | No (paid, per-user tokens). |
| Luma API (https://api.lu.ma/public/v1/...) | Needs Luma Plus on the calendar. Manages your own calendars; no public discovery endpoint. 200 req/min per calendar. | API key | No for discovery. Calendar iCal subscription exists but no official URL pattern or terms found; check terms first. |
| Ticket Tailor, Tito | Per-organiser APIs for your own events. Not researched further. | Per-account key | No. |
| confs.tech data | Open GitHub JSON (MIT repo, crowd-sourced). Fields: name, url, startDate, endDate, city, country, cfpUrl. Topics incl. data, ux, product, python, security, leadership, networking. | None | Yes. Conferences only, not meetups. |
| dev.events RSS | Valid RSS 2.0, conferences and meetups. Event date only in description text. Channel says "All rights reserved". | None | Titles/links only; ask permission before storing or republishing. |
| PredictHQ | Free plan: 2 locations, 2-mile radius, limited APIs. Events API on paid plan. Built for demand forecasting. | Bearer token | No. |
| Google / Bing search APIs | Not checked. Bing search API reportedly retired in 2025 (from memory). | | Skip. |
| HN, Dev.to events, TechMeetups, Tech Nation | No events API found; not checked in depth. | | Skip. |
| Council / university feeds | Some publish iCal/RSS; patchy, one-off each. | | Optional later. |

Example fetch:
https://raw.githubusercontent.com/tech-conferences/conference-data/main/conferences/2027/data.json
(one file per topic per year; use the 2026 folder for the next few weeks)

### Recommended combo
1. confs.tech JSON: programmatic core. Cache 24h. Filter by topic file, date window, city/country.
2. Pre-filled search links the user opens (no requests, no terms issue). URL shapes from memory; test before shipping:
   - Luma: https://lu.ma/discover or https://lu.ma/<city-slug> (e.g. lu.ma/london)
   - Meetup: https://www.meetup.com/find/?keywords=data&location=gb--London&source=EVENTS
   - Eventbrite: https://www.eventbrite.co.uk/d/united-kingdom--london/data-events/?start_date=2026-12-14&end_date=2026-12-21
3. Optional: dev.events RSS for titles/links only, not stored.

UK coverage: keep a hand-maintained list of UK community calendars with iCal/RSS; check each one's terms.

## B) Recruiters / hiring managers

Legal and low-risk:
- LinkedIn people-search URLs the user opens, e.g.
  https://www.linkedin.com/search/results/people/?keywords=recruiter%20data%20London
  (parameter shape from memory). LinkedIn's terms prohibit scraping and it has enforced this (hiQ, Proxycurl). The agent never fetches LinkedIn.
- ATS public job APIs (no auth; secondary sources, verify with vendor docs):
  - Greenhouse: https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
  - Lever: https://api.lever.co/v0/postings/{slug}?mode=json
  - Ashby: https://api.ashbyhq.com/posting-api/job-board/{name}
  They give team/department, not reliably a named recruiter.
- Hacker News "Who is hiring" via Algolia (free, no key): find thread with
  https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring then
  https://hn.algolia.com/api/v1/items/{id} and read child comments. Posters often give a contact email. Use only role/city-matched comments.
- Company team/careers pages and GitHub org members: send the user to open them; do not crawl.

Plan: return 10 items mixing companies with live roles (from existing job search and ATS data), HN contact lines, and 3-4 pre-filled LinkedIn people-search links per company ("recruiter"/"talent" + company). Store nothing about individuals.

### GDPR / UK GDPR cautions
- Name and work email are personal data even when public.
- No persistent contact database; show results in chat only.
- If stored: need a lawful basis (legitimate interests with a written assessment) and Article 14 notification. Experian tribunal case: cost alone does not excuse skipping notification. No ICO guidance found specific to cold outreach from public contact details.
- Do not auto-send email; draft messages for the user to send.

## Risks
- confs.tech has no meetups and sparse non-tech coverage.
- Search-link URL formats can change; add a test.
- ATS board tokens must be discovered per company (take from existing job results).
- Meetup/Luma may later offer free public tiers; recheck before building anything paid.

## Sources
- Eventbrite changelog: https://www.eventbrite.co/platform/docs/changelog
- Eventbrite forum: https://groups.google.com/g/eventbrite-api/c/NxLHqrcuuJQ
- Eventbrite search shutdown: https://groups.google.com/g/eventbrite-api/c/FT2MsDswdrA
- Meetup API help: https://help.meetup.com/hc/en-us/articles/41467209211917-What-happens-to-my-API-access-when-my-Meetup-Pro-subscription-expires
- Luma API help: https://help.luma.com/p/luma-api
- Luma iCal help: https://help.luma.com/p/ical-syncing.md
- confs.tech: https://github.com/tech-conferences/confs.tech
- confs.tech data: https://github.com/tech-conferences/conference-data
- dev.events RSS: https://dev.events/rss.xml
- PredictHQ pricing: https://www.predicthq.com/pricing
- HN Algolia API: https://hn.algolia.com/api
- LinkedIn hiQ: https://blog.linkedin.com/2022/november/4/update-hi-q-legal-proceeding
- LinkedIn 2025 action: https://news.linkedin.com/2025/linkedin-takes-legal-action-to-defend-member-privacy
- ICO recruitment guidance: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/employment/recruitment-and-selection/data-protection-and-recruitment/
