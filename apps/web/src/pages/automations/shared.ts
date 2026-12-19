import { type ActionType, type TriggerType } from "@/lib/api"

export const FEATURE = "Automations"

// ── Labels / small helpers ──────────────────────────────────────────────────

export const TRIGGER_TYPE_LABELS: Record<TriggerType, string> = {
  on_signal: "Signal",
  on_row_changed: "Row changed",
  on_row_added: "Row added",
  on_schedule: "Schedule",
  on_audience_enter: "Audience entry",
  on_audience_exit: "Audience exit",
}

export const ACTION_TYPE_LABELS: Record<ActionType, string> = {
  re_enrich: "Re-enrich",
  push_crm: "Push to CRM",
  webhook: "Webhook",
  sequencer: "Sequencer (legacy)",
  send_email: "Send email (legacy)",
}

export const SCHEDULE_INTERVALS = ["hourly", "daily", "weekly"] as const
export const CRM_TYPES = ["hubspot", "salesforce", "attio", "pipedrive"] as const
export const WEBHOOK_METHODS = ["POST", "PUT", "GET"] as const

export const usd = (n: number) =>
  `$${(Number.isFinite(n) ? n : 0).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`

export function relativeTime(iso: string | null): string {
  if (!iso) return "—"
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return "—"
  const diff = Date.now() - t
  const min = Math.round(diff / 60000)
  if (min < 1) return "just now"
  if (min < 60) return `${min}m ago`
  const hr = Math.round(min / 60)
  if (hr < 24) return `${hr}h ago`
  return `${Math.round(hr / 24)}d ago`
}

export const isRunActive = (s: string) => s === "queued" || s === "running"
