![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3) ![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

# Job Elf 🧝

**Live jobs for any role and any city, the recruiters who hire for it, and free career events this week, in one chat.**

Job Elf is a Fetch.ai uAgent built for the Merry Shipmas hackathon. Tell it the job you want and where, and it searches live roles on employers' own job boards, ranks them by fit and freshness, and explains each match in one line. When nothing is close by, it says so honestly and offers the nearest options. It never pads the page with jobs from somewhere you didn't ask for.

| | |
|---|---|
| **Agent name** | Job Elf |
| **Agent address** | `agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a` |
| **Agentverse profile** | https://agentverse.ai/agents/details/agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a/profile |
| **Version** | v3.6 (22 Dec 2026) · online 24/7 |

## 🎄 Built at Merry Shipmas 2026

Job Elf was built at **[Merry Shipmas 2026](https://app.merryshipmas.com)**, a week-long Christmas AI hackathon by **[NERDCONF](https://github.com/nerdconf)** in partnership with **[Fetch.ai](https://fetch.ai)**. Builders shipped for seven days, from the in-person kick-off on **Saturday 12 December 2026** to the final deadline on **Saturday 19 December, 23:59 PT**. In-person kick-offs ran in London, San Francisco, New York and Bangalore; Job Elf was built in **London** 🇬🇧.

| | |
|---|---|
| **Main challenge** | 🟢 **Fetch.ai: Get your agent hired**: build an agent people actually use, discoverable on Agentverse and ASI:One |
| **Built with** | [Fetch.ai uAgents](https://github.com/fetchai/uAgents) · [Agentverse](https://agentverse.ai) (mailbox + profile) · [ASI:One](https://asi1.ai) (Chat Protocol + Interactive Cards) |
| **Started from** | The official [NERDCONF `shipmas-starter`](https://github.com/nerdconf/shipmas-starter) `fetch-agent` template (15s reply SLA, telemetry) and its AI system files (`AGENTS.md`, `PLAN.md`, `SHIP-LOG.md`) |
| **Other event tracks** | Linq (One Text Away), Nebius Token Factory and Shelled AI power-ups |
| **Rules and hackpack** | [Fetch.ai × NERDCONF hackpack](https://www.fetch.ai/events/hackathons/merry-shipmas-2026-a-christmas-hackathon-by-nerdconf-x-fetch-ai/hackpack) · [Merry Shipmas app](https://app.merryshipmas.com) · [event chat](https://merryshipmas.com/chat) |
| **Event listing** | [Merry Shipmas on vibecoding.app](https://vibecoding.app/ai-events/nerdconf-merry-shipmas-2026-12) |

Job Elf is registered on **Agentverse** (mailbox), publishes the **AgentChatProtocol** manifest, and is usable in **ASI:One**. Every message is acknowledged straight away, and every search does real work: a live search across hundreds of public job feeds, answered in about a second (95% of replies within 1.3 s in testing).

### Why I built it

Before landing my current role, I submitted 85 job applications. Job hunting goes far beyond cold applications: networking, reaching out to recruiters, finding career events and browsing job boards and company websites. At Merry Shipmas I asked myself what I genuinely wished I'd had during my own search. Job Elf brings all of it into one conversation, free for anyone to use.

## Try it

Open the Agentverse profile above, start a chat, and send `hi`. Tap through the questions, or ask in one line:

- `Nurse jobs in Birmingham`
- `Junior graphic designer jobs in London`
- `Data analyst jobs in Manchester, SQL and Python`
- `Software engineer jobs in Austin`
- `Recruiters for marketing manager in Leeds`
- `Career events in London this week`
- `more` · `visa sponsors` · `events` · `recruiters` · `delete my data`

## What it does

**🔎 Live jobs, anywhere**
- Searches about 46,000 live jobs from 300+ public feeds, refreshed in the background: company job boards on Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Personio, NHS Jobs, Hacker News "Who is hiring?", Remotive, Arbeitnow, Himalayas and more.
- Ranks by fit (role, level, skills, place) and freshness. Jobs posted in the last 30 days lead; ads older than 120 days never reach the top list. Each job shows "Posted 3 days ago" and a closing date when the ad gives one.
- Understands places worldwide using GeoNames: it knows that Richmond in London and Richmond, Virginia are different places, and asks when a name is ambiguous.
- If there's nothing in your city, it tells you, then widens step by step (nearby, then country) and labels every widened result.
- 🛂 UK jobs at companies on the Home Office sponsor register get a visa sponsor badge.

**🤝 Recruiters who hire for your role, in your city**
- 8,400+ recruitment desks across about 130 agencies in the UK, US, Ireland, Canada, Australia and Germany.
- Each one is matched to your field and city: the right desk (for example "Marketing desk, Leeds office"), the office page, phone and business inbox, and the consultant's name where the agency's own website lists them, linked to their profile on that site.
- Every link is checked before release. No LinkedIn or search-page links, and no personal emails.

**📅 Free career events in the next 7 days**
- Pulled from 182 public calendars: university careers services, public job centres and libraries, Get Into Teaching, and community calendars that publish official iCal feeds.
- Online events are labelled 🌐 and only shown at sensible local times.

**✉️ Who to contact at each employer**
- A link to the employer's careers page (and the named contact when the advert gives one), plus a short note you can copy and edit.

## How it works

```
ASI:One / Agentverse chat
   |  your message
   v
uAgent chat protocol  -->  instant acknowledgement
   |
   v
Understand the request: role, level, skills, place (GeoNames)
   |
   v
Search the live job index (300+ public feeds, refreshed in the background)
   |
   v
Fit + freshness scoring  -->  honest widening if the city is empty
   |
   v
Reply as an Interactive Card: top jobs, recruiters, events, buttons
```

## Quality and testing

Job Elf was tested much more heavily than a typical hackathon build:

| Test | Result (v3.6) |
|---|---|
| 1,000-conversation test (every check on every turn must pass) | **98.8%** (up from 53% at the start of the week) |
| Jobs in the right place / right role / right level | 99.8% / 100% / 100% of 1,109 jobs checked |
| Regression suite (701 past conversations) | 699 / 701 |
| Pasted CVs (180 made-up CVs, read and then used in a chat) | 179 / 180 |
| Unit tests | 1,634 passing |
| Recruiter links that work | 100% (1,837 checked) |
| Crashes | 0 |

How the tests are built:
- 5,000 test conversations covering roles, levels, typos, follow-ups and places around the world.
- An answer key of 11,685 hand-labelled place names.
- Blind relevance reviews by two independent AI judges plus an adjudicator, used to tune the automatic checks.

## Privacy

- Free, public, no-sign-up sources only. No scraping of job adverts and no LinkedIn.
- Job Elf does not store CVs or anything users type. It records timings only.
- Usage is counted anonymously with a keyed hash of the sender ID.
- Recruiter contacts are business addresses published by the agencies themselves.
- Say `delete my data` at any time.

## Tech

- **Fetch.ai uAgents**, **Agentverse mailbox**, **ASI:One chat protocol** and **Interactive Cards**.
- Python 3.12. Fit scoring, place matching and ranking run locally in milliseconds.
- GeoNames place data; UK Home Office register of licensed sponsors (Open Government Licence v3.0).
- Hosted on a small Google Cloud server with automatic restarts.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in your own values
python agent.py --local-test "Data analyst jobs in Manchester, SQL and Python"
python -m unittest discover -s tests
```

You will need your own `AGENT_SEED` (generate one with `python3 -c "import secrets; print(secrets.token_hex(24))"`). Run `python agent.py` to start the agent with its Agentverse mailbox.

## Roadmap

- More recruiters outside the UK and US, and in smaller towns
- Saved searches with "3 new jobs since Tuesday" updates
- Skill-gap coaching for each role

## Built for

Merry Shipmas 2026, by NERDCONF × Fetch.ai, built with Agentverse and ASI:One. Thanks to the NERDCONF and Fetch.ai teams and fellow builders, and to every employer, job board and public body that publishes open data.
