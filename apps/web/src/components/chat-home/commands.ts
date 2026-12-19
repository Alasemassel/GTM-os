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
  { name: "find", label: "Find organizations", hint: "MSAs, mosques, associations, employers", icon: Search, group: "Find",
    action: { kind: "prompt", text: "Find [20] [MSAs at large universities] in [Texas] with their own general contact" } },
  { name: "people", label: "Find contacts", hint: "An organization's own published contact", icon: Users, group: "Find",
    action: { kind: "prompt", text: "Find the general contact (info@, board@, contact page) for [the MSA at UT Austin]" } },
  { name: "research", label: "Research a partner", hint: "Sourced brief before a call or visit", icon: Building2, group: "Find",
    action: { kind: "prompt", text: "Research [imana.org]: who they serve, upcoming events, and the best Wasat session angle" } },
  { name: "signals", label: "Scan for signals", hint: "New boards, events, competitor complaints", icon: Radar, group: "Find",
    action: { kind: "prompt", text: "Which partners have a new board, an upcoming event or a youth program this month?" } },
  { name: "enrich", label: "Enrich partners", hint: "Fill general emails, socials and about", icon: Sparkles, group: "Work",
    action: { kind: "prompt", text: "Enrich the [MSAs] workbook rows that are missing a general email" } },
  { name: "audience", label: "Build an audience", hint: "Segment partners or consenting leads", icon: Target, group: "Work",
    action: { kind: "prompt", text: "Build an audience of [Texas MSAs with fit 4 or 5] for the 18 January workshop emails" } },
  { name: "outreach", label: "Draft outreach", hint: "Claims-safe draft, a person sends it", icon: Mail, group: "Work",
    action: { kind: "prompt", text: "Draft a partnership email to [audience] offering a free halal-investing workshop (draft only, follow gtm/ICP.md)" } },
  { name: "watch", label: "Watch a partner", hint: "Get told when something changes", icon: Eye, group: "Work",
    action: { kind: "prompt", text: "Watch [partner site] and tell me about new boards, events and programs" } },
  { name: "stats", label: "Pipeline stats", hint: "Where the pipeline stands", icon: BarChart3, group: "Work",
    action: { kind: "prompt", text: "Show me my pipeline stats", run: true } },
  { name: "hot", label: "Hot leads", hint: "Partners worth contacting today", icon: Flame, group: "Work",
    action: { kind: "prompt", text: "Which partners should we contact today, and why?", run: true } },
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
  { title: "Research a partner", body: "A sourced brief before a call or visit", icon: Building2,
    action: { kind: "prompt", text: "Research [imana.org]: who they serve, upcoming events, and the best Wasat session angle" } },
  { title: "Prioritize partners", body: "Highest-fit MSAs, mosques and associations first", icon: Flame,
    action: { kind: "prompt", text: "Which partners should we contact today, and why?", run: true } },
  { title: "Fill missing contacts", body: "General emails and socials for partner rows", icon: Sparkles,
    action: { kind: "prompt", text: "Find partner rows missing a general email and enrich them", run: true } },
  { title: "Spot timely reasons", body: "New boards, events, Ramadan, competitor complaints", icon: Radar,
    action: { kind: "prompt", text: "Which partners have a new board, an upcoming event or a youth program this month?", run: true } },
  { title: "Find MSAs in a state", body: "Large campus MSAs with their own contact", icon: Search,
    action: { kind: "prompt", text: "Build a list of 20 MSAs at large universities in [New Jersey] with their own general contact", run: true } },
  { title: "Import CSV", body: "Upload a list and enrich it in a workbook", icon: Upload,
    action: { kind: "go", to: "/workbooks" } },
]

/** Select the first [placeholder] so typing replaces it. */
export function placeholderRange(text: string): [number, number] | null {
  const start = text.indexOf("[")
  const end = text.indexOf("]", start)
  return start >= 0 && end > start ? [start, end + 1] : null
}
