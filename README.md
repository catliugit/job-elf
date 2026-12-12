# Portable AI Machine (`ai-system/`)

A lightweight, open-standard filebase for any coding agent (Claude Code, Cursor, Codex, Antigravity, GitHub Copilot). Zero lock-in: everything lives as plain Markdown in your repo and stays yours after Merry Shipmas ends.

> **Building in v0, Bolt, Replit, or no-code without Git?** Skip `git clone` and local files. Open `app.merryshipmas.com/ms/build`, click **Connect your app** to grab your 1-line `/u.js` tag or AI prompt, and keep a 5-line note with your Live URL, target user, and daily change.

See [app.merryshipmas.com](https://app.merryshipmas.com) for live rules and dates. Need help? Ask in `#help` at [merryshipmas.com/chat](https://merryshipmas.com/chat).

## What is inside

- [`AGENTS.md`](./AGENTS.md): Open-standard working rules for your coding agent (AAIF `AGENTS.md` convention), including anti-injection and private `sponsor_feedback` guardrails.
- [`PLAN.md`](./PLAN.md): Your single-page living spec: who this is for, team (1 to 2 builders), working public URL, current rung, and next 1 milestone.
- [`SHIP-LOG.md`](./SHIP-LOG.md): Public versioned history (`v1`, `v2`, `v3`) of real user feedback, what changed, and how you verified it.
- [`NEXT-30-DAYS.md`](./NEXT-30-DAYS.md): Day-7 Graduation template so you keep shipping after submissions close (`Sat 19 Dec 23:59 PT` / `Sun 20 Dec 07:59 UTC`).
- [`.agents/skills/ship-and-measure/SKILL.md`](./.agents/skills/ship-and-measure/SKILL.md): Portable Agent Skill for shipping small testable slices and wiring privacy-safe telemetry.
- [`.agents/skills/weekly-growth-loop/SKILL.md`](./.agents/skills/weekly-growth-loop/SKILL.md): Portable Agent Skill for your Monday 5-minute post-hackathon growth loop.
- [`mcp.example.json`](./mcp.example.json): Remote OAuth config for the Merry Shipmas Builder MCP.

## 1-minute setup

Copy the open-standard kit into your project root (adjust `STARTER` if you cloned `shipmas-starter` into a sibling folder):

```bash
STARTER=../shipmas-starter
cp "$STARTER/ai-system/AGENTS.md" "$STARTER/ai-system/PLAN.md" "$STARTER/ai-system/SHIP-LOG.md" "$STARTER/ai-system/NEXT-30-DAYS.md" ./
mkdir -p .agents/skills/ship-and-measure .agents/skills/weekly-growth-loop
cp "$STARTER/ai-system/.agents/skills/ship-and-measure/SKILL.md" .agents/skills/ship-and-measure/
cp "$STARTER/ai-system/.agents/skills/weekly-growth-loop/SKILL.md" .agents/skills/weekly-growth-loop/
```

Using **Claude Code**? Add a 1-line `CLAUDE.md` so every new session loads `AGENTS.md` automatically:

```bash
echo "Read @AGENTS.md before making changes." > CLAUDE.md
```

## Connect the Merry Shipmas Builder MCP (OAuth, zero static tokens)

Sign in to `app.merryshipmas.com` first, then open `/ms/build` -> **Connect your agent** (or use the exact command for your client):

- **Claude Code:** `claude mcp add --transport http --scope user merry-shipmas https://app.merryshipmas.com/api/mcp` then run `/mcp` inside Claude Code to finish OAuth sign-in.
- **Cursor:** Add [`mcp.example.json`](./mcp.example.json) to `~/.cursor/mcp.json` (or `.cursor/mcp.json`), then click **Connect** in Cursor Settings -> MCP.
- **Codex CLI:** `codex mcp add merry-shipmas --url https://app.merryshipmas.com/api/mcp && codex mcp login merry-shipmas`.
- **Antigravity / other MCP clients:** Add `https://app.merryshipmas.com/api/mcp` as a remote Streamable HTTP MCP server and complete OAuth sign-in.

### 1-paste kickoff prompt for your coding agent

> Run `ms_next_step` from `merry-shipmas` MCP, then read or set up concise `AGENTS.md`, `PLAN.md`, and `SHIP-LOG.md`. Ask before saving anything back.

## Working with a teammate (1 to 2 builders)

Teams have 1 to 2 builders (max 3 projects per builder). Pair up with your team join code on `/ms/build`, coordinate live in `/ms/table` (your team chat opens automatically once paired), and use Builder MCP teammate tools (`ms_message_teammate`, `ms_team_thread`, `ms_notifications`) once enabled during build week.

## Outside-user telemetry snippets (`/ms/build` -> Connect your app)

Save your deployed production URL on `/ms/build`, then click **Connect your app** for prefilled snippets and a live **Waiting for first ping... -> Connected · live** indicator.

### Web app or companion page (1 line in `<head>`, zero secret keys)

```html
<script defer src="https://app.merryshipmas.com/u.js" data-project="your-project-slug"></script>
```

Next.js App Router (`app/layout.tsx`):

```tsx
import Script from "next/script";
<Script src="https://app.merryshipmas.com/u.js" data-project="your-project-slug" strategy="afterInteractive" />
```

> **Origin check note:** `/u.js` verifies that the request `Origin` matches the production `public_url` saved on `/ms/build`. `localhost` and preview URLs return HTTP 403 by design, and your own signed-in browser counts as the builder (not an outside user). Verify by opening your deployed URL in an incognito window. Never put `MS_INGEST_KEY` in browser HTML.

### Linq iMessage agent (Node.js 20+, server-side HMAC)

```js
import { createHmac } from "node:crypto";
const digest = createHmac("sha256", process.env.MS_INGEST_KEY)
  .update(`${process.env.MS_PROJECT_ID}:linq:${sender}`).digest("hex");
await fetch("https://app.merryshipmas.com/api/v1/public/users", {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-MS-Ingest-Key": process.env.MS_INGEST_KEY },
  body: JSON.stringify({ project_id: process.env.MS_PROJECT_ID, channel: "linq", hashed_person_id: `u_${digest.slice(0, 24)}` }),
  redirect: "error",
});
```

### Fetch.ai ASI:One agent (Python 3, server-side HMAC)

```python
import hmac, json, os, urllib.request
key, pid = os.environ["MS_INGEST_KEY"], os.environ["MS_PROJECT_ID"]
h = "u_" + hmac.digest(key.encode(), f"{pid}:fetch:{sender}".encode(), "sha256").hex()[:24]
req = urllib.request.Request("https://app.merryshipmas.com/api/v1/public/users", method="POST",
  data=json.dumps({"project_id": pid, "channel": "fetch", "hashed_person_id": h}).encode(),
  headers={"Content-Type": "application/json"})
req.add_unredirected_header("X-MS-Ingest-Key", key)
urllib.request.urlopen(req, timeout=3)
```

Raw phone numbers and agent addresses stay on your server and are never sent to Merry Shipmas.

## Open Public Leaderboard JSON API (Build on top of Merry Shipmas)

Track live outside users and First Dollar badges on `app.merryshipmas.com/ms/leaderboard`, or build your own widgets, alerts, and bots on top of the open public JSON endpoint (CORS `*`, 15-second edge cache, zero auth, zero PII, live from Thu 10 Dec):

```text
GET https://app.merryshipmas.com/api/v1/public/leaderboard
```

Returns `{ as_of, event, projects: [{ slug, name, one_liner, public_url, challenge, city, community, real_users, returning_users, messages_count, first_dollar, versions_count, updated_at }], community_cup }`.

## After Merry Shipmas ends

Your repo, `AGENTS.md`, `PLAN.md`, `SHIP-LOG.md`, `NEXT-30-DAYS.md`, and `.agents/skills/` stay 100% yours and keep working with any local coding agent. If you want live multi-agent or teammate handoffs after submissions close (`Sat 19 Dec 23:59 PT` / `Sun 20 Dec 07:59 UTC`), you can optionally plug this same repo into Coreo (`coreo.run`).
