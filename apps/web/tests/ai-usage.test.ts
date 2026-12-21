import { describe, expect, test } from "bun:test"
import { claudeTurnError, describeConnection, formatTokens, formatUsageLine, monthSpend, showsEffort, type AiModel } from "../src/lib/ai-usage"

const models: AiModel[] = [
  { id: "sonnet", label: "Sonnet 5.5", input_per_mtok: 3, output_per_mtok: 15, supports_effort: true },
  { id: "haiku", label: "Haiku 5", input_per_mtok: 1, output_per_mtok: 5, supports_effort: false },
]

describe("ai usage helpers", () => {
  test("formatTokens", () => {
    expect(formatTokens(340)).toBe("340")
    expect(formatTokens(1234)).toBe("1.2k")
    expect(formatTokens(1000)).toBe("1k")
    expect(formatTokens(12_400)).toBe("12k")
    expect(formatTokens(1_500_000)).toBe("1.5M")
  })
  test("showsEffort", () => {
    expect(showsEffort("sonnet", models)).toBe(true)
    expect(showsEffort("haiku", models)).toBe(false)
    expect(showsEffort("unknown", models)).toBe(false)
  })
  test("formatUsageLine", () => {
    const u = { model: "sonnet", effort: "medium", input_tokens: 1234, output_tokens: 340, cost_usd: 0.0123, month_cost_usd: 1.4, monthly_budget_usd: 20 }
    expect(formatUsageLine(u, models)).toBe("Sonnet 5.5 · medium · 1.2k in / 340 out · $0.0123 · month $1.40 of $20")
    expect(formatUsageLine({ ...u, model: "haiku" }, models)).toBe("Haiku 5 · 1.2k in / 340 out · $0.0123 · month $1.40 of $20")
  })
  test("monthSpend and errors", () => {
    expect(monthSpend(0, 12.5)).toBe("$0.00 of $12.50")
    expect(claudeTurnError(402)).toContain("budget reached")
    expect(claudeTurnError(500, "boom")).toBe("boom")
  })
})

describe("describeConnection", () => {
  test("env credentials are managed by the server", () => {
    expect(describeConnection({ connected: true, method: "api_key" })).toEqual({ text: "Connected with an Anthropic API key (set on the server)", envManaged: true })
    expect(describeConnection({ connected: true, method: "oauth_token" }).envManaged).toBe(true)
  })
  test("login shows the account when known", () => {
    expect(describeConnection({ connected: true, method: "login", account: "a@b.co" })).toEqual({ text: "Connected as a@b.co", envManaged: false })
    expect(describeConnection({ connected: true, method: "login" }).text).toBe("Connected with a Claude login")
    expect(describeConnection({ connected: false, method: null })).toEqual({ text: "Connect your Claude subscription so the chat can use it.", envManaged: false })
  })
})
