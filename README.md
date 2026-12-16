# GTM OS

Our self-hosted GTM and marketing environment: build lists, enrich companies
and people, track signals, and push results to a CRM, all driven from Claude
Code. GTM OS is a fork of [OpenGTM](https://github.com/debpalash/OpenGTM) 4.2.0
(AGPL-3.0, see `NOTICE`).

| Path | What |
|---|---|
| `apps/backend-go/` | Go backend: API, worker, scheduler, MCP server, migrations |
| `apps/web/` | Web UI (React, Vite, Bun) |
| `apps/docs/` | Documentation site |
| `apps/browser-service/` | Internal browser automation (Python) |
| `gtm/` | Our GTM rules (`RULES.md`) and optional targeting defaults (`ICP.md`) |
| `.claude/` | Claude Code skills and approval settings |
| `.mcp.json` | Connects Claude Code to the GTM OS MCP server |
| `qa/smoke.sh` | chrome-agent smoke test |
| `docs/` | Architecture, runbooks, ADRs |

## Roadmap

Plan, step status and the map of how GTM OS works:
[GTM OS roadmap](https://claude.ai/artifact/9khc8fB33ibYkkgKyMfA8g) (private
Claude artifact; ask for access). Every step ends with a chrome-agent check
(`qa/smoke.sh`).

Workstreams: F foundation, A Claude Code layer, B Odoo CRM, C output
channels, D ops and docs, E UI.

## Run it locally

Needs Docker with Compose v2.20 or later.

```bash
scripts/install.sh --no-start   # creates .env (gitignored) with random keys
docker compose up -d --build
docker compose ps
```

Open `http://localhost:3000` (or the `PORT` in `.env`), go to `/setup`, and
enter the one-time token from `docker compose logs api-go | grep -i 'setup token'`.

```bash
docker compose --profile demo up seed-go   # demo workbook (after /setup)
docker compose --profile mcp up -d         # MCP server for agents
docker compose down                        # stop; data stays in Docker volumes
```

The Compose project is named `opengtm`, so an existing OpenGTM install's
database volumes are reused.

Building from source without Docker: see `AGENTS.md` (`make build`, `make test`).

## Claude Code

1. In the web UI, mint an MCP token (read: `leads:read records:read`; add
   `workbooks:write` to let Claude Code fill workbook cells).
2. `export OPENGTM_MCP_TOKEN=ycp_...` and start Claude Code in this folder.
   To let it write (e.g. `gtm-fill-column`), also `export MCP_WRITE_ENABLED=1`.
   Writes are capped per workspace per day: 200 writes and 50 enrichments by
   default (`MCP_MAX_WRITES_PER_DAY`, `MCP_MAX_ENRICH_PER_DAY` in `.env`).
3. Claude Code starts the MCP server through Docker (`.mcp.json`). Sending,
   enrolling, automations and deletes always ask before running.

Skills in `.claude/skills/`: `gtm-list-build`, `gtm-account-brief`,
`gtm-enrich`, `gtm-draft-outreach`, `gtm-weekly-report`, `gtm-fill-column`. They are generic:
targeting comes from your request, with optional defaults in `gtm/ICP.md`.

## Testing

```bash
qa/smoke.sh http://localhost:3000/login F1
```

Fails on uncaught exceptions, `console.error`, failed requests and HTTP
4xx/5xx; saves a screenshot and the event log under `qa/out/` (gitignored).
Needs [chrome-agent](https://github.com/captivus/chrome-agent).

## Upstream fixes

OpenGTM is kept as a remote for picking fixes by hand; nothing syncs
automatically.

```bash
git remote add upstream https://github.com/debpalash/OpenGTM.git
git fetch upstream
git cherry-pick <commit>   # same paths as upstream since the flatten
```

## Rules

Anything that contacts people (email, LinkedIn, sequencers) is a GTM action
governed by `gtm/RULES.md`: agents draft, a human approves and sends. Never
commit `.env` files or tokens.
