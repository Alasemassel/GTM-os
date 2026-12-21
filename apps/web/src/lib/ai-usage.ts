// Pure helpers for the Claude Code AI mode: usage line, token counts, effort visibility.

export interface AiModel { id: string; label: string; input_per_mtok: number; output_per_mtok: number; supports_effort: boolean }

export interface ClaudeUsage {
  model: string
  effort?: string
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens?: number
  cache_creation_input_tokens?: number
  cost_usd: number
  month_cost_usd: number
  monthly_budget_usd: number
}

export const EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const
export type Effort = (typeof EFFORTS)[number]

/** 950 → "950", 1234 → "1.2k", 12000 → "12k", 1500000 → "1.5M". */
export function formatTokens(n: number): string {
  if (n < 1000) return String(Math.round(n))
  const [value, unit] = n < 1e6 ? [n / 1e3, "k"] : [n / 1e6, "M"]
  return `${value < 10 ? Math.round(value * 10) / 10 : Math.round(value)}${unit}`
}

export function formatUsd(n: number): string {
  return `$${n < 1 && n > 0 ? n.toFixed(4) : n.toFixed(2)}`
}

export function modelLabel(id: string, models: AiModel[] = []): string {
  return models.find(m => m.id === id)?.label ?? id
}

/** Whether the effort picker applies to this model (unknown models: no). */
export function showsEffort(modelId: string, models: AiModel[] = []): boolean {
  return models.find(m => m.id === modelId)?.supports_effort ?? false
}

/** "Sonnet 5.5 · medium · 1.2k in / 340 out · $0.0123 · month $1.40 of $20" */
export function formatUsageLine(u: ClaudeUsage, models: AiModel[] = []): string {
  const parts = [modelLabel(u.model, models)]
  if (u.effort && showsEffort(u.model, models)) parts.push(u.effort)
  parts.push(`${formatTokens(u.input_tokens)} in / ${formatTokens(u.output_tokens)} out`)
  parts.push(formatUsd(u.cost_usd))
  parts.push(`month ${monthSpend(u.month_cost_usd, u.monthly_budget_usd)}`)
  return parts.join(" · ")
}

/** "$1.40 of $20" (whole budgets drop the cents). */
export function monthSpend(cost: number, budget: number): string {
  const b = Number.isInteger(budget) ? `$${budget}` : `$${budget.toFixed(2)}`
  return `$${cost.toFixed(2)} of ${b}`
}

/** Friendly message for the errors POST /api/claude/turn returns before streaming. */
export function claudeTurnError(status: number, detail?: string): string {
  if (status === 402) return "Monthly Claude budget reached — an admin can raise it in Settings → AI mode."
  if (status === 409) return "Claude Code mode is off for this workspace. An admin can switch it in Settings → AI mode."
  if (status === 503) return "Claude Code runner not configured (run `claude auth login` on the server, or set ANTHROPIC_API_KEY)."
  return detail || `Claude request failed (${status})`
}

/** The runner's Claude sign-in (GET /api/claude/connection). */
export interface ClaudeConnection { connected: boolean; method: "api_key" | "oauth_token" | "login" | null; account?: string }

/** One status line for the connection, and whether the environment manages it (no Connect/Disconnect). */
export function describeConnection(c: ClaudeConnection): { text: string; envManaged: boolean } {
  if (c.method === "api_key") return { text: "Connected with an Anthropic API key (set on the server)", envManaged: true }
  if (c.method === "oauth_token") return { text: "Connected with a Claude OAuth token (set on the server)", envManaged: true }
  if (c.connected) return { text: c.account ? `Connected as ${c.account}` : "Connected with a Claude login", envManaged: false }
  return { text: "Connect your Claude subscription so the chat can use it.", envManaged: false }
}
