import { useState, useMemo, useEffect } from "react"
import { useQuery } from "@tanstack/react-query"
import type { ColumnConfig, WorkbookLeadRow, RunCostEstimate } from "@/lib/workbook-api"
import { fetchRunEstimate, fetchWorkbookCost } from "@/lib/workbook-api"
import { ChevronDown, DollarSign } from "lucide-react"
import { reviewWorkbookEmails, workbookEmailKind } from "@/lib/workbook-email"
import { NativeSelect } from "@/components/ui/native-select"
import { Dialog, Button as DesignButton } from "@/design-system/primitives"

export function CostChip({ workbookId, isRunning, viewId, search, onClick }: {
  workbookId: string; isRunning: boolean; viewId?: string | null; search?: string; onClick: () => void
}) {
  // Share the Budget tab's balance so a saved limit appears immediately.
  const { data: cost, isError, refetch } = useQuery({
    queryKey: ["workbook-cost", workbookId], queryFn: () => fetchWorkbookCost(workbookId),
    retry: false, refetchInterval: isRunning ? 3000 : false,
  })
  const [est, setEst] = useState<RunCostEstimate | null>(null)

  useEffect(() => { if (!isRunning) void refetch() }, [isRunning, refetch])
  useEffect(() => {
    let alive = true
    setEst(null)
    fetchRunEstimate(workbookId, viewId, search).then(e => { if (alive) setEst(e) }).catch(() => {})
    return () => { alive = false }
  }, [workbookId, isRunning, viewId, search])

  if (!cost || isError) return <button type="button" onClick={onClick} aria-label="Open cost settings. Spend unavailable" className="px-2 text-xs text-muted-foreground">Cost —</button>
  const spent = cost.budget_spent_usd
  const cap = cost.budget_max_usd
  const remaining = cost.remaining_usd
  const overCap = remaining !== null && remaining <= 0
  const title = [
    `Spent: $${spent.toFixed(3)}`,
    cap > 0 ? `Spend limit: $${cap.toFixed(2)}${cost?.ceiling_is_default ? " (default)" : ""}` : "Spend limit: none (unlimited)",
    remaining !== null ? `Remaining after reservations and uncertain charges: $${remaining.toFixed(4)}` : "",
    overCap ? "Limit reached. Open Cost to review the balance." : "",
    !overCap && remaining !== null && est && est.worst_usd > remaining ? "Worst-case estimate exceeds the remaining limit. Some paid cells may stop." : "",
    est ? `Next run catalog estimate: $${est.best_usd.toFixed(4)}–$${est.worst_usd.toFixed(4)} (${est.rows} ${est.rows === 1 ? "row" : "rows"})` : "",
    est && !est.catalog_complete ? "Some prices may be missing. Review the run before starting." : "",
    "Click to change the spend limit",
  ].filter(Boolean).join("\n")

  return (
    <button
      onClick={onClick}
      title={title}
      aria-label={`Open cost settings. ${title}`}
      className={`inline-flex items-center gap-1 px-2 py-1.5 rounded-md text-xs tabular-nums transition-colors hover:bg-muted ${overCap ? "text-destructive" : "text-muted-foreground"}`}
    >
      <DollarSign className="size-3.5" />
      <span>{spent === 0 ? "0" : spent.toFixed(3)}</span>
      {cap > 0 && <span>/ {cap}</span>}
    </button>
  )
}

export function downloadCsv(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

// Mounted inside the popup so the grid doesn't scan email cells during normal use.
export function EmailQualityReview({ columns, rows, page, selected, busy, onVisit }: {
  columns: ColumnConfig[]
  rows: { index: number; original: WorkbookLeadRow }[]
  page: number
  selected: boolean
  busy: boolean
  onVisit: (row: number, column: string) => void
}) {
  const [columnId, setColumnId] = useState("")
  const [expanded, setExpanded] = useState("")
  const column = columns.find(c => c.id === columnId) ?? columns.find(c => workbookEmailKind(c) === "address") ?? columns[0]
  const review = useMemo(() => reviewWorkbookEmails(column, rows), [column, rows])
  const input = workbookEmailKind(column) === "input"
  function download() {
    if (busy) return
    const csv = review.csv()
    if (csv) downloadCsv(new Blob([csv], { type: "text/csv;charset=utf-8" }), `verified-emails-page-${page}.csv`)
  }
  return <>
    <Dialog.Header>
      <Dialog.Title>Email quality</Dialog.Title>
      <Dialog.Description>Page {page} only · {rows.length} {selected ? "selected" : "loaded"} {rows.length === 1 ? "row" : "rows"}</Dialog.Description>
    </Dialog.Header>
    <Dialog.Body>
      {columns.length === 1 ? <p className="break-words text-sm font-medium">{column.name}</p> :
        <NativeSelect className="w-full" aria-label="Email column" value={column.id}
          onChange={e => { setColumnId(e.target.value); setExpanded("") }}>
          {columns.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </NativeSelect>}
      <p className="mt-2 text-sm text-muted-foreground">
        {input ? "Input addresses have no attached checks. Review a Find Email result instead."
          : "Only unique addresses marked Valid in this column with a known source. No guesses or separate checks."}
      </p>
      {!rows.length ? <p role="status" className="mt-3 text-sm">No {selected && "selected "}rows on this page.</p> :
        <div className="mt-3 divide-y text-sm">
          {Array.from(review.groups, ([reason, indices]) => (
            <div key={reason}>
              <button type="button" aria-expanded={expanded === reason}
                onClick={() => setExpanded(expanded === reason ? "" : reason)}
                className="flex w-full items-center gap-2 rounded px-1 py-2 hover:bg-muted">
                {reason}<span className="ml-auto tabular-nums">{indices.length}</span>
                <ChevronDown aria-hidden="true" className={`size-4 ${expanded === reason ? "rotate-180" : ""}`} />
              </button>
              {expanded === reason && <div className="flex max-h-40 flex-wrap gap-1 overflow-auto py-1">
                {indices.map(index => <Dialog.Close key={index} render={<DesignButton disabled={busy}
                  onClick={() => onVisit(index, column.id)} />}>Row {index + 1}</Dialog.Close>)}
              </div>}
            </div>
          ))}
        </div>}
      <p className="mt-3 text-xs text-muted-foreground">Mailbox checks don’t confirm identity or consent.</p>
    </Dialog.Body>
    <Dialog.Footer>
      <Dialog.Close render={<DesignButton />}>Close</Dialog.Close>
      <DesignButton variant="solid" disabled={busy || !review.count} onClick={download}>Download verified CSV ({review.count})</DesignButton>
    </Dialog.Footer>
  </>
}

// ── Main Editor Page ─────────────────────────────────────────────────────
