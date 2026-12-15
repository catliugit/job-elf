# Legal / data audit (14 Dec 2026)

MUST FIX: cards never say which site a job came from. Remotive, Remote OK, Jobicy, Himalayas and WWR require their name plus a link back -> "via {source}" line linked to the source page.

| Source | Terms | Verdict | Action |
|---|---|---|---|
| Greenhouse/Lever/Ashby/Workable/Recruitee/SmartRecruiters APIs | public, documented | OK | keep |
| Remotive | credit + link back, max 4 calls/day | OK w/ attribution | badge |
| Remote OK, Jobicy, Himalayas, WWR RSS, Arbeitnow | credit + link | OK w/ attribution | badge |
| Working Nomads, The Muse, HN Algolia | no terms found | OK low risk | keep |
| Teaching Vacancies, GOV.UK sponsor register | OGL v3 | OK w/ attribution | README |
| NHS Jobs XML | NHSBSA rights; embedding invited | OK w/ attribution | fix note in sources_uk.py |
| NYC / Calgary / Edmonton open data | open-data terms | OK w/ attribution | README |
| Teamtailor, Pinpoint, university RSS, Workable XML, Personio XML | published feeds | OK | keep |
| GeoNames | CC-BY 4.0 | OK w/ attribution | README |
| NEOGOV governmentjobs.com | ToS bans scraping | grey/avoid | switch off or ask |
| Workday/Oracle/Amazon unpublished endpoints | Amazon CoU bans robots | grey/avoid | JOB_ELF_UNPUBLISHED_SOURCES=off |
| BambooHR, Breezy, JSON-LD pages | unpublished / page reading | grey | same flag, robots.txt |
| Eventbrite page reading | ToS prohibits scraping | avoid | switch off, keep links |
| Luma api.lu.ma/discover | only publicly supported interfaces | grey/avoid | switch off, keep links |

Drafts (README attribution, privacy reply, disclaimer): see the legal-audit message in the 14 Dec session; copied below.

README: "Job Elf links to public job listings and sends you to the original advert to apply. Listings come from Greenhouse, Lever, Ashby, Workable, Recruitee, SmartRecruiters, Teamtailor, Pinpoint and Personio job boards; Remotive, Remote OK, Jobicy, Himalayas, We Work Remotely, Working Nomads, Arbeitnow, The Muse and Hacker News 'Who is hiring' (via Algolia). Each listing links back to its source. Contains public sector information licensed under the Open Government Licence v3.0 (Teaching Vacancies, DfE; Register of licensed sponsors, Home Office). NHS Jobs listings © NHS Business Services Authority. NYC Open Data; Open Government Licence – City of Calgary; Open Government Licence – Edmonton. Place data © GeoNames (geonames.org), CC BY 4.0. Names and trademarks belong to their owners."

Privacy reply: "While we chat (30 minutes) I keep your search, the last few messages and the first 600 characters of any CV you paste. For up to 30 days after your last visit I keep your preferences (role, place, level, skills, a few skill words from your CV), your last search, the jobs I've shown you and any 'Not for me' reasons. It all stays in memory only: nothing goes to disk, and a restart wipes it. I never sell or share it. Job sites only get the role and place words of a search, never your CV. Usage counting uses an anonymous scrambled ID, not your messages. ASI:One delivers our chat under its own privacy policy. Type 'forget me' to delete everything now."

Disclaimer: "Jobs come from public listings and can change or close. Check the employer's page before you apply."
