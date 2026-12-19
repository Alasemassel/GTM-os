import { useState, useMemo, useCallback, useRef, useEffect, useDeferredValue } from "react"
import { useConfirm } from "@/components/dialog-provider"
import { useNavigate, useSearchParams } from "react-router-dom"
import { type ColumnDef, type CellContext, type RowSelectionState, type SortingState } from "@tanstack/react-table"
import { useWorkbook, useUpdateLeadField, useUpdateWorkbookRow, useBulkUpdateWorkbookRows, useImportLeads, useRunWorkbook, useDeleteWorkbookRows, useDeleteMatchingWorkbookRows, useWorkbookSocket, useRunCell, useConnectorRuns, useSaveWorkbookColumnWidth, useSaveWorkbookColumnSettings, useAddWorkbookColumn } from "@/lib/workbook-hooks"
import type { ColumnConfig, WorkbookLeadRow, WorkbookView } from "@/lib/workbook-api"
import { generateColumn } from "@/lib/workbook-api"
import { ExternalLink, ArrowUp, ArrowDown, Settings } from "lucide-react"
import { workbookEmailKind, workbookEmailResult } from "@/lib/workbook-email"
import { cellOutcome } from "@/lib/workbook-outcomes"
import { sortToSortingState } from "@/components/workbook-view-bar"
import { useColumnMovement } from "@/features/workbooks/use-column-movement"
import { normalizeWorkbookColumns } from "@/lib/workbook-columns"
import type { SourceEnginePanel as SourceEnginePanelType } from "@/components/source-engine-panel"
import { type CsvImportDraft } from "@/components/csv-import-dialog"
import { toast } from "@/lib/notify"
import { publicDemo } from "./table-features"
import type { WorkbookTableFeatures, WorkbookEditorProps } from "./table-features"
import { COL_TYPE_META, TYPED_FIELDS, CellContent, TypedCellValue, ColumnDragHandle } from "./cells"

export function useWorkbookEditorState({ id, availableProviders = [], views = [], aiPresets = [] }: WorkbookEditorProps) {
  const confirm = useConfirm()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const [workbookPage, setWorkbookPage] = useState(1)
  const [activeViewId, setActiveViewId] = useState<string | null>(null)
  const [globalFilter, setGlobalFilter] = useState("")
  const [workbookCursor, setWorkbookCursor] = useState<string | null>(null)
  const [cursorHistory, setCursorHistory] = useState<Array<string | null>>([])
  const deferredGlobalFilter = useDeferredValue(globalFilter)
  const workbookPageSize = publicDemo ? 25 : 1000
  const cursorMode = !publicDemo && !activeViewId
  const { data, isLoading, isFetching, isPlaceholderData, error, refetch } = useWorkbook(
    id!, workbookPageSize, workbookPage, activeViewId, deferredGlobalFilter, cursorMode, workbookCursor,
  )
  const scopeChanging = isPlaceholderData || globalFilter !== deferredGlobalFilter
  const [deleteColumnScope, setDeleteColumnScope] = useState<ColumnConfig | null>(null)
  const { mutate: saveColumnWidth } = useSaveWorkbookColumnWidth(id!)
  const settingsSave = useSaveWorkbookColumnSettings(id!)
  const addColumnMut = useAddWorkbookColumn(id!)
  const addingColumn = useRef(false)
  const persistNewColumn = async (column: Partial<ColumnConfig>) => {
    if (addingColumn.current) return false
    addingColumn.current = true
    try {
      await addColumnMut.mutateAsync(column)
      return true
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Failed to add column")
      return false
    } finally { addingColumn.current = false }
  }
  const renameSave = useSaveWorkbookColumnSettings(id!)
  const renameSubmitting = useRef(false)
  const renameFocus = useRef<{ columnId: string; name: string } | null>(null)
  const settingsSubmitting = useRef(false)
  const { mutateAsync: updateLeadField } = useUpdateLeadField(id!)
  const { mutateAsync: updateWorkbookRow } = useUpdateWorkbookRow(id!)
  const bulkUpdateWorkbookRows = useBulkUpdateWorkbookRows(id!)
  const importLeadsMut = useImportLeads(id!)
  const runMut = useRunWorkbook(id!)
  const deleteMut = useDeleteWorkbookRows(id!)
  const deleteMatchingMut = useDeleteMatchingWorkbookRows(id!)
  const { mutate: runCell, isPending: cellRunPending, variables: cellRunVariables } = useRunCell(id!)
  const liveWorkbookId = !publicDemo && data?.workbook ? id : undefined
  const { data: connectorRunsData } = useConnectorRuns(liveWorkbookId)
  // Only open the live socket once the workbook has actually loaded — a 404/403
  // workbook should never spawn a doomed WebSocket that just 403s in a loop.
  const { connected } = useWorkbookSocket(liveWorkbookId)
  const tableContainerRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [csvImportDraft, setCsvImportDraft] = useState<CsvImportDraft | null>(null)
  const [moreActions, setMoreActions] = useState(false)
  const [showSourcePanel, setShowSourcePanel] = useState(false)
  const [sourcePanelTab, setSourcePanelTab] = useState<"source" | "cost">("source")
  const [SourceEnginePanel, setSourceEnginePanel] = useState<typeof SourceEnginePanelType | null>(null)
  const [sourcePanelLoading, setSourcePanelLoading] = useState(false)
  const sourcePanelLoadingRef = useRef(false)
  const openSourcePanel = async (tab: "source" | "cost") => {
    setSourcePanelTab(tab)
    if (SourceEnginePanel) {
      setShowSourcePanel(true)
      return
    }
    if (sourcePanelLoadingRef.current) return
    sourcePanelLoadingRef.current = true
    setSourcePanelLoading(true)
    try {
      const module = await import("@/components/source-engine-panel")
      setSourceEnginePanel(() => module.SourceEnginePanel)
      setShowSourcePanel(true)
    } catch {
      toast.error("Source Engine could not load. Reload the page and try again.")
    } finally {
      sourcePanelLoadingRef.current = false
      setSourcePanelLoading(false)
    }
  }
  const [showColPicker, setShowColPicker] = useState(false)
  const [newColName, setNewColName] = useState("")
  const [newColType, setNewColType] = useState<"lead_field" | "ai_formula" | "waterfall" | "enrichment" | "output" | "research" | "http" | "formula">("lead_field")
  const [newColHttpUrl, setNewColHttpUrl] = useState("")
  const [newColHttpMethod, setNewColHttpMethod] = useState<"GET" | "POST">("GET")
  const [newColHttpExtract, setNewColHttpExtract] = useState("")
  const [newColHttpBody, setNewColHttpBody] = useState("")
  const [newColFormula, setNewColFormula] = useState("")
  const [newColLeadField, setNewColLeadField] = useState("")
  const [newColPrompt, setNewColPrompt] = useState("")
  const [newColCondition, setNewColCondition] = useState("")
  const [rowSelection, setRowSelection] = useState<RowSelectionState>({})
  const [allMatchingSelected, setAllMatchingSelected] = useState(false)
  const [sorting, setSorting] = useState<SortingState>([])
  const [hiddenColumns, setHiddenColumns] = useState<Set<string>>(new Set())
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; colId: string } | null>(null)
  const [configPanelColId, setConfigPanelColId] = useState<string | null>(null)
  const configTrigger = useRef<HTMLElement | null>(null)
  const [renamingColId, setRenamingColId] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState("")
  const [renameExpected, setRenameExpected] = useState("")
  const [newColProvider, setNewColProvider] = useState("")
  const [newColWaterfall, setNewColWaterfall] = useState<string[]>([])
  const [newColTargetField, setNewColTargetField] = useState("")
  // Output-column config
  const [newColDest, setNewColDest] = useState<"webhook" | "crm" | "sequencer" | "airtable" | "sheets">("webhook")
  const [newColCrmType, setNewColCrmType] = useState<"hubspot" | "salesforce">("hubspot")
  const [newColAirtableBase, setNewColAirtableBase] = useState("")
  const [newColAirtableTable, setNewColAirtableTable] = useState("")
  const [newColSheetId, setNewColSheetId] = useState("")
  const [newColSheetRange, setNewColSheetRange] = useState("Sheet1")
  const [newColWebhookUrl, setNewColWebhookUrl] = useState("")
  const [newColWebhookBody, setNewColWebhookBody] = useState("")
  const [newColSequenceId, setNewColSequenceId] = useState("")
  const [newColMaxSteps, setNewColMaxSteps] = useState(4)
  // NL → column generator ("Generate with AI")
  const [nlInstruction, setNlInstruction] = useState("")
  const [nlBusy, setNlBusy] = useState(false)
  const [nlExplanation, setNlExplanation] = useState("")
  const [showColumnVisibility, setShowColumnVisibility] = useState(false)
  const [activityOpen, setActivityOpen] = useState(false)
  const activityTriggerRef = useRef<HTMLButtonElement>(null)
  const [exportingCsv, setExportingCsv] = useState(false)
  const reviewCell = useRef<{ index: number; column: string } | null>(null)
  const [activeCell, setActiveCell] = useState({ row: 0, column: 2 })
  const [selectionAnchor, setSelectionAnchor] = useState<{ row: number; column: number } | null>(null)
  const queryTotalRows = data?.query_total_rows ?? data?.total_rows ?? 0
  const totalPages = Math.max(1, Math.ceil(queryTotalRows / workbookPageSize))
  const displayedWorkbookPage = data?.page ?? workbookPage

  const changeWorkbookPage = useCallback((nextPage: number) => {
    const bounded = Math.max(1, Math.min(nextPage, totalPages))
    if (bounded === workbookPage) return
    if (cursorMode) {
      if (bounded === workbookPage + 1) {
        // Legacy lead-backed pages return has_more but use page numbers only.
        if (!data?.next_cursor && !data?.has_more) return
        setCursorHistory(history => [...history, workbookCursor])
        setWorkbookCursor(data.next_cursor ?? null)
      } else if (bounded === workbookPage - 1) {
        const previous = cursorHistory[cursorHistory.length - 1] ?? null
        setCursorHistory(history => history.slice(0, -1))
        setWorkbookCursor(previous)
      } else return
    }
    setWorkbookPage(bounded)
    setActiveCell({ row: 0, column: 2 })
    setSelectionAnchor(null)
    tableContainerRef.current?.scrollTo({ top: 0, behavior: "auto" })
  }, [cursorHistory, cursorMode, data?.next_cursor, data?.has_more, totalPages, workbookCursor, workbookPage])

  useEffect(() => {
    if (workbookPage > totalPages) {
      setWorkbookPage(1)
      setWorkbookCursor(null)
      setCursorHistory([])
    }
  }, [totalPages, workbookPage])

  // NL → column: call the generator and pre-fill the custom-column form.
  const handleGenerateColumn = async () => {
    if (!nlInstruction.trim() || !workbook || nlBusy) return
    setNlBusy(true)
    setNlExplanation("")
    try {
      const res = await generateColumn(workbook.id, nlInstruction.trim())
      const col = res.column
      setNewColType(res.kind)
      setNewColName(col.name || "")
      setNewColPrompt(col.prompt || "")
      setNewColFormula(col.formula || "")
      setNewColHttpUrl(col.http_url || "")
      setNewColHttpMethod(col.http_method === "POST" ? "POST" : "GET")
      setNewColHttpExtract(col.http_extract || "")
      setNewColHttpBody(col.http_body == null ? "" : typeof col.http_body === "string" ? col.http_body : JSON.stringify(col.http_body))
      setNlExplanation(res.explanation)
    } catch (e: any) {
      toast.error(e?.message || "Failed to generate column")
    } finally {
      setNlBusy(false)
    }
  }


  // Column resize state — uses a ref to avoid re-rendering entire table on drag
  const columnWidthsRef = useRef<Record<string, number>>({})
  const [, forceResizeRender] = useState(0) // only triggers on mouseUp
  const resizeRef = useRef<{ colId: string; startX: number; startW: number } | null>(null)

  const workbook = data?.workbook
  const rows = data?.rows ?? []
  // Normalize columns — ensure every column has an `id` (templates use `key`)
  const columns = useMemo(() => normalizeWorkbookColumns(workbook?.columns_config ?? []), [workbook?.columns_config])
  useEffect(() => {
    const target = renameFocus.current
    if (!target || renamingColId || !columns.some(column => column.id === target.columnId && column.name === target.name)) return
    const frame = requestAnimationFrame(() => {
      const header = Array.from(tableContainerRef.current?.querySelectorAll<HTMLElement>("th[data-col-id]") || [])
        .find(element => element.dataset.colId === target.columnId)
      ;(header?.querySelector<HTMLElement>("[data-column-settings-trigger]") || tableContainerRef.current)?.focus()
      renameFocus.current = null
    })
    return () => cancelAnimationFrame(frame)
  }, [columns, renamingColId])

  // ── Saved views: backend applies filters/sort before pagination ──
  const activeView = views.find(v => v.id === activeViewId) ?? null

  const resetScope = useCallback(() => {
    setWorkbookPage(1)
    setWorkbookCursor(null)
    setCursorHistory([])
    setAllMatchingSelected(false)
    setRowSelection({})
    setActiveCell({ row: 0, column: 2 })
    setSelectionAnchor(null)
    tableContainerRef.current?.scrollTo({ left: 0, top: 0 })
  }, [])

  const handleSelectView = useCallback((v: WorkbookView | null) => {
    setActiveViewId(v?.id ?? null)
    resetScope()
    setSorting(v ? sortToSortingState(v.config?.sort) : [])
    setHiddenColumns(new Set(v?.config?.hidden_columns ?? []))
  }, [resetScope])

  const viewRows = rows

  const columnMovement = useColumnMovement(id!, columns, hiddenColumns)
  const emailColumns = useMemo(() => columns.filter(column => {
    if (hiddenColumns.has(column.id)) return false
    const kind = workbookEmailKind(column)
    return kind === "address" || kind === "input"
  }), [columns, hiddenColumns])

  // Initialize column widths from config (once)
  useEffect(() => {
    if (columns.length > 0 && Object.keys(columnWidthsRef.current).length === 0) {
      for (const col of columns) {
        columnWidthsRef.current[col.id] = col.width || 180
      }
    }
  }, [columns])

  // Get width for a column (reads ref, no re-render)
  const getColWidth = useCallback((colId: string, defaultW: number = 180) => {
    return columnWidthsRef.current[colId] || defaultW
  }, [])

  // Column resize handlers — uses direct DOM mutation during drag for zero re-renders
  const handleResizeKey = useCallback((colId: string, currentWidth: number, e: React.KeyboardEvent) => {
    // Never forward Space/arrows to the parent sortable-header sensor.
    e.stopPropagation()
    const step = e.shiftKey ? 50 : 10
    const next = e.key === "ArrowRight" ? currentWidth + step
      : e.key === "ArrowLeft" ? currentWidth - step
      : e.key === "Home" ? 80
      : e.key === "End" ? 600 : null
    if (next === null) return
    e.preventDefault()
    const width = Math.max(80, Math.min(600, Math.round(next)))
    if (width === currentWidth) return
    columnWidthsRef.current[colId] = width
    forceResizeRender(n => n + 1)
    saveColumnWidth({ columnId: colId, width }, {
      onError: () => toast.error("Column width was not saved. Resize again to retry; reload may restore the old width."),
    })
  }, [saveColumnWidth])

  const handleResizeStart = useCallback((colId: string, e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    const startW = columnWidthsRef.current[colId] || 180
    resizeRef.current = { colId, startX: e.clientX, startW }

    const onMouseMove = (ev: MouseEvent) => {
      if (!resizeRef.current) return
      const diff = ev.clientX - resizeRef.current.startX
      const newW = Math.max(80, Math.min(600, resizeRef.current.startW + diff))
      columnWidthsRef.current[resizeRef.current.colId] = newW
      // Direct DOM update — zero React re-renders during drag
      const container = tableContainerRef.current
      if (container) {
        const cells = container.querySelectorAll(`[data-col-id="${resizeRef.current.colId}"]`)
        cells.forEach(cell => {
          ;(cell as HTMLElement).style.width = `${newW}px`
          ;(cell as HTMLElement).style.maxWidth = `${newW}px`
        })
      }
    }
    const onMouseUp = () => {
      const resized = resizeRef.current
      resizeRef.current = null
      document.removeEventListener("mousemove", onMouseMove)
      document.removeEventListener("mouseup", onMouseUp)
      document.body.style.cursor = ""
      document.body.style.userSelect = ""
      forceResizeRender(n => n + 1) // single re-render on release
      if (resized) {
        const width = Math.round(columnWidthsRef.current[resized.colId] || resized.startW)
        columnWidthsRef.current[resized.colId] = width
        if (width !== resized.startW) saveColumnWidth({ columnId: resized.colId, width }, {
          onError: () => toast.error("Column width was not saved. Resize again to retry; reload may restore the old width."),
        })
      }
    }
    document.addEventListener("mousemove", onMouseMove)
    document.addEventListener("mouseup", onMouseUp)
    document.body.style.cursor = "col-resize"
    document.body.style.userSelect = "none"
  }, [saveColumnWidth])

  // ── Build TanStack Table columns ───────────────────────────────────────

  const tableColumns = useMemo<ColumnDef<WorkbookTableFeatures, WorkbookLeadRow>[]>(() => {
    const cols: ColumnDef<WorkbookTableFeatures, WorkbookLeadRow>[] = [
      // Checkbox column
      {
        id: "_select",
        header: ({ table }) => (
          <label className="gtm-checkbox-target">
            <input
              type="checkbox"
              aria-label="Select all rows on this page"
              className="size-3.5 rounded border-border accent-primary cursor-pointer"
              checked={allMatchingSelected || table.getIsAllRowsSelected()}
              aria-disabled={allMatchingSelected}
              onChange={table.getToggleAllRowsSelectedHandler()}
            />
          </label>
        ),
        cell: ({ row }) => (
          <label className="gtm-checkbox-target">
            <input
              type="checkbox"
              aria-label={`Select row ${row.original.row_id ?? row.original.lead_id}`}
              tabIndex={-1}
              className="size-3.5 rounded border-border accent-primary cursor-pointer"
              checked={allMatchingSelected || row.getIsSelected()}
              aria-disabled={allMatchingSelected}
              onChange={row.getToggleSelectedHandler()}
            />
          </label>
        ),
      },
      // Row number column
      {
        id: "_index",
        header: publicDemo ? "Rank" : "#",
        cell: ({ row }) => (
          <div className="flex items-center gap-1 px-1.5">
            <span className="text-xs text-muted-foreground tabular-nums">
              {publicDemo ? row.original.data?.rank : row.index + 1}
            </span>
            {row.original.lead_id != null && (
              <a
                href={`/leads/${row.original.lead_id}`}
                className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 text-muted-foreground hover:text-foreground transition-all"
                title="Open lead detail"
                onClick={e => e.stopPropagation()}
              >
                <ExternalLink className="size-3" />
              </a>
            )}
          </div>
        ),
      },
      { id: "_identity", header: publicDemo ? "Company" : "Record" },
      // Dynamic columns from workbook config
      ...columns.filter(col => !hiddenColumns.has(col.id)).map((col) => {
        const meta = COL_TYPE_META[col.type] || COL_TYPE_META.lead_field
        const Icon = meta.icon

        return {
          id: col.id,
          accessorFn: (row: WorkbookLeadRow) => {
            if (col.type === "lead_field" || col.type === "input") {
                        return (row.data || row.lead)[col.lead_field || col.id] ?? ""
            }
            return row.enrichments?.[col.id]?.value ?? ""
          },
          header: ({ column }: any) => {
            const sort = column.getIsSorted()
            return (
              <div
                className={`workbook-column-head flex items-center gap-1 px-2 h-full select-none ${meta.headerBg}`}
                data-narrow={getColWidth(col.id, col.width || 180) < 112}
                title={col.name}
                onContextMenu={publicDemo ? undefined : (e) => {
                  e.preventDefault()
                  setCtxMenu({ x: e.clientX, y: e.clientY, colId: col.id })
                }}
              >
                {!publicDemo && <ColumnDragHandle name={col.name} />}
                <button type="button" onClick={column.getToggleSortingHandler()} aria-label={`Sort ${col.name}${sort === "asc" ? ", ascending" : sort === "desc" ? ", descending" : ""}`} className="workbook-column-sort">
                <Icon aria-hidden="true" className={`size-3 ${meta.color} shrink-0`} />
                <span className="truncate text-xs font-medium flex-1">{col.name}</span>
                {sort === "asc" && <ArrowUp className="size-3 text-primary shrink-0" />}
                {sort === "desc" && <ArrowDown className="size-3 text-primary shrink-0" />}
                </button>
                {!publicDemo && <button type="button" data-column-settings-trigger aria-label={`Configure ${col.name} column`}
                  className="shrink-0 size-8 inline-flex items-center justify-center rounded hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                  onPointerDown={event => event.stopPropagation()}
                  onKeyDown={event => event.stopPropagation()}
                  onClick={event => { event.stopPropagation(); configTrigger.current = event.currentTarget; setConfigPanelColId(col.id) }}>
                  <Settings aria-hidden="true" className="size-3" />
                </button>}
              </div>
            )
          },
          cell: ({ row }: CellContext<WorkbookTableFeatures, WorkbookLeadRow, unknown>) => {
            const email = workbookEmailResult(col, row.original)
            // For lead_field columns (or legacy "input" type), get value from lead data
            if (col.type === "lead_field" || col.type === "input") {
              const leadField = col.lead_field || col.id
              const value = (row.original.data || row.original.lead)[leadField] ?? ""
              const strVal = String(value)

              return (
                <CellContent
                  value={value}
                  email={email}
                  displayOverride={strVal && TYPED_FIELDS.has(leadField)
                    ? <TypedCellValue value={strVal} fieldName={leadField} accountDomain={String((row.original.data || row.original.lead).domain || "")} />
                    : undefined}
                  isEditable={!publicDemo && (row.original.row_id != null || row.original.lead_id != null)}
                />
              )
            }

            // For enrichment/AI columns, get from overlay
            // A missing overlay means the cell has no result yet. Only show a
            // pending indicator when the server actually queued an enrichment.
            const overlay = row.original.enrichments?.[col.id]

            // Fallback: if enrichment has no value, check if lead already has this field
            const hasOverlayValue = overlay?.value != null && overlay.value !== ""
            const sourceData = row.original.data || row.original.lead
            const leadFallback = hasOverlayValue || email?.kind === "verdict" ? null : (sourceData[col.id] ?? sourceData[col.lead_field || ""] ?? null)
            const hasLeadFallback = leadFallback != null && leadFallback !== ""
            const displayValue = hasOverlayValue ? overlay.value : (hasLeadFallback ? String(leadFallback) : null)
            const displayStatus = hasLeadFallback ? "complete" : overlay?.status

            // Per-cell force re-run (hover affordance). Output columns are
            // run-once + side-effecting, so force re-pushing needs a confirm.
            const cellRowId = row.original.row_id ?? row.original.lead_id
            const isRerunningCell = cellRunPending
              && cellRunVariables?.rowId === cellRowId
              && cellRunVariables?.colId === col.id
            const handleRerun = async () => {
              if (cellRowId == null) {
                toast.error("This row has no workbook identity")
                return
              }
              if (col.type === "output") {
                if (!await confirm({ title: `Re-run output column “${col.name}” for this row?`, description: "Output columns run once per row. Force re-running pushes this row to the destination again.", confirmLabel: "Re-run and push" })) return
              }
              runCell({ rowId: cellRowId, colId: col.id, force: true }, {
                onSuccess: (res) => {
                  if (res.status === "complete") toast.success("Cell re-run complete")
                  else if (res.verify_status === "unknown" && cellOutcome(res.status, res.error) === "no_data") toast.info("Email check inconclusive")
                  else if (res.status === "skipped") toast.info("Skipped — output cell already ran (use force)")
                  else toast.error(res.error ? `Cell failed: ${res.error}` : "Cell failed")
                },
                onError: () => toast.error("Failed to re-run cell"),
              })
            }

            return (
              <CellContent
                value={displayValue}
                status={displayStatus}
                provider={hasOverlayValue ? overlay.provider : (hasLeadFallback ? "lead" : null)}
                error={hasLeadFallback ? null : overlay?.error}
                email={email}
                provenance={hasOverlayValue ? overlay.provenance : null}
                research={overlay?.research}
                skipped={Array.isArray(overlay?.skipped_providers) ? overlay.skipped_providers : null}
                isEditable={false}
                onRerun={publicDemo ? undefined : handleRerun}
                rerunning={isRerunningCell}
              />
            )
          },
        } satisfies ColumnDef<WorkbookTableFeatures, WorkbookLeadRow>
      }),
    ]
    return cols
  }, [columns, hiddenColumns, getColWidth, runCell, cellRunPending, cellRunVariables, allMatchingSelected])

  return { id, availableProviders, views, aiPresets, confirm, navigate, searchParams, workbookPage,
    setWorkbookPage, activeViewId, setActiveViewId, globalFilter, setGlobalFilter, workbookCursor,
    setWorkbookCursor, cursorHistory, setCursorHistory, deferredGlobalFilter, workbookPageSize, cursorMode,
    data, isLoading, isFetching, isPlaceholderData, error, refetch, scopeChanging, deleteColumnScope,
    setDeleteColumnScope, saveColumnWidth, settingsSave, addColumnMut, addingColumn, persistNewColumn,
    renameSave, renameSubmitting, renameFocus, settingsSubmitting, updateLeadField, updateWorkbookRow,
    bulkUpdateWorkbookRows, importLeadsMut, runMut, deleteMut, deleteMatchingMut, runCell, cellRunPending,
    cellRunVariables, liveWorkbookId, connectorRunsData, connected, tableContainerRef, fileInputRef,
    csvImportDraft, setCsvImportDraft, moreActions, setMoreActions, showSourcePanel, setShowSourcePanel,
    sourcePanelTab, setSourcePanelTab, SourceEnginePanel, setSourceEnginePanel, sourcePanelLoading,
    setSourcePanelLoading, sourcePanelLoadingRef, openSourcePanel, showColPicker, setShowColPicker, newColName,
    setNewColName, newColType, setNewColType, newColHttpUrl, setNewColHttpUrl, newColHttpMethod,
    setNewColHttpMethod, newColHttpExtract, setNewColHttpExtract, newColHttpBody, setNewColHttpBody,
    newColFormula, setNewColFormula, newColLeadField, setNewColLeadField, newColPrompt, setNewColPrompt,
    newColCondition, setNewColCondition, rowSelection, setRowSelection, allMatchingSelected,
    setAllMatchingSelected, sorting, setSorting, hiddenColumns, setHiddenColumns, ctxMenu, setCtxMenu,
    configPanelColId, setConfigPanelColId, configTrigger, renamingColId, setRenamingColId, renameValue,
    setRenameValue, renameExpected, setRenameExpected, newColProvider, setNewColProvider, newColWaterfall,
    setNewColWaterfall, newColTargetField, setNewColTargetField, newColDest, setNewColDest, newColCrmType,
    setNewColCrmType, newColAirtableBase, setNewColAirtableBase, newColAirtableTable, setNewColAirtableTable,
    newColSheetId, setNewColSheetId, newColSheetRange, setNewColSheetRange, newColWebhookUrl,
    setNewColWebhookUrl, newColWebhookBody, setNewColWebhookBody, newColSequenceId, setNewColSequenceId,
    newColMaxSteps, setNewColMaxSteps, nlInstruction, setNlInstruction, nlBusy, setNlBusy, nlExplanation,
    setNlExplanation, showColumnVisibility, setShowColumnVisibility, activityOpen, setActivityOpen,
    activityTriggerRef, exportingCsv, setExportingCsv, reviewCell, activeCell, setActiveCell, selectionAnchor,
    setSelectionAnchor, queryTotalRows, totalPages, displayedWorkbookPage, changeWorkbookPage,
    handleGenerateColumn, columnWidthsRef, forceResizeRender, resizeRef, workbook, rows, columns, activeView,
    resetScope, handleSelectView, viewRows, columnMovement, emailColumns, getColWidth, handleResizeKey,
    handleResizeStart, tableColumns }
}

export type WorkbookEditorState = ReturnType<typeof useWorkbookEditorState>
