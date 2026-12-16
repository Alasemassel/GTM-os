---
name: gtm-account-brief
description: One-page brief on a single company before outreach or a meeting - what they do, size, signals, people, and a reason to talk now - every fact sourced. Use for "brief on <company>", "research <domain>", "prep for a call with".
---

# Account brief

1. Read `gtm/RULES.md` and `gtm/ICP.md`.
2. Find the company: `search_companies` by name or domain, then `get_company`.
   If it is only a lead, use `find_leads` then `get_lead_detail`.
3. Gather signals: `get_hiring_signals` and `list_signals`, kept to this company.
4. If a web research tool is connected (e.g. Firecrawl), read the company's own
   site for what they sell and recent news. Public pages only, logged out.
5. Write the brief:
   - What they do (1 to 2 sentences), size, country.
   - Fit: against the request's criteria, or ICP defaults if set; skip if neither.
   - Why now: the strongest signal, with its date.
   - People to talk to (title, not personal contact data, in the brief itself).
   - Open questions.
   Every fact gets its source (tool name or URL). Unknown stays "unknown".
6. Save to `out/briefs/<domain>.md`. Do not draft a message unless asked; then
   use `gtm-draft-outreach`.
