---
name: gtm-fill-column
description: Fill an AI or research column of a GTM OS workbook from Claude Code instead of an in-app LLM key - read the rows, research each one on public pages, write the answers back with their sources. Use for "fill the HQ research column", "research these rows", "complete column X in workbook Y", "run the AI column with Claude Code".
---

# Fill a workbook column with Claude Code

1. Read `gtm/RULES.md`.
2. Find the workbook (`list_workbooks`) and read it with `get_workbook_rows`
   (page with `offset` past 200 rows). Pick the column the human named. If it
   is a `lead_field` column, stop: that is input data.
3. Work out what the column asks for: its name, and its prompt or
   instructions if the column config has one. Restate it in one line and say
   how many rows are empty. Get a "yes" before the first write.
4. For each row whose cell is empty (or every row if the human asked for a
   refresh): research it from the row's data (company, domain, person) with
   web search and public pages only. No logins, no paywalls, no LinkedIn
   scraping.
5. Answer in the shortest form that fits the column (a city, a number, one
   sentence). Keep every source URL. If you can't find it, leave the cell
   empty; never guess.
6. Write answers with `set_cells` in batches of up to 25, each with its
   `sources` and an `idempotency_key` like `<workbook>-<column>-<first row id>`.
   A refusal ("is running", "not found") means stop and tell the human.
7. Report: rows filled, rows left empty and why, and two or three examples
   with sources. Check the grid with `get_workbook_rows`.

This spends no provider credits: the research runs on your Claude Code
session. It needs a token with `records:read` and `workbooks:write`, and the
MCP server started with `MCP_WRITE_ENABLED=1`.
