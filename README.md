# Wasat GTM OS

Wasat's self-hosted go-to-market and marketing workspace. It holds the MSAs,
mosques and associations we partner with, enriches them from public pages,
watches the news and competitors, runs the Issue Radar agents, posts alerts and
a weekly report to Discord, and drafts outreach that a person reviews and sends.
It can be driven from the web app or from Claude Code.

| Path | What |
|---|---|
| `apps/backend-go/` | Go backend: API, worker, scheduler, MCP server, migrations |
| `apps/web/` | Web UI (React, Vite, Bun) |
| `apps/claude-runner/` | Claude Code runner for the in-app chat |
| `apps/docs/` | Documentation site |
| `apps/browser-service/` | Internal browser automation (Python) |
| `gtm/` | Wasat GTM rules (`RULES.md`), targeting defaults (`ICP.md`), team guide |
| `.claude/` | Claude Code skills and approval settings |
| `.mcp.json` | Connects Claude Code to the GTM OS MCP server |
| `qa/smoke.sh` | chrome-agent smoke test |
| `docs/` | Architecture, runbooks, ADRs |

## What's inside

- **Partner lists:** MSAs, mosques and professional associations in TX, NJ, CA,
  IL and MI as workbooks and company records, with fit scores and audiences by
  state and segment.
- **Free enrichment:** a waterfall of free providers fills general emails and
  "about" text from each organization's own pages, with verification.
- **Signals:** 23 news and competitor watches (Google News RSS) create signals
  with a reading card (topic, why it matters, next step). Scan checks every feed
  at once; clean-up rules skip non-English, excluded and duplicate news.
- **Discord:** new signals post to the team channel (company, topic, headline,
  small source link, time in each reader's time zone), plus a Monday report.
- **Agents tab:** runs Issue Radar (wasat-agents): competitor complaints,
  holdings screen, conferences, content questions, MSA and mosque finders, with
  a live run log and import into the workbooks.
- **Chat on Claude Code:** the in-app chat runs on the team's Claude
  subscription (Connect Claude, no API key), with model and effort pickers,
  usage and cost per turn, and read access to Records and workbooks. Sending,
  enrolling, deleting and automations are refused: a person does those.
- **New chat interface:** rebuilt on [Vercel AI Elements](https://ai-sdk.dev/elements):
  reasoning, tool calls, sources, plans and tasks inline; Claude's questions as
  a short form; a message queue while it works; follow-up suggestions; a
  context tree of what it can see.
- **Interface:** shadcn/ui components throughout (Base UI primitives, plus
  Radix ones for AI Elements), 16px radius, neutral accents, higher contrast in
  light and dark mode, shadcn charts in Analytics and chat answers.
- **One-click connections:** Connect Claude, and Connect with Google / HubSpot /
  Airtable / Salesforce (OAuth, tokens refreshed automatically, saved per
  workspace).
- **Outreach drafts:** sequences for MSA workshops and mosque talks, grounded
  in each organization's pages. Drafts only: a person reviews and sends.

## Run it locally

Needs Docker with Compose v2.20 or later.

```bash
scripts/install.sh --no-start   # creates .env (gitignored) with random keys
docker compose --profile mcp --profile claude up -d --build
docker compose ps
```

Open `http://localhost:3100` (the `PORT` in `.env`), go to `/setup`, and
enter the one-time token from `docker compose logs api-go | grep -i 'setup token'`.

```bash
docker compose down   # stop; data stays in the Docker volumes
```

Building from source without Docker: see `AGENTS.md` (`make build`, `make test`).

## Connections

All set up from **Settings** in the web app, per workspace:

- **Claude Code chat:** Settings → AI Providers → Claude Code → **Connect Claude**
  (an admin signs in with the Claude subscription once).
- **Google Sheets, HubSpot, Airtable, Salesforce:** Settings → Integrations →
  **Connect with …** once the provider's OAuth client is in `.env`
  (`GOOGLE_OAUTH_CLIENT_ID` / `_SECRET`, etc.; redirect URI
  `http://localhost:3100/api/integrations/oauth/callback`, base from `PUBLIC_BASE_URL`).
- **Discord:** Settings → Integrations → Discord → paste the channel webhook.
  New signals and the Monday report are posted there.
- **Issue Radar (wasat-agents):** set `WASAT_AGENTS_URL`; the Agents tab runs
  the agents and imports their finds.

## Claude Code in a terminal

1. In the web UI, mint an MCP token (read: `leads:read records:read`; add
   `workbooks:write` to let Claude Code fill workbook cells), or run
   `scripts/gtm-session.sh` for a short-lived token.
2. `export OPENGTM_MCP_TOKEN=ycp_...` and start Claude Code in this folder.
   To let it write (e.g. `gtm-fill-column`), also `export MCP_WRITE_ENABLED=1`.
   Writes are capped per workspace per day: 200 writes and 50 enrichments by
   default (`MCP_MAX_WRITES_PER_DAY`, `MCP_MAX_ENRICH_PER_DAY` in `.env`).
3. Claude Code starts the MCP server through Docker (`.mcp.json`). Sending,
   enrolling, automations and deletes always ask before running.

Skills in `.claude/skills/`: `gtm-list-build`, `gtm-account-brief`,
`gtm-enrich`, `gtm-draft-outreach`, `gtm-weekly-report`, `gtm-fill-column`,
`wasat-radar`. Targeting defaults come from `gtm/ICP.md`.

## Testing

```bash
qa/smoke.sh http://localhost:3100/login F1
```

Fails on uncaught exceptions, `console.error`, failed requests and HTTP
4xx/5xx; saves a screenshot and the event log under `qa/out/` (gitignored).
Needs [chrome-agent](https://github.com/captivus/chrome-agent).

## Rules

Anything that contacts people (email, LinkedIn, sequencers) is a GTM action
governed by `gtm/RULES.md`: agents draft, a human approves and sends. Wasat is
pre-launch and not SEC-registered: say what it is designed to do, never promise
returns or "guaranteed halal". Never commit `.env` files or tokens.

## License

AGPL-3.0. See `LICENSE` and `NOTICE`.
