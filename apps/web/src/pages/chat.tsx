import { randomId, copyText } from "@/lib/insecure-context"
import { useState, useRef, useEffect, useCallback } from "react"
import { useLocation, useNavigate, useSearchParams } from "react-router-dom"
import { useAuth } from "@/lib/auth-context"
import { fetchOnboarding } from "@/features/onboarding/onboarding-client"
import { isCompanySearch } from "@/components/chat-home/company-search"
import { SavedCompanies } from "@/components/chat-home/saved-companies"
import {
  Send, Bot, Pencil, RotateCcw, Copy, Check, X,
  Sparkles, Search, Globe, Database,
  ShieldAlert, ShieldCheck, AlertTriangle, ChevronDown, Wrench, type LucideIcon
} from "lucide-react"
import type { ToolUIPart } from "ai"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Conversation, ConversationContent, ConversationScrollButton } from "@/components/ai-elements/conversation"
import { Message, MessageAction, MessageActions, MessageContent } from "@/components/ai-elements/message"
import { Tool, ToolContent, ToolHeader, ToolInput } from "@/components/ai-elements/tool"
import { ChainOfThought, ChainOfThoughtContent, ChainOfThoughtHeader } from "@/components/ai-elements/chain-of-thought"
import { Reasoning, ReasoningContent, ReasoningTrigger } from "@/components/ai-elements/reasoning"
import { Task, TaskContent, TaskItem, TaskTrigger } from "@/components/ai-elements/task"
import { Source, Sources, SourcesContent, SourcesTrigger } from "@/components/ai-elements/sources"
import { Suggestion, Suggestions } from "@/components/ai-elements/suggestion"
import {
  Queue, QueueItem, QueueItemAction, QueueItemContent, QueueItemIndicator, QueueList, QueueSection, QueueSectionContent,
  QueueSectionLabel, QueueSectionTrigger,
} from "@/components/ai-elements/queue"
import {
  StackTrace, StackTraceActions, StackTraceContent, StackTraceCopyButton, StackTraceError, StackTraceErrorMessage,
  StackTraceErrorType, StackTraceExpandButton, StackTraceFrames, StackTraceHeader,
} from "@/components/ai-elements/stack-trace"
import {
  Confirmation, ConfirmationAccepted, ConfirmationAction, ConfirmationActions, ConfirmationRejected, ConfirmationRequest, ConfirmationTitle,
} from "@/components/ai-elements/confirmation"
import { Loader } from "@/components/ai-elements/loader"
import { Shimmer } from "@/components/ai-elements/shimmer"
import { useConversationMessages } from "@/lib/hooks"
import {
  CHAT_DRAFT_EVENT,
  COLLECTION_CLARIFICATION_EVENT,
  streamChat,
  streamClaudeTurn,
  ClaudeTurnError,
  type ChatMessage,
  type ChatStreamEvent,
  type ToolCall,
  type ApprovedToolCall,
} from "@/lib/api"
import { queryClient, queryKeys } from "@/lib/query-client"
import { TaskDetailCard } from "@/components/task-detail-card"
import { HybridMessage } from "@/components/openui-renderer"
import { AutopilotPlanCard, type AutopilotPlan } from "@/components/autopilot-plan-card"
import { toast } from "@/lib/notify"
import { ChatHome, ChatSky } from "@/components/chat-home/chat-home"
import { Composer, type ComposerHandle } from "@/components/chat-home/composer"
import { useAiMode } from "@/features/settings/ai-mode"
import { Questionnaire, parseQuestions, type Question } from "@/components/ai-elements/questionnaire"
import { profileKey } from "@/lib/native-connection"

// An unanswered questionnaire survives a reload: kept per conversation in this browser only (a convenience;
// the agent can always ask again). Storage can be unavailable, so every access is guarded.
const questionsKey = (convId: string) => profileKey(`gtm-chat-questions:${convId}`)
function saveQuestions(convId: string | null | undefined, qs: Question[]) {
  if (!convId) return
  try {
    if (qs.length) localStorage.setItem(questionsKey(convId), JSON.stringify(qs))
    else localStorage.removeItem(questionsKey(convId))
  } catch { /* storage unavailable */ }
}
function loadQuestions(convId: string | null | undefined): Question[] {
  if (!convId) return []
  try { return parseQuestions({ questions: JSON.parse(localStorage.getItem(questionsKey(convId)) || "[]") }) } catch { return [] }
}
import { formatUsageLine, type ClaudeUsage, type Effort } from "@/lib/ai-usage"



// ── Tool Execution Indicator ──────────────────────────────────────

// Our stream has no tool ids or states: a call in flight maps to the AI SDK's "input-available" ToolUIPart state.
function ToolIndicator({ toolName, detail }: { toolName: string; detail?: string }) {
  const name = toolName.replace("Running tool: ", "").replace("...", "")
  return (
    <Tool defaultOpen={false}>
      <ToolHeader title={toolTitle(name)} type={`tool-${name}` as ToolUIPart["type"]} state="input-available" />
      <ToolContent><ToolInput input={detail ? { args: detail } : {}} /></ToolContent>
    </Tool>
  )
}

// ── Confirmation Gate ─────────────────────────────────────────────

interface ConfirmationInfo {
  confirmation_id: string
  tool_call: ToolCall
  name: string
  args: Record<string, unknown>
  label: string
  description: string
  level: "high" | "medium" | "low"
}

const LEVEL_COLORS = {
  high: "bg-red-500/10 text-red-700 dark:text-red-300",
  medium: "bg-amber-500/10 text-amber-800 dark:text-amber-300",
  low: "bg-muted text-foreground",
} as const

function ConfirmationItem({ info }: { info: ConfirmationInfo }) {
  // Autopilot plans get the Plan element instead of plain text lines.
  if (info.name === "execute_plan" && info.args?.plan) {
    return <AutopilotPlanCard plan={info.args.plan as AutopilotPlan} />
  }
  const LevelIcon = info.level === "high" ? AlertTriangle : info.level === "medium" ? ShieldAlert : ShieldCheck
  const lines = info.description.split("\n").filter(Boolean)
  return (
    <div className={`flex items-start gap-3 rounded-md p-3 ${LEVEL_COLORS[info.level]}`}>
      <LevelIcon className="size-5 shrink-0 mt-0.5" />
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <span className="text-sm font-medium">{lines[0] || info.label}</span>
          <span className={`px-1.5 py-0.5 text-xs font-medium rounded-full uppercase tracking-wider ${
            info.level === "high" ? "bg-red-500/15"
            : info.level === "medium" ? "bg-amber-500/15"
            : "bg-background text-muted-foreground"
          }`}>{info.level} risk</span>
        </div>
        {lines.slice(1).map((line, i) => (
          <div key={i} className="text-xs text-muted-foreground">{line}</div>
        ))}
      </div>
    </div>
  )
}

// Blocking human-in-the-loop gate (AI Elements Confirmation): the turn paused awaiting approval.
// Resolving resubmits the chat with the per-call approve/deny decisions so the backend executes
// (or skips) each dangerous tool; the gate then stays as an accepted/rejected record.
function ConfirmationGate({
  confirmations, onResolve, disabled, state = "request",
}: {
  confirmations: ConfirmationInfo[]
  onResolve: (decisions: Record<string, "approve" | "deny">) => void
  disabled?: boolean
  state?: "request" | "accepted" | "rejected"
}) {
  const resolveAll = (decision: "approve" | "deny") =>
    onResolve(Object.fromEntries(confirmations.map(c => [c.confirmation_id, decision])))
  const many = confirmations.length > 1
  const names = confirmations.map(c => c.label || toolTitle(c.name)).join(", ")

  // Adapter to the AI SDK approval shape: request → "approval-requested", decided → "approval-responded" + approved.
  const id = confirmations.map(c => c.confirmation_id).join(",")
  const approval = state === "request" ? { id } : { id, approved: state === "accepted" }
  return (
    <Confirmation state={state === "request" ? "approval-requested" : "approval-responded"} approval={approval}>
      <ConfirmationTitle>
        <ConfirmationRequest>
          {many ? `${confirmations.length} actions need your approval before they run:` : "This action needs your approval before it runs:"}
        </ConfirmationRequest>
        <ConfirmationAccepted><span className="inline-flex items-center gap-1.5"><Check className="size-3.5 text-primary" aria-hidden="true" /> Approved: {names}</span></ConfirmationAccepted>
        <ConfirmationRejected><span className="inline-flex items-center gap-1.5"><X className="size-3.5 text-destructive" aria-hidden="true" /> Denied: {names}</span></ConfirmationRejected>
      </ConfirmationTitle>
      <ConfirmationRequest>
        <div className="space-y-2">{confirmations.map(c => <ConfirmationItem key={c.confirmation_id} info={c} />)}</div>
      </ConfirmationRequest>
      <ConfirmationActions>
        <ConfirmationAction variant="ghost" onClick={() => resolveAll("deny")} disabled={disabled}>
          <X className="size-3.5" /> {many ? "Deny all" : "Deny"}
        </ConfirmationAction>
        <ConfirmationAction onClick={() => resolveAll("approve")} disabled={disabled}>
          <Check className="size-3.5" /> {many ? "Approve all" : "Approve"}
        </ConfirmationAction>
      </ConfirmationActions>
    </Confirmation>
  )
}

// ── Reasoning / Steps Timeline ────────────────────────────────────
// A live view of the agent's multi-step tool use this turn, built from the
// tool_call / tool_result / tool_denied stream events.

interface ReasoningStep {
  id: string
  name: string
  title: string
  status: "running" | "done" | "denied" | "error"
  detail?: string
  url?: string
}

/** Everything kept from the last finished turn: shown on its reply, not persisted across reloads. */
interface TurnRecord { steps: ReasoningStep[]; reasoning: string; seconds?: number }

interface TurnError { title: string; message: string; details?: string }

// Tool families shown as one Task each ("subagents" of the turn).
const FAMILIES: Array<{ test: RegExp; title: string; icon: LucideIcon }> = [
  { test: /^WebSearch$/, title: "Searched the web", icon: Globe },
  { test: /^(WebFetch|scrape_website)$/, title: "Read web pages", icon: Globe },
  { test: /^enrich/, title: "Enriched records", icon: Sparkles },
  { test: /^(search|find|list|get|read|count|ambitionbox_search|ambitionbox_jobs)/, title: "Searched workspace", icon: Search },
  { test: /^(create|add|update|import|set|start|draft|execute|verify)/, title: "Worked in the workspace", icon: Database },
]
function familyOf(name: string) {
  const bare = name.replace(/^mcp__[^_]+__/, "")
  return FAMILIES.find(f => f.test.test(bare)) ?? { title: "Other tools", icon: Wrench }
}

function groupSteps(steps: ReasoningStep[]) {
  const groups = new Map<string, { icon: LucideIcon; steps: ReasoningStep[] }>()
  for (const st of steps) {
    const f = familyOf(st.name)
    const g = groups.get(f.title) ?? { icon: f.icon, steps: [] }
    g.steps.push(st)
    groups.set(f.title, g)
  }
  return [...groups.entries()]
}

const URL_RE = /https?:\/\/[^\s<>()[\]"'`]+[^\s<>()[\]"'`.,;:!?]/g
/** Distinct http(s) links in a reply's markdown, then the pages the turn fetched. */
function sourcesFor(content: string, steps: ReasoningStep[] = []): string[] {
  return [...new Set([...(content.match(URL_RE) ?? []), ...steps.flatMap(st => st.url ? [st.url] : [])])]
}

/** Two or three follow-ups picked from the reply's wording; no model call. */
function followUps(content: string): string[] {
  const t = content.toLowerCase()
  const out: string[] = []
  if (/compan|account|lead|prospect|contact/.test(t)) out.push("Draft outreach for these")
  if (/\n\s*([-*]|\d+\.)\s/.test(content) && !/\|\s*-{3,}/.test(content)) out.push("Show as a table")
  if (/compan|account/.test(t)) out.push("Find similar companies")
  if (out.length < 2) out.push("Summarize the key points", "What should I do next?")
  return out.slice(0, 3)
}

// One-line summary of a tool call's arguments, for the reasoning trace.
function summarizeArgs(args: Record<string, unknown> | undefined): string {
  if (!args) return ""
  // Prefer the most informative common args, then fall back to the first value.
  const pref = ["goal", "query", "icp_description", "company", "column_name", "status", "interval"]
  for (const k of pref) {
    const v = args[k]
    if (typeof v === "string" && v.trim()) return v.length > 60 ? v.slice(0, 57) + "…" : v
  }
  const lead = args["lead_id"]
  if (lead !== undefined) return `lead #${lead}`
  for (const v of Object.values(args)) {
    if (typeof v === "string" && v.trim()) return v.length > 60 ? v.slice(0, 57) + "…" : v
    if (typeof v === "number") return String(v)
  }
  return ""
}

// Mark the most recently-started running step with a terminal status. Tools
// run sequentially server-side, so events arrive in order and the last running
// step is the one this result/denial belongs to.
/** "mcp__opengtm__search_companies" → "search companies" (Claude Code tools carry an MCP prefix). */
function toolTitle(name: string): string {
  return name.replace(/^mcp__[^_]+__/, "").replace(/_/g, " ")
}

function markLastRunning(steps: ReasoningStep[], status: "done" | "denied" | "error"): ReasoningStep[] {
  for (let i = steps.length - 1; i >= 0; i--) {
    if (steps[i].status === "running") {
      const next = [...steps]
      next[i] = { ...next[i], status }
      return next
    }
  }
  return steps
}

const STEP_ICON = {
  running: <Loader size={12} className="text-primary" />,
  denied: <X className="size-3 text-muted-foreground" />,
  error: <X className="size-3 text-destructive" />,
  done: <Check className="size-3 text-primary" />,
} as const

/** The turn's thinking and tool steps: a Reasoning block, then one Task per tool family in a Chain of Thought. */
function TurnTrace({ steps, reasoning, live, seconds }: { steps: ReasoningStep[]; reasoning: string; live: boolean; seconds?: number }) {
  if (steps.length === 0 && !reasoning) return null
  const working = live && steps.some(s => s.status === "running")
  const label = working ? "Working…" : `Used ${steps.length} tool${steps.length === 1 ? "" : "s"}`
  return (
    <div className="flex flex-col gap-4">
      {reasoning && (
        <Reasoning className="mb-0" isStreaming={live && steps.length === 0} defaultOpen={live} duration={live ? undefined : seconds}>
          <ReasoningTrigger />
          <ReasoningContent>{reasoning}</ReasoningContent>
        </Reasoning>
      )}
      {steps.length > 0 && (
        <ChainOfThought defaultOpen={live}>
          <ChainOfThoughtHeader>
            {working ? <Shimmer as="span" duration={1.6}>{label}</Shimmer> : label}
          </ChainOfThoughtHeader>
          <ChainOfThoughtContent className="ml-2 border-l pl-4">
            {groupSteps(steps).map(([title, g]) => (
              <Task key={title} defaultOpen={live}>
                <TaskTrigger title={`${title} (${g.steps.length})`}>
                  <div className="flex w-full cursor-pointer items-center gap-2 text-muted-foreground text-sm transition-colors hover:text-foreground">
                    <g.icon className="size-4" aria-hidden="true" />
                    <p className="text-sm">{title} ({g.steps.length})</p>
                    <ChevronDown className="size-4 transition-transform group-data-[state=open]:rotate-180" aria-hidden="true" />
                  </div>
                </TaskTrigger>
                <TaskContent>
                  {g.steps.map(st => (
                    <TaskItem key={st.id} className="flex items-start gap-1.5">
                      <span className="mt-0.5 shrink-0">{STEP_ICON[st.status]}</span>
                      <span className="min-w-0"><span className="capitalize">{st.title}</span>{st.detail && <span className="text-muted-foreground/70"> — {st.detail}</span>}</span>
                    </TaskItem>
                  ))}
                </TaskContent>
              </Task>
            ))}
          </ChainOfThoughtContent>
        </ChainOfThought>
      )}
    </div>
  )
}

function ReplySources({ urls }: { urls: string[] }) {
  if (urls.length === 0) return null
  return (
    <Sources className="mb-0">
      <SourcesTrigger count={urls.length} />
      <SourcesContent>
        {urls.map(u => <Source key={u} href={u} title={u.replace(/^https?:\/\/(www\.)?/, "")} />)}
      </SourcesContent>
    </Sources>
  )
}

// ── Typing Indicator ──────────────────────────────────────────────

function TypingIndicator() {
  return (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader size={14} />
      <Shimmer as="span">Thinking...</Shimmer>
    </div>
  )
}

// ── Message actions ───────────────────────────────────────────────

const ACTIONS_CLASS = "mt-1 opacity-0 transition-opacity duration-200 group-hover:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100"

function CopyAction({ content }: { content: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <MessageAction tooltip={copied ? "Copied" : "Copy"} onClick={() => {
      copyText(content)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    }}>
      {copied ? <Check className="text-primary" /> : <Copy />}
    </MessageAction>
  )
}

// ── Main Chat Page ────────────────────────────────────────────────

interface ChatPageProps {
  activeConvId: string | null
  onConversationCreated: (id: string) => void
  compact: boolean
  request?: { draft?: string; companyResearch?: boolean }
}

export default function ChatPage({ activeConvId, onConversationCreated, compact, request }: ChatPageProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const draft = compact ? null : searchParams.get("draft")

  const { activeWorkspaceId } = useAuth()
  const [companySearch, setCompanySearch] = useState<{ query: string; noModel: boolean } | null>(null)
  const [input, setInput] = useState("")
  const [isLoading, setIsLoading] = useState(false)
  const [streamingContent, setStreamingContent] = useState("")
  const [streamingTool, setStreamingTool] = useState<string | null>(null)
  const [optimisticMessages, setOptimisticMessages] = useState<ChatMessage[]>([])
  const [editingMsgId, setEditingMsgId] = useState<string | null>(null)
  const [editText, setEditText] = useState("")
  const [streamingJobIds, setStreamingJobIds] = useState<string[]>([])
  const [confirmations, setConfirmations] = useState<ConfirmationInfo[]>([])
  const [reasoningSteps, setReasoningSteps] = useState<ReasoningStep[]>([])
  const [streamingReasoning, setStreamingReasoning] = useState("")
  // The last finished turn's trace (tools, thinking), kept on its reply until the next send.
  const [lastTurn, setLastTurn] = useState<TurnRecord | null>(null)
  const [turnErrors, setTurnErrors] = useState<TurnError[]>([])
  // Messages typed while a reply streams; sent one by one when the turn ends.
  const [queue, setQueue] = useState<Array<{ id: string; text: string }>>([])
  // The gate just resolved, shown as approved/denied until the next message.
  const [resolvedGate, setResolvedGate] = useState<{ items: ConfirmationInfo[]; state: "accepted" | "rejected" } | null>(null)
  // Seconds the last turn spent thinking (Reasoning's "Thought for N seconds").
  const [thinkingSeconds, setThinkingSeconds] = useState<number | undefined>(undefined)
  // The agent's open questions (AskUserQuestion): shown as a card until answered, skipped or a new message.
  const [questions, setQuestions] = useState<Question[]>(() => loadQuestions(activeConvId))
  // Opening another conversation shows that conversation's open questions, if any.
  useEffect(() => { setQuestions(loadQuestions(activeConvId)) }, [activeConvId])
  // History of the turn that paused for confirmation, replayed on approve/deny.
  const [pausedHistory, setPausedHistory] = useState<Array<{ role: string; content: string }>>([])

  // Claude Code mode: per-chat model/effort override, last turn's usage, refusal message.
  const { data: aiMode } = useAiMode()
  const claudeMode = aiMode?.mode === "claude_code"
  const [claudeModel, setClaudeModel] = useState<string | null>(null)
  const [claudeEffort, setClaudeEffort] = useState<Effort | null>(null)
  const [lastUsage, setLastUsage] = useState<ClaudeUsage | null>(null)

  const inputRef = useRef<ComposerHandle>(null)
  const editRef = useRef<HTMLTextAreaElement>(null)
  const appliedRequest = useRef<ChatPageProps["request"]>(undefined)
  const companyResearchDraft = useRef(false)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    if (!request || appliedRequest.current === request) return
    appliedRequest.current = request
    if (request.draft) {
      setCompanySearch(null)
      companyResearchDraft.current = request.companyResearch === true
      const suggestion = request.draft
      setInput(previous => previous.trim() ? `${previous}\n${suggestion}` : suggestion)
    }
    if (isLoading) document.querySelector<HTMLButtonElement>("#workspace-assistant button[aria-label=\"Stop generating\"]")?.focus()
    else inputRef.current?.focus()
  }, [request, isLoading])

  useEffect(() => () => { abortRef.current?.abort() }, [])

  useEffect(() => {
    if (!draft || activeConvId) return
    setCompanySearch(null)
    companyResearchDraft.current = false
    setInput(draft)
    const next = new URLSearchParams(searchParams)
    next.delete("draft")
    navigate(`/chat${next.size ? `?${next.toString()}` : ""}${location.hash}`, { replace: true })
    requestAnimationFrame(() => inputRef.current?.focus())
  }, [activeConvId, draft, location.hash, navigate, searchParams])

  useEffect(() => {
    if (compact) return
    const onDraft = (event: Event) => {
      const nextDraft = (event as CustomEvent<{ draft?: string }>).detail?.draft
      if (!nextDraft) return
      setCompanySearch(null)
      companyResearchDraft.current = false
      setInput(nextDraft)
      requestAnimationFrame(() => inputRef.current?.focus())
    }
    window.addEventListener(CHAT_DRAFT_EVENT, onDraft)
    return () => window.removeEventListener(CHAT_DRAFT_EVENT, onDraft)
  }, [compact])

  const { data: detailData, isLoading: isLoadingMessages } = useConversationMessages(activeConvId)

  const serverMessages = detailData?.messages || []
  // Mid-stream the saved conversation can already hold the turn's user message: hide its optimistic twin.
  const savedTail = serverMessages.slice(-optimisticMessages.length || serverMessages.length)
  const displayMessages = [...serverMessages, ...optimisticMessages.filter(o =>
    !savedTail.some(m => m.role === o.role && m.content === o.content))]

  // Focus edit textarea
  useEffect(() => {
    if (editingMsgId && editRef.current) {
      editRef.current.focus()
      editRef.current.setSelectionRange(editRef.current.value.length, editRef.current.value.length)
    }
  }, [editingMsgId])

  // ── Core send ──

  const sendMessages = useCallback(async (
    history: Array<{ role: string; content: string }>,
    optimistic: ChatMessage[],
    opts: { approvedToolCalls?: ApprovedToolCall[]; companyResearch?: boolean; replaceFrom?: string } = {},
  ) => {
    if (opts.replaceFrom && activeConvId) {
      // Hide the replaced turn now; the server drops it before saving the new one.
      queryClient.setQueryData(queryKeys.conversations.detail(activeConvId), (old: typeof detailData) => {
        if (!old?.messages) return old
        const i = old.messages.findIndex(m => m.id === opts.replaceFrom)
        return i < 0 ? old : { ...old, messages: old.messages.slice(0, i) }
      })
    }
    setOptimisticMessages(optimistic)
    setIsLoading(true)
    setStreamingContent("")
    setStreamingTool(null)
    setStreamingJobIds([])
    setConfirmations([])
    setReasoningSteps([])
    setStreamingReasoning("")
    setLastTurn(null)
    setTurnErrors([])
    setPausedHistory(history)  // replayed if the turn pauses for confirmation

    const ac = new AbortController()
    abortRef.current = ac

    let currentConvId = activeConvId
    let paused = false   // turn ended awaiting confirmation — keep gate visible
    let aborted = false
    let partialContent = ""  // mirror of streamingContent for the abort path
    let turnSteps: ReasoningStep[] = []  // mirrors of the trace, saved as lastTurn when the turn ends
    let turnReasoning = ""
    let thinkingStart = 0
    const steps = (f: (prev: ReasoningStep[]) => ReasoningStep[]) => { turnSteps = f(turnSteps); setReasoningSteps(turnSteps) }
    const addError = (e: TurnError) => setTurnErrors(prev => [...prev, e])

    try {
      const onEvent = (event: ChatStreamEvent) => {
        if (ac.signal.aborted) return
        if (event.conversation_id && !currentConvId) {
          currentConvId = event.conversation_id
          onConversationCreated(currentConvId)
          queryClient.invalidateQueries({ queryKey: queryKeys.conversations.all })
        }
        if (event.content) { partialContent += event.content; setStreamingContent(prev => prev + event.content) }
        if (event.reasoning) {
          if (!turnReasoning) thinkingStart = Date.now()
          turnReasoning += event.reasoning
          setStreamingReasoning(turnReasoning)
        }
        if (event.tool_call?.name === "AskUserQuestion") {
          const qs = parseQuestions(event.tool_call.args)
          setQuestions(qs)
          saveQuestions(currentConvId, qs)
        } else if (event.tool_call) {
          const tname = event.tool_call.name
          setStreamingTool(`Running tool: ${tname}...`)
          const detail = summarizeArgs(event.tool_call.args)
          // Tools run one after another: a new call means the previous one finished (Claude Code sends no results).
          const url = /WebFetch$/.test(tname) && typeof event.tool_call.args?.url === "string" && /^https?:\/\//.test(event.tool_call.args.url)
            ? event.tool_call.args.url : undefined
          steps(prev => [...prev.map(st => st.status === "running" ? { ...st, status: "done" as const } : st), {
            id: `${tname}-${prev.length}`, name: tname, title: toolTitle(tname), status: "running", detail, url,
          }])
        }
        if (event.tool_result) {
          setStreamingTool(null)
          // Mark the most recent running step done (tools run sequentially).
          const failed = event.tool_result.result?.error
          if (typeof failed === "string" && failed) {
            steps(prev => markLastRunning(prev, "error"))
            addError({ title: `${toolTitle(event.tool_result.name)} failed`, message: failed, details: JSON.stringify(event.tool_result.result, null, 2) })
          } else steps(prev => markLastRunning(prev, "done"))
          const jobId = event.tool_result?.result?.job_id as string | undefined
          if (jobId) setStreamingJobIds(prev => [...prev, jobId])
        }
        if (event.tool_denied) {
          steps(prev => markLastRunning(prev, "denied"))
        }
        if (event.intent_clarification) {
          window.dispatchEvent(new CustomEvent(COLLECTION_CLARIFICATION_EVENT, {
            detail: event.intent_clarification,
          }))
        }
        if (event.confirmation_required) {
          paused = true
          setConfirmations(prev => [...prev, event.confirmation_required as ConfirmationInfo])
        }
        if (event.warning) toast.warning(event.warning)
        if (event.error) {
          toast.error(event.error)
          // Errors stay on screen as a stack-trace block, not only in a toast.
          addError({ title: claudeMode ? "Claude Code error" : "Chat error", message: event.error })
        }
        if (event.usage) setLastUsage(event.usage)
      }
      if (claudeMode && aiMode) {
        setLastUsage(null)
        await streamClaudeTurn({
          message: history[history.length - 1]?.content ?? "",
          conversation_id: currentConvId,
          model: claudeModel ?? aiMode.model,
          effort: claudeEffort ?? aiMode.effort,
          replace_from: opts.replaceFrom,
        }, onEvent, ac.signal)
      } else {
        await streamChat(history, currentConvId, onEvent, { ...opts, signal: ac.signal })
      }

      if (currentConvId) {
        await queryClient.invalidateQueries({ queryKey: queryKeys.conversations.detail(currentConvId) })
        queryClient.invalidateQueries({ queryKey: queryKeys.conversations.all })
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        aborted = true
        toast("Stopped")
      } else if (err instanceof ClaudeTurnError) {
        toast.error(err.message)
        addError({ title: `Claude Code refused the turn (HTTP ${err.status})`, message: err.message })
      } else {
        const message = err instanceof Error ? err.message : "Chat failed"
        toast.error(message)
        addError({ title: err instanceof Error ? err.name : "Error", message, details: err instanceof Error ? err.stack : undefined })
      }
    } finally {
      abortRef.current = null
      setIsLoading(false)
      setStreamingTool(null)
      setStreamingReasoning("")
      setThinkingSeconds(thinkingStart ? Math.max(1, Math.ceil((Date.now() - thinkingStart) / 1000)) : undefined)
      const finished = turnSteps.map(st => st.status === "running" ? { ...st, status: "done" as const } : st)
      if (!paused && (finished.length || turnReasoning)) setLastTurn({ steps: finished, reasoning: turnReasoning })
      if (document.activeElement?.closest("#workspace-assistant")) inputRef.current?.focus()
      if (paused) {
        // Leave streamingContent + confirmations visible; the gate drives the
        // next step. Do NOT clear them here.
      } else if (aborted) {
        // Keep the partial answer in the transcript instead of discarding it.
        const partial = partialContent
        if (partial.trim()) {
          setOptimisticMessages(prev => [...prev, {
            id: randomId(),
            conversation_id: currentConvId || "",
            role: "assistant",
            content: partial,
            tool_data: null,
            created_at: new Date().toISOString(),
          }])
        }
        setStreamingContent("")
        setStreamingJobIds([])
        setConfirmations([])
        setReasoningSteps([])
      } else {
        setStreamingContent("")
        setStreamingJobIds([])
        setConfirmations([])
        setReasoningSteps([])
        setOptimisticMessages([])
      }
    }
  }, [activeConvId, onConversationCreated, claudeMode, aiMode, claudeModel, claudeEffort])

  // ── Send ──

  const handleSend = useCallback(async (override?: string) => {
    const text = (override ?? input).trim()
    if (!text) return
    if (isLoading) {
      setQueue(q => [...q, { id: randomId(), text }])
      if (override === undefined) setInput("")
      return
    }
    setQuestions([])
    saveQuestions(activeConvId, [])
    setResolvedGate(null)
    const companyResearch = override === undefined && companyResearchDraft.current
    companyResearchDraft.current = false
    if (!compact && !activeConvId && activeWorkspaceId && !companyResearch && isCompanySearch(text)) {
      // Check only on a matching submission. The standard chat path still
      // handles an unknown configuration or an unavailable checklist.
      const check = new AbortController()
      abortRef.current = check
      setIsLoading(true)
      const setup = await fetchOnboarding(check.signal).catch(() => null)
      setIsLoading(false)
      abortRef.current = null
      if (check.signal.aborted) return
      if (setup?.steps.some(step => step.id === "llm_provider" && !step.done)) {
        setCompanySearch({ query: text, noModel: true })
        return
      }
    }
    setCompanySearch(null)

    const userMsg: ChatMessage = {
      id: randomId(),
      conversation_id: activeConvId || "",
      role: "user",
      content: text,
      tool_data: null,
      created_at: new Date().toISOString(),
    }

    setInput("")
    const history = serverMessages.map(m => ({ role: m.role, content: m.content || "" }))
    history.push({ role: "user", content: text })
    await sendMessages(history, [userMsg], { companyResearch })
  }, [input, isLoading, activeConvId, serverMessages, sendMessages, compact, activeWorkspaceId])

  // Send queued messages one by one once the turn (and any approval it waits on) is over.
  useEffect(() => {
    if (isLoading || confirmations.length > 0 || queue.length === 0) return
    const [next, ...rest] = queue
    setQueue(rest)
    void handleSend(next.text)
  }, [isLoading, confirmations.length, queue, handleSend])

  // ── Edit & resubmit ──

  const handleEditSubmit = useCallback(async (msgId: string) => {
    const text = editText.trim()
    if (!text || isLoading) return
    setEditingMsgId(null)

    const msgIndex = serverMessages.findIndex(m => m.id === msgId)
    if (msgIndex === -1) return

    const historyBefore = serverMessages.slice(0, msgIndex).map(m => ({ role: m.role, content: m.content || "" }))
    historyBefore.push({ role: "user", content: text })

    const editedMsg: ChatMessage = {
      id: randomId(),
      conversation_id: activeConvId || "",
      role: "user",
      content: text,
      tool_data: null,
      created_at: new Date().toISOString(),
    }

    await sendMessages(historyBefore, [editedMsg], { replaceFrom: msgId })
  }, [editText, isLoading, serverMessages, activeConvId, sendMessages])

  // ── Regenerate ──

  const handleRegenerate = useCallback(async () => {
    if (isLoading) return
    const lastUserIdx = [...serverMessages].reverse().findIndex(m => m.role === "user")
    if (lastUserIdx === -1) return
    const actualIdx = serverMessages.length - 1 - lastUserIdx
    const history = serverMessages.slice(0, actualIdx + 1).map(m => ({ role: m.role, content: m.content || "" }))
    // The last user message is re-sent (so it shows while streaming) and replaces itself and the old answer.
    await sendMessages(history, [serverMessages[actualIdx]], { replaceFrom: serverMessages[actualIdx].id })
  }, [isLoading, serverMessages, sendMessages])

  // ── Stop the in-flight stream ──
  // Stop also drops queued follow-ups: they were written for the answer being stopped.
  const handleStop = useCallback(() => {
    setQueue([])
    abortRef.current?.abort()
  }, [])

  // ── Resolve a confirmation gate (approve/deny) → resubmit the paused turn ──
  const handleConfirmationResolve = useCallback(async (
    decisions: Record<string, "approve" | "deny">,
  ) => {
    const approvedToolCalls: ApprovedToolCall[] = confirmations.map(c => ({
      tool_call: c.tool_call,
      decision: decisions[c.confirmation_id] ?? "deny",
    }))
    const history = pausedHistory
    setResolvedGate({ items: confirmations, state: Object.values(decisions).includes("approve") ? "accepted" : "rejected" })
    setConfirmations([])
    setStreamingContent("")
    await sendMessages(history, [], { approvedToolCalls })
  }, [confirmations, pausedHistory, sendMessages])

  // Last assistant index for regenerate button
  const lastAssistantIdx = (() => {
    for (let i = displayMessages.length - 1; i >= 0; i--) {
      if (displayMessages[i].role === "assistant") return i
    }
    return -1
  })()

  const isHome = !activeConvId && displayMessages.length === 0
  const composer = (<>
    {turnErrors.length > 0 && <div className="mb-2 w-full max-w-3xl space-y-1.5" role="alert">
      {turnErrors.map((e, i) => (
        <StackTrace key={i} trace={`${e.title}: ${e.message}${e.details ? `\n${e.details}` : ""}`}>
          <StackTraceHeader>
            <StackTraceError>
              <StackTraceErrorType />
              <StackTraceErrorMessage />
            </StackTraceError>
            <StackTraceActions>
              <StackTraceCopyButton />
              <StackTraceExpandButton />
            </StackTraceActions>
          </StackTraceHeader>
          <StackTraceContent>
            {/* Our errors are messages, rarely JS stacks: show the full text, then any parsed frames. */}
            <pre className="whitespace-pre-wrap break-words p-3 text-xs text-muted-foreground">{e.message}{e.details ? `\n\n${e.details}` : ""}</pre>
            <StackTraceFrames showInternalFrames={false} />
          </StackTraceContent>
        </StackTrace>
      ))}
    </div>}
    {queue.length > 0 && <Queue className="mb-2 w-full max-w-3xl bg-background" aria-label="Queued messages">
      <QueueSection>
        <QueueSectionTrigger>
          <QueueSectionLabel count={queue.length} label={queue.length === 1 ? "message queued, sent when this reply ends" : "messages queued, sent when this reply ends"} />
        </QueueSectionTrigger>
        <QueueSectionContent>
          <QueueList>
            {queue.map(q => (
              <QueueItem key={q.id}>
                <div className="flex items-center gap-2">
                  <QueueItemIndicator />
                  <QueueItemContent title={q.text}>{q.text}</QueueItemContent>
                  <QueueItemAction aria-label="Remove from queue" onClick={() => setQueue(prev => prev.filter(x => x.id !== q.id))}>
                    <X className="size-3" />
                  </QueueItemAction>
                </div>
              </QueueItem>
            ))}
          </QueueList>
        </QueueSectionContent>
      </QueueSection>
    </Queue>}
    <Composer
      ref={inputRef}
      value={input}
      onChange={text => {
        if (!text.trim()) companyResearchDraft.current = false
        setInput(text)
      }}
      onSend={handleSend}
      onStop={handleStop}
      isLoading={isLoading}
      variant={isHome && !compact ? "hero" : "dock"}
      claude={claudeMode && aiMode ? {
        models: aiMode.models,
        model: claudeModel ?? aiMode.model,
        effort: claudeEffort ?? aiMode.effort,
        onModel: setClaudeModel,
        onEffort: setClaudeEffort,
      } : undefined}
    />
  </>)

  if (isHome && compact) {
    return <div className="ai-chat flex h-full min-h-0 flex-col justify-end p-3">
      <div className="flex flex-1 items-center justify-center text-muted-foreground" aria-hidden="true"><Bot className="size-8" /></div>
      {composer}
    </div>
  }

  if (isHome) {
    return (
      <div className="gtm-chat ai-chat relative h-full min-h-0 w-full overflow-hidden bg-background">
        <ChatSky />
        <div className="relative h-full overflow-y-auto">
          {companySearch !== null && activeWorkspaceId
            ? <SavedCompanies {...companySearch} workspace={activeWorkspaceId}
              onSearch={query => setCompanySearch({ ...companySearch, query })} onClose={() => {
              setCompanySearch(null)
              requestAnimationFrame(() => inputRef.current?.focus())
            }} />
            : <ChatHome composer={composer} onAction={(action) => inputRef.current?.apply(action)}
              onCompanies={activeWorkspaceId && !isLoading ? () => setCompanySearch({ query: input.trim(), noModel: false }) : undefined} />}
        </div>
      </div>
    )
  }

  return (
    <div className="gtm-chat ai-chat h-full min-h-0 relative bg-background w-full overflow-hidden flex flex-col">
      <Conversation aria-label="Conversation" aria-live="off" className="min-h-0">
        <span role="status" className="sr-only">{isLoading ? "Assistant responding" : displayMessages.at(-1)?.role === "assistant" ? "Assistant response ready" : ""}</span>
        <ConversationContent className="max-w-3xl mx-auto w-full pb-44 pt-6">

          {/* ── Loading ── */}
          {isLoadingMessages && activeConvId && displayMessages.length === 0 && (
            <div className="flex justify-center p-12 text-muted-foreground/60">
              <Loader size={20} />
            </div>
          )}

          {/* Collect all job IDs from tool messages for "merge all" */}
          {(() => {
            const allJobIds = displayMessages
              .filter(m => m.role === "tool" && m.tool_data)
              .map(m => {
                try {
                  const d = typeof m.tool_data === "string" ? JSON.parse(m.tool_data) : m.tool_data
                  return d?.job_id || d?.result?.job_id || null
                } catch { return null }
              })
              .filter(Boolean) as string[]

            if (allJobIds.length < 2) return null

            return (
              <div className="flex items-center justify-between p-2.5 rounded-xl border border-primary/10 bg-primary/5 mb-4 animate-in fade-in duration-300">
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Database className="size-4 text-primary" />
                  <span>{allJobIds.length} tasks in this chat</span>
                </div>
                <Button
                  size="sm"
                  onClick={async () => {
                    try {
                      const { createWorkbookFromJobs } = await import("@/lib/workbook-api")
                      const wb = await createWorkbookFromJobs({ job_ids: allJobIds })
                      toast.success(`Workbook "${wb.name}" created with ${wb.total_rows} leads`)
                      navigate(`/workbooks/${wb.id}`)
                    } catch {
                      toast.error("Failed to create workbook")
                    }
                  }}
                >
                  <Database className="size-3" />
                  Merge all to Workbook
                </Button>
              </div>
            )
          })()}

          <div className="flex flex-col gap-8">
            {displayMessages.map((msg, idx) => {
              const isUser = msg.role === "user"
              const isAssistant = msg.role === "assistant"
              const isTool = msg.role === "tool"
              const isEditing = editingMsgId === msg.id
              const isLastAssistant = idx === lastAssistantIdx
              const isServerMsg = idx < serverMessages.length

              // Extract job_id from tool data for inline task cards
              const toolJobId = (() => {
                if (!isTool || !msg.tool_data) return null
                try {
                  const d = typeof msg.tool_data === "string" ? JSON.parse(msg.tool_data) : msg.tool_data
                  return d?.job_id || d?.result?.job_id || null
                } catch { return null }
              })()

              // Skip tool messages unless they have a job to track
              if (isTool && !toolJobId) return null

              const animation = { className: "animate-in fade-in duration-300", style: { animationDelay: `${Math.min(idx * 30, 150)}ms` } }

              if (isUser) return (
                <Message key={msg.id} from="user" {...animation}>
                  {isEditing ? (
                    <div className="w-full max-w-[80%] md:max-w-[70%] space-y-2 animate-in fade-in zoom-in-95 duration-200">
                      <Textarea
                        ref={editRef}
                        value={editText}
                        onChange={(e) => setEditText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleEditSubmit(msg.id) }
                          if (e.key === "Escape") setEditingMsgId(null)
                        }}
                        className="resize-none min-h-[52px] max-h-[200px] w-full rounded-2xl bg-muted border-primary/20 px-3 py-3 text-[15px] focus-visible:ring-1 focus-visible:ring-primary/30"
                        rows={2}
                      />
                      <div className="flex justify-end gap-1.5">
                        <Button size="sm" variant="ghost" onClick={() => setEditingMsgId(null)} className="h-7 px-3 text-xs rounded-full">
                          Cancel
                        </Button>
                        <Button size="sm" onClick={() => handleEditSubmit(msg.id)} disabled={!editText.trim() || isLoading}
                          className="h-7 px-3 text-xs rounded-full">
                          <Send className="size-3 mr-1.5" /> Submit
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex min-w-0 flex-col items-end gap-1">
                      <MessageContent className="whitespace-pre-wrap">{msg.content}</MessageContent>
                      {!isLoading && isServerMsg && (
                        <MessageActions className={ACTIONS_CLASS}>
                          <CopyAction content={msg.content || ""} />
                          <MessageAction tooltip="Edit message" onClick={() => { setEditingMsgId(msg.id); setEditText(msg.content || "") }}>
                            <Pencil />
                          </MessageAction>
                        </MessageActions>
                      )}
                    </div>
                  )}
                </Message>
              )

              if (isAssistant) return (
                <Message key={msg.id} from="assistant" {...animation}>
                  <MessageContent className="w-full gap-4">
                    {isLastAssistant && !isLoading && lastTurn && <TurnTrace steps={lastTurn.steps} reasoning={lastTurn.reasoning} live={false} seconds={thinkingSeconds} />}
                    <HybridMessage content={msg.content || ""} />
                    <ReplySources urls={sourcesFor(msg.content || "", isLastAssistant && !isLoading ? lastTurn?.steps : undefined)} />
                    {!isLoading && isServerMsg && (
                      <MessageActions className={ACTIONS_CLASS}>
                        <CopyAction content={msg.content || ""} />
                        {isLastAssistant && (
                          <MessageAction tooltip="Regenerate" onClick={handleRegenerate}><RotateCcw /></MessageAction>
                        )}
                      </MessageActions>
                    )}
                    {isLastAssistant && !isLoading && isServerMsg && questions.length === 0 && confirmations.length === 0 && (
                      <Suggestions aria-label="Follow-ups">
                        {followUps(msg.content || "").map(f => <Suggestion key={f} suggestion={f} onClick={t => { void handleSend(t) }} />)}
                      </Suggestions>
                    )}
                  </MessageContent>
                </Message>
              )

              /* ── Inline Task Progress Card ── */
              return (
                <Message key={msg.id} from="assistant" {...animation}>
                  <MessageContent className="w-full"><TaskDetailCard jobId={toolJobId} compact /></MessageContent>
                </Message>
              )
            })}
          </div>

          {lastUsage && !isLoading && (
            <p className="mt-2 font-mono text-[11px] tabular-nums text-muted-foreground/70">{formatUsageLine(lastUsage, aiMode?.models)}</p>
          )}

          {resolvedGate && confirmations.length === 0 && (
            <Message from="assistant" className="mt-6">
              <MessageContent className="w-full">
                <ConfirmationGate confirmations={resolvedGate.items} onResolve={() => {}} state={resolvedGate.state} />
              </MessageContent>
            </Message>
          )}

          {/* ── Streaming Response ── */}
          {(streamingContent || streamingTool || streamingReasoning || reasoningSteps.length > 0 || (isLoading && !streamingContent && !streamingTool)) && (
            <Message from="assistant" className="mt-8 animate-in fade-in slide-in-from-bottom-2 duration-300">
              <MessageContent className="w-full gap-4">
                <TurnTrace steps={reasoningSteps} reasoning={streamingReasoning} live={isLoading} seconds={thinkingSeconds} />
                {streamingTool && !streamingContent && reasoningSteps.length === 0 && (
                  <ToolIndicator toolName={streamingTool} detail={reasoningSteps.findLast(s => s.status === "running")?.detail} />
                )}
                {streamingContent && (
                  <div>
                    <HybridMessage content={streamingContent} isStreaming={true} />
                  </div>
                )}
                {isLoading && !streamingContent && !streamingTool && !streamingReasoning && (
                  <TypingIndicator />
                )}
              </MessageContent>
            </Message>
          )}

          {/* ── The agent's questions ── */}
          {questions.length > 0 && !isLoading && (
            <Message from="assistant" className="mt-6 animate-in fade-in slide-in-from-bottom-2 duration-300">
              <MessageContent className="w-full">
                <Questionnaire key={questions.map(q => q.question).join("\n")} questions={questions} onSubmit={text => { void handleSend(text) }} onDismiss={() => { setQuestions([]); saveQuestions(activeConvId, []) }} />
              </MessageContent>
            </Message>
          )}

          {/* ── Confirmation Gate (human-in-the-loop) ── */}
          {confirmations.length > 0 && (
            <Message from="assistant" className="mt-6 animate-in fade-in slide-in-from-bottom-2 duration-300">
              <MessageContent className="w-full">
                <ConfirmationGate
                  confirmations={confirmations}
                  onResolve={handleConfirmationResolve}
                  disabled={isLoading}
                />
              </MessageContent>
            </Message>
          )}

          {/* ── Inline Task Progress Cards (from streaming) ── */}
          {streamingJobIds.map((jid) => (
            <Message key={jid} from="assistant" className="mt-6 animate-in fade-in slide-in-from-bottom-2 duration-300">
              <MessageContent className="w-full"><TaskDetailCard jobId={jid} compact /></MessageContent>
            </Message>
          ))}

        </ConversationContent>
        <ConversationScrollButton className="bottom-40 z-10" />
      </Conversation>

      {/* ── Input Area ── */}
      <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-background from-60% to-transparent pointer-events-none">
        <div className="mx-auto flex max-w-4xl flex-col items-center px-3 pb-4 pt-8 pointer-events-auto">
          {composer}
          {!compact && <div className="text-center mt-2.5 text-xs text-muted-foreground/60 select-none">
            GTM OS agents can make mistakes. Consider verifying important information.
          </div>}
        </div>
      </div>
    </div>
  )
}
