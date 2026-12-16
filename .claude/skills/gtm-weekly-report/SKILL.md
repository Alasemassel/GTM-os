---
name: gtm-weekly-report
description: Weekly GTM report from real numbers - pipeline, enrichment runs, audiences, signals, destinations health - each figure with its source. Use for "weekly report", "how are we doing", "GTM status", "pipeline update".
---

# Weekly GTM report

1. Read `gtm/RULES.md`.
2. Pull the numbers (all read-only):
   - Pipeline: `get_pipeline_stats`.
   - Enrichment: `list_workbooks`, then `get_run_status` for the ones updated
     this week (rows done, fill rate).
   - Audiences: `list_audiences` (member counts, refresh health).
   - Signals: `list_signals` (newest first; count this week's by type).
   - Delivery: `list_destinations` (health, last run succeeded/failed).
   - If PostHog is connected, add site and campaign numbers from it.
3. Compare with last week's report in `out/reports/` if there is one.
4. Write the report: 5 headline numbers, what changed, what is broken
   (failed runs, degraded destinations, refresh errors), and 3 next actions.
   Every number says which tool it came from. Missing data says "no data",
   never an estimate.
5. Save to `out/reports/<YYYY-MM-DD>.md`.
