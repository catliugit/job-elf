# Next 30 Days (`NEXT-30-DAYS.md`)

Fill this in right after you submit (Day-7 Graduation). Use `SHIP-LOG.md`, public peer feedback, and outside-user counts (never include private `sponsor_feedback` or raw PII). Most hackathon projects die on Monday morning. This file turns your 7-day sprint into a repeatable 30-day shipping loop.

## What We Learned This Week

- **Real users reached:** [Count from outside-user telemetry]
- **Strongest signal:** [What users actually loved, repeated, or paid for]
- **Biggest drop-off:** [Where first-time visitors hesitated or bounced]
- **First Dollar status:** [Not tried yet | Checkout live | First paying user landed]

## One Metric That Matters (Next 30 Days)

- **Metric:** [e.g., Weekly active returning users | Paid conversions | Completed workflows per week]
- **Current baseline:** [Number on Day 7]
- **30-day target:** [Honest, concrete number]

## Weekly Rhythm (Weeks 1 to 4)

- **Week 1 (Fix the top drop-off):** Remove the single biggest friction point seen during peer testing and talk to 5 target users directly.
- **Week 2 (Distribution channel):** Pick 1 repeatable channel (community, direct outreach, iMessage/ASI:One share loop, or short demo clip) and run 3 real tests.
- **Week 3 (Retention or First Dollar):** Ship the 1 feature that brings users back on Day 7 or unlocks paid checkout.
- **Week 4 (Review and double down):** Audit `SHIP-LOG.md` against your metric. Keep what moved the number, cut everything else.

## Keep Running Your AI Machine

Use `.agents/skills/weekly-growth-loop/SKILL.md` or paste this into any coding agent (Claude Code, Cursor, Codex, Antigravity, GitHub Copilot) every Monday:

> Read `AGENTS.md`, `PLAN.md`, `SHIP-LOG.md`, and `NEXT-30-DAYS.md`. Propose the single highest-leverage improvement for this week's target metric, ask me before editing files, implement it cleanly with tests, and update `SHIP-LOG.md` once deployed.

## Post-Event Cleanup & Optional Live Multi-Agent Handoffs

1. Once Merry Shipmas Wrapped opens on Dec 25, you can remove `merry-shipmas` from your local MCP config cleanly. Your codebase and Markdown AI Machine (`AGENTS.md`, `PLAN.md`, `SHIP-LOG.md`, `NEXT-30-DAYS.md`, `.agents/skills/`) stay 100% yours and work forever on any local agent with zero lock-in.
2. If you want shared teammate handoffs and continuous multi-agent workflows after Merry Shipmas closes, you can optionally plug this exact repo into Coreo (`coreo.run`).
