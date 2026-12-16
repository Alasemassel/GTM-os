//go:build integration

package mcp

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

// seedCells adds a workbook with an input column and an AI column and two rows
// to each workspace of the read-more env; returns the row ids per workspace.
func seedCells(t *testing.T, e *readMoreEnv) map[string][]int32 {
	t.Helper()
	ids := map[string][]int32{}
	for _, ws := range []string{e.ws, e.other} {
		if err := e.d.RunInWorkspace(context.Background(), ws, func(tx pgx.Tx) error {
			if _, err := tx.Exec(context.Background(), `INSERT INTO workbooks (id, name, workspace_id, status, columns_config)
			   VALUES ($1::text||'-wbc', 'Cells', $1::text, 'complete',
			   '[{"id":"company","name":"Company","type":"lead_field"},{"id":"hq","name":"HQ research","type":"ai"}]'::jsonb)`, ws); err != nil {
				return err
			}
			rows, err := tx.Query(context.Background(), `INSERT INTO workbook_rows (workbook_id, workspace_id, position, data, enrichments)
			   VALUES ($1::text||'-wbc', $1::text, 0, '{"company":"Acme"}', '{}'), ($1::text||'-wbc', $1::text, 1, '{"company":"Globex"}', '{}')
			   RETURNING id`, ws)
			if err != nil {
				return err
			}
			for rows.Next() {
				var id int32
				if err := rows.Scan(&id); err != nil {
					return err
				}
				ids[ws] = append(ids[ws], id)
			}
			return rows.Err()
		}); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		for _, ws := range []string{e.ws, e.other} {
			_ = e.d.RunInWorkspace(context.Background(), ws, func(tx pgx.Tx) error {
				for _, q := range []string{`DELETE FROM workbook_enrichments`, `DELETE FROM workbook_rows`} {
					_, _ = tx.Exec(context.Background(), q+` WHERE workspace_id=$1`, ws)
				}
				return nil
			})
		}
	})
	return ids
}

func (e *readMoreEnv) setCells(t *testing.T, ws string, a Args) map[string]any {
	t.Helper()
	var text string
	if err := e.d.RunInWorkspace(context.Background(), ws, func(tx pgx.Tx) error {
		var err error
		text, err = setCells(context.Background(), tx, Ctx{WorkspaceID: ws, Capabilities: AllCaps}, a)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	var out map[string]any
	if err := json.Unmarshal([]byte(text), &out); err != nil {
		t.Fatalf("%q: %v", text, err)
	}
	return out
}

func TestSetCellsWritesCellsTheGridReads(t *testing.T) {
	e := newReadMoreEnv(t)
	ids := seedCells(t, e)
	wb := e.ws + "-wbc"
	cells := []any{
		map[string]any{"row_id": float64(ids[e.ws][0]), "value": "Paris, France", "sources": []any{"https://acme.test/about"}},
		map[string]any{"row_id": float64(ids[e.ws][1]), "value": "London, UK"},
	}
	out := e.setCells(t, e.ws, Args{"workbook_id": wb, "column_id": "hq", "cells": cells})
	if out["status"] != "updated" || out["cells_written"].(float64) != 2 || out["changed"].(float64) != 2 {
		t.Fatalf("set_cells: %v", out)
	}
	// Same values again: written, nothing changed.
	if again := e.setCells(t, e.ws, Args{"workbook_id": wb, "column_id": "hq", "cells": cells}); again["changed"].(float64) != 0 {
		t.Fatalf("rewrite: %v", again)
	}
	got := e.call(t, "get_workbook_rows", Args{"workbook_id": wb})
	if got["total"].(float64) != 2 || len(got["columns"].([]any)) != 2 {
		t.Fatalf("get_workbook_rows: %v", got)
	}
	raw, _ := json.Marshal(got["rows"])
	for _, want := range []string{`"value":"Paris, France"`, `"status":"complete"`, `"provider":"mcp"`, `"value":"London, UK"`} {
		if !strings.Contains(string(raw), want) {
			t.Fatalf("rows missing %s: %s", want, raw)
		}
	}
	var meta string
	if err := e.d.RunInWorkspace(context.Background(), e.ws, func(tx pgx.Tx) error {
		return tx.QueryRow(context.Background(), `SELECT cell_metadata::text FROM workbook_enrichments
		   WHERE workbook_id=$1 AND column_id='hq' AND value='Paris, France'`, wb).Scan(&meta)
	}); err != nil || !strings.Contains(meta, "https://acme.test/about") {
		t.Fatalf("cell_metadata %q %v", meta, err)
	}
}

func TestSetCellsRefusals(t *testing.T) {
	e := newReadMoreEnv(t)
	ids := seedCells(t, e)
	wb := e.ws + "-wbc"
	one := func(row int32) []any { return []any{map[string]any{"row_id": float64(row), "value": "x"}} }
	for _, tc := range []struct {
		name string
		args Args
		want string
	}{
		{"other workspace's workbook", Args{"workbook_id": e.other + "-wbc", "column_id": "hq", "cells": one(ids[e.other][0])}, "Workbook not found"},
		{"other workspace's row", Args{"workbook_id": wb, "column_id": "hq", "cells": one(ids[e.other][0])}, "not found in this workbook"},
		{"unknown column", Args{"workbook_id": wb, "column_id": "nope", "cells": one(ids[e.ws][0])}, "Column not found"},
		{"input column", Args{"workbook_id": wb, "column_id": "company", "cells": one(ids[e.ws][0])}, "cannot be set"},
		{"running workbook", Args{"workbook_id": e.ws + "-wb1", "column_id": "email", "cells": one(ids[e.ws][0])}, "is running"},
	} {
		if out := e.setCells(t, e.ws, tc.args); !strings.Contains(out["error"].(string), tc.want) {
			t.Errorf("%s: %v", tc.name, out)
		}
	}
	// The other workspace's rows are untouched and invisible.
	if got := e.call(t, "get_workbook_rows", Args{"workbook_id": e.other + "-wbc"}); got["error"] != "Workbook not found" {
		t.Fatalf("cross-workspace read: %v", got)
	}
}
