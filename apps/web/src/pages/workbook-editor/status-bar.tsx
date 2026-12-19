import { loadedCellProgress, isExecutableColumn } from "@/lib/workbook-progress"
import { Loader2, ChevronDown, ChevronUp } from "lucide-react"
import { publicDemo } from "./table-features"
import type { WorkbookEditorView } from "./view"

export function WorkbookStatusBar({ s }: { s: WorkbookEditorView }) {
  const { workbookPage, workbookPageSize, data, isFetching, connected, activityOpen, setActivityOpen,
    activityTriggerRef, queryTotalRows, totalPages, displayedWorkbookPage, changeWorkbookPage, workbook, rows,
    columns, activeView, connectorRun, connectorActive } = s
  return (
    <>
      {/* ── Status Bar ───────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-1 border-t text-xs text-muted-foreground bg-muted/30 shrink-0">
        <div className="flex flex-wrap items-center gap-3 min-w-0">
          <span className="tabular-nums">
            {totalPages > 1 && `${(displayedWorkbookPage - 1) * workbookPageSize + 1}–${Math.min(displayedWorkbookPage * workbookPageSize, queryTotalRows)} of `}{queryTotalRows} {queryTotalRows === 1 ? "row" : "rows"}
            {queryTotalRows !== (data?.total_rows ?? 0) && (
              <span className="text-primary/70"> · {data?.total_rows ?? 0} total{activeView ? ` · view “${activeView.name}”` : ""}</span>
            )}
          </span>
          {totalPages > 1 && (
            <span className="inline-flex items-center overflow-hidden rounded border bg-background">
              <button
                type="button"
                aria-label="Previous workbook page"
                disabled={workbookPage <= 1 || isFetching}
                onClick={() => changeWorkbookPage(workbookPage - 1)}
                className="px-2 py-0.5 hover:bg-muted disabled:opacity-40"
              >‹</button>
              <span className="border-x px-2 py-0.5 tabular-nums">{isFetching ? "Loading…" : `Page ${workbookPage} / ${totalPages}`}</span>
              <button
                type="button"
                aria-label="Next workbook page"
                disabled={workbookPage >= totalPages || isFetching}
                onClick={() => changeWorkbookPage(workbookPage + 1)}
                className="px-2 py-0.5 hover:bg-muted disabled:opacity-40"
              >›</button>
            </span>
          )}
          <span>{columns.length} {columns.length === 1 ? "column" : "columns"}</span>
          {columns.filter(c => c.type === "waterfall" || c.type === "enrichment").length > 0 && (
            <>
              <span className="text-border">│</span>
              <span>{columns.filter(c => c.type === "waterfall" || c.type === "enrichment").length} enrichment</span>
            </>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3 min-w-0 max-w-full">
          {connected && (
            <span className="inline-flex items-center gap-1 text-[var(--gtm-success)]">
              <span className="size-1.5 rounded-full bg-emerald-400" />
              Live
            </span>
          )}
          {connectorActive && connectorRun && (() => {
            const pct = connectorRun.requested_count > 0
              ? Math.min(100, Math.round((connectorRun.fetched_count / connectorRun.requested_count) * 100))
              : 0
            return (
              <span className="inline-flex items-center gap-2 text-[var(--gtm-link)]" title={`Page ${connectorRun.pages_fetched} · ${connectorRun.connector}`}>
                <Loader2 className="size-3 animate-spin" />
                <span className="capitalize">{connectorRun.connector}</span>
                <span className="tabular-nums">{connectorRun.fetched_count}/{connectorRun.requested_count} {connectorRun.requested_count === 1 ? "row" : "rows"}</span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-16 h-1.5 rounded-full bg-muted overflow-hidden">
                    <span className="block h-full rounded-full bg-blue-400 transition-all duration-300" style={{ width: `${pct}%` }} />
                  </span>
                  <span className="tabular-nums">{pct}%</span>
                </span>
              </span>
            )
          })()}
          {workbook?.status === "running" && !connectorActive && (() => {
            const { total: totalCells, complete, errors, skipped, running } = loadedCellProgress(rows, columns)
            const pct = totalCells > 0 ? Math.round(((complete + errors + skipped) / totalCells) * 100) : 0
            return (
              <span className="inline-flex flex-wrap items-center gap-2 text-[var(--gtm-link)] max-w-full">
                <Loader2 className="size-3 animate-spin" />
                <span className="tabular-nums">Loaded cells: {complete}/{totalCells} complete</span>
                {errors > 0 && <span className="text-[var(--gtm-danger)] tabular-nums">{errors} err</span>}
                {skipped > 0 && <span className="text-muted-foreground tabular-nums">{skipped} skipped</span>}
                {running > 0 && <span className="text-[var(--gtm-warning)] tabular-nums">{running} active</span>}
                <span className="inline-flex items-center gap-1">
                  <span className="w-16 h-1.5 rounded-full bg-muted overflow-hidden">
                    <span className="h-full rounded-full bg-blue-400 transition-all duration-300" style={{ width: `${pct}%` }} />
                  </span>
                  <span className="tabular-nums">{pct}% processed</span>
                </span>
              </span>
            )
          })()}
          {/* Activity drawer toggle — inline in status bar */}
          {!publicDemo && columns.some(c => isExecutableColumn(c.type)) && (
            <button
              className="activity-drawer-trigger"
              ref={activityTriggerRef}
              aria-expanded={activityOpen}
              aria-controls={activityOpen ? "workbook-activity-panel" : undefined}
              onClick={() => setActivityOpen(!activityOpen)}
              title={activityOpen ? "Collapse activity panel" : "Expand activity panel"}
            >
              {activityOpen ? <ChevronDown className="size-3" /> : <ChevronUp className="size-3" />}
              Activity
            </button>
          )}
        </div>
      </div>
    </>
  )
}
