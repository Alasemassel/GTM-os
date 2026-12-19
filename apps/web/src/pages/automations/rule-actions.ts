import { type ActionType, type RuleAction } from "@/lib/api"

/** UI-friendly action shape; serialized to RuleAction on save. */
export interface UIAction {
  type: ActionType
  // re_enrich
  columnIds: string[]
  // push_crm
  crmType: string
  crmFields: { k: string; v: string }[]
  // webhook
  webhookUrl: string
  webhookMethod: string
  webhookBody: string
  webhookSecretRef: string
  // legacy (read-only passthrough)
  legacyConfig?: Record<string, unknown>
  readOnly?: boolean
}

export function emptyAction(type: ActionType): UIAction {
  return {
    type,
    columnIds: [],
    crmType: "hubspot",
    crmFields: [],
    webhookUrl: "",
    webhookMethod: "POST",
    webhookBody: "",
    webhookSecretRef: "",
  }
}

export function actionToUI(a: RuleAction, allowLegacy: boolean): UIAction {
  const c = a.config ?? {}
  const ui = emptyAction(a.type)
  if (a.type === "re_enrich") {
    ui.columnIds = Array.isArray(c.column_ids) ? (c.column_ids as string[]) : []
  } else if (a.type === "push_crm") {
    ui.crmType = typeof c.type === "string" ? c.type : "hubspot"
    const fm = (c.field_map ?? {}) as Record<string, unknown>
    ui.crmFields = Object.entries(fm).map(([k, v]) => ({ k, v: String(v) }))
  } else if (a.type === "webhook") {
    ui.webhookUrl = typeof c.url === "string" ? c.url : ""
    ui.webhookMethod = typeof c.method === "string" ? c.method : "POST"
    ui.webhookBody = c.body ? JSON.stringify(c.body, null, 2) : ""
    ui.webhookSecretRef =
      typeof c.header_secret_ref === "string" ? c.header_secret_ref : ""
  } else {
    // sequencer / send_email — keep config, render read-only when legacy is off
    ui.legacyConfig = c
    ui.readOnly = !allowLegacy
  }
  return ui
}

/** Returns a serialized action or an error string. */
export function uiToAction(a: UIAction): { action?: RuleAction; error?: string } {
  switch (a.type) {
    case "re_enrich":
      if (a.columnIds.length === 0)
        return { error: "Re-enrich needs at least one column." }
      return { action: { type: a.type, config: { column_ids: a.columnIds } } }
    case "push_crm": {
      const field_map: Record<string, string> = {}
      for (const { k, v } of a.crmFields) {
        if (k.trim()) field_map[k.trim()] = v
      }
      return {
        action: { type: a.type, config: { type: a.crmType, field_map } },
      }
    }
    case "webhook": {
      const url = a.webhookUrl.trim()
      try {
        const u = new URL(url)
        if (u.protocol !== "http:" && u.protocol !== "https:")
          return { error: "Webhook URL must be http(s)." }
        if (u.username || u.password)
          return { error: "Webhook URL must not embed credentials." }
      } catch {
        return { error: "Webhook URL is not a valid URL." }
      }
      const config: Record<string, unknown> = { url, method: a.webhookMethod }
      if (a.webhookBody.trim()) {
        try {
          config.body = JSON.parse(a.webhookBody)
        } catch {
          return { error: "Webhook body must be valid JSON." }
        }
      }
      if (a.webhookSecretRef.trim())
        config.header_secret_ref = a.webhookSecretRef.trim()
      return { action: { type: a.type, config } }
    }
    default:
      return { action: { type: a.type, config: a.legacyConfig ?? {} } }
  }
}

export function move<T>(arr: T[], from: number, to: number): T[] {
  if (to < 0 || to >= arr.length) return arr
  const copy = [...arr]
  const [item] = copy.splice(from, 1)
  copy.splice(to, 0, item)
  return copy
}
