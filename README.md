# GTM-os

Our GTM and marketing environment: [OpenGTM](https://github.com/debpalash/OpenGTM)
(an open-source, self-hosted Clay alternative) with our own layer on top, run
locally with Docker and driven from Claude Code.

| Path | What |
|---|---|
| `opengtm/` | OpenGTM, imported as a git subtree (AGPL-3.0, see `NOTICE`) |
| `docker-compose.yml` | Runs OpenGTM from `opengtm/`; the entry point for Docker |
| `.mcp.json` | Connects Claude Code to OpenGTM's MCP server |
| `.claude/settings.json` | Sending, enrolling, automations and deletes always ask for approval |
| `qa/smoke.sh` | chrome-agent smoke test: page loads, no JS errors, no failed requests |
| `.github/workflows/ci.yml` | Layer checks, Go vet/type check/tests, web lint/type check/build, browser service, secret scan |

## Run it locally

Needs Docker with Compose v2.20 or later.

```bash
# 1. OpenGTM secrets: creates opengtm/.env (gitignored) with random keys
opengtm/scripts/install.sh --no-start

# 2. Start everything from the repo root
docker compose up -d --build
docker compose ps
```

Open `http://localhost:3000` (or the `PORT` set in `opengtm/.env`), go to
`/setup`, and enter the one-time setup token from
`docker compose logs api-go | grep -i 'setup token'`.

Optional:

```bash
docker compose --profile demo up seed-go   # zero-key demo workbook (after /setup)
docker compose --profile mcp up -d         # MCP server for agents
docker compose down                        # stop; data stays in Docker volumes
```

The Compose project is named `opengtm`, so an existing OpenGTM install's
database volumes are reused.

## Claude Code

1. In OpenGTM, mint a read-only MCP token (caps `leads:read records:read`).
2. `export OPENGTM_MCP_TOKEN=ycp_...` and start Claude Code in this folder.
3. Claude Code starts the MCP server through Docker (`.mcp.json`) and gets the
   OpenGTM tools. Risky tools (`send_email`, `enroll_leads`,
   `create_automation`, `delete_*`) always ask before running.

## Testing

Every roadmap step ends with a chrome-agent check. Install
[chrome-agent](https://github.com/captivus/chrome-agent) (`uv tool install chrome-agent`)
and run:

```bash
qa/smoke.sh http://localhost:3000/login F1
```

It fails on uncaught exceptions, `console.error`, failed requests and HTTP
4xx/5xx, and saves a screenshot and the event log under `qa/out/` (gitignored).

## Updating OpenGTM

```bash
git subtree pull --prefix=opengtm https://github.com/debpalash/OpenGTM.git main --squash
```

## Rules

Anything that contacts people (email, LinkedIn, sequencers) is a GTM action
governed by `opengtm/gtm/RULES-OF-ENGAGEMENT.md`: draft, then a human approves.
Never commit `.env` files or tokens.
