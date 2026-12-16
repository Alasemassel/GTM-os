---
name: gtm-enrich
description: Plan and run enrichment (emails, phones, company size, LinkedIn URL, email verification) on a workbook or a short list, with the cost shown first and a human yes before anything is spent. Use for "enrich", "find emails for", "verify these emails", "fill the workbook".
---

# Enrich

1. Read `gtm/RULES.md`.
2. Identify the target: a workbook (`list_workbooks`, then `get_run_status`) or
   a handful of leads/companies.
3. Cost first:
   - Workbook: `estimate_run_cost` with `workbook_id` (and `view_id`/`search`
     if only part of it). Report worst and best case.
   - Single records: say how many `enrich_company` / `verify_email` calls that
     is. Each one spends provider credits and counts against the daily cap.
4. Ask: "Run this for about $X / N calls?" Wait for an explicit yes.
5. After yes, run the calls (needs a token with write or enrich rights; if the
   tool is missing from the list, say so and stop). Track with `get_run_status`.
6. Report fill rate per column and what failed, from the tool output. Do not
   retry failed cells in a loop.
