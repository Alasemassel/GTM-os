import { ArrowLeft, Download, Upload, Loader2, X, Filter, Search, Eye, ChevronDown, Zap, Columns3, MailCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import { WorkbookViewBar } from "@/components/workbook-view-bar"
import { WorkbookRunReview } from "@/components/workbooks/run-review"
import { WorkbookRunHistory } from "@/components/workbooks/run-history"
import { WorkbookShortcuts } from "@/components/workbooks/grid-shortcuts"
import { Dialog, Button as DesignButton } from "@/design-system/primitives"
import { publicDemo } from "./table-features"
import { CostChip, EmailQualityReview } from "./toolbar-parts"
import type { WorkbookEditorView } from "./view"

export function WorkbookToolbar({ s }: { s: WorkbookEditorView }) {
  const { id, navigate, searchParams, activeViewId, globalFilter, setGlobalFilter, deferredGlobalFilter,
    isFetching, refetch, scopeChanging, runMut, fileInputRef, moreActions, setMoreActions, showSourcePanel,
    setShowSourcePanel, sourcePanelTab, SourceEnginePanel, sourcePanelLoading, openSourcePanel,
    allMatchingSelected, sorting, hiddenColumns, setHiddenColumns, showColumnVisibility,
    setShowColumnVisibility, exportingCsv, reviewCell, setSelectionAnchor, queryTotalRows,
    displayedWorkbookPage, workbook, rows, columns, activeView, resetScope, handleSelectView, emailColumns,
    table, selectedCount, focusGridCell, handleCSVImport, handleExport, isRunning, emailReviewBusy, filterDesc } = s
  return (
    <>
      {/* ── Toolbar ─────────────────────────────────────────────────────── */}
      <div className="workbook-toolbar">
        {!publicDemo && <button
          onClick={() => navigate("/workbooks")}
          aria-label="Back to workbooks" className="size-8 inline-flex items-center justify-center rounded-md hover:bg-muted transition-colors"
        >
          <ArrowLeft className="size-4" />
        </button>}

        <div className="workbook-toolbar-heading">
          <h1 tabIndex={-1} data-page-title title={workbook.name} className="text-lg font-semibold truncate">{workbook.name}</h1>
          {publicDemo && <p className="text-xs text-muted-foreground">Read-only · {workbook.description} Sorts apply to this page.</p>}
          {!scopeChanging && rows.length > 0 && (
            <a href="#workbook-grid" className="gtm-skip-link" onClick={event => {
              event.preventDefault()
              setSelectionAnchor(null)
              focusGridCell(0, 2)
            }}>Skip to first row</a>
          )}
          {filterDesc && <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <Filter aria-hidden="true" className="size-3 shrink-0" />
            <span className="truncate" title={filterDesc}>{filterDesc}</span>
          </div>}
        </div>

        {/* Saved views: switcher + filter builder */}
        {!publicDemo && <WorkbookViewBar
          workbookId={id!}
          columns={columns}
          activeViewId={activeViewId}
          onSelectView={handleSelectView}
          sorting={sorting}
          hiddenColumns={hiddenColumns}
        />}

        {/* Search Bar */}
        <div className="workbook-search relative">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 size-4 text-muted-foreground pointer-events-none" />
          <input
            type="text"
            aria-label="Search rows"
            maxLength={publicDemo ? 200 : undefined}
            placeholder="Search"
            value={globalFilter}
            onChange={e => { setGlobalFilter(e.target.value); resetScope() }}
            className="h-8 w-44 pl-8 pr-6 rounded-md border bg-background text-sm focus:outline-none focus:ring-1 focus:ring-primary/50 placeholder:text-muted-foreground"
          />
          {globalFilter && (
            <button
              onClick={() => { setGlobalFilter(""); resetScope() }}
              aria-label="Clear row search"
              className="absolute right-1.5 top-1/2 -translate-y-1/2 p-0.5 rounded hover:bg-muted"
            >
              <X className="size-3 text-muted-foreground" />
            </button>
          )}
        </div>

        {/* Column Visibility Toggle */}
        {hiddenColumns.size > 0 && (
          <div className="relative">
            <button
              onClick={() => setShowColumnVisibility(!showColumnVisibility)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded text-xs text-muted-foreground hover:bg-muted transition-colors"
            >
              <Columns3 className="size-3" />
              {hiddenColumns.size} hidden
              <ChevronDown className="size-2.5" />
            </button>
            {showColumnVisibility && (
              <div className="absolute right-0 top-7 z-50 w-52 rounded-lg border bg-card shadow-xl py-1 animate-in fade-in zoom-in-95 duration-150">
                <div className="px-3 py-1.5 text-xs text-muted-foreground font-medium uppercase tracking-wide">Hidden Columns</div>
                {[...hiddenColumns].map(colId => {
                  const col = columns.find(c => c.id === colId)
                  if (!col) return null
                  return (
                    <button
                      key={colId}
                      onClick={() => {
                        setHiddenColumns(prev => {
                          const next = new Set(prev)
                          next.delete(colId)
                          return next
                        })
                      }}
                      className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
                    >
                      <Eye className="size-3 text-muted-foreground" />
                      <span className="truncate">{col.name}</span>
                    </button>
                  )
                })}
                <div className="h-px bg-border mx-2 my-1" />
                <button
                  onClick={() => { setHiddenColumns(new Set()); setShowColumnVisibility(false) }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-primary hover:bg-muted transition-colors"
                >
                  <Eye className="size-3" /> Show All
                </button>
              </div>
            )}
          </div>
        )}

        {/* Actions */}
        <div className="workbook-toolbar-actions" role="group" aria-label="Workbook actions" data-expanded={moreActions}>
          {!publicDemo && <>
          <Button className="workbook-more" variant="ghost" aria-expanded={moreActions}
            onClick={() => setMoreActions(value => !value)}>
            {moreActions ? "Less" : "More"} <ChevronDown aria-hidden="true" />
          </Button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv"
            onChange={handleCSVImport}
            className="hidden"
          />
          <Button
            variant="ghost"
            onClick={() => fileInputRef.current?.click()}
            className="workbook-secondary"
            title="Import a CSV or Clay table export"
          >
            <Upload />
            Import
          </Button>
          </>}

          <Button
            variant="ghost"
            onClick={handleExport}
            disabled={exportingCsv || scopeChanging || (publicDemo && !queryTotalRows)}
            className={publicDemo ? undefined : "workbook-secondary"}
            title={publicDemo ? "Export every row matching the current search" : "Export every row matching the current search and saved view"}
          >
            {exportingCsv ? <Loader2 className="animate-spin" /> : <Download />}
            {exportingCsv ? "Exporting…" : publicDemo ? "Export CSV" : "Export"}
          </Button>

          {!publicDemo && <>
          {emailColumns.length > 0 && <Dialog.Root>
            <Dialog.Trigger render={<DesignButton className="workbook-secondary" disabled={emailReviewBusy}
              startIcon={<MailCheck aria-hidden="true" className="size-4" />} />}>Email quality</Dialog.Trigger>
            <Dialog.Popup size="sm" finalFocus={() => {
              const target = reviewCell.current
              reviewCell.current = null
              if (!target) return true
              const row = table.getRowModel().rows.findIndex(r => r.index === target.index)
              const column = table.getVisibleLeafColumns().findIndex(c => c.id === target.column)
              if (row < 0 || column < 0) return true
              setSelectionAnchor(null)
              focusGridCell(row, column)
              return false
            }}>
              <EmailQualityReview columns={emailColumns} page={displayedWorkbookPage}
                rows={selectedCount ? table.getSelectedRowModel().rows : table.getRowModel().rows}
                selected={!!selectedCount || allMatchingSelected} busy={emailReviewBusy}
                onVisit={(index, column) => { reviewCell.current = { index, column } }} />
            </Dialog.Popup>
          </Dialog.Root>}

          <CostChip workbookId={id!} isRunning={isRunning} viewId={activeViewId} search={deferredGlobalFilter} onClick={() => openSourcePanel("cost")} />

          <Button
            variant="outline"
            onClick={() => openSourcePanel("source")}
            disabled={sourcePanelLoading}
            aria-busy={sourcePanelLoading}
            className="workbook-secondary"
            title="Source leads, set a budget, make this workbook living"
          >
            {sourcePanelLoading ? <Loader2 className="animate-spin" /> : <Zap />}
            {sourcePanelLoading ? "Loading Source Engine…" : "Source Engine"}
          </Button>
          {SourceEnginePanel && <SourceEnginePanel
            workbookId={id!}
            initialTab={sourcePanelTab}
            open={showSourcePanel}
            onOpenChange={setShowSourcePanel}
            onChanged={() => refetch()}
          />}

          <WorkbookRunReview key={id} workbookId={id!} initiallyOpen={searchParams.get("review")==="1"} viewId={activeViewId}
            viewName={activeView?.name || (activeViewId ? "Selected view unavailable" : "All rows")} search={deferredGlobalFilter}
            running={isRunning} busy={isFetching || runMut.isPending || scopeChanging || (!!activeViewId && !activeView)}
            outputColumns={columns.filter(column => column.type === "output").map(column => column.name)}
            columnNames={Object.fromEntries(columns.map(column => [column.id, column.name]))} />
          <WorkbookRunHistory key={`history-${id}`} workbookId={id!} />
          <WorkbookShortcuts />
          </>}
        </div>
      </div>
    </>
  )
}
