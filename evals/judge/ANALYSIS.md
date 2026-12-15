# Why the judges and the deterministic checker disagree (rc2)

Source: every item whose final verdict is "no" in `evals/judge/REPORT.json` (A and B agree, or C decided).
312 field verdicts on 299 distinct items (136 location, 176 role; level has 4 and is left out). Each was read next to its
rc2 reply, including the widening note. Where rc2's saved text was cut at 260 characters or the note was missing, the
scenario was replayed in-process for the full reply (a few replays drift, so rc2's own text decided those).

Classes: W honest widening the judges could not see, L real location bug, R real role bug (includes recruiter-desk
mismatches), C recruiter-card bug, E events, J judge error or arguable verdict, with evidence.

## Counts

| class | location | role | total |
|---|---|---|---|
| W honest widening | 104 | 0 | 104 |
| L real location bug | 27 | 0 | 27 |
| R real role bug | 3 | 151 | 154 |
| C recruiter-card bug | 0 | 0 | 0 (see note below) |
| E events | 0 | 2 | 2 |
| J judge error / arguable | 2 | 23 | 25 |
| total | 136 | 176 | 312 |

The location "R" rows are 3 location verdicts on job listings that came back for an "any recruiters?" ask (the role bug R1 below).

**C is 0, and that is partly my fault.** All 11 "careers page shown as recruiter" verdicts (9 role, 2 location) came from the
batch builder: it read the markdown links in the reply text and picked up the separate "At the employers on your list"
section (employer careers pages) as if it were the recruiter list. In the card, those are per-employer "Careers page"
buttons under each employer, not rows in the recruiters group (`cards.py` `people_card`, `role_recruiters_element`). I filed
them as J (extraction artefact) and fixed the runner (`md_links` now stops at "At the employers on your list") in both
repos. One thing is still real: ae0264 says "I have no verified legal agencies ... none shown", so for that ask the only
"who to contact" content is employer pages; that is honest, not a bug.

Of the 312, the deterministic checker passed 311 on the same turn (it flagged 1 W and 1 R). That is the gap: the checker
does not see these.

## Adjusted rates (decided = yes / (yes + no), W and J counted as fine)

| | location now | location adjusted | role now | role adjusted |
|---|---|---|---|---|
| jobs | 89.9% | 98.9% (104 W) | 87.4% | 87.9% (6 J) |
| recruiters | 82.9% | 84.7% (2 J) | 76.0% | 90.1% (17 J) |
| all | 89.2% | 97.6% | 86.2% | 88.0% |

So location is mostly the blind-judge effect (W): the real location problem is about 13 job verdicts and 17 recruiter
verdicts. Role is not: 139 of 145 job role verdicts are real mismatches, and the checker's role check lets them through.

## W: honest widening (104 location verdicts)

The reply said "No live X jobs in P right now, so here's all of the UK/US/Canada", "closest match ... in the UK", or labelled
the job "~N miles away", and the judges (blind to the note) said the job was not in the place. Top places: London, Ontario -> Toronto/Calgary/Vancouver (17), Perth, Scotland -> English towns (12), Birmingham,
Alabama -> SF/NYC (10), Georgia, USA (7), Portland, Oregon (7), Lancaster (6), Montreal (5), Worcester (5).
Two follow-ups ("more" after a widened first reply) carry the scope only in the
title ("Next 3 ... jobs in the US"), no note; counted W.
A product point worth knowing: for tiny-market searches the widened list leads with the country's biggest cities, which the
note covers honestly but a user will read as "far from me". Not a bug.

## L: real location bugs (27 verdicts, 6 clusters)

| cluster | items | examples | likely file / function |
|---|---|---|---|
| London, Ontario recruiters show London UK agency offices | 17 (4 replies) | ae1666:1 painter and decorator -> "Blue Arrow, Construction & Engineering desk, London office"; ae4909:1 mental health nurse -> "Pulse, Nursing desk, London office" (8 rows, even "NHS Professionals ... covers London, Ontario"); ae4841:1 recruitment consultant -> "Randstad UK, HR desk, London office" | `recruiters.py` `_country_key` returns "uk" when the country is unknown, so `recruiters_for` matches `_fold(e["city"]) == want` on the name "london" alone |
| Wales and Northern Ireland searches show England jobs with no widening note (title says "in the UK") | 5 (2 replies) | ae2814:1 electrician, Wales -> Romsey, Aldeburgh, Sheffield; ae3017:1 researcher, Northern Ireland -> Bristol, Southampton | `agent.py` search fallback that widens a UK nation to the whole UK without the "No live ... so here's all of ..." note |
| Remote US/UK shows a German-language "Homeoffice (Remote)" job | 4 (2 replies) | ae2013:0 and ae2521:0 cloud engineer -> "Kubernetes Administrator/Private Cloud Engineer (m/w/d)", virtual7 GmbH | `sources_remote.py` (arbeitnow listings flagged remote) and the remote-scope filter in `matcher.py` |
| Newport, Wales -> Newport, Isle of Wight (PO30 5QT) | 1 | ae2032:0 teacher job; the note even says "closest match: teacher jobs in Newport, Wales" | `geo.py` / `matcher.py` place match on the town name "Newport" (needs the postcode area or county) |
| Remote Europe search shows an on-site Coventry job | 1 | ae3805:0 "Home Care Support Worker", Styvechale, Cheylesmore & Earlsdon | remote-scope filter in `matcher.py` (location string without a remote marker) |

Not L, though reported earlier: Richmond -> Arlington, VA / Newark, NJ (ae0827) carries "No live it support jobs in
Richmond, Virginia right now, so here's all of the US", so it is W. Likewise Hadleigh/Southend-type cases are checker-side.

## R: real role bugs (154 verdicts, 11 clusters)

| cluster | items (replies) | examples | likely file / function |
|---|---|---|---|
| R1 "any recruiters?" / "recruiters" answered with Recruiter JOB listings | 34 (14) | ae2810:1 SEN teacher -> "FT Recruiter"; ae3369:3 maths teacher -> "Internal Recruiter"; ae4068:1 plumber -> "Technical Recruiter (12 month FTC)", Intercom; ae2936:1 -> "Recruiter, GTM", GitLab; the reply says "I read *recruiters* as *recruiter*" | `extras.py` `wants_recruiters` (misses the bare plural) and `agent.py` `_recruiter_job_search` / the typo fixer `_role_words_fixed` |
| Management trainee matched on the word "management" | 18 (9) | ae3691:0 -> "Medicines Management Administrator"; ae3411:0 -> "Inventory Management System Administrator"; ae4366:0 -> "Graduate Civil Engineer", "Graduate Maths Tutor" | `matcher.py` `_role_hit` / `_role_overlap` (token overlap on a generic word) |
| Recruiter desks for the wrong field | 12 (3) | ae2927:1 doctor -> six nursing desks; ae0131:2 pharmacist -> five retail desks; ae1207:3 social worker -> a "support workers" desk | `recruiters.py` `role_family` (doctor and pharmacist fall into the nearest family instead of none) |
| SEN teacher matched mainstream teachers | 11 (5) | ae3438:0/1/2 -> Music, Maths, History teacher; ae0928:2 -> class teacher | `matcher.py` role synonym for "SEN teacher" (collapses to "teacher") |
| Architect matched IT, chip and solutions architects | 9 (4) | ae1266:1 and ae1940:0 -> "Staff SoC Architect", Graphcore; ae2548:0 -> "Solutions Architect", MongoDB; ae2568:0 -> "Automotive MCU Chip Architect" | `matcher.py` `_role_hit` (no building-vs-software split for "architect") |
| Teacher roles matched online ESL tutoring gigs | 8 (6) | ae0258:0 primary teacher -> "Looking For Online ESL Teachers", Polly English; ae4647:0, ae3459:0 -> "Online English Teacher", Native Camp | `matcher.py` (teacher family) and `sources_remote.py` (ESL gigs); needs a tutoring exclusion |
| Care or health assistant matched Nurse Practitioner / PA | 6 (5) | ae1575:0 care assistant, ae0778:0 and ae3436:4 healthcare assistant -> One Medical "Nurse Practitioner or Physician Assistant" | `matcher.py` ("assistant" token hit via "Physician Assistant") |
| Retail or shop assistant matched remote Sales Associate roles | 6 (2) | ae2907:0 shop assistant, remote UK -> "Sales Associate - San Francisco/Los Angeles", Instacart; ae0131:0 retail assistant -> "Entry Level Sales Associate - Work From Home" | `matcher.py` synonym map (retail/shop = sales associate) with no on-site requirement |
| Researcher matched Research Nurse | 4 (3) | ae2031:0, ae3017:1, ae3079:0 | `matcher.py` `_role_hit` |
| Financial analyst matched "Financial Crime Data Analyst" (Capitex) | 4 (4) | ae0003:0, ae2080:0, ae2380:0 | `matcher.py` `_role_overlap` |
| Cloud engineer matched "Senior Atlassian Cloud Engineer" (Dropbox) | 4 (2) | ae2668:0, ae0744:0 | `matcher.py` `_role_hit` |

Smaller ones (items): digital marketing executive matched "Senior Digital Marketing Sales Executive", Firegang (3);
"Operations" manager matched People Operations / Product & Engineering Operations Manager (4); about 31 one-off
shared-word matches (Biomedical Support Worker for support worker, Plumbing Inspector for plumber, Waiting List
Co-ordinator for waiter, Laboratory Analyst for graduate analyst, Senior TA Operations Specialist (talent acquisition)
for teaching assistant, SoC and cooking-helper cases).

## E: events (2 verdicts, 5 judged items in total)

ae2948:3 (nursery practitioner -> "Mental Health Technology + Innovation Hubinar") and ae0862:2 (data scientist -> a
Kubernetes/CI-CD meetup). In this boot no event cards render, so events were barely sampled; run it against live feeds.

## J: judge errors or arguable (25 verdicts)

- 11 careers-page verdicts: my batch builder's artefact, described above.
- ae0293:1 product designer -> 7 UK-wide marketing desks: the closest field the recruiter data holds; arguable.
- ae2124:1 customer service advisor -> Robert Half administrative desk: arguable.
- ae0884:2 "Inventory Management System Administrator" (NHS) for systems administrator: the title says System Administrator.
- ae2111:0 "Communication Support Worker BSL" and ae1859:0 "Dental Receptionist and Decontamination Support Worker" for
  support worker: same role family by title.
- ae4467:2 "Medical Secretary & Medico-Legal Administrator" for legal secretary: plausible neighbour.
- ae1179:1 "Project Management": the judge's own reason is "title too vague", which should have been `unsure`.

Rows I classified as R but a reader could call borderline (so the true R count is somewhat lower): the Capitex financial
crime analyst, the Atlassian cloud engineer, Cook Helper for chef, the hospice staff nurse for mental health nurse.

## Judge-side caveats

- A and B disagreed on 5.8% of items, so the verdicts are fairly stable; the W-class is a design limit (judges blind to the note).
- Recruiter location is mostly `unsure` (49 of 160) because desks give a town but no distance; "decided" rates ignore those.
- This sample is rc2 replies with items: 523 job, 36 recruiter and 3 event replies, so recruiter and events rates rest on small numbers.
- The deterministic checker passed 311 of these 312 verdicts. Its location check accepts a widening note, and its role
  check uses family patterns that let shared-word matches through; the gap in R is therefore a checker blind spot too.
  Tightening the checker's role rule (for example flagging "management" or "architect" shared-word hits and recruiter
  job listings on a recruiters ask) would let the fix loop see R1 to R11 without judges. I have not changed it.
