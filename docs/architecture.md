# OpenGTM architecture and orchestration

This describes the deployed 4.x architecture (Go services, one host), not an
aspirational one. It replaces the 3.0.0 description, which covered the Python
runtime. What 4.0.0 shipped and what was verified is in
[the 4.0.0 release notes](releases/v4.0.0.md); the Compose services and
settings are in the [Docker Compose runbook](go-port/runbooks/docker-compose.md).

## Runtime topology

```text
browser ──► nginx :3000 ──► api-go (REST + embedded web UI, enqueue and query)
                                │                  ▲
                                ▼                  │ SSE progress
                         PostgreSQL ◄──────────── Redis (pub/sub, optional)
                    (tenant data + jobs)           ▲
                         ▲      ▲                  │
          claim jobs ────┘      └──── recurring    │
          (SKIP LOCKED)               jobs         │
     worker-go ×N ─────────────────────────────────┘
        │   └──► browser service (Python, internal network only)
        └──► provider APIs, CRMs, SMTP, LLMs (through the egress / URL guard)
     scheduler-go (one active, advisory lock) ──► PostgreSQL
     mcp (stdio, SSE or Streamable HTTP) ──► PostgreSQL
     migrate (one-shot, owner role) ──► schema; runtime role is NOBYPASSRLS
```

| Service | Binary | Job |
|---|---|---|
| `api-go` | `cmd/api` | REST API and the embedded React UI. Validates, writes, and enqueues; never runs long work in the request. |
| `worker-go` | `cmd/worker` | Claims jobs from PostgreSQL and runs them: enrichment runs, imports, audience refreshes, automations, sends, scans. Scale it horizontally. |
| `scheduler-go` | `cmd/scheduler` | Every `SCHEDULER_RECONCILE_SECONDS` (default 60, min 10) runs nine bootstraps that enqueue due recurring work: signal scan, automations, outreach, inbound mail, intent poller, source health, audiences, retention, playbooks. A PostgreSQL advisory lock keeps exactly one active. |
| `mcp` | `cmd/mcp` | MCP server for agents (opt-in Compose profile `mcp`). Token per workspace with capabilities; write tools off unless `MCP_WRITE_ENABLED`. |
| `migrate` | `cmd/migrate` | Applies goose migrations with owner credentials, then exits. Also runs `import-v3` for 3.0.0 upgrades. |
| `browser` | `apps/browser-service` | The only Python: Playwright Chromium for page rendering, reachable only by the Go services with `BROWSER_SERVICE_TOKEN`; its outbound traffic goes through an in-process egress proxy. |
| `seed-go` | `/opengtm-seed` | Opt-in (`--profile demo`): zero-key demo workbook after first-run setup. |

All Go services are static binaries on `distroless/static-debian12`, non-root.
They refuse to start without `SECRET_KEY`, `INTERNAL_SERVICE_TOKEN` and
`BROWSER_SERVICE_TOKEN`. There is no default admin: the first admin is created
at `/setup` with a one-time token printed in the `api-go` log.

## Data ownership

| Data | Where | Isolation |
|---|---|---|
| Companies, people, observations, workbooks, rows, cell traces, audiences, signals, destinations, outreach, automations, MCP tokens and audit | PostgreSQL | `workspace_id` with forced row-level security; runtime role is `NOBYPASSRLS` |
| Users, workspaces, members | PostgreSQL | identity plane, documented exceptions to tenant RLS |
| Workspace settings and secrets (provider keys, CRM tokens) | PostgreSQL `workspace_settings`, secrets encrypted with a key derived from `SECRET_KEY` | forced RLS, role-gated; a restore needs the original `SECRET_KEY` |
| Durable job queue (`jobs`) | PostgreSQL | global control table; every job carries its workspace and handlers check it |
| Live progress and reconnect history | Redis | per-workspace channel; without `REDIS_URL` the SSE stream sends heartbeats only |

PostgreSQL is the only system of record. SQLite appears only in `import-v3`,
which reads a 3.0.0 installation's files once during an upgrade.

## Request and tenant boundary

1. The access token resolves an active user; the workspace comes from the
   request and is checked against membership.
2. Every tenant read and write runs inside `tenancy.InWorkspace`, which opens a
   transaction and sets `app.workspace_id` for it. PostgreSQL RLS is the final
   boundary: a missing workspace setting returns no rows.
3. Roles gate mutations and spend (owner, admin, editor); viewers read only.
4. MCP tokens (`ycp_…`) resolve to one workspace and a capability set. Read tools
   run through `Deps.RunInWorkspace`; write tools go through the write gate
   (enabled flag, role, capability, daily cap, idempotency key, audit row).

Workers do the same per job: a handler without a workspace fails instead of
falling back to a global tenant.

## Durable job lifecycle

```text
API / MCP / scheduler transaction
  validate role + ownership, write the domain record
  INSERT jobs (pending, workspace payload, optional fire_key)
        │
        ▼
worker claim: SELECT … FOR UPDATE SKIP LOCKED  → processing, heartbeat
        │
        ▼
handler inside tenancy.InWorkspace
  publish progress to Redis, write cells / pages / deliveries
        ├─► success  → completed
        ├─► retryable error → retrying → pending at next_run_at (backoff)
        ├─► terminal error  → failed (+ domain failure hooks)
        └─► cancelled stays cancelled
```

`fire_key` plus a partial unique index (`uq_jobs_fire_key_active`) gives
single-flight for recurring work. Heartbeats default to 30 s
(`GO_WORKER_HEARTBEAT_SECONDS`); concurrency per worker is
`GO_WORKER_CONCURRENCY`; `WORKER_MAX_ACTIVE_PER_WORKSPACE` (default 2) caps one
workspace's parallel jobs across workers.

## Enrichment runs

`POST /api/workbooks/{id}/run` plans and starts a run in one workspace
transaction: `runplan` builds the column graph and provider waterfall, billing
debits once per run id when `BILLING_ENABLED`, the workbook flips to running and
the run job is enqueued. Any failure rolls all of it back. Workers call
providers through `providerrun` with declarative YAML manifests
(`internal/manifest`), per-workspace credentials, cooldowns, rate limits and the
result cache, and record each cell's final state.

## Outbound execution safety

- Tenant-facing fetches go through the egress / URL guard: non-HTTP schemes,
  embedded credentials, private, loopback, link-local and metadata addresses
  are refused, DNS is pinned, and redirects are checked hop by hop or disabled.
- The browser service sits on an internal network with its own egress path and
  proxy; only the Go services can call it.
- Provider credentials resolve per workspace at call time and never enter job
  payloads.
- Sends commit an in-flight ledger row before the SMTP dial, because a send
  cannot be safely repeated.

## Limits of this topology

From the 4.0.0 release notes, stated so nobody infers them from silence:

- **Single host.** Workers on other hosts, PostgreSQL or Redis high
  availability, scheduler failover between hosts and zero-downtime upgrades are
  not verified.
- **Stop-the-world, forward-only upgrades.** Stop every writer before `migrate`;
  rollback means restoring a backup.
- **No live-provider validation.** Release gates use fixtures and a provider
  simulator; integrations report `beta` until certified.

Moving to a multi-host or hosted service needs, at least: an audited egress
proxy as the network-level boundary, managed keys instead of a single
`SECRET_KEY`, scheduler leadership across hosts, and load and migration timing
measured on production-sized data.
