# Agents engine

The research agents behind GTM OS's Agents tab. Moved in from `wasat-GTM-OS` (`d666bab`, where Achref wrote it as Issue
Radar) and retargeted to Hyko.ai. Python 3.11, FastAPI, SQLModel. Its tables live in GTM OS's Postgres, in the `agents`
schema, through its own `hyko_agents` login (created by `migrate`; no access to GTM OS's tables). The
`hyko-agents-data` volume keeps only the agents' working notes.

| Agent | What it finds |
|---|---|
| radar (Issues Radar) | Complaints about competing AI agent builders and automation platforms, grouped into issues to turn into Hyko features. Competitors start from `gtm/ICP.md` and are edited on the Agents tab |
| linkedin | People posting about AI agents, automating their own work or running AI in house (leads), and agencies that build automations (partners). Apify, spending-capped, `gtm/RULES.md` exception |
| starter | Starter Pack prospects: organizations that gather independent experts, by country, and independent experts on LinkedIn |
| content | Questions Hyko's audiences ask, by audience and topic, plus the SEO hub (Search Console, keyword volumes, title and post writer) |
| conferences | AI, automation and no-code events in France, Europe, the UK and the US |

Plus drafts (blog post, video script, LinkedIn post, product brief, first email, event plan), headlines, Decisions and
This week. Nothing here sends anything: drafts are for a person to review and send.

It runs only inside the Compose stack: no published port, and it answers requests whose Host is `localhost`
(`guard.py`); the API (`apps/backend-go/internal/api/hykoagents.go`) is its only client. Every model call goes through
GTM OS's AI mode (`GTMOS_AI_URL`), and GTM OS's scheduler calls `POST /api/agents/tick` every minute.

```bash
cd apps/agents
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                          # on SQLite in memory
AGENTS_TEST_PG=postgresql+psycopg://user:pw@localhost:5432/db .venv/bin/python -m pytest -q   # on Postgres, as CI does
```
