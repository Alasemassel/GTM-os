package mcp

import (
	"context"
	"encoding/json"
	"strings"
	"unicode/utf8"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/mcp/pyjson"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/workbook"
)

// Workbook cells for agents: get_workbook_rows reads a page of rows with their
// cells, set_cells writes values an agent produced (e.g. Claude Code doing the
// research an AI column would do) through the same cell writer as a run.
// set_cells is all or nothing and needs records:read as well as workbooks:write; every row must belong to the workbook, and a
// running workbook is refused so the agent never races the executor.
const (
	workbookRowsDefault = 50
	workbookRowsMax     = 200
	maxCellsPerCall     = 100
	maxCellValueRunes   = 10000
	maxCellSources      = 10
	maxSourceURLLen     = 2048
	maxColumnIDLen      = 100
	externalCellSource  = "mcp"
)

// alsoRequires names a second capability a tool needs: set_cells is only usable
// with the rows get_workbook_rows returns, so it needs records:read too.
var alsoRequires = map[string]string{"set_cells": CapRecordsRead}

var cellSpecs = []ToolSpec{
	{
		Name: "get_workbook_rows", Capability: CapRecordsRead,
		Description: "Read a page of one workbook's rows: the workbook's columns (id, name, type) and, for each row, its row_id, input data and current cells. Use the row_id and column id with set_cells.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"workbook_id", pyjson.NewObj("type", "string", "description", "The workbook ID (from list_workbooks)"),
			"limit", pyjson.NewObj("type", "integer", "description", "Max rows (default 50, max 200)", "default", int64(workbookRowsDefault)),
			"offset", pyjson.NewObj("type", "integer", "description", "Pagination offset (default 0)", "default", int64(0)),
		), "required", []any{"workbook_id"}),
	},
	{
		Name: "set_cells", Capability: CapWorkbooksWrite,
		Description: "Write values into one column of a workbook for up to 100 rows, as complete cells with their source URLs. For agent-produced results such as research. Not for input (lead_field) columns. All or nothing; refused while the workbook is running.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"workbook_id", pyjson.NewObj("type", "string", "description", "The workbook ID"),
			"column_id", pyjson.NewObj("type", "string", "description", "The column ID (from get_workbook_rows)"),
			"cells", pyjson.NewObj("type", "array", "description", "Up to 100 cells",
				"items", pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
					"row_id", pyjson.NewObj("type", "integer", "description", "Row ID (from get_workbook_rows)"),
					"value", pyjson.NewObj("type", "string", "description", "Cell value, at most 10000 characters"),
					"sources", pyjson.NewObj("type", "array", "items", pyjson.NewObj("type", "string"),
						"description", "Up to 10 https URLs the value comes from"),
				), "required", []any{"row_id", "value"})),
			"idempotency_key", pyjson.NewObj("type", "string", "description", "Optional; a retry with the same key is a no-op."),
		), "required", []any{"workbook_id", "column_id", "cells"}),
	},
}

func cellReadTools(d Deps) []Tool {
	return []Tool{{Name: "get_workbook_rows", Capability: CapRecordsRead, Handler: func(ctx context.Context, c Ctx, a Args) (string, error) {
		return getWorkbookRows(ctx, d, c, a)
	}}}
}

func cellWriteTools(Deps) []WriteTool {
	return []WriteTool{{Name: "set_cells", Capability: CapWorkbooksWrite, Roles: WriteRoles, Apply: setCells}}
}

type wbColumn struct {
	ID   string `json:"id"`
	Name string `json:"name"`
	Type string `json:"type"`
}

func workbookIDArg(a Args) (string, string) {
	id, ok, err := a.String("workbook_id")
	switch {
	case err != nil:
		return "", "workbook_id must be a string"
	case !ok || id == "":
		return "", "workbook_id is required"
	case utf8.RuneCountInString(id) > maxWorkbookIDLen:
		return "", msgWorkbookIDLength
	}
	return id, ""
}

func parseColumns(raw []byte) []wbColumn {
	var cols []wbColumn
	_ = json.Unmarshal(raw, &cols) // a malformed config reads as no columns
	return cols
}

func getWorkbookRows(ctx context.Context, d Deps, c Ctx, a Args) (string, error) {
	id, msg := workbookIDArg(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	limit, msg := boundedLimit(a, workbookRowsDefault, workbookRowsMax)
	if msg != "" {
		return errJSON(msg), nil
	}
	offset, msg := offsetArg(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	var (
		wb    gen.GetWorkbookForRunRow
		found bool
		rows  []gen.ListWorkbookRowsRow
	)
	err := d.RunInWorkspace(ctx, c.WorkspaceID, func(tx pgx.Tx) error {
		q := gen.New(tx)
		var e error
		if wb, e = q.GetWorkbookForRun(ctx, gen.GetWorkbookForRunParams{WorkbookID: id, WorkspaceID: c.WorkspaceID}); e == pgx.ErrNoRows {
			return nil
		} else if e != nil {
			return e
		}
		found = true
		// ponytail: loads every row and pages in Go; add LIMIT/OFFSET to the query if workbooks grow past ~10k rows.
		rows, e = q.ListWorkbookRows(ctx, gen.ListWorkbookRowsParams{WorkbookID: id, WorkspaceID: c.WorkspaceID})
		return e
	})
	if err != nil {
		return "", err
	}
	if !found {
		return errJSON("Workbook not found"), nil
	}
	type row struct {
		RowID  int32           `json:"row_id"`
		LeadID any             `json:"lead_id"`
		Data   json.RawMessage `json:"data"`
		Cells  json.RawMessage `json:"cells"`
	}
	total := len(rows)
	page := rows[min(int(offset), total):min(int(offset+limit), total)]
	out := make([]row, 0, len(page))
	for _, r := range page {
		out = append(out, row{r.ID, int4OrNil(r.LeadID), rawOrNil(r.Data), rawOrNil(r.Enrichments)})
	}
	return marshalString(map[string]any{"workbook_id": id, "status": textOrNil(wb.Status),
		"columns": parseColumns(wb.ColumnsConfig), "rows": out, "count": len(out), "total": total})
}

type cellInput struct {
	rowID   int32
	value   string
	sources []string
}

func parseCells(a Args) ([]cellInput, string) {
	raw, ok := a["cells"].([]any)
	if !ok {
		return nil, "cells must be an array"
	}
	if len(raw) == 0 || len(raw) > maxCellsPerCall {
		return nil, "cells must contain 1 to 100 items"
	}
	seen := map[int32]bool{}
	out := make([]cellInput, 0, len(raw))
	for _, item := range raw {
		m, ok := item.(map[string]any)
		if !ok {
			return nil, "each cell must be an object"
		}
		ca := Args(m)
		id, ok, err := ca.Int("row_id")
		if err != nil || !ok || id <= 0 || id > 1<<31-1 {
			return nil, "row_id must be a positive integer"
		}
		value, ok, err := ca.String("value")
		if err != nil || !ok {
			return nil, "value must be a string"
		}
		if utf8.RuneCountInString(value) > maxCellValueRunes {
			return nil, "value must be at most 10000 characters"
		}
		sources, _, err := ca.StringList("sources")
		if err != nil || len(sources) > maxCellSources {
			return nil, "sources must be a list of at most 10 URLs"
		}
		for _, s := range sources {
			if !strings.HasPrefix(s, "https://") || len(s) > maxSourceURLLen {
				return nil, "sources must be https URLs of at most 2048 characters"
			}
		}
		if seen[int32(id)] {
			return nil, "row_id " + itoa(int(id)) + " appears twice"
		}
		seen[int32(id)] = true
		out = append(out, cellInput{int32(id), value, sources})
	}
	return out, ""
}

func setCells(ctx context.Context, tx pgx.Tx, c Ctx, a Args) (string, error) {
	if !c.Has(alsoRequires["set_cells"]) {
		return errJSON("set_cells also needs the records:read capability"), nil
	}
	id, msg := workbookIDArg(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	colID, ok, err := a.String("column_id")
	if err != nil || !ok || colID == "" || utf8.RuneCountInString(colID) > maxColumnIDLen {
		return errJSON("column_id is required, at most 100 characters"), nil
	}
	cells, msg := parseCells(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	q := gen.New(tx)
	wb, err := q.GetWorkbookForRun(ctx, gen.GetWorkbookForRunParams{WorkbookID: id, WorkspaceID: c.WorkspaceID})
	if err == pgx.ErrNoRows {
		return errJSON("Workbook not found"), nil
	}
	if err != nil {
		return "", err
	}
	if wb.Status.String == "running" {
		return errJSON("Workbook is running; wait for the run to finish"), nil
	}
	var col *wbColumn
	for _, cc := range parseColumns(wb.ColumnsConfig) {
		if cc.ID == colID {
			col = &cc
			break
		}
	}
	if col == nil {
		return errJSON("Column not found"), nil
	}
	if col.Type == "lead_field" {
		return errJSON("Column " + colID + " holds input data and cannot be set"), nil
	}
	ids := make([]int32, len(cells))
	for i, cell := range cells {
		ids[i] = cell.rowID
	}
	rows, err := q.ListWorkbookRows(ctx, gen.ListWorkbookRowsParams{WorkbookID: id, WorkspaceID: c.WorkspaceID, ByRowIds: true, RowIds: ids})
	if err != nil {
		return "", err
	}
	leadOf := make(map[int32]int32, len(rows))
	for _, r := range rows {
		leadOf[r.ID] = r.ID // workbook_enrichments keys a row without a lead by its row id
		if r.LeadID.Valid {
			leadOf[r.ID] = r.LeadID.Int32
		}
	}
	for _, cell := range cells {
		if _, ok := leadOf[cell.rowID]; !ok {
			return errJSON("Row " + itoa(int(cell.rowID)) + " not found in this workbook"), nil
		}
	}
	changed := 0
	for _, cell := range cells {
		meta := map[string]any{"source": externalCellSource}
		if len(cell.sources) > 0 {
			meta["sources"] = cell.sources
		}
		ch, err := workbook.SetExternalCell(ctx, tx, c.WorkspaceID, id, cell.rowID, leadOf[cell.rowID], colID, cell.value, externalCellSource, meta)
		if err != nil {
			return "", err
		}
		if ch {
			changed++
		}
	}
	return dumps(pyjson.NewObj("status", "updated", "workbook_id", id, "column_id", colID,
		"cells_written", int64(len(cells)), "changed", int64(changed))), nil
}
