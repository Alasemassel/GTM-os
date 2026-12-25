# Hyko GTM OS

The go-to-market workspace for [Hyko.ai](https://hyko.ai), the no-code AI agent builder. It runs Hyko's research
agents (competitor issues, LinkedIn leads, Starter Pack prospects, content ideas, events), builds and enriches lists,
watches the news and competitors, posts alerts and a weekly report to Discord, and drafts outreach that a person
reviews and sends. It runs from the web app or from Claude Code. GTM OS is a fork of
[OpenGTM](https://github.com/debpalash/OpenGTM) 4.2.0 (AGPL-3.0, see `NOTICE`).

Agents and the chat draft. A person sends.

## Get started

You need Docker with Compose v2.20 or later. From the repo root:

```bash
scripts/install.sh --no-start   # writes .env (gitignored) with random keys and passwords
docker compose --profile mcp --profile claude up -d --build
```

Open `http://localhost:3000`, go to `/setup`, and enter the one-time token from
`docker compose logs api-go | grep -i 'setup token'`. Then, in **Settings**:

- **AI mode:** Connect Claude (the team's Claude subscription), or add an OpenRouter key.
- **Integrations → Research agents:** the agents' search keys (Tavily, Firecrawl, Apify, Reddit, YouTube, Search
  Console). All optional.
- **Integrations → Agents:** their schedule, the LinkedIn budget, and the Hyko facts every draft must follow.
- **Integrations → Discord:** the channel webhook for signals and the Monday report.

`docker compose --profile demo up seed-go` adds a demo workbook (after `/setup`). `docker compose down` stops
everything; data stays in the Docker volumes. The Compose project is named `opengtm`, so an existing OpenGTM install's
volumes are reused.

To drive it from Claude Code in a terminal, mint an MCP token in the web app (or run `scripts/gtm-session.sh`),
`export OPENGTM_MCP_TOKEN=ycp_...` and start Claude Code in this folder; `.mcp.json` connects it. To let it write
(for example `gtm-fill-column`), also `export MCP_WRITE_ENABLED=1`; writes are capped per workspace per day
(`MCP_MAX_WRITES_PER_DAY`, `MCP_MAX_ENRICH_PER_DAY`). Sends, enrolments, automations and deletes always ask first.

## How it fits together

```mermaid
flowchart LR
    web["Web app<br/>(apps/web)"] --> api
    cc["Claude Code<br/>(terminal)"] --> mcp["MCP server"] --> api
    api["API<br/>(Go)"] --> pg[("Postgres")]
    worker["Worker + scheduler<br/>(Go)"] --> pg
    api --> runner["Claude Code runner<br/>(in-app chat)"]
    api <--> agents["Agents engine<br/>(apps/agents, Python)"]
    worker -- "every minute: who is due" --> agents
    agents -- "agents schema" --> pg
    worker -- "signals, Monday report" --> discord["Discord"]
```

One Go backend (API, worker, scheduler, MCP server) on one Postgres, behind nginx. The services talk over an internal
Docker network; only nginx is open to the network (Postgres, Redis and the API are bound to this machine).

The research agents are a Python engine run as a service of the stack. GTM OS owns everything around them: the AI they
use (its AI mode, Claude Code or OpenRouter), their keys and settings, their schedule, the Agents tab and each agent's
chat. Their tables sit in Postgres in their own `agents` schema, behind their own login; when a run ends, its finds land
in workbooks:

| Agent | Finds | Workbook |
| ----- | ----- | -------- |
| Issues Radar | Complaints about competing AI agent builders and automation platforms, grouped into issues to turn into Hyko features | Competitor issues |
| LinkedIn finder | People asking how to put AI agents to work, and automation agencies as partners | LinkedIn leads |
| Starter Pack finder | Organizations that gather independent experts, by country, and independent experts on LinkedIn | Starter Pack prospects |
| Marketing content ideas | Questions Hyko's audiences ask, plus the SEO hub | Content ideas |
| Events finder | AI, automation and no-code events in France, Europe, the UK and the US | Events |

## Where things live

| Path                    | What's in it                                                       |
| ----------------------- | ------------------------------------------------------------------ |
| `apps/backend-go/`      | The Go backend: API, worker, scheduler, MCP server, migrations     |
| `apps/web/`             | The web app (React, Vite, Bun)                                     |
| `apps/agents/`          | The research agents engine (Python, FastAPI)                       |
| `apps/claude-runner/`   | Runs Claude Code for the in-app chat and the agents' AI calls      |
| `apps/browser-service/` | Internal browser automation (Python)                               |
| `apps/docs/`            | Documentation site                                                 |
| `gtm/`                  | Hyko's GTM rules (`RULES.md`) and targeting defaults (`ICP.md`)    |
| `.claude/skills/`       | Claude Code skills: list build, account brief, enrich, drafts, ... |
| `qa/`                   | End-to-end checks with chrome-agent                                |
| `docs/`                 | Architecture, runbooks, ADRs                                       |

## Testing

`make test` runs the Go and web checks; the agents engine's tests are in [its README](apps/agents/README.md).
End to end, through the real login page:

```bash
E2E_USER=... E2E_PASSWORD=... qa/e2e-agents.sh http://localhost:3000
qa/smoke.sh http://localhost:3000/login F1
```

They need [chrome-agent](https://github.com/captivus/chrome-agent) and fail on browser errors, failed requests or a
page that does not show what it should. Screenshots land in `qa/out/` (gitignored).

## Upstream fixes

OpenGTM is kept as a remote for picking fixes by hand; nothing syncs automatically.

```bash
git remote add upstream https://github.com/debpalash/OpenGTM.git
git fetch upstream
git cherry-pick <commit>
```

## Documentation

| Read this                                    | For                                                              |
| -------------------------------------------- | ---------------------------------------------------------------- |
| [AGENTS.md](AGENTS.md)                       | Building, testing and the conventions: start here to change code |
| [GTM rules](gtm/RULES.md)                    | What may be sent, to whom, and what Hyko may never claim         |
| [Architecture](docs/architecture.md)         | The services, routes and how they talk                           |
| [Agents engine](apps/agents/README.md)       | The five agents and how the engine runs inside GTM OS            |
| [Migrations](docs/MIGRATIONS.md)             | Schema changes                                                   |

AGPL-3.0, see `LICENSE` and `NOTICE`.
