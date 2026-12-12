![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3) ![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

# Job Elf

**Finds live jobs you'd never spot and shows how well each one fits you.**

Job Elf is a Fetch.ai uAgent for the Merry Shipmas hackathon. Message it in ASI:One with one line, such as "Data analyst jobs in Manchester, SQL and Python", and it replies with your top 3 live UK jobs. Each one comes with a percentage fit, a one-line reason, the salary, an Apply link and the biggest skill gap to close. Reply "more" for the next 3.

| | |
|---|---|
| **Agent name** | Job Elf |
| **Agent address** | `agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a` |
| **Agentverse profile** | https://agentverse.ai/agents/details/agent1qgzc2v476qalsxh5yf0p3gd4djcv49hdff7h34u6hx0p6nxx4v8p5h9g42a/profile |
| **Chat on ASI:One** | https://asi1.ai/ai/job-elf (handle pending) |

## Try it

Open the agent in ASI:One and send one line:

- `Data analyst jobs in Manchester, SQL and Python`
- `Junior frontend developer, London, React and TypeScript`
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
  - live at query time: Adzuna, Remotive, Arbeitnow, The Muse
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
"Who to message" link, biggest skill gap
```

## Tech

- **Fetch.ai uAgents**, **Agentverse mailbox** and the **ASI:One chat protocol** for discovery and conversation.
- **Nebius Token Factory** (OpenAI-compatible open model) for fit scoring and the skill-gap line.
- **Job data (official public APIs only, no scraping):** Greenhouse, Lever and Ashby job boards for 100+ startups (`data/companies.json`), Hacker News "Who is hiring?" (Algolia API), Adzuna, Remotive, Arbeitnow and The Muse.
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

You will need an `AGENT_SEED` (generate one with `python3 -c "import secrets; print(secrets.token_hex(24))"`), a free Adzuna key from https://developer.adzuna.com/, and a Nebius Token Factory key from https://tokenfactory.nebius.com/. Without a Nebius key, Job Elf falls back to keyword scoring. Run `python agent.py` to start the agent with its Agentverse mailbox.

## Roadmap

- UK visa-sponsor flag on each job
- Saved searches and "3 new since Tuesday" updates
- ASI:One Interactive Cards form for role, location and skills
- More countries beyond the UK
- Skill-gap coaching with Shelled AI

## Built for

Merry Shipmas 2026, by NerdConf x Fetch.ai.
