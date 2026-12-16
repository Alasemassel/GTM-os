package mcp

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

func TestSetCellsIsACataloguedWriteTool(t *testing.T) {
	r := BuildRegistry(Deps{})
	wt, ok := r.Writes["set_cells"]
	if !ok || wt.Capability != CapWorkbooksWrite {
		t.Fatalf("set_cells registered as %+v", wt)
	}
}

func TestSetCellsNeedsRecordsRead(t *testing.T) {
	c := Ctx{WorkspaceID: "ws", Capabilities: capSet(CapWorkbooksWrite)}
	if got, _ := setCells(context.Background(), nil, c, Args{}); !strings.Contains(got, "records:read") {
		t.Fatalf("without records:read: %q", got)
	}
	s := NewServer(Deps{Cfg: Config{WriteEnabled: true}}, BuildRegistry(Deps{}))
	listed := func(c Ctx) bool {
		raw, _ := json.Marshal(s.List(c))
		return strings.Contains(string(raw), `set_cells`)
	}
	if listed(c) || !listed(Ctx{Capabilities: capSet(CapWorkbooksWrite, CapRecordsRead)}) {
		t.Fatal("set_cells must be listed only with workbooks:write and records:read")
	}
}

// Argument errors are returned before the transaction is touched (nil tx).
func TestSetCellsArgumentValidation(t *testing.T) {
	cell := func(kv ...any) map[string]any {
		m := map[string]any{}
		for i := 0; i < len(kv); i += 2 {
			m[kv[i].(string)] = kv[i+1]
		}
		return m
	}
	many := make([]any, 101)
	for i := range many {
		many[i] = cell("row_id", float64(i+1), "value", "x")
	}
	base := func(cells any) Args { return Args{"workbook_id": "w", "column_id": "hq", "cells": cells} }
	for _, tc := range []struct {
		args Args
		want string
	}{
		{Args{"column_id": "hq", "cells": []any{}}, "workbook_id is required"},
		{Args{"workbook_id": "w", "cells": []any{}}, "column_id is required"},
		{base(nil), "cells must be an array"},
		{base([]any{}), "1 to 100"},
		{base(many), "1 to 100"},
		{base([]any{"x"}), "each cell must be an object"},
		{base([]any{cell("value", "x")}), "row_id must be a positive integer"},
		{base([]any{cell("row_id", float64(0), "value", "x")}), "row_id must be a positive integer"},
		{base([]any{cell("row_id", 1.5, "value", "x")}), "row_id must be a positive integer"},
		{base([]any{cell("row_id", float64(1))}), "value must be a string"},
		{base([]any{cell("row_id", float64(1), "value", strings.Repeat("v", 10001))}), "at most 10000"},
		{base([]any{cell("row_id", float64(1), "value", "x", "sources", []any{"http://a.test"})}), "https URLs"},
		{base([]any{cell("row_id", float64(1), "value", "x", "sources", []any{1})}), "sources must be a list"},
		{base([]any{cell("row_id", float64(1), "value", "a"), cell("row_id", float64(1), "value", "b")}), "appears twice"},
	} {
		got, err := setCells(context.Background(), nil, Ctx{WorkspaceID: "ws", Capabilities: AllCaps}, tc.args)
		if err != nil || !strings.Contains(got, tc.want) || !strings.Contains(got, `"error"`) {
			t.Errorf("%v: %q %v, want %q", tc.args, got, err, tc.want)
		}
	}
}
