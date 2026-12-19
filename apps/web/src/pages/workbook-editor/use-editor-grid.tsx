import { copyText } from "@/lib/insecure-context"
import { useState, useMemo, useCallback, useEffect } from "react"
import { useTable } from "@tanstack/react-table"
import { useVirtualizer } from "@tanstack/react-virtual"
import { parseClipboardTable, serializeClipboardTable } from "@/lib/workbook-clipboard"
import { workbookColumnWindow } from "@/lib/workbook-column-window"
import type { ColumnConfig, WorkbookLeadRow } from "@/lib/workbook-api"
import { exportWorkbookCsv } from "@/lib/workbook-api"
import { workbookEmailResult } from "@/lib/workbook-email"
import { selectedWorkbookRowIds, type WorkbookDeleteScope } from "@/lib/workbook-selection"
import { toast } from "@/lib/notify"
import { useQuickLook, type QuickLookField, type QuickLookPayload } from "@/components/quick-look/quick-look"
import { publicDemo, workbookTableFeatures } from "./table-features"
import { rowIdentity } from "./cells"
import { downloadCsv } from "./toolbar-parts"
import type { WorkbookEditorState } from "./use-editor-state"

export function useWorkbookEditorGrid(s: WorkbookEditorState) {
  const { confirm, activeViewId, deferredGlobalFilter, data, isLoading, scopeChanging, setDeleteColumnScope,
    renameSave, renameSubmitting, renameFocus, updateLeadField, updateWorkbookRow, bulkUpdateWorkbookRows,
    runMut, deleteMut, deleteMatchingMut, tableContainerRef, setCsvImportDraft, rowSelection, setRowSelection,
    allMatchingSelected, setAllMatchingSelected, sorting, setSorting, setHiddenColumns, ctxMenu, setCtxMenu,
    setConfigPanelColId, renamingColId, setRenamingColId, renameValue, setRenameValue, renameExpected,
    setRenameExpected, exportingCsv, setExportingCsv, activeCell, setActiveCell, selectionAnchor,
    setSelectionAnchor, queryTotalRows, workbook, columns, viewRows, getColWidth, tableColumns } = s
  // Search and saved-view filters are applied server-side before pagination, so
  // the table registers no filtering feature; `globalFilter` stays page state.
  const table = useTable({
    features: workbookTableFeatures,
    data: viewRows,
    columns: tableColumns,
    state: { rowSelection, sorting },
    onRowSelectionChange: updater => { if (!allMatchingSelected && !scopeChanging) setRowSelection(updater) },
    onSortingChange: setSorting,
    getRowId: (row) => row.row_id != null ? `row:${row.row_id}` : `lead:${row.lead_id}`,
  })

  const selectedCount = Object.keys(rowSelection).filter(k => rowSelection[k]).length

  const handleExportSelected = useCallback(async () => {
    if (!workbook || exportingCsv) return
    setExportingCsv(true)
    try {
      const rowIds = selectedWorkbookRowIds(rowSelection)
      if (!rowIds.length) return
      const blob = await exportWorkbookCsv(workbook.id, activeViewId, deferredGlobalFilter, rowIds)
      downloadCsv(blob, `${workbook.name || "export"}_selected.csv`)
      toast.success(`Exported ${rowIds.length} selected ${rowIds.length === 1 ? "row" : "rows"}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Selected CSV export failed")
    } finally {
      setExportingCsv(false)
    }
  }, [activeViewId, deferredGlobalFilter, exportingCsv, rowSelection, workbook])

  const handleDeleteSelected = async (scope: WorkbookDeleteScope) => {
    const result = scope.kind === "matching"
      ? await deleteMatchingMut.mutateAsync({ expected_count: scope.count, confirmation: `DELETE ${scope.count} ROWS`, view_id: scope.viewId || undefined, search: scope.search.trim() || undefined })
      : await deleteMut.mutateAsync({ rowIds: scope.rowIds, leadIds: [] })
    toast.success(`Deleted ${result.deleted} ${result.deleted === 1 ? "row" : "rows"}`)
    setAllMatchingSelected(false)
    setRowSelection({})
  }

  const handleDeleteColumn = useCallback((colId: string) => {
    // Confirm raw stored configuration, not synthesized display defaults.
    const col = workbook?.columns_config.find(c => c.id === colId)
    if (!col) return
    setDeleteColumnScope(structuredClone(col))
    setCtxMenu(null)
    setConfigPanelColId(null)
  }, [workbook])

  const handleHideColumn = useCallback((colId: string) => {
    setHiddenColumns(prev => new Set([...prev, colId]))
    setCtxMenu(null)
  }, [])

  const handleRenameColumn = useCallback((colId: string) => {
    const col = columns.find(c => c.id === colId)
    if (!col) return
    setRenamingColId(colId)
    setRenameValue(col.name)
    setRenameExpected(col.name)
    renameSave.reset()
    setCtxMenu(null)
  }, [columns, renameSave])

  const handleRenameSubmit = async () => {
    if (!renamingColId || !renameValue.trim() || renameSubmitting.current) return
    renameSubmitting.current = true
    try {
      await renameSave.mutateAsync({ columnId: renamingColId, changes: { name: renameValue.trim() }, expected: { name: renameExpected } })
      renameFocus.current = { columnId: renamingColId, name: renameValue.trim() }
      setRenamingColId(null)
      setRenameValue("")
    } catch { /* The dialog keeps the draft and displays the mutation error. */ }
    finally { renameSubmitting.current = false }
  }

  const handleRunSingleColumn = useCallback((colId: string) => {
    runMut.mutate({ column_ids: [colId] }, {
      onSuccess: (data) => toast.success(data.message),
      onError: () => toast.error("Failed to start enrichment"),
    })
    setCtxMenu(null)
  }, [runMut])

  const handleForceRunColumn = useCallback(async (colId: string) => {
    const col = columns.find(c => c.id === colId)
    if (!col) return
    // Output columns are run-once + side-effecting: force re-pushes EVERY row.
    if (col.type === "output"
        && !await confirm({ title: `Re-run output column “${col.name}” for every row?`, description: "Output columns run once per row. Force re-running pushes every row to the destination again.", confirmLabel: "Re-run all rows" })) {
      setCtxMenu(null)
      return
    }
    runMut.mutate({ column_ids: [colId], force: true }, {
      onSuccess: (data) => toast.success(data.message),
      onError: () => toast.error("Failed to start force re-run"),
    })
    setCtxMenu(null)
  }, [columns, runMut, confirm])

  // Close context menu on click outside
  useEffect(() => {
    if (!ctxMenu) return
    const close = () => setCtxMenu(null)
    window.addEventListener("click", close)
    return () => window.removeEventListener("click", close)
  }, [ctxMenu])

  // ── Virtual scrolling ──────────────────────────────────────────────────

  const rowVirtualizer = useVirtualizer({
    count: table.getRowModel().rows.length,
    getScrollElement: () => tableContainerRef.current,
    estimateSize: () => 36,
    overscan: 20,
  })
  const { getVirtualItems, getTotalSize } = rowVirtualizer
  const [horizontalViewport, setHorizontalViewport] = useState({ left: 0, width: 1440 })
  useEffect(() => {
    const container = tableContainerRef.current
    if (!container) return
    let frame = 0
    const measure = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => setHorizontalViewport(previous => {
        const next = { left: container.scrollLeft, width: container.clientWidth }
        return previous.left === next.left && previous.width === next.width ? previous : next
      }))
    }
    const observer = new ResizeObserver(measure)
    observer.observe(container)
    container.addEventListener("scroll", measure, { passive: true })
    measure()
    return () => { observer.disconnect(); container.removeEventListener("scroll", measure); cancelAnimationFrame(frame) }
  }, [workbook?.id, isLoading])
  const visibleGridColumns = table.getVisibleLeafColumns()
  const compactGrid = horizontalViewport.width < 600
  // On phones the preview and first field scroll together. Avoid spending
  // half the screen repeating a name already visible in the editable field.
  // Preserve the pinned identity on desktop and for mixed company/contact lists.
  const firstField = columns.find(column => column.id === visibleGridColumns[3]?.id)
  const previewOnly = useMemo(() => {
    if (!compactGrid || !firstField || firstField.type !== "lead_field" || !data?.rows.length) return false
    const field = firstField.lead_field || firstField.id
    return data.rows.every(row => (row.data || row.lead)[field] === rowIdentity(row).name)
  }, [compactGrid, firstField, data?.rows])
  const identityColumnWidth = previewOnly ? 72 : compactGrid ? 160 : 240
  const gridColumnWidths = visibleGridColumns.map(column => column.id === "_select" ? 36 : column.id === "_index" ? 50 : column.id === "_identity" ? identityColumnWidth : getColWidth(column.id, columns.find(config => config.id === column.id)?.width || 180))
  const columnWindow = workbookColumnWindow(gridColumnWidths, horizontalViewport.left, horizontalViewport.width, [0, 1, 2, activeCell.column])
  const gridColumnCount = visibleGridColumns.length + (publicDemo ? 0 : 1)

  const focusGridCell = useCallback((row: number, column: number) => {
    const rowCount = table.getRowModel().rows.length
    const columnCount = table.getVisibleLeafColumns().length
    if (!rowCount || !columnCount) return
    const next = {
      row: Math.max(0, Math.min(row, rowCount - 1)),
      column: Math.max(0, Math.min(column, columnCount - 1)),
    }
    setActiveCell(next)
    rowVirtualizer.scrollToIndex(next.row, { align: "auto" })
    const container = tableContainerRef.current
    if (container) {
      const visible = table.getVisibleLeafColumns()
      const widths = visible.map(col => col.id === "_select" ? 36 : col.id === "_index" ? 50 : col.id === "_identity" ? identityColumnWidth : getColWidth(col.id, columns.find(config => config.id === col.id)?.width || 180))
      const left = widths.slice(0, next.column).reduce((sum, width) => sum + width, 0)
      const pinnedCount = compactGrid ? 1 : 3
      if (next.column >= pinnedCount) {
        const pinnedWidth = widths.slice(0, pinnedCount).reduce((sum, width) => sum + width, 0)
        if (left < container.scrollLeft+pinnedWidth) container.scrollLeft=Math.max(0,left-pinnedWidth)
        else if (left+widths[next.column]>container.scrollLeft+container.clientWidth) container.scrollLeft=Math.max(0,Math.min(left-pinnedWidth,left+widths[next.column]-container.clientWidth))
      }
    }
    requestAnimationFrame(() => {
      const cell=tableContainerRef.current?.querySelector<HTMLElement>(`[data-grid-row="${next.row}"][data-grid-column="${next.column}"]`)
      const target=next.column===0?cell?.querySelector<HTMLElement>('input[type="checkbox"]'):cell
      target?.focus({preventScroll:true})
    })
  }, [rowVirtualizer, table, columns, getColWidth, identityColumnWidth, compactGrid])

  function editField(row: WorkbookLeadRow, column?: ColumnConfig) {
    if (!column || (column.type !== "lead_field" && column.type !== "input")) return
    const { row_id: rowId, lead_id: leadId } = row
    if (rowId == null && leadId == null) return
    const key = column.lead_field || column.id
    return {
      label: column.name,
      value: String((row.data || row.lead)[key] ?? ""),
      save(value: string) {
        const fields = { [key]: value }
        return rowId != null
          ? updateWorkbookRow({ rowId, fields })
          : updateLeadField({ leadId: leadId!, fields })
      },
    }
  }

  function stepAfterEdit(row: number, column: number, key: "Enter" | "Tab", reverse: boolean) {
    const direction = reverse ? -1 : 1
    setSelectionAnchor(null)
    if (key === "Enter") return focusGridCell(row + direction, column)
    const next = column + direction
    if (next >= visibleGridColumns.length) focusGridCell(row + 1, 0)
    else focusGridCell(row, next)
  }

  // Quick Look (Space) for the focused grid row: the preview shows the row's
  // visible columns; ←/→ in the preview move the grid's active row with it.
  const quickLook = useQuickLook()
  const rowQuickLook = useCallback((rowIndex: number): QuickLookPayload | null => {
    const row = table.getRowModel().rows[rowIndex]?.original
    if (!row) return null
    const record = { ...(row.lead || {}), ...(row.data || {}) } as Record<string, unknown>
    const text = (value: unknown) => (value == null ? "" : typeof value === "string" ? value : JSON.stringify(value))
    const person = text(record.full_name || record.contact_person)
    const company = text(record.company || row.company)
    const website = text(record.website)
    const linkedin = text(record.linkedin_url)
    const title = rowIdentity(row).name
    const fields: QuickLookField[] = []
    table.getVisibleLeafColumns().forEach(column => {
      if (column.id === "_select" || column.id === "_index") return
      const config = columns.find(item => item.id === column.id)
      if (!config) return
      const field = config.lead_field || config.id
      const raw = config.type === "lead_field" || config.type === "input"
        ? record[field] : row.enrichments?.[config.id]?.value
      const email = workbookEmailResult(config, row)
      const value = email?.kind === "verdict" ? email.label : text(raw).trim()
      if (!value || (value === title && ["full_name", "contact_person", "company", "name"].includes(field))) return
      const label = config.name || field
      fields.push({ label: email?.kind === "address" ? `${label} · ${email.label}` : label, value, href: /^https?:\/\//i.test(value) ? value : undefined })
    })
    return {
      kind: person ? "Person" : "Company",
      title,
      subtitle: [text(record.title || record.contact_title), person ? company : ""].filter(Boolean).join(" · ") || undefined,
      domain: website ? website.replace(/^https?:\/\//i, "").split("/")[0] : undefined,
      fields,
      actions: [
        ...(linkedin ? [{ label: "LinkedIn", href: linkedin, external: true }] : []),
        ...(website ? [{ label: "Website", href: /^https?:/i.test(website) ? website : `https://${website}`, external: true }] : []),
      ],
    }
  }, [columns, table])

  const previewRow = useCallback((row: number, column: number) => {
    quickLook.open({
      count: table.getRowModel().rows.length,
      index: row,
      get: rowQuickLook,
      onIndexChange: index => focusGridCell(index, column),
      elementAt: index => tableContainerRef.current
        ?.querySelector<HTMLElement>(`[data-grid-row="${index}"][data-grid-column="${column}"]`) ?? null,
    })
  }, [focusGridCell, quickLook, rowQuickLook, table])

  const gridCellValue = useCallback((rowIndex: number, columnIndex: number) => {
    const row = table.getRowModel().rows[rowIndex]?.original
    const columnId = table.getVisibleLeafColumns()[columnIndex]?.id
    if (!row || !columnId || columnId === "_select") return ""
    if (columnId === "_index") return String(publicDemo ? row.data?.rank : rowIndex + 1)
    if (columnId === "_identity") return rowIdentity(row).name
    const config = columns.find(column => column.id === columnId)
    if (!config) return ""
    if (config.type === "lead_field" || config.type === "input") {
      return (row.data || row.lead)[config.lead_field || config.id] ?? ""
    }
    return row.enrichments?.[config.id]?.value ?? ""
  }, [columns, table])

  const handleGridKeyDown = useCallback((event: React.KeyboardEvent<HTMLTableCellElement>, row: number, column: number) => {
    const target = event.target as HTMLElement
    // Interactive descendants (including portalled dialogs) own their keys.
    // Grid shortcuts must not suppress button activation or dialog Escape/Tab.
    const checkboxNavigation = target.matches('input[type="checkbox"]') &&
      ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown", "Tab", "Escape"].includes(event.key)
    if (!checkboxNavigation && target.closest("input, textarea, select, button, a, [role=dialog], [contenteditable=true]")) return

    const shortcut = event.ctrlKey || event.metaKey
    if (event.key === "Escape" && selectionAnchor) {
      event.preventDefault()
      setSelectionAnchor(null)
      return
    }
    if (event.key === " " && !shortcut && !event.shiftKey) {
      event.preventDefault()
      previewRow(row, column)
      return
    }
    const anchor = selectionAnchor ?? { row, column }
    const range = {
      top: Math.min(anchor.row, row), bottom: Math.max(anchor.row, row),
      left: Math.min(anchor.column, column), right: Math.max(anchor.column, column),
    }
    if (shortcut && event.key.toLowerCase() === "c") {
      event.preventDefault()
      const text = serializeClipboardTable(Array.from({ length: range.bottom - range.top + 1 }, (_, rowOffset) =>
        Array.from({ length: range.right - range.left + 1 }, (_, columnOffset) =>
          String(gridCellValue(range.top + rowOffset, range.left + columnOffset))
        )
      ))
      copyText(text)
        .then(() => toast.success("Copied selection", { duration: 1200 }))
        .catch(() => toast.error("Clipboard access was denied"))
      return
    }
    if (!publicDemo && shortcut && event.key.toLowerCase() === "d") {
      event.preventDefault()
      if (range.bottom <= range.top) {
        toast.error("Select at least two rows to fill down")
        return
      }
      const visibleRows = table.getRowModel().rows
      const visibleColumns = table.getVisibleLeafColumns()
      const updates = new Map<number, Record<string, any>>()
      for (let rowIndex = range.top + 1; rowIndex <= range.bottom; rowIndex++) {
        const targetRow = visibleRows[rowIndex]?.original
        if (targetRow?.row_id == null) continue
        for (let columnIndex = range.left; columnIndex <= range.right; columnIndex++) {
          const config = columns.find(item => item.id === visibleColumns[columnIndex]?.id)
          if (!config || (config.type !== "lead_field" && config.type !== "input")) continue
          const field = config.lead_field || config.id
          updates.set(targetRow.row_id, {
            ...(updates.get(targetRow.row_id) || {}),
            [field]: gridCellValue(range.top, columnIndex),
          })
        }
      }
      if (!updates.size) {
        toast.error("Fill down requires editable input columns")
        return
      }
      bulkUpdateWorkbookRows.mutate(
        [...updates].map(([row_id, fields]) => ({ row_id, fields })),
        {
          onSuccess: data => toast.success(`Filled ${data.updated_rows} row${data.updated_rows === 1 ? "" : "s"}`),
          onError: error => toast.error(error.message),
        },
      )
      return
    }

    // Let Tab reach the evidence dialog trigger inside a read-only research cell.
    if (publicDemo && event.key === "Tab" && !event.shiftKey && event.currentTarget.querySelector('button[aria-haspopup="dialog"]:not([tabindex="-1"])')) return
    let nextRow = row
    let nextColumn = column
    if (event.key === "ArrowUp") nextRow--
    else if (event.key === "ArrowDown") nextRow++
    else if (event.key === "Enter") nextRow += event.shiftKey ? -1 : 1
    else if (event.key === "ArrowLeft") nextColumn--
    else if (event.key === "ArrowRight") nextColumn++
    else if (event.key === "Tab") nextColumn += event.shiftKey ? -1 : 1
    else if (event.key === "Home") {
      nextColumn = 0
      if (shortcut) nextRow = 0
    } else if (event.key === "End") {
      nextColumn = table.getVisibleLeafColumns().length - 1
      if (shortcut) nextRow = table.getRowModel().rows.length - 1
    } else if (event.key === "PageUp" || event.key === "PageDown") {
      const height = tableContainerRef.current?.clientHeight ?? 0
      const pageRows = Math.max(1, Math.floor(height / event.currentTarget.offsetHeight) - 1)
      nextRow += event.key === "PageUp" ? -pageRows : pageRows
    } else return

    const columnCount = table.getVisibleLeafColumns().length
    // Let native Tab leave the grid at its boundaries.
    if (event.key === "Tab" && ((nextColumn >= columnCount && row === table.getRowModel().rows.length - 1) ||
      (nextColumn < 0 && row === 0))) return
    event.preventDefault()
    if (event.key === "Tab" && nextColumn >= columnCount) {
      nextColumn = 0
      nextRow++
    } else if (event.key === "Tab" && nextColumn < 0) {
      nextColumn = columnCount - 1
      nextRow--
    }
    if (event.shiftKey && event.key !== "Tab" && event.key !== "Enter") setSelectionAnchor(current => current ?? { row, column })
    else setSelectionAnchor(null)
    focusGridCell(nextRow, nextColumn)
  }, [bulkUpdateWorkbookRows, columns, focusGridCell, gridCellValue, previewRow, selectionAnchor, table])

  const handleGridPaste = useCallback((event: React.ClipboardEvent<HTMLTableCellElement>, startRow: number, startColumn: number) => {
    const target = event.target as HTMLElement
    if (target.matches("input, textarea, [contenteditable=true]")) return
    let matrix: string[][]
    try { matrix = parseClipboardTable(event.clipboardData.getData("text/plain")) }
    catch (error) {
      event.preventDefault()
      toast.error(error instanceof Error ? error.message : "Clipboard could not be parsed")
      return
    }
    if (!matrix.length || !matrix[0].length) return

    const visibleColumns = table.getVisibleLeafColumns()
    const visibleRows = table.getRowModel().rows
    const updates = new Map<number, Record<string, string>>()
    let pastedCells = 0
    matrix.forEach((values, rowOffset) => {
      const row = visibleRows[startRow + rowOffset]?.original
      if (row?.row_id == null) return
      const rowId = row.row_id
      values.forEach((value, columnOffset) => {
        const columnId = visibleColumns[startColumn + columnOffset]?.id
        const config = columns.find(column => column.id === columnId)
        if (!config || (config.type !== "lead_field" && config.type !== "input")) return
        const field = config.lead_field || config.id
        updates.set(rowId, { ...(updates.get(rowId) || {}), [field]: value })
        pastedCells++
      })
    })
    if (!updates.size) {
      toast.error("Paste into editable input columns")
      return
    }
    event.preventDefault()
    bulkUpdateWorkbookRows.mutate(
      [...updates].map(([row_id, fields]) => ({ row_id, fields })),
      {
        onSuccess: () => {
          toast.success(`Pasted ${pastedCells} cell${pastedCells === 1 ? "" : "s"}`)
          focusGridCell(startRow + matrix.length - 1, startColumn + Math.max(...matrix.map(row => row.length)) - 1)
        },
        onError: error => toast.error(error.message),
      },
    )
  }, [bulkUpdateWorkbookRows, columns, focusGridCell, table])



  // ── CSV Import ─────────────────────────────────────────────────────────

  const handleCSVImport = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    // Release the input before awaiting the optional parser chunk, so selecting
    // the same file again still works after a download or parse failure.
    e.target.value = ""

    try {
      const { default: Papa } = await import("papaparse")
      Papa.parse(file, {
        header: true,
        skipEmptyLines: true,
        complete: (results) => {
          // A single-column CSV legitimately has no detectable delimiter.
          // Structural errors, however, must not silently shift imported data.
          const parseError = results.errors.find(error => error.code !== "UndetectableDelimiter")
          if (parseError) {
            toast.error(`Invalid CSV: ${parseError.message}`)
            return
          }
          if (!results.data?.length) {
            toast.error("Empty CSV file")
            return
          }
          const fields = (results.meta.fields || []).filter(Boolean)
          if (!fields.length) {
            toast.error("CSV needs a header row")
            return
          }
          setCsvImportDraft({ fileName: file.name, rows: results.data as Record<string, any>[], fields })
        },
        error: () => toast.error("Failed to parse CSV"),
      })
    } catch {
      toast.error("Failed to load CSV importer. Reload the page and try again.")
    }
  }, [])

  // ── CSV Export ─────────────────────────────────────────────────────────

  const handleExport = useCallback(async () => {
    if (!workbook || exportingCsv) return
    setExportingCsv(true)
    try {
      const blob = await exportWorkbookCsv(workbook.id, activeViewId, deferredGlobalFilter)
      downloadCsv(blob, `${workbook.name || "export"}.csv`)
      toast.success(`Exported ${queryTotalRows} row${queryTotalRows === 1 ? "" : "s"}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "CSV export failed")
    } finally {
      setExportingCsv(false)
    }
  }, [activeViewId, deferredGlobalFilter, exportingCsv, queryTotalRows, workbook])

  return { table, selectedCount, handleExportSelected, handleDeleteSelected, handleDeleteColumn,
    handleHideColumn, handleRenameColumn, handleRenameSubmit, handleRunSingleColumn, handleForceRunColumn,
    rowVirtualizer, getVirtualItems, getTotalSize, horizontalViewport, setHorizontalViewport,
    visibleGridColumns, compactGrid, firstField, previewOnly, identityColumnWidth, gridColumnWidths,
    columnWindow, gridColumnCount, focusGridCell, editField, stepAfterEdit, quickLook, rowQuickLook, previewRow,
    gridCellValue, handleGridKeyDown, handleGridPaste, handleCSVImport, handleExport }
}

export type WorkbookEditorGrid = ReturnType<typeof useWorkbookEditorGrid>
