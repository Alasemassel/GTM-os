import { Trash2, ArrowUp, ArrowDown, EyeOff, Pencil, Settings, Zap, RefreshCw } from "lucide-react"
import { DeleteColumnDialog } from "@/components/workbooks/delete-column-dialog"
import { Dialog, Button as DesignButton, Input as DesignInput } from "@/design-system/primitives"
import type { WorkbookEditorView } from "./view"

export function ColumnMenus({ s }: { s: WorkbookEditorView }) {
  const { id, deleteColumnScope, setDeleteColumnScope, renameSave, renameSubmitting, tableContainerRef, ctxMenu,
    setCtxMenu, setConfigPanelColId, renamingColId, setRenamingColId, renameValue, setRenameValue, columns,
    table, handleDeleteColumn, handleHideColumn, handleRenameColumn, handleRenameSubmit, handleRunSingleColumn,
    handleForceRunColumn } = s
  return (
    <>
      {/* ── Column Context Menu ─────────────────────────────────────── */}
      {ctxMenu && (() => {
        const col = columns.find(c => c.id === ctxMenu.colId)
        if (!col) return null
        const tableCol = table.getColumn(ctxMenu.colId)
        const isEnrichable = ["enrichment", "waterfall", "ai_formula", "output", "research"].includes(col.type)
        return (
          <div
            className="fixed z-[100] min-w-[180px] rounded-lg border bg-card shadow-xl py-1 animate-in fade-in zoom-in-95 duration-150"
            style={{ left: ctxMenu.x, top: ctxMenu.y }}
            onClick={e => e.stopPropagation()}
          >
            <div className="px-3 py-1.5 text-xs font-medium text-muted-foreground uppercase tracking-wide">{col.name}</div>
            <button
              onClick={() => handleRenameColumn(ctxMenu.colId)}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
            >
              <Pencil className="size-3.5" /> Rename
            </button>
            <button
              onClick={() => { setConfigPanelColId(ctxMenu.colId); setCtxMenu(null) }}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
            >
              <Settings className="size-3.5" /> Configure
            </button>
            <div className="h-px bg-border mx-2 my-1" />
            <button
              onClick={() => { tableCol?.toggleSorting(false); setCtxMenu(null) }}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
            >
              <ArrowUp className="size-3.5" /> Sort Ascending
            </button>
            <button
              onClick={() => { tableCol?.toggleSorting(true); setCtxMenu(null) }}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
            >
              <ArrowDown className="size-3.5" /> Sort Descending
            </button>
            {isEnrichable && (
              <>
                <div className="h-px bg-border mx-2 my-1" />
                <button
                  onClick={() => handleRunSingleColumn(ctxMenu.colId)}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-[var(--gtm-link)] hover:bg-blue-500/10 transition-colors"
                >
                  <Zap className="size-3.5" /> Run This Column
                </button>
                <button
                  onClick={() => handleForceRunColumn(ctxMenu.colId)}
                  title="Re-run every cell, bypassing success-skip gates (output columns re-push)"
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-[var(--gtm-warning)] hover:bg-amber-500/10 transition-colors"
                >
                  <RefreshCw className="size-3.5" /> Re-run Column (force)
                </button>
              </>
            )}
            <div className="h-px bg-border mx-2 my-1" />
            <button
              onClick={() => handleHideColumn(ctxMenu.colId)}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-muted transition-colors"
            >
              <EyeOff className="size-3.5" /> Hide Column
            </button>
            <div className="h-px bg-border mx-2 my-1" />
            <button
              onClick={() => handleDeleteColumn(ctxMenu.colId)}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-destructive hover:bg-destructive/10 transition-colors"
            >
              <Trash2 className="size-3.5" /> Delete Column
            </button>
          </div>
        )
      })()}

      {/* ── Inline Rename Overlay ────────────────────────────────────── */}
      {deleteColumnScope && <DeleteColumnDialog workbookId={id!} column={deleteColumnScope}
        onClose={() => setDeleteColumnScope(null)} finalFocus={tableContainerRef} />}
      {renamingColId && (() => {
        const col = columns.find(c => c.id === renamingColId)
        if (!col) return null
        return (
          <Dialog.Root open onOpenChange={(open, details) => {
            if (renameSubmitting.current) { details.cancel(); return }
            if (!open) setRenamingColId(null)
          }}>
            <Dialog.Popup size="sm" finalFocus={() => {
              const header = Array.from(tableContainerRef.current?.querySelectorAll<HTMLElement>("th[data-col-id]") || [])
                .find(element => element.dataset.colId === col.id)
              return header?.querySelector<HTMLElement>("[data-column-settings-trigger]") || tableContainerRef.current
            }}>
              <Dialog.Header><Dialog.Title>Rename column</Dialog.Title></Dialog.Header>
              <Dialog.Body>
              <label htmlFor="rename-column-name" className="text-xs font-medium">Column name</label>
              <DesignInput id="rename-column-name" disabled={renameSave.isPending}
                value={renameValue}
                onChange={e => setRenameValue(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); void handleRenameSubmit() } }}
              />
              {renameSave.isError && <p role="alert" className="mt-2 text-xs text-destructive">{renameSave.error.message} Your draft is kept. Retry, or cancel and refresh the workbook before reviewing another edit.</p>}
              </Dialog.Body>
              <Dialog.Footer>
                <Dialog.Close render={<DesignButton disabled={renameSave.isPending} />}>Cancel</Dialog.Close>
                <DesignButton onClick={() => void handleRenameSubmit()} disabled={!renameValue.trim() || renameSave.isPending}>{renameSave.isPending ? "Saving…" : "Rename"}</DesignButton>
              </Dialog.Footer>
            </Dialog.Popup>
          </Dialog.Root>
        )
      })()}

    </>
  )
}
