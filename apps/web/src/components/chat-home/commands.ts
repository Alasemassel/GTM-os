/**
 * Everything the chat can start: slash commands and the prompt suggestions on the empty state.
 *
 * A `prompt` action fills the composer (the first [placeholder] is selected so
 * the user can type over it); `run: true` sends it straight away. A `go`
 * action navigates to a page instead.
 */
import {
  BarChart3, Building2, Eye, Flame, Mail, Megaphone, Plug, Plus, Radar,
  Search, Settings, Sparkles, Table2, Target, Upload, Users, Workflow,
  type LucideIcon,
} from "lucide-react"

export type ChatAction =
  | { kind: "prompt"; text: string; run?: boolean }
  | { kind: "go"; to: string }

export interface SlashCommand {
  name: string
  label: string
  hint: string
  icon: LucideIcon
  group: "Find" | "Work" | "Go to"
  action: ChatAction
}

export const SLASH_COMMANDS: SlashCommand[] = [
  { name: "find", label: "Find companies", hint: "Department leaders, CIOs, consultancies, agencies", icon: Search, group: "Find",
    action: { kind: "prompt", text: "Find [20] [consultancies with 50-500 employees] in [France] with a finance or operations leader" } },
  { name: "people", label: "Find contacts", hint: "Decision makers at a company", icon: Users, group: "Find",
    action: { kind: "prompt", text: "Find the CFO, COO or CIO at [company.com] with sources" } },
  { name: "research", label: "Research an account", hint: "Sourced brief before a call or demo", icon: Building2, group: "Find",
    action: { kind: "prompt", text: "Research [company.com]: what they do, a recent signal, and the best Hyko angle (department use case, Starter Pack or self-hosting)" } },
  { name: "signals", label: "Scan for signals", hint: "Ops hiring, AI initiatives, new CIO/COO", icon: Radar, group: "Find",
    action: { kind: "prompt", text: "Which target accounts are hiring for ops or automation roles, launching an AI initiative or have a new CIO or COO this month?" } },
  { name: "enrich", label: "Enrich accounts", hint: "Fill emails, LinkedIn URLs and about", icon: Sparkles, group: "Work",
    action: { kind: "prompt", text: "Enrich the [finance leaders] workbook rows that are missing an email" } },
  { name: "audience", label: "Build an audience", hint: "Segment accounts by fit and department", icon: Target, group: "Work",
    action: { kind: "prompt", text: "Build an audience of [finance and ops leaders with fit 4 or 5] for a Hyko demo invitation" } },
  { name: "outreach", label: "Draft outreach", hint: "Claims-safe draft, a person sends it", icon: Mail, group: "Work",
    action: { kind: "prompt", text: "Draft a first-touch email to [audience] about one Hyko use case for their team (draft only, follow gtm/RULES.md and gtm/ICP.md)" } },
  { name: "watch", label: "Watch an account", hint: "Get told when something changes", icon: Eye, group: "Work",
    action: { kind: "prompt", text: "Watch [company site] and tell me about new hires, AI initiatives and news" } },
  { name: "stats", label: "Pipeline stats", hint: "Where the pipeline stands", icon: BarChart3, group: "Work",
    action: { kind: "prompt", text: "Show me my pipeline stats", run: true } },
  { name: "hot", label: "Hot leads", hint: "Accounts worth contacting today", icon: Flame, group: "Work",
    action: { kind: "prompt", text: "Which accounts should we contact today, and why?", run: true } },
  { name: "workbook", label: "Workbooks", hint: "Tables that enrich themselves", icon: Table2, group: "Go to", action: { kind: "go", to: "/workbooks" } },
  { name: "import", label: "Import a CSV", hint: "Open a workbook, then import a file", icon: Upload, group: "Go to", action: { kind: "go", to: "/workbooks" } },
  { name: "leads", label: "Leads", hint: "Every lead in this workspace", icon: Users, group: "Go to", action: { kind: "go", to: "/leads" } },
  { name: "campaigns", label: "Campaigns", hint: "Sequences and sends", icon: Megaphone, group: "Go to", action: { kind: "go", to: "/campaigns" } },
  { name: "automations", label: "Automations", hint: "Rules that run on new rows", icon: Workflow, group: "Go to", action: { kind: "go", to: "/automations" } },
  { name: "sources", label: "Sources", hint: "Providers and connectors", icon: Plug, group: "Go to", action: { kind: "go", to: "/sources" } },
  { name: "settings", label: "Settings", hint: "Workspace, keys and team", icon: Settings, group: "Go to", action: { kind: "go", to: "/settings" } },
  { name: "new", label: "New chat", hint: "Start over", icon: Plus, group: "Go to", action: { kind: "go", to: "/chat" } },
]

/** Match on name first, then label/hint; an empty query lists everything. */
export function matchCommands(query: string): SlashCommand[] {
  const q = query.trim().toLowerCase()
  if (!q) return SLASH_COMMANDS
  const starts = SLASH_COMMANDS.filter(c => c.name.startsWith(q))
  const words = (c: SlashCommand) => `${c.label} ${c.hint}`.toLowerCase().split(/[^a-z0-9]+/)
  const rest = SLASH_COMMANDS.filter(c => !starts.includes(c) && words(c).some(w => w.startsWith(q)))
  return [...starts, ...rest]
}

export interface Suggestion { title: string; body: string; icon: LucideIcon; action: ChatAction }

export const SUGGESTIONS: Suggestion[] = [
  { title: "Research an account", body: "A sourced brief before a call or demo", icon: Building2,
    action: { kind: "prompt", text: "Research [company.com]: what they do, a recent signal, and the best Hyko angle (department use case, Starter Pack or self-hosting)" } },
  { title: "Prioritize accounts", body: "Highest-fit department leaders and CIOs first", icon: Flame,
    action: { kind: "prompt", text: "Which accounts should we contact today, and why?", run: true } },
  { title: "Fill missing contacts", body: "Emails and LinkedIn URLs for account rows", icon: Sparkles,
    action: { kind: "prompt", text: "Find account rows missing an email and enrich them", run: true } },
  { title: "Spot timely reasons", body: "Ops hiring, AI initiatives, new CIO/COO", icon: Radar,
    action: { kind: "prompt", text: "Which target accounts are hiring for ops or automation roles, launching an AI initiative or have a new CIO or COO this month?", run: true } },
  { title: "Find consultancies", body: "Consultancies and agencies with client delivery work", icon: Search,
    action: { kind: "prompt", text: "Build a list of 20 consultancies and agencies in [France] with a delivery or operations leader", run: true } },
  { title: "Import CSV", body: "Upload a list and enrich it in a workbook", icon: Upload,
    action: { kind: "go", to: "/workbooks" } },
]

/** Select the first [placeholder] so typing replaces it. */
export function placeholderRange(text: string): [number, number] | null {
  const start = text.indexOf("[")
  const end = text.indexOf("]", start)
  return start >= 0 && end > start ? [start, end + 1] : null
}
