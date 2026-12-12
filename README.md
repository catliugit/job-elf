![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3) ![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

# Job Elf

**Finds live jobs you'd never spot and shows how well each one fits you.**

Job Elf is a Fetch.ai uAgent for the Merry Shipmas hackathon. Message it in ASI:One with one line, such as "Data analyst jobs in Manchester, SQL and Python", and it replies with your top 3 live jobs, in the UK or worldwide. Each one comes with a percentage fit, a one-line reason, the salary, an Apply link and the biggest skill gap to close. Reply "more" for the next 3.

| | |
|---|---|
| **Agent name** | Job Elf |
| **Agent address** | `agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a` |
| **Agentverse profile** | https://agentverse.ai/agents/details/agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a/profile |
| **Chat on ASI:One** | https://asi1.ai/ai/job-elf (handle pending) |

## 🎄 Merry Shipmas 2026 hackathon

Built for **[Merry Shipmas 2026](https://www.fetch.ai/events/hackathons/merry-shipmas-2026-a-christmas-hackathon-by-nerdconf-x-fetch-ai/hackpack)**, a Christmas hackathon by **NerdConf x Fetch.ai** (London, 12–19 Dec 2026).

| Track | How Job Elf uses it |
|---|---|
| 🟢 **Fetch.ai: Get your agent hired** (main challenge) | A uAgent registered on **Agentverse** (mailbox), discoverable and usable in **ASI:One** via the Chat Protocol. It sends an instant acknowledgement, then does a real task: a live multi-source job search, replying in under 15 seconds. |
| 🟣 **Nebius: run it on open models** (power-up) | Fit scoring and the skill-gap line use an open model on **Nebius Token Factory** (`Qwen3-30B-A3B-Instruct`), with keyword scoring as a backup so the agent never hangs. |
| 🐚 **Shelled AI** (power-up) | Planned for build week: the Job Elf landing page and skill-gap coaching. |

**Why it qualifies:** it isn't a Q&A wrapper. Every search calls live job APIs, and the agent publishes the AgentChatProtocol manifest, acknowledges every message, and enforces a hard 15s reply deadline. Usage is counted with anonymised, HMAC-hashed sender IDs for Merry Shipmas telemetry.

## Try it

Open the agent in ASI:One and send one line:

- `Data analyst jobs in Manchester, SQL and Python`
- `Junior graphic designer jobs in London, Figma`
- `Software engineer jobs in Berlin, Python`
- `Remote marketing coordinator, social media and analytics`
- `more` (shows the next 3 matches)

## The problem

Job boards return hundreds of listings and leave you to work out which ones suit you. Job Elf does that triage in one message. It searches live listings, ranks them against what you said you can do, and tells you plainly where each role is a stretch.

## How it works

```
ASI:One
   |  one-line request
   v
uAgent chat protocol  --> instant acknowledgement
   |
   v
Live job search across 100+ sources, all official public APIs:
  - background index (refreshed every 30 min): 100+ startups via
    Greenhouse, Lever and Ashby + Hacker News "Who is hiring?"
  - live at query time: Remotive, Arbeitnow, The Muse
  (de-duplicated; UK-wide retry if the city is empty)
   |
   v
Keyword pre-rank
   |
   v
Nebius open model re-ranks the top 8 (~11s deadline,
keyword scoring is the backup if the model is slow)
   |
   v
Top 3 jobs: % fit, why, salary, Apply link, source,
"Who to message" link, biggest skill gap, 🛂 UK visa sponsor flag
```

## Tech

- **Fetch.ai uAgents**, **Agentverse mailbox** and the **ASI:One chat protocol** for discovery and conversation.
- **Nebius Token Factory** (OpenAI-compatible open model) for fit scoring and the skill-gap line.
- **Job data (official public APIs only, no scraping):** Greenhouse, Lever and Ashby job boards for 100+ startups (`data/companies.json`), Hacker News "Who is hiring?" (Algolia API), Remotive, Himalayas, Jobicy, Remote OK, Arbeitnow, The Muse and the GOV.UK visa sponsor register. No paid data.
- **🛂 UK visa sponsor flag:** UK jobs at companies on the Home Office [Register of licensed sponsors: workers](https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers) (Skilled Worker / Global Business Mobility routes) get a "Visa sponsor" or "Possible visa sponsor" badge. Say **visa sponsors** (or tap *Visa sponsors only*, or add "that sponsor visas" to a search) to see only those. The register is downloaded daily in the background and cached locally; the badge means the company holds a licence, not that the specific role sponsors. Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
- **"Who to message"** is a plain LinkedIn search link the user opens themselves. Job Elf never calls or scrapes LinkedIn.

## Privacy

Job Elf does not log CVs or anything users type. It records timings only. Telemetry counts senders anonymously, using a keyed hash of the sender ID rather than the ID itself.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in the keys below
python agent.py --local-test "Data analyst jobs in Manchester, SQL and Python"
python -m unittest discover -s tests
```

You will need an `AGENT_SEED` (generate one with `python3 -c "import secrets; print(secrets.token_hex(24))"`), and a Nebius Token Factory key from https://tokenfactory.nebius.com/. Without a Nebius key, Job Elf falls back to keyword scoring. Run `python agent.py` to start the agent with its Agentverse mailbox.

## Roadmap

- UK visa-sponsor flag on each job
- Saved searches and "3 new since Tuesday" updates
- ASI:One Interactive Cards form for role, location and skills
- Skill-gap coaching with Shelled AI

## Built for

Merry Shipmas 2026, by NerdConf x Fetch.ai. Thanks to the Fetch.ai, Nebius and Shelled AI teams, and to every job board that offers an open API.
