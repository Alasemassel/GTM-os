---
name: hyko-radar
description: Read Hyko's research agents (the Agents tab, apps/agents) - Issues Radar's competitor complaint issues, the decisions summary, This week's queue, Starter Pack organizations, events, SEO priorities and run history - through GTM OS's API. Read only. Use for "what are people complaining about in Zapier/n8n", "which competitor pain should Hyko build for", "content ideas for CIOs", "upcoming AI events in Paris", "what did the Starter Pack finder find", "which country first".
---

# Hyko radar (read the research agents)

GTM OS runs five agents: Issues Radar (complaints about competing AI agent builders
and automation platforms), the LinkedIn finder, the Starter Pack finder, marketing
content ideas and the events finder. This skill only reads what they found.
Starting runs is a human click on the Agents page (or the agent's chat there).

1. Read `gtm/RULES.md` (Hyko claims, the LinkedIn exception) and `gtm/ICP.md`.
2. Read through GTM OS, signed in (`/api/hyko-agents/...`). The engine itself has
   no published port.
   - Agents and their state: `GET /api/hyko-agents/status`
   - Run history with progress and notes: `GET /api/hyko-agents/runs/{radar|linkedin|starter|content|conferences}`
   - Starter Pack organizations: `GET /api/hyko-agents/orgs/starter`
   - Events board: `GET /api/hyko-agents/events`
   - This week's queue per agent: `GET /api/hyko-agents/views/week`
   - Decisions (product issues ranked, content questions, countries first):
     `GET /api/hyko-agents/views/decisions?period=week|year|all`
   - SEO: `GET /api/hyko-agents/views/{seo-status|seo-dashboard|seo-priorities|seo-posts}`
   - Competitors Issues Radar tracks: `GET /api/hyko-agents/competitors`
   - The finds are also copied into workbooks: "Competitor issues", "LinkedIn
     leads", "Starter Pack prospects", "Content ideas", "Events" (read them with
     the MCP workbook tools).
3. Answer with numbers and links from those responses only. Quote complaint text
   without who wrote it. Never name a private person outside the LinkedIn leads
   and Starter Pack workbooks, and never suggest messaging someone the rules
   exclude (LinkedIn: US people only, first message written by hand).
4. Turn findings into next steps that respect the claims rules: a competitor's pain
   becomes "what Hyko is designed to do differently" or a feature idea for the
   product team, never an attack, never a number about a competitor.
5. If an endpoint fails or is empty, say so (for example "the agents service is
   not running" or "no runs yet") instead of guessing.
