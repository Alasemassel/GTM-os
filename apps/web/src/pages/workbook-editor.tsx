import { useState, useEffect } from "react"
import { useParams } from "react-router-dom"
import { useProviders, useWorkbookViews } from "@/lib/workbook-hooks"
import type { AiColumnPreset } from "@/lib/workbook-api"
import { fetchAiColumnPresets } from "@/lib/workbook-api"
import { ArrowLeft, Loader2, AlertCircle, RefreshCw } from "lucide-react"
import { runNeedsAttention } from "@/lib/workbook-outcomes"
import { Button } from "@/components/ui/button"
import { WorkbookSelectionBar } from "@/components/workbooks/selection-bar"
import "@/components/workbooks/column-settings.css"
import "@/components/workbooks/workbook-toolbar.css"
import { selectedWorkbookRowIds } from "@/lib/workbook-selection"
import { ActivityDrawer } from "@/components/activity-drawer"
import { CsvImportDialog } from "@/components/csv-import-dialog"
import { toast } from "@/lib/notify"
import { publicDemo } from "./workbook-editor/table-features"
import type { WorkbookEditorProps } from "./workbook-editor/table-features"
import { useWorkbookEditorState } from "./workbook-editor/use-editor-state"
import { useWorkbookEditorGrid } from "./workbook-editor/use-editor-grid"
import type { WorkbookEditorView } from "./workbook-editor/view"
import { WorkbookToolbar } from "./workbook-editor/toolbar"
import { WorkbookGrid } from "./workbook-editor/grid"
import { ColumnMenus } from "./workbook-editor/column-menus"
import { ColumnConfigPanel } from "./workbook-editor/column-config-panel"
import { WorkbookStatusBar } from "./workbook-editor/status-bar"

/**
 * Workbook Editor — Hybrid model.
 *
 * Rows are leads from the DB. Columns show lead fields + enrichment overlays.
 * Edits to lead_field columns write back to the Lead record.
 * AI/enrichment columns show overlay data.
 */

// ── Main Editor Page ─────────────────────────────────────────────────────

export default function WorkbookEditorPage() {
  const { id } = useParams<{ id: string }>()
  // React Router reuses this route when switching books. Never carry a selection,
  // view, pending dialog or placeholder rows into a different workbook.
  if (publicDemo) return <WorkbookEditor id="global-100" />
  return <LiveWorkbookEditor key={id} id={id!} />
}

// The snapshot grid needs neither provider discovery nor live column presets.
function LiveWorkbookEditor({ id }: { id: string }) {
  const { data: providersData } = useProviders()
  const { data: viewsData } = useWorkbookViews(id)
  const [aiPresets, setAiPresets] = useState<AiColumnPreset[]>([])
  useEffect(() => { fetchAiColumnPresets().then(d => setAiPresets(d.presets || [])).catch(() => {}) }, [])
  return <WorkbookEditor id={id} availableProviders={providersData?.providers} views={viewsData?.views} aiPresets={aiPresets} />
}

function WorkbookEditor(props: WorkbookEditorProps) {
  const state = useWorkbookEditorState(props)
  const grid = useWorkbookEditorGrid(state)
  const s0 = { ...state, ...grid }
  const { id, navigate, activeViewId, deferredGlobalFilter, isLoading, isFetching, error, refetch,
    scopeChanging, importLeadsMut, deleteMut, deleteMatchingMut, connectorRunsData, connected,
    tableContainerRef, csvImportDraft, setCsvImportDraft, rowSelection, setRowSelection, allMatchingSelected,
    setAllMatchingSelected, activityOpen, setActivityOpen, activityTriggerRef, exportingCsv, queryTotalRows,
    workbook, rows, columns, activeView, table, selectedCount, handleExportSelected, handleDeleteSelected,
    handleExport } = s0
  // ── Loading / Error ────────────────────────────────────────────────────

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-full">
        <Loader2 className="size-6 animate-spin text-primary" />
      </div>
    )
  }

  if (error || !workbook) {
    const status = (error as (Error & { status?: number }) | null)?.status
    const notFound = status === 404 || status === 403 || (!error && !workbook)
    return (
      <div className="flex flex-col items-center justify-center h-full gap-3">
        <AlertCircle className="size-8 text-destructive" />
        <p className="text-sm text-muted-foreground">
          {notFound ? "Workbook not found or you don't have access" : "Couldn't load this workbook"}
        </p>
        <div className="flex items-center gap-3">
          {!notFound && (
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              <RefreshCw /> Retry
            </Button>
          )}
          {!publicDemo && <Button variant="ghost" size="sm" onClick={() => navigate("/workbooks")}>
            <ArrowLeft /> Back to workbooks
          </Button>}
        </div>
      </div>
    )
  }

  const isRunning = workbook.status === "running"
  const emailReviewBusy = scopeChanging || isFetching || (!!activeViewId && !activeView)
  const connectorRun = connectorRunsData?.runs[0]
  const connectorActive = connectorRun?.status === "pending" || connectorRun?.status === "running" || connectorRun?.status === "retrying"
  const filterDesc = workbook.filter_criteria
    ? Object.entries(workbook.filter_criteria).filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`).join(", ")
    : ""

  const view: WorkbookEditorView = { ...s0, workbook, isRunning, emailReviewBusy, connectorRun, connectorActive, filterDesc }

  return (
    <div className="workbook-editor flex flex-col h-full overflow-hidden">
      {runNeedsAttention(workbook.status) && <div role="alert" className="flex items-start gap-2 border-b border-destructive/30 bg-background px-3 py-3 text-sm shrink-0">
        <AlertCircle aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-destructive" />
        <div><p className="font-medium">Run needs attention</p>
          <p className="text-muted-foreground">{workbook.status === "failed" ? "The run failed." : "Some cells ended in errors."} Open Run history and inspect cell errors before retrying. Successful cells may remain; avoid re-sending completed outputs.</p>
        </div>
      </div>}
      {/* ── Selection Toolbar ─────────────────────────────────────────── */}
      <WorkbookSelectionBar count={selectedCount} visibleCount={table.getSelectedRowModel().rows.length}
        matchingCount={queryTotalRows} allMatching={allMatchingSelected}
        busy={scopeChanging || isFetching || deleteMut.isPending || deleteMatchingMut.isPending}
        exportDisabled={exportingCsv} finalFocus={tableContainerRef}
        onSelectAll={() => { setAllMatchingSelected(true); setRowSelection({}) }}
        onClear={() => { setRowSelection({}); setAllMatchingSelected(false) }}
        onExport={allMatchingSelected ? handleExport : handleExportSelected}
        getDeleteScope={() => allMatchingSelected
          ? { kind: "matching", count: queryTotalRows, viewId: activeViewId, search: deferredGlobalFilter }
          : { kind: "rows", rowIds: selectedWorkbookRowIds(rowSelection) }}
        onDelete={handleDeleteSelected} />

      <WorkbookToolbar s={view} />

      <WorkbookGrid s={view} />

      <ColumnMenus s={view} />
      <ColumnConfigPanel s={view} />

      {csvImportDraft && (
        <CsvImportDialog
          draft={csvImportDraft}
          columns={columns}
          importing={importLeadsMut.isPending}
          onClose={() => { if (!importLeadsMut.isPending) setCsvImportDraft(null) }}
          onImport={async options => {
            try {
              const result = await importLeadsMut.mutateAsync(options)
              const duplicateNote = result.skipped_duplicates
                ? ` · ${result.skipped_duplicates} duplicate${result.skipped_duplicates === 1 ? "" : "s"} skipped`
                : ""
              const columnNote = result.columns_added.length
                ? ` · ${result.columns_added.length} column${result.columns_added.length === 1 ? "" : "s"} added`
                : ""
              toast.success(`Imported ${result.added} row${result.added === 1 ? "" : "s"}${duplicateNote}${columnNote}`)
              setCsvImportDraft(null)
            } catch (error) {
              toast.error(error instanceof Error ? error.message : "CSV import failed")
            }
          }}
        />
      )}

      {/* ── Activity Drawer (slides up from status bar) ─────────────── */}
      {!publicDemo && <ActivityDrawer
        key={id}
        rows={rows}
        columns={columns}
        connected={connected}
        isOpen={activityOpen}
        onToggle={() => { setActivityOpen(!activityOpen); if (activityOpen) activityTriggerRef.current?.focus() }}
      />}

      <WorkbookStatusBar s={view} />
    </div>
  )
}
