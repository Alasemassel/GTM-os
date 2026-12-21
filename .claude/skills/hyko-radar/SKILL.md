---
name: hyko-radar
description: Read Hyko's research agents (Issue Radar in hyko-agents) - competitor complaint issues, the decisions summary, content questions, events, MSA and mosque finds, and run history - through GTM OS or Issue Radar's own API. Read only. Use for "what are people complaining about", "top Wahed issues", "content ideas for new investors", "upcoming Islamic finance events", "what did the MSA finder find", "which state first".
---

# Hyko radar (read Issue Radar)

Issue Radar runs six agents: competitor complaints (radar), the SPUS holdings
screen, conferences, content questions, MSA finder and mosque finder. This skill
only reads what they found. Starting runs is a human click on the Agents page.

1. Read `gtm/RULES.md` (Hyko claims) and `gtm/ICP.md`.
2. Pick the endpoint. Through GTM OS (signed in, `/api/hyko-agents/...`):
   - Agents and their state: `GET /api/hyko-agents/status`
   - Run history with progress and notes: `GET /api/hyko-agents/runs/{radar|screen|conferences|content|msa|mosque}`
   - MSAs or mosques found: `GET /api/hyko-agents/orgs/{msa|mosque}`
   - Events board: `GET /api/hyko-agents/events`

   For data the proxy does not pass (issues, decisions, questions), call Issue Radar
   directly on this machine (`http://localhost:8010`, local only, read-only GETs):
   - Decisions summary (product, compliance, growth): `GET /api/decisions?period=week|year|all`
   - Complaint issues: `GET /api/issues` and `GET /api/issues/{id}` (evidence links)
   - Content questions: `GET /api/content/questions` (filter by audience)
   - Competitor page: `GET /api/competitors/{app_slug}`
3. Answer with numbers and links from those responses only. Quote complaint text
   without who wrote it. Never name a private person.
4. Turn findings into next steps that respect the claims rules: a pain point
   becomes "what Hyko is designed to do differently", never an attack, never a
   performance claim. Mention a holding only if the holdings screen has a ruling.
5. If an endpoint fails or is empty, say so (for example "Issue Radar is not
   running" or "no runs yet") instead of guessing.
