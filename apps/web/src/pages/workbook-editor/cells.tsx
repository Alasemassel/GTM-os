import { CompanyMark } from "@/features/records/company-mark"
import { copyText } from "@/lib/insecure-context"
import { useMemo, createContext, useContext } from "react"
import { Link } from "react-router-dom"
import type { WorkbookLeadRow, Provenance } from "@/lib/workbook-api"
import { Sparkles, Type, Layers, Brain, GitBranch, Send, Globe, Loader2, AlertCircle, Clock, Copy, ChevronRight, Eye, GripVertical, Webhook, Calculator, RefreshCw } from "lucide-react"
import { type WorkbookEmailResult } from "@/lib/workbook-email"
import { cellOutcome } from "@/lib/workbook-outcomes"
import { nextStepFor, toast } from "@/lib/notify"
import { useSortable } from "@dnd-kit/sortable"
import { CSS } from "@dnd-kit/utilities"
import { ResearchEvidenceInspector } from "@/components/workbooks/research-evidence"
import type { ResearchEvidence } from "@/lib/workbook-api"
import { publicDemo } from "./table-features"

// ── Column Type Metadata ─────────────────────────────────────────────────

export const COL_TYPE_META: Record<string, { icon: typeof Type; color: string; label: string; headerBg: string }> = {
  lead_field: { icon: Type, color: "text-[var(--muted-foreground)]", label: "Lead Field", headerBg: "" },
  input: { icon: Type, color: "text-[var(--muted-foreground)]", label: "Lead Field", headerBg: "" },  // Legacy alias
  source: { icon: Globe, color: "text-muted-foreground", label: "Source", headerBg: "" },
  agent: { icon: Brain, color: "text-muted-foreground", label: "Agent", headerBg: "" },
  enrichment: { icon: Sparkles, color: "text-[var(--gtm-chart-purple)]", label: "Enrichment", headerBg: "bg-violet-500/5" },
  waterfall: { icon: Layers, color: "text-[var(--gtm-link)]", label: "Waterfall", headerBg: "bg-blue-500/5" },
  ai_formula: { icon: Brain, color: "text-[var(--gtm-warning)]", label: "AI Formula", headerBg: "bg-amber-500/5" },
  conditional: { icon: GitBranch, color: "text-[var(--gtm-success)]", label: "Conditional", headerBg: "bg-emerald-500/5" },
  output: { icon: Send, color: "text-[var(--gtm-danger)]", label: "Output", headerBg: "bg-rose-500/5" },
  research: { icon: Globe, color: "text-[var(--gtm-link)]", label: "Research", headerBg: "bg-cyan-500/5" },
  http: { icon: Webhook, color: "text-[var(--gtm-chart-teal)]", label: "HTTP API", headerBg: "bg-teal-500/5" },
  formula: { icon: Calculator, color: "text-[var(--gtm-warning)]", label: "Formula", headerBg: "bg-orange-500/5" },
}

// Fields that get type-aware rendering (module-level constant)
export const TYPED_FIELDS = new Set(["website", "linkedin_url", "twitter_url", "facebook_url", "email", "score", "score_tier", "status"])

// ── Cell Status Indicator ────────────────────────────────────────────────

export function CellStatus({ status, error }: { status?: string; error?: string | null }) {
  if (!status || status === "complete") return null
  if (status === "running") return <Loader2 className="size-3 animate-spin text-[var(--gtm-link)] shrink-0" />
  if (status === "error") {
    // Only a real failure is red: no data is a normal result, and a missing setup is something the user can fix.
    const outcome = cellOutcome(status, error)
    if (outcome === "no_data") return <span role="img" aria-label="No data found" title="No data found" className="size-3 text-muted-foreground/50 shrink-0 text-xs leading-3">∅</span>
    if (outcome === "needs_setup") return <Link to={nextStepFor(error)?.to ?? "/settings"} aria-label={`Needs setup: ${error || "open Settings"}`} title={`Needs setup: ${error || "open Settings"}`} className="size-3 text-[var(--gtm-warning)] shrink-0 text-xs leading-3 font-medium" onClick={e => e.stopPropagation()}>!</Link>
    return <AlertCircle aria-label="Error" className="size-3 text-destructive shrink-0" />
  }
  if (status === "pending") return <Clock aria-label="Pending" className="size-3 text-muted-foreground/60 shrink-0" />
  if (status === "skipped") return <span className="size-3 text-muted-foreground/40 shrink-0 text-xs leading-3">—</span>
  return null
}

// ── Domain mark ────────────────────────────────────────────────────────
// A local icon, not a favicon fetched from a third-party service: that would send every domain in the
// workbook to that service on page view.
export function Favicon({ domain }: { domain?: string }) {
  if (!domain) return null
  return <CompanyMark fields={{ domain, name: domain }} />
}

// ── Column Progress Bar ────────────────────────────────────────────────
export function ColumnProgressBar({ rows, colId }: { rows: WorkbookLeadRow[]; colId: string }) {
  const total = rows.length
  if (total === 0) return null
  const completed = rows.filter(r => {
    const overlay = r.enrichments?.[colId]
    return overlay?.status === 'complete'
  }).length
  const pct = Math.round((completed / total) * 100)
  if (pct === 0) return null
  return (
    <div className="col-progress">
      <div className="col-progress-fill" style={{ width: `${pct}%` }} />
    </div>
  )
}

// ── Per-fact provenance card ──────────────────────────────────────────────

// License → colour chip. Green = openly redistributable, amber = public-record /
// scraped (use-at-own-risk), red = proprietary-api (vendor ToS: do not resell).
export const LICENSE_CHIP: Record<string, string> = {
  "CC0-1.0":         "text-[var(--gtm-success)] bg-green-500/10 border-green-500/20",
  "CC-BY-4.0":       "text-[var(--gtm-success)] bg-green-500/10 border-green-500/20",
  "public-record":   "text-[var(--gtm-warning)] bg-amber-500/10 border-amber-500/20",
  "scraped":         "text-[var(--gtm-warning)] bg-amber-500/10 border-amber-500/20",
  "proprietary-api": "text-[var(--gtm-danger)] bg-red-500/10 border-red-500/20",
  "user-provided":   "text-muted-foreground bg-muted border-border",
  "unknown":         "text-muted-foreground bg-muted border-border",
}

// Default staleness threshold (days) when a column has no per-field
// staleness_ttl_days policy. A fact older than this shows a "stale" dot.
export const DEFAULT_STALENESS_DAYS = 90

export function relativeTime(iso?: string | null): string {
  if (!iso) return ""
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ""
  const secs = Math.max(0, (Date.now() - t) / 1000)
  const d = Math.floor(secs / 86400)
  if (d >= 1) return `${d}d ago`
  const h = Math.floor(secs / 3600)
  if (h >= 1) return `${h}h ago`
  const m = Math.floor(secs / 60)
  if (m >= 1) return `${m}m ago`
  return "just now"
}

export function isStale(iso?: string | null, ttlDays = DEFAULT_STALENESS_DAYS): boolean {
  if (!iso) return false
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return false
  return (Date.now() - t) / 86400000 > ttlDays
}

export function ProvenanceCard({ prov, ttlDays }: { prov: Provenance; ttlDays?: number }) {
  const chip = LICENSE_CHIP[prov.license] || LICENSE_CHIP.unknown
  const stale = isStale(prov.fetched_at, ttlDays)
  const rel = relativeTime(prov.fetched_at)
  return (
    <div className="absolute z-50 hidden group-hover/cell:block left-0 top-full mt-1 w-56 rounded-md border bg-popover p-2.5 text-xs shadow-md text-popover-foreground">
      <div className="flex items-center justify-between gap-2 mb-1.5">
        <span className="font-medium truncate">{prov.source}</span>
        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-xs font-medium ${chip}`}>
          {prov.license}
        </span>
      </div>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        {prov.confidence != null && (
          <span>conf {Math.round(prov.confidence * 100)}%</span>
        )}
        {rel && (
          <span className="inline-flex items-center gap-1">
            {stale && (
              <span title="Stale — older than the refresh policy"
                className="inline-block size-1.5 rounded-full bg-amber-500" />
            )}
            {rel}
          </span>
        )}
      </div>
    </div>
  )
}

// ── Editable Cell ────────────────────────────────────────────────────────

export const emailTone = {
  success: "text-[var(--gtm-success)]",
  danger: "text-[var(--gtm-danger)]",
  warning: "text-[var(--gtm-warning)]",
  neutral: "text-muted-foreground",
}


export function CellContent({
  value, displayOverride, status, provider, error, email, provenance, staleTtlDays, isEditable,
  onRerun, rerunning, research, skipped,
}: {
  value: any; status?: string; provider?: string | null; error?: string | null
  displayOverride?: React.ReactNode
  email?: WorkbookEmailResult | null; provenance?: Provenance | null; staleTtlDays?: number
  isEditable: boolean
  research?: ResearchEvidence | null
  /** Selected providers that never ran for this result, with the reason. */
  skipped?: { provider: string; reason: string }[] | null
  /** Re-run this cell's enrichment (force). Shown as a hover affordance. */
  onRerun?: () => void; rerunning?: boolean
}) {
  const displayValue = useMemo(() => {
    if (value == null || value === "") return ""
    const str = typeof value === "string" ? value : JSON.stringify(value)
    if (str.startsWith("[{") || str.startsWith("{")) {
      try {
        const parsed = JSON.parse(str)
        if (Array.isArray(parsed)) {
          const first = parsed[0]
          if (first?.name) return `${first.name}${parsed.length > 1 ? ` +${parsed.length - 1} more` : ""}`
          if (first?.email) return first.email
          return `${parsed.length} items`
        }
        if (parsed.name) return parsed.name
        if (parsed.email) return parsed.email
        return str.slice(0, 80)
      } catch { /* fall through */ }
    }
    return str
  }, [value])

  // Provenance card replaces the plain title tooltip when present.
  const showProvenance = !!provenance && !!displayValue && status === "complete"
  return (
    <div
      data-editable-cell={isEditable ? "true" : undefined}
      className={`relative flex items-center gap-1.5 px-2 h-full min-h-[32px] max-w-full cursor-default group/cell overflow-hidden ${email?.kind === "address" ? "" : "py-1"}`}
      title={showProvenance && !email ? undefined : [
        email?.kind === "verdict" ? email.label : displayValue,
        email?.kind === "address" ? email.label : undefined,
        email && provider ? `via ${provider}` : undefined,
        error ? `Error: ${error}` : !email && !displayValue && provider ? `via ${provider}` : undefined,
        skipped?.length ? `Skipped: ${skipped.map(s => `${s.provider} (${s.reason})`).join(", ")}` : undefined,
        isEditable ? "Double-click or press Enter to edit" : undefined,
      ].filter(Boolean).join("\n") || undefined}
    >
      {showProvenance && <ProvenanceCard prov={provenance!} ttlDays={staleTtlDays} />}
      <CellStatus status={status} error={error} />
      {publicDemo && research && <ResearchEvidenceInspector evidence={research} />}
      {email ? (
        <span className="min-w-0 flex-1">
          {email.kind === "address" && (
            <span className="block truncate text-sm leading-4">{displayOverride ?? displayValue}</span>
          )}
          <span className={`block truncate text-xs font-medium leading-4 ${emailTone[email.tone]}`}>
            {email.label}
          </span>
        </span>
      ) : (
        <span className="truncate text-sm flex-1 min-w-0">
          {displayOverride ?? displayValue}
        </span>
      )}
      {!publicDemo && research && <ResearchEvidenceInspector evidence={research} />}
      {onRerun && (
        <button
          onClick={(e) => { e.stopPropagation(); if (!rerunning) onRerun() }}
          className={`${rerunning ? "inline-flex" : "hidden group-hover/cell:inline-flex"} p-0.5 rounded hover:bg-muted shrink-0`}
          title="Re-run this cell (force)"
        >
          <RefreshCw className={`size-3 text-muted-foreground ${rerunning ? "animate-spin" : ""}`} />
        </button>
      )}
      {displayValue && (
        <button
          onClick={(e) => {
            e.stopPropagation()
            copyText(displayValue)
              .then(() => toast.success("Copied", { duration: 1200 }))
              .catch(() => toast.error("Clipboard access was denied"))
          }}
          className="hidden group-hover/cell:inline-flex p-0.5 rounded hover:bg-muted shrink-0"
          title="Copy"
        >
          <Copy className="size-3 text-muted-foreground" />
        </button>
      )}
      {!email && provider && status === "complete" && (
        <span className="hidden group-hover/cell:inline text-xs text-muted-foreground/50 shrink-0">
          {provider}
        </span>
      )}
    </div>
  )
}
// ── Type-Aware Cell Formatters ──────────────────────────────────────────

export function TypedCellValue({ value, fieldName, accountDomain }: { value: string; fieldName: string; accountDomain?: string }) {
  if (!value || value === "") return <span className="text-muted-foreground/30">—</span>

  // URL fields → clickable link with favicon showing domain only
  if (fieldName === "website" || fieldName === "linkedin_url" || fieldName === "twitter_url" || fieldName === "facebook_url") {
    try {
      const url = value.startsWith("http") ? value : `https://${value}`
      const domain = new URL(url).hostname.replace("www.", "")
      const display = fieldName.includes("linkedin") ? domain.replace("linkedin.com/in/", "")
        : fieldName.includes("twitter") ? domain.replace("twitter.com/", "@")
        : domain
      return (
        <span className="inline-flex items-center gap-1.5 min-w-0">
          <Favicon domain={fieldName === "website" && accountDomain ? accountDomain : domain} />
          <a href={url} target="_blank" rel="noopener" onClick={e => e.stopPropagation()}
            className="text-[var(--gtm-link)] hover:text-blue-300 hover:underline truncate text-sm">
            {display}
          </a>
        </span>
      )
    } catch { /* fall through */ }
  }

  // Email → mailto link
  if (fieldName === "email" && value.includes("@")) {
    return (
      <a href={`mailto:${value}`} onClick={e => e.stopPropagation()}
        className="text-[var(--gtm-link)] hover:text-blue-300 hover:underline truncate text-sm font-mono text-[13px]">
        {value}
      </a>
    )
  }

  // Score → colored badge
  if (fieldName === "score" || fieldName === "score_tier") {
    const num = Number(value)
    if (!isNaN(num)) {
      const color = num >= 80 ? "bg-emerald-500/15 text-[var(--gtm-success)]" : num >= 50 ? "bg-amber-500/15 text-[var(--gtm-warning)]" : "bg-zinc-500/15 text-[var(--muted-foreground)]"
      return <span className={`inline-flex px-1.5 py-0.5 rounded text-xs font-medium tabular-nums ${color}`}>{num}</span>
    }
    // score_tier text
    const tierColor = value === "hot" ? "text-[var(--gtm-success)]" : value === "warm" ? "text-[var(--gtm-warning)]" : "text-[var(--muted-foreground)]"
    return <span className={`text-sm ${tierColor}`}>{value}</span>
  }

  // Status → colored dot
  if (fieldName === "status") {
    const statusColor = value === "new" ? "bg-blue-400" : value === "contacted" ? "bg-amber-400" : value === "qualified" ? "bg-emerald-400" : value === "lost" ? "bg-red-400" : "bg-zinc-400"
    return (
      <span className="inline-flex items-center gap-1.5 text-sm">
        <span className={`size-2 rounded-full ${statusColor}`} />
        {value}
      </span>
    )
  }

  return null // fallback to default CellContent display
}

export function rowIdentity(row: WorkbookLeadRow) {
  const fields = {...row.lead,...row.data}
  return {
    name:String(fields.full_name || fields.contact_person || fields.name || fields.company || row.company || fields.email || fields.domain || "Unnamed record"),
    detail:String(fields.contact_title || fields.title || fields.domain || fields.email || fields.website || ""),
  }
}

export function RecordPreviewButton({ row, condensed, onPreview }: { row: WorkbookLeadRow; condensed: boolean; onPreview: () => void }) {
  const { name, detail } = rowIdentity(row)
  // The grid cell is the keyboard stop. Space opens the same preview there.
  return (
    <button type="button" tabIndex={-1} aria-haspopup="dialog"
      title={`Preview ${name} (Space)`} className="workbook-preview-trigger"
      onClick={event => {
        if (event.shiftKey) event.currentTarget.closest("td")?.focus()
        else onPreview()
      }}>
      <span className="sr-only">{condensed ? `Preview ${name}` : "Preview "}</span>
      {!condensed && <span className="workbook-record-identity">
        <strong>{name}</strong>{" "}
        {detail && detail !== name && <span>{detail}</span>}
      </span>}
      {condensed
        ? <Eye aria-hidden="true" className="mx-auto size-4 text-muted-foreground" />
        : <ChevronRight aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />}
    </button>
  )
}

// ── Sortable Column Header (DnD wrapper) ─────────────────────────────────

export const ColumnDragContext = createContext<Pick<ReturnType<typeof useSortable>, "attributes" | "listeners" | "setActivatorNodeRef"> | null>(null)
export function ColumnDragHandle({ name }: { name: string }) {
  const drag = useContext(ColumnDragContext)
  return <button type="button" ref={drag?.setActivatorNodeRef} {...drag?.attributes} {...drag?.listeners} aria-label={`Move ${name} column`} title="Move column: Space to pick up, arrow keys to move, Escape to cancel" className="workbook-column-drag" onClick={event => event.stopPropagation()}><GripVertical aria-hidden="true" className="size-3" /></button>
}

export function SortableColumnHeader({ id, w, className, children, ...rest }: {
  id: string; w: number; className?: string; children: React.ReactNode;
  [key: string]: any;
}) {
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id, disabled: publicDemo })

  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
    width: w,
    maxWidth: w,
  }

  return (
    <th
      ref={setNodeRef}
      style={style}
      className={className}
      {...rest}
    >
      <ColumnDragContext.Provider value={{attributes,listeners,setActivatorNodeRef}}>{children}</ColumnDragContext.Provider>
    </th>
  )
}

// ── Inline cost chip ─────────────────────────────────────────────────────
// Replaces the old blocking window.confirm() spend gate. Always-visible:
// shows spend-to-date (polled live while a run is active) and, on hover, the
// estimated cost of the next run. Click opens the Source Engine cost tab to set
// a budget ceiling. Free OSS providers cost $0, so most runs read "$0.000".
