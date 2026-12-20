# OpenGTM system reference

This file used to describe a pre-product design: a Python orchestrator with a
SQLite job queue and four scraping tiers. That design was never the shipped
system. OpenGTM runs on a Go backend with PostgreSQL. The full, code-checked
description is [`docs/architecture.md`](../docs/architecture.md); this page is
a short map for agents.

## Where things live

| Concern | Path |
|---|---|
| Binaries: `api`, `worker`, `scheduler`, `mcp`, `migrate`, `seed`, `suppressnorm`, `providersim` | `apps/backend-go/cmd/` |
| Tenancy (`tenancy.InWorkspace`, forced RLS, `NOBYPASSRLS` runtime role) | `apps/backend-go/internal/tenancy/` |
| Postgres job queue (`FOR UPDATE SKIP LOCKED`, 2^n minute retry backoff) | `apps/backend-go/internal/queue/`, `internal/db/queries/jobs*.sql` |
| Scheduler bootstraps | `apps/backend-go/internal/schedboot/` |
| Records: companies, people, employments, observations, accepted facts | `apps/backend-go/internal/records/` |
| Workbook runs and enrichment | `internal/runplan/`, `internal/runstart/`, `internal/providerrun/`, `internal/providers/`, `internal/manifest/` |
| Outbound HTTP (SSRF / URL guard) | `apps/backend-go/internal/egress/` |
| Collection (lead discovery) | `internal/collect/`, `internal/leadweb/`, `internal/browserclient/` |
| Signals, watches, audiences, automations | `internal/signalscan/`, `internal/watchsvc/`, `internal/audiencesched/`, `internal/autoengine/` |
| Outreach (drafts, sends, IMAP replies) | `internal/outreachdraft/`, `internal/outreachsend/`, `internal/outreachinbound/` |
| Destinations | `internal/deststore/`, `internal/destsync/`, `internal/destinbound/` |
| Copilot and MCP server | `internal/copilot/`, `internal/mcp/` |
| wasat-agents proxy (`WASAT_AGENTS_URL`) | `internal/api/wasatagents.go` |
| Claude Code chat and AI mode (`CLAUDE_RUNNER_URL`) | `internal/api/claudecode.go`, `apps/claude-runner/` |
| Schema and migrations | `internal/db/schema.sql`, `internal/migrate/migrations/` |
| Browser rendering (the only Python) | `apps/browser-service/` |
| Web UI | `apps/web/` |
| Compose stack, nginx | `docker-compose.yml`, `infra/nginx/default.conf` |

## Rules for agents

Read [`AGENTS.md`](../AGENTS.md) before changing code and
[`gtm/RULES.md`](../gtm/RULES.md) before any go-to-market action.

## Research notes

`reference/research-ai-context/` holds code-level digests of third-party
scraping and browser tools gathered during early research. They describe
outside projects, not OpenGTM.
