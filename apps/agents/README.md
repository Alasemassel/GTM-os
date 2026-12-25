# Agents engine

The research agents behind GTM OS's Agents tab, written by Achref (Issue Radar) and moved into GTM OS from
`Wasat-Invest/wasat-agents` at `c4a3f85`. Python 3.11, FastAPI, SQLModel. Its tables live in GTM OS's Postgres, in
the `agents` schema, through its own `wasat_agents` login (created by `migrate`; no access to GTM OS's tables). The
`wasat-radar-data` volume keeps only the agents' working notes. `scripts/sqlite_to_postgres.py` copied the old SQLite
database over once.

| Agent | What it finds |
|---|---|
| radar | Competitor app complaints, grouped into issues |
| screen | SPUS holdings with deals in or with Israel |
| conferences | Islamic finance and Muslim startup events |
| content | Forum questions per audience and topic |
| msa, mosque, network | Muslim student associations, mosques, professional networks by US state |
| linkedin | People posting about halal investing or 401k rollovers (Apify, spending-capped) |

Plus the SEO hub (Search Console, keyword volumes, title and post writer), drafts, headlines, Decisions and This week.

It runs only inside the Compose stack: no published port, and it answers requests whose Host is `localhost`
(`guard.py`); the API (`apps/backend-go/internal/api/wasatagents.go`) is its only client. The browser never
reaches it. Its own web app, password login and Odoo push were left out; GTM OS replaces them.

```bash
cd apps/agents
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                          # on SQLite in memory
AGENTS_TEST_PG=postgresql+psycopg://user:pw@localhost:5432/db .venv/bin/python -m pytest -q   # on Postgres, as CI does
```
