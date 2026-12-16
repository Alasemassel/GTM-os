package workbook

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
)

// SetExternalCell writes a complete cell produced outside the run executor (an
// MCP agent) through the same path as a run: workbook_enrichments plus the
// row overlay the grid reads. The caller owns the workspace transaction and has
// checked that the row and column belong to the workbook. meta lands in
// cell_metadata. It reports whether the value changed.
//
// ponytail: on_row_changed automations are not fired for these writes; queue
// the returned change like runState.queueChange if agents need to trigger them.
func SetExternalCell(ctx context.Context, tx pgx.Tx, ws, wb string, rowID, leadID int32, columnID, value, provider string, meta map[string]any) (changed bool, err error) {
	change, err := writeEnrichment(ctx, gen.New(tx), cellWrite{WorkspaceID: ws, WorkbookID: wb, LeadID: leadID, RowID: rowID,
		ColumnID: columnID, Value: &value, Status: "complete", Provider: &provider, Meta: meta})
	return change != nil, err
}
