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
| `seed-go` | `cmd/seed` | Opt-in (`--profile demo`): zero-key demo workbook after first-run setup. |
| `nginx` | `infra/nginx/default.conf`, `nginx:alpine` | Public entry on :3000; proxies to `api-go`. |
| `redis` | `redis:7-alpine` | Progress pub/sub for SSE (`REDIS_URL`); not a system of record. |
| `claude-runner` | `apps/claude-runner` | Opt-in (`--profile claude`): Node sidecar that runs Claude Code chat turns with the Claude Agent SDK. See below. |
| `reacher`, `providersim` | images | Opt-in profiles `reacher` (email verification) and `bench` (provider simulator, `cmd/providersim`). |

All Go services are static binaries on `distroless/static-debian12`, non-root.
They refuse to start without `SECRET_KEY`, `INTERNAL_SERVICE_TOKEN` and
`BROWSER_SERVICE_TOKEN`. There is no default admin: the first admin is created
at `/setup` with a one-time token printed in the `api-go` log.

Binaries live in `apps/backend-go/cmd/`, everything else in
`apps/backend-go/internal/` (paths below are relative to it). Services are
defined in `docker-compose.yml`; `make build` / `make run` in the root
`Makefile` build and start api, worker and scheduler locally.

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

1. `identity/` authenticates: the access token resolves an active user; the workspace comes from the
   request and is checked against membership.
2. Every tenant read and write runs inside `tenancy.InWorkspace`
   (`tenancy/tx.go`), which opens a
   transaction and sets `app.workspace_id` for it. PostgreSQL RLS is the final
   boundary: a missing workspace setting returns no rows.
3. Roles gate mutations and spend (owner, admin, editor); viewers read only.
4. MCP tokens (`ycp_…`) resolve to one workspace and a capability set. Read tools
   run through `Deps.RunInWorkspace`; write tools go through the write gate
   (enabled flag, role, capability, daily cap, idempotency key, audit row).

Workers do the same per job: a handler without a workspace fails instead of
falling back to a global tenant.

## Durable job lifecycle

Code: `queue/` (claim, finalize, `reap.go`), SQL in
`db/queries/jobs*.sql`, worker in `cmd/worker`.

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

Retries use `retry_count` / `max_retries` with a 2^n minute backoff
(`queue/finalize.go`); `ReapStale` returns jobs from dead workers to pending
the same way.

The scheduler (`cmd/scheduler`, `schedboot/`) reconciles schedule mirror
tables each pass and enqueues the next occurrence once per fire key, so a
restart neither loses nor duplicates recurring work.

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

## Records model

`records/` owns the accepted record layer: `company_entities`,
`person_entities` and `person_employments` (person at company, with
`is_current`) each keep their accepted values in `accepted_fields`.
Every incoming value is written to `record_observations` (record, field,
value, source, `observed_at`, `accepted`, `reason`), so a field's history and
why a value won are queryable. Identity keys live in `company_identifiers` and
`person_identifiers`; `entities/` is the canonical company entity store.

## Workbooks and enrichment

```mermaid
flowchart LR
  UI[POST /api/workbooks/id/run] --> RP[runplan: columns, rows, cost, payload]
  RP --> TX[(one tenant tx: debit + status + jobs row)]
  TX --> W[worker]
  W --> PR[providerrun]
  PR --> GP[providers: Go adapters]
  PR --> MF[manifest: YAML manifests]
  GP & MF --> EG[egress client / URL guard] --> API[(vendor APIs)]
  PR --> C[(cells, enrichment cache, provider_stats)]
```

- `wbcrud/` and `workbook/` handle workbook and row CRUD; `runplan/` plans a
  run; `runstart/` debits, flips the workbook to running and enqueues, in the
  caller's workspace transaction.
- `providerrun/` runs one provider call with per-workspace credentials
  (`credentials/`, `secrets/`), cooldowns (`cooldown/`), rate limits
  (`ratelimit/`) and the cache (`enrichcache/`).
- Declarative providers are YAML in `manifest/builtin/manifests/`, executed
  by `manifest/`; hand-written adapters are in `providers/`.
- `egress/` is the SSRF guard and pooled HTTP client for all outbound calls.

## Signals, watches, audiences, automations

- **Signals**: `signalscan/` runs the scheduled scan (deterministic scan ids,
  hiring detector, score boosts) and writes `signals`; `signals/` is the read
  side.
- **Watches**: `watchsvc/` (CRUD, cursor, poll-now) and `poller/` (the intent
  poller, `watch_subscriptions`, `watch_schedules`).
- **Audiences**: `audiences`, `audience_members` and membership events;
  `audiencesched/` schedules refreshes, `audiencerefresh/` holds the refresh
  seam, `audiencevalid/` validates definitions.
- **Automations**: `autosvc/` (rules, CRUD, manual run), `autoschedule/`,
  `autoengine/` (the `trigger_eval` handler: idempotency key, cap reservation
  and an in-flight marker committed before the external effect), `autocaps/`.

## Outreach

- **Drafts**: `outreachdraft/` writes evidence-grounded rows to
  `outreach_drafts`. There is no draft-to-send path; suppressed addresses are
  not eligible.
- **Sends**: `outreachsend/` is the send pipeline. Before each send it checks the send window,
  the suppression list (`outreach_suppressions`), SMTP configuration and
  hourly and daily caps and the `outreach_sends`
  ledger row is committed `in_flight` before the SMTP dial (`smtpclient/`,
  `smtpmail/`), so a crash never re-sends.
- **Replies and bounces**: `outreachinbound/` polls each workspace's IMAP
  mailbox through `imapclient/` (SSRF-guarded dial, verified TLS), classifies
  with `dsnparse/` and `replyclass/`, and applies the effect once to the send
  matched by Message-ID.
- Sequences, enrollments and schedules are in `outreachstore/`;
  `outreachcfg/` holds SMTP/IMAP settings.

## Destinations

`deststore/` keeps destinations, sync runs, the `destination_deliveries`
ledger and health; `destvalidate/` accepts webhook, HubSpot, Salesforce,
Attio, warehouse HTTP and Slack configs that reference workspace secrets only;
`destsync/` is the worker that streams an audience to a destination;
`destdeliver/` holds the provider ports; `destinbound/` issues hashed,
destination-bound tokens that CRMs use to call back. CRM import and push are in
`crm/` and `crmpush/`.

## Copilot and MCP server

- **Copilot** (`copilot/`, routes in `api/copilotchat.go`,
  `POST /api/copilotkit`): in-app chat with a tool catalog over workspace
  data, using the workspace's own LLM key through `llm/`. This is AI mode
  `provider`.
- **MCP server** (`mcp/`, binary `cmd/mcp`): stdio, SSE
  (`transport_sse.go`) and Streamable HTTP (`transport_http.go`). Tokens
  (`ycp_…`, table `mcp_tokens`, stored hashed) bind one workspace and a set of
  capabilities. Read tools run through `Deps.RunInWorkspace`; write tools go
  through the write gate in `execute.go`: `MCP_WRITE_ENABLED`, role,
  capability, daily caps (`MCP_MAX_WRITES_PER_DAY`, `MCP_MAX_ENRICH_PER_DAY`),
  idempotency key and a `mcp_audit_log` row. Tools are listed in `catalog.go`.

## Fork additions (this branch)

### Research agents (hyko-agents)

The research agents run in their own engine, `apps/agents/` (Python, FastAPI),
Compose service `hyko-agents`, on the internal network only: no published port
and no web app of its own. Five agents: `radar` (Issues Radar: complaints about
competing agent builders and automation platforms, grouped into issues),
`linkedin` (people posting about AI agents, and agencies and integrators,
through Apify within a spending cap), `starter` (Starter Pack prospects:
organisations that reach independent experts, by ISO country code, plus people
found on LinkedIn), `content` (questions audiences ask, and the SEO hub) and
`conferences` (AI, automation and no-code events).

**Proxy.** `api/hykoagents.go` passes a fixed allowlist of the engine's
endpoints through, so the browser never talks to it and no request path or
query reaches it. Action bodies are rebuilt from checked fields
(`api/agentsviews.go`).

| Route | Role |
|---|---|
| `GET /api/hyko-agents/status` | member |
| `POST /api/hyko-agents/{agent}/run` | editor or admin; agent in `radar`, `linkedin`, `starter`, `content`, `conferences` |
| `PUT`/`DELETE /api/hyko-agents/{agent}/pause` | editor or admin; pause or resume the agent (engine hibernation) |
| `GET /api/hyko-agents/runs/{agent}` | member |
| `GET /api/hyko-agents/orgs/{kind}` | member; `starter` |
| `GET /api/hyko-agents/events` | member |
| `GET /api/hyko-agents/views/{view}` | member; `week`, `decisions`, `seo-status`, `seo-dashboard`, `seo-priorities`, `seo-posts` |
| `POST /api/hyko-agents/week/{agent}/{key}` | editor or admin; action `act`, `later` or `drop` |
| `POST /api/hyko-agents/seo/pulls`, `POST /api/hyko-agents/seo/posts/{id}/write` | editor or admin |
| `GET`/`POST /api/hyko-agents/competitors`, `POST /api/hyko-agents/competitors/{id}/delete` | member to read, editor or admin to change; kind `agent_builder` or `automation` |
| `POST /api/hyko-agents/{agent}/chat` | editor or admin; needs a database and `INTERNAL_SERVICE_TOKEN` |

`HYKO_AGENTS_URL` is the internal base URL; unset leaves the routes
unregistered (404). Calls use `egress.NewOperatorClient` with that host added
to the allowlist, a 30 s timeout, an 8 MiB body cap and `Host: localhost` (the
engine refuses any other host).

**Chat** (`api/agentschat.go`). Each message gives the model the agent's
status, recent runs and best finds, and four actions as tools: run (with the
agent's own checked options; a LinkedIn search needs the user's confirmation of
its cost), stop, pause or resume, and write a draft from one find (brief for an
issue; blog, video or LinkedIn post for a content question; plan for an event;
email for a Starter Pack organisation). It runs on the workspace's AI mode, at
most four model calls per message; the browser keeps the conversation.

**Engine to GTM OS** (`api/agentsai.go`, bearer `INTERNAL_SERVICE_TOKEN`; nginx
answers 404 for `/internal/`):

- `POST /internal/agents/v1/chat/completions`: every model call of the engine,
  OpenAI-shaped. AI mode `provider` forwards it to the workspace's
  OpenAI-compatible providers in failover order; `claude_code` makes one call
  on the runner's `POST /complete` and turns a `{"tool_call": ...}` reply back
  into OpenAI `tool_calls`. Spend is recorded in the workspace's AI usage.
- `GET /internal/agents/v1/settings`: the engine's keys and settings, from
  Settings → Integrations → Research agents and Agents (workspace, global,
  environment).
- `POST /internal/agents/v1/finished`: a run ended; that agent's finds are
  imported now.

**Workbooks** (`api/hykoimport.go`). Every five minutes, and when a run ends,
the API copies new finds into each workspace's workbooks, created when missing:
Competitor issues (pruned to mirror the engine's issues), LinkedIn leads
(leads and partners, with an Outside US marker: first messages go to US people
only, `gtm/RULES.md`), Starter Pack prospects (organisations and people, one
row each; a finished `linkedin` run refreshes it too), Content ideas and Events.
A find already in its workbook, by its key, is skipped.

**Schedule** (`internal/schedboot/agents.go`). The scheduler's
`agents_schedule` subsystem posts `/api/agents/tick` every tick; when an agent
is due stays the engine's rule.

**Database.** The engine keeps its tables in the `agents` schema of GTM OS's
Postgres, through its own login (`HYKO_AGENTS_DB_USER`, default `hyko_agents`,
password `HYKO_AGENTS_DB_PASSWORD`). `cmd/migrate` creates or updates that login
when the password is set: it owns the `agents` schema, has `NOBYPASSRLS` and no
grant on GTM OS's tables. These tables have no `workspace_id` or RLS: the
engine serves the install's one workspace, a documented exception to the
tenancy rule (`AGENTS.md`).

### Discord signal alerts

`internal/signalnotify` posts one message per watch poll to the workspace's own
Discord channel when the poll inserts new signals (rows the `ON CONFLICT` skips
are not posted). The poller collects the inserted signals of each committed
source transaction and calls `Notify` when the handler returns; it is
best-effort and never fails the poll. It is on once a workspace saves
`DISCORD_WEBHOOK_URL` (workspace value only, no global fallback); the optional
non-secret `DISCORD_SIGNAL_TYPES` limits the posted types. Only `https` URLs on
`discord.com` / `discordapp.com` under `/api/webhooks/` are used, through the
egress client, with a 5 s timeout, mentions disabled and untrusted text
escaped. The webhook URL is never logged. `POST /api/integrations/discord/test`
(editor or admin, `integrations.manage`) sends a fixed test message from
Settings.

**Weekly report.** Every Monday from 13:00 UTC the scheduler's
`discord_weekly_report` subsystem (`internal/schedboot/weeklyreport.go`)
enqueues one job per workspace that saved `DISCORD_WEBHOOK_URL`, with the fire
key `discord_weekly_report:<workspace>:<ISO week>`; a job of any status under
that key blocks a second one, so a week is sent at most once. The worker
(`cmd/worker/automations.go`) skips it when the non-secret
`DISCORD_WEEKLY_REPORT` is `off` (blank = on), then `signalnotify.SendReport`
reads the last seven days inside `tenancy.InWorkspace`
(`internal/db/queries/weekly_report.sql`): signal count, top four topic labels,
the three latest headlines, companies added, row counts of the target
workbooks (`signalnotify.ReportWorkbooks`), audiences and the three largest, outreach
sequences in draft, and completed workbook runs. Empty sections are left out
and long reports split into 1900-character messages. Failures are logged, not
retried. `POST /api/integrations/discord/report` (`integrations.manage`) sends
it now from the Settings button "Send weekly report now".

### Signal filters

Before a poll inserts signals, `poller.cleanEvents` (pure rules in
`internal/signalfilter`) skips items matching the workspace's
`SIGNAL_EXCLUDE_TERMS` (Settings → Integrations → Signal filters;
comma-separated, case-insensitive whole words or phrases against headline and
source) unless they name a competitor from `gtm/ICP.md`; items naming none of
its `SIGNAL_INCLUDE_TERMS` (headline and description; blank keeps everything);
and repeats of a signal of the last 14 days or an earlier item of the same
batch: the same normalised headline (lowercase, " - Publisher" removed,
punctuation collapsed), or the same story in other words
(`signalfilter.SameStory`: at least four telling words in common, 60% of the
shorter headline, common English and French words left out). Headlines in any
language are kept. A re-polled item with the same signal id is still counted as
a dupe. The check runs under a per-workspace transaction advisory lock, so two
watches polled at once cannot both save one story. Skipped items are never
inserted or posted; the `watch_poll done` log line counts them as `skipped`.
Discord gets only signals dated by their source within the last 90 days
(`signalnotify.Recent`); an RSS item with no date is saved but not posted.

### Integration sign-in (OAuth)

`internal/oauthconn` lets an editor or admin connect Google Sheets, HubSpot,
Airtable and Salesforce from Settings → Integrations instead of pasting a
token. The provider catalogue (authorize/token URLs, scopes, PKCE) is code. A
provider is connectable when its operator pair is set
(`GOOGLE_OAUTH_CLIENT_ID/SECRET`, `HUBSPOT_…`, `AIRTABLE_…`, `SALESFORCE_…`)
and the app has a public origin (`PUBLIC_BASE_URL`, else
`SSO_REDIRECT_BASE_URL`). Register
`{PUBLIC_BASE_URL}/api/integrations/oauth/callback` as the redirect URI with
each provider (locally `http://localhost:3100/api/integrations/oauth/callback`).

Routes: `GET /api/integrations/oauth/providers` (member),
`POST /api/integrations/{id}/oauth/start` and
`DELETE /api/integrations/{id}/oauth` (`integrations.manage`), and the
unauthenticated `GET /api/integrations/oauth/callback`. The pending sign-in is a
workspace secret (`<KEY>_OAUTH_STATE`): one per workspace and provider, 10
minutes, burnt on first use, bound to the starting user (who must still hold
`integrations.manage`) and to the starting browser by an HttpOnly cookie scoped
to the callback path. The callback only ever redirects to
`/settings?tab=integrations&connected=<id>` or `&oauth_error=<code>`.

Tokens are workspace secrets: the access token goes into the key the client
already reads (`GOOGLE_SHEETS_TOKEN`, `HUBSPOT_TOKEN`, `AIRTABLE_TOKEN`,
`SALESFORCE_ACCESS_TOKEN`, plus `SALESFORCE_INSTANCE_URL`), with
`<KEY>_REFRESH_TOKEN`, `<KEY>_TOKEN_EXPIRES_AT` and `<KEY>_OAUTH_ACCOUNT`
(Google's ID-token email, unverified, display only). `secrets.TokenHook`
(installed by importing `oauthconn`, done in api, worker, scheduler and mcp)
refreshes the access token inside `Resolver.Credential` when it expires within
2 minutes, serialized per workspace and provider in-process; a workspace
without a refresh token resolves its pasted token as before. Token calls use
the egress client; codes, tokens and token-endpoint bodies are never logged.
Disconnect clears the keys and revokes the Google refresh token (best effort).
nginx logs the callback path without its query.

### Claude Code chat and AI mode

```mermaid
sequenceDiagram
  participant UI as Web UI
  participant API as api-go (claudecode.go)
  participant R as claude-runner
  participant M as mcp (SSE)
  UI->>API: POST /api/claude/turn
  API->>API: tenant tx: mode, budget, message, mint 15-min MCP token
  API->>R: POST /turn (X-Runner-Token)
  R->>M: tools with the turn's token
  R-->>API: NDJSON text / tool / result (usage, cost)
  API-->>UI: SSE stream, cost recorded
```

- `api/claudecode.go` registers `GET`/`PUT /api/settings/ai-mode` (PUT is
  admin only) and `POST /api/claude/turn` (editor or admin).
- AI mode is a workspace setting (`ai_mode`): `provider` (default, in-app
  copilot with a provider key) or `claude_code`. Model, effort and a monthly
  budget in USD are also settings; month spend is stored as
  `ai_cost_<YYYY-MM>`.
- Each turn mints a workspace MCP token valid 15 minutes with capabilities
  `records:read`, `leads:read`, `workbooks:write`; turns time out after 15
  minutes.
- `CLAUDE_RUNNER_URL` points at the sidecar; `CLAUDE_MCP_URL` (default
  `http://mcp-http:3100/mcp`) is the MCP endpoint the runner uses.
- `apps/claude-runner/server.mjs` exposes `POST /turn` and `/health`, checks
  `RUNNER_TOKEN` (Compose sets it to `INTERNAL_SERVICE_TOKEN`), and refuses
  turns without a Claude credential. Limits: `RUNNER_MAX_CONCURRENT`,
  `RUNNER_TURN_TIMEOUT_SECONDS`, `RUNNER_MAX_TURN_USD`.

#### Connect Claude (subscription login)

An admin links the runner to a Claude subscription from Settings → AI mode →
Claude Code → **Connect Claude**, with no terminal:

- `GET`/`DELETE /api/claude/connection`, `POST /api/claude/connection/start`
  and `POST /api/claude/connection/code` (admin only, audited) proxy to the
  runner's `GET /auth/status`, `POST /auth/logout`, `POST /auth/start` and
  `POST /auth/code`.
- `start` runs `claude auth login --claudeai` in the runner and returns the
  `https://claude.ai/` authorize URL; the admin signs in, copies the code
  Claude shows and pastes it; `code` feeds it to the waiting CLI. One login at
  a time; a pending one expires after 10 minutes.
- The login is saved in `CLAUDE_CONFIG_DIR=/claude`, the `claude-login` named
  volume, and survives restarts. `ANTHROPIC_API_KEY` or
  `CLAUDE_CODE_OAUTH_TOKEN` in the environment take precedence; the UI then
  shows the connection as environment-managed and hides Connect/Disconnect.
- Security-sensitive: the code and credentials are never logged or returned,
  and the runner is reachable only on the internal network.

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
