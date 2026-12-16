---
name: gtm-list-build
description: Build a target list of companies (and people) from OpenGTM that matches the request (or the optional ICP defaults), with sources and a cost estimate, ready for human review. Use for "build a list", "find companies like", "who should we target", "prospects in <country/industry>".
---

# Build a target list

1. Read `gtm/RULES.md` and `gtm/ICP.md`. Filters come from the request first,
   then from ICP defaults. Ask only if neither gives an industry or country.
2. Restate the request as filters: countries, industries, size, signals,
   exclusions. Confirm with the human if anything is ambiguous.
3. Pull candidates with the `opengtm` tools:
   - `search_companies` for shared Company records (page with `offset`).
   - `find_leads` for leads by city, industry or tier.
   - `list_audiences` + `get_audience_members` if a saved audience already fits.
   - `list_signals` (e.g. `signal_type: hiring`) to rank companies showing intent now.
4. Drop exclusions (ICP "Exclude"), duplicates by domain, and companies
   outside our regions (US, UK, France, EU, Middle East). Flag rows in
   "consent required" countries from `gtm/RULES.md`.
5. Output a table: company, domain, country, size, matching signal, why it fits,
   source tool. Put the full list in `out/lists/<date>-<slug>.csv`.
6. If enrichment is needed, say which columns, run `estimate_run_cost` on the
   workbook (or state the row count), and stop for a "yes". Hand over to
   `gtm-enrich`.

Do not create workbooks, audiences or automations without an explicit yes.
