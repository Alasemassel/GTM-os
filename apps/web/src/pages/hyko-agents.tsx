import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useEffect, useRef, useState } from "react"
import { Link } from "react-router-dom"
import { ExternalLink, History, Loader2, MessageSquare, Pause, Play, Plus, Send, Table2, X } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Textarea } from "@/components/ui/textarea"
import { Empty, ErrorState, Loading } from "@/components/states"
import { PageHeader } from "@/design-system/patterns/workbench"
import { toast } from "@/lib/notify"
import { fetchWorkbooks } from "@/lib/workbook-api"

// Hyko's research agents (apps/agents) run inside GTM OS on its AI mode. This page shows their status, starts,
// pauses and resumes them, and links the workbooks GTM OS keeps their finds in, all through /api/hyko-agents.

interface AgentStatus {
  agent: string
  name: string
  asleep: boolean
  running: boolean
  done: number
  total: number
  remaining_seconds: number | null
  last_status: string | null
  last_finished_at: string | null
}

interface Org {
  name: string; city?: string; state: string; size?: string
  fit?: number; why?: string; contact?: string; url: string; status?: string
}

const ABOUT: Record<string, string> = {
  radar: "Complaints about agent builders and automation platforms, grouped into issues to turn into Hyko features.",
  linkedin: "People on LinkedIn posting about AI agents or automating their work, and agencies that could partner (Apify, capped at the set budget).",
  starter: "Starter Pack prospects: organisations that reach independent experts, per country, and independent experts on LinkedIn.",
  content: "Real questions our audiences ask about AI agents, automation and sovereignty, for blog posts, videos and LinkedIn posts.",
  conferences: "AI, automation and no-code events in France, Europe, the UK and the US.",
}
/** Agents with their own schedule; the others run when someone starts them. */
const CADENCE: Record<string, string> = { radar: "weekly", conferences: "monthly" }
/** The workbook GTM OS keeps each agent's finds in (created by the API's importer the moment a run ends). */
export const WORKBOOK: Record<string, string> = {
  radar: "Competitor issues", linkedin: "LinkedIn leads", starter: "Starter Pack prospects", content: "Content ideas", conferences: "Events",
}
/** One quick question per agent, next to Run and the progress question. */
const PROMPTS: Record<string, string> = {
  radar: "Which issues should Hyko fix first?",
  linkedin: "Who is worth a message?",
  starter: "Which prospects fit the Starter Pack best?",
  content: "Write a LinkedIn post on the top question",
  conferences: "Which events are worth attending?",
}
const PLACEHOLDER: Record<string, string> = {
  starter: "Run for FR and BE only…",
  conferences: "Run for France and the UK, next 6 months…",
  content: "Run for the automation topic only…",
}

/** One run or search as Issue Radar lists it; the count field differs per agent. */
interface Run {
  id: number; status: string; started_at: string; finished_at: string | null
  done?: number; total?: number; note?: string; error?: string; trigger?: string
  found?: number; new_orgs?: number; new_questions?: number; with_findings?: number
  states?: string[]; countries?: string[]; audiences?: string[]
}

async function getRuns(agent: string): Promise<Run[]> {
  const res = await fetch(`/api/hyko-agents/runs/${encodeURIComponent(agent)}`)
  if (!res.ok) throw new Error("Could not load the runs")
  const data = await res.json()
  return Array.isArray(data) ? data : []
}

function runFound(r: Run) {
  if (r.new_orgs !== undefined) return `${r.new_orgs} new organizations`
  if (r.new_questions !== undefined) return `${r.new_questions} new questions`
  if (r.with_findings !== undefined) return `${r.with_findings} companies with findings`
  if (r.found !== undefined) return `${r.found} found`
  return ""
}

interface ChatMsg { role: "user" | "assistant"; content: string; actions?: string[] }

const chatKey = (agent: string) => `hyko-agent-chat:${agent}`
function loadChat(agent: string): ChatMsg[] {
  try { return JSON.parse(localStorage.getItem(chatKey(agent)) ?? "[]") as ChatMsg[] } catch { return [] }
}
function saveChat(agent: string, msgs: ChatMsg[]) {
  try { localStorage.setItem(chatKey(agent), JSON.stringify(msgs.slice(-40))) } catch { /* private window: this chat is not kept */ }
}

/** Talk with one agent on the workspace's AI mode: it can run, stop, pause and resume itself and write drafts.
 * ponytail: the conversation is kept in this browser (localStorage); move it to chat history to share it across devices. */
function AgentChat({ agent, onClose }: { agent: AgentStatus | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [msgs, setMsgs] = useState<ChatMsg[]>([])
  const [draft, setDraft] = useState("")
  const [watching, setWatching] = useState(false) // a run this chat started: its progress shows until it ends
  const sawRunning = useRef(false)
  const end = useRef<HTMLDivElement>(null)
  const id = agent?.agent
  useEffect(() => { if (id) setMsgs(loadChat(id)); setWatching(false) }, [id])
  useEffect(() => {
    if (!watching || !agent) return
    if (agent.running) { sawRunning.current = true; return }
    if (!sawRunning.current) return
    sawRunning.current = false
    setWatching(false)
    setMsgs(prev => {
      const done = [...prev, { role: "assistant" as const, content: `The run finished (${agent.last_status ?? "done"}). Ask me what I found.` }]
      saveChat(agent.agent, done)
      return done
    })
  }, [watching, agent])
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }) }, [msgs])
  const send = useMutation({
    mutationFn: async (text: string) => {
      const next: ChatMsg[] = [...msgs, { role: "user", content: text }]
      setMsgs(next)
      setDraft("")
      const res = await fetch(`/api/hyko-agents/${encodeURIComponent(agent!.agent)}/chat`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: next.map(({ role, content }) => ({ role, content })) }),
      })
      const body = await res.json().catch(() => null)
      if (!res.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "The agent did not answer")
      const done = [...next, { role: "assistant" as const, content: String(body?.reply ?? ""), actions: body?.actions ?? [] }]
      setMsgs(done)
      saveChat(agent!.agent, done)
      if (body?.actions?.length) void qc.invalidateQueries({ queryKey: ["hyko-agents"] })
      if (body?.actions?.includes("Started a run")) { sawRunning.current = false; setWatching(true) }
    },
    onError: (e: Error) => toast.error(e.message),
  })
  const ask = (text: string) => { if (text.trim() && !send.isPending) send.mutate(text.trim()) }
  return (
    <Sheet open={!!agent} onOpenChange={open => { if (!open) onClose() }}>
      <SheetContent style={{ width: "min(560px, 100vw)" }} className="flex max-w-full flex-col sm:max-w-[560px]">
        <SheetHeader>
          <SheetTitle>{agent?.name ?? ""}</SheetTitle>
          <SheetDescription>Ask it to run, or about what it found. It answers on the AI mode set in Settings.</SheetDescription>
        </SheetHeader>
        <div className="flex flex-wrap gap-2 px-4">
          {["Run", "How is the run going?", PROMPTS[id ?? ""] ?? "What did you find last time?"].map(q => (
            <Button key={q} size="sm" variant="outline" disabled={send.isPending} onClick={() => ask(q)}>{q}</Button>
          ))}
        </div>
        <div className="grid flex-1 content-start gap-3 overflow-y-auto px-4" aria-label="Conversation" aria-live="polite">
          {msgs.map((m, i) => (
            <div key={i} className={m.role === "user" ? "ml-8 rounded-lg bg-muted p-3 text-sm" : "mr-8 grid gap-1 rounded-lg border p-3 text-sm"}>
              <p className="whitespace-pre-wrap">{m.content}</p>
              {m.actions?.map(a => <Badge key={a} variant="secondary" className="w-fit">{a}</Badge>)}
            </div>
          ))}
          {watching && agent?.running && (
            <div className="mr-8 grid gap-2 rounded-lg border p-3 text-sm" role="status">
              <span><Loader2 className="mr-1 inline size-4 animate-spin" aria-hidden="true" />
                Running{agent.total ? `: ${agent.done} of ${agent.total}` : "…"}
                {agent.remaining_seconds != null ? `, about ${Math.max(1, Math.round(agent.remaining_seconds / 60))} min left` : ""}</span>
              {agent.total > 0 && <Progress value={Math.round((agent.done / agent.total) * 100)} aria-label="Run progress" />}
            </div>
          )}
          {send.isPending && <p className="text-sm text-muted-foreground"><Loader2 className="mr-1 inline size-4 animate-spin" aria-hidden="true" />Thinking…</p>}
          <div ref={end} />
        </div>
        <form className="flex gap-2 p-4" onSubmit={e => { e.preventDefault(); ask(draft) }}>
          <Textarea aria-label="Message" rows={2} value={draft} placeholder={PLACEHOLDER[id ?? ""] ?? "What did you find last time?"} onChange={e => setDraft(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(draft) } }} />
          <Button type="submit" size="icon" aria-label="Send" disabled={send.isPending || !draft.trim()}><Send aria-hidden="true" /></Button>
        </form>
      </SheetContent>
    </Sheet>
  )
}

interface Competitor { id: number; name: string; kind: string }

const KINDS: Record<string, string> = { agent_builder: "Agent builder", automation: "Automation platform" }

/** Issue Radar's competitors: the products whose complaints it reads (Reddit, YouTube, review sites, the web). */
function Competitors() {
  const qc = useQueryClient()
  const [name, setName] = useState("")
  const [kind, setKind] = useState("agent_builder")
  const list = useQuery({
    queryKey: ["hyko-agents", "competitors"],
    queryFn: async () => {
      const res = await fetch("/api/hyko-agents/competitors")
      if (!res.ok) throw new Error("Could not load the competitors")
      return (await res.json()) as Competitor[]
    },
  })
  const change = useMutation({
    mutationFn: async (op: { add?: { name: string; kind: string }; remove?: number }) => {
      const res = op.add !== undefined
        ? await fetch("/api/hyko-agents/competitors", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(op.add) })
        : await fetch(`/api/hyko-agents/competitors/${op.remove}/delete`, { method: "POST" })
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(typeof body?.detail === "string" ? body.detail : "That did not work")
      }
    },
    onSuccess: () => { setName(""); void qc.invalidateQueries({ queryKey: ["hyko-agents", "competitors"] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Competitors">
      <h2 className="font-semibold">Competitors Issue Radar watches</h2>
      <p className="text-sm text-muted-foreground">Issue Radar reads complaints about these agent builders and automation platforms. With none, it has nothing to read.</p>
      <ul className="flex flex-wrap gap-2">
        {(list.data ?? []).map(c => (
          <li key={c.id}>
            <Badge variant="secondary" className="gap-1" title={KINDS[c.kind] ?? c.kind}>{c.name}
              <Button type="button" variant="ghost" size="icon" className="size-4" aria-label={`Remove ${c.name}`} disabled={change.isPending}
                onClick={() => change.mutate({ remove: c.id })}><X className="size-3" aria-hidden="true" /></Button>
            </Badge>
          </li>
        ))}
        {list.data?.length === 0 && <li className="text-sm text-muted-foreground">None yet.</li>}
      </ul>
      <form className="flex flex-wrap gap-2" onSubmit={e => { e.preventDefault(); if (name.trim()) change.mutate({ add: { name: name.trim(), kind } }) }}>
        <Input aria-label="Competitor" placeholder="Add a competitor, like n8n" value={name} onChange={e => setName(e.target.value)} className="max-w-xs" />
        <NativeSelect aria-label="Kind" value={kind} onChange={e => setKind(e.target.value)}>
          {Object.entries(KINDS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </NativeSelect>
        <Button type="submit" size="sm" variant="outline" disabled={change.isPending || !name.trim()}><Plus aria-hidden="true" /> Add</Button>
      </form>
    </section>
  )
}

function RunPanel({ agent, onClose }: { agent: AgentStatus | null; onClose: () => void }) {
  const runs = useQuery({
    queryKey: ["hyko-agents", "runs", agent?.agent],
    queryFn: () => getRuns(agent!.agent),
    enabled: !!agent,
    // Poll fast while something runs, slowly otherwise.
    refetchInterval: q => (q.state.data ?? []).some(r => r.status === "running") ? 3_000 : 15_000,
  })
  const orgs = useQuery({
    queryKey: ["hyko-agents", "orgs", agent?.agent],
    queryFn: async () => ((await (await fetch(`/api/hyko-agents/orgs/${agent!.agent}`)).json())?.orgs ?? []) as Org[],
    enabled: agent?.agent === "starter",
    refetchInterval: 15_000,
  })
  return (
    <Sheet open={!!agent} onOpenChange={open => { if (!open) onClose() }}>
      <SheetContent style={{ width: "min(520px, 100vw)" }} className="max-w-full overflow-y-auto sm:max-w-[520px]">
        <SheetHeader>
          <SheetTitle>{agent?.name ?? ""}</SheetTitle>
          <SheetDescription>Runs, progress and notes. Updates live while a run is going.</SheetDescription>
        </SheetHeader>
        <div className="grid gap-4 px-4 pb-6">
          {runs.isLoading ? <Loading rows={3} /> : runs.isError ? <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
            : !runs.data?.length ? <Empty title="No runs yet" description="Press Run now to start one." />
            : (
              <ol className="grid gap-3" aria-label="Runs">
                {runs.data.slice(0, 10).map(r => {
                  const pct = r.total ? Math.round(((r.done ?? 0) / r.total) * 100) : r.status === "running" ? 0 : 100
                  const scope = r.states ?? r.countries ?? r.audiences
                  return (
                    <li key={r.id} className="grid gap-2 rounded-lg border p-3 text-sm">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium">Run #{r.id}{r.trigger ? ` · ${r.trigger}` : ""}</span>
                        <Badge variant={r.status === "failed" ? "destructive" : r.status === "running" ? "default" : "outline"}>
                          {r.status === "running" && <Loader2 className="animate-spin" aria-hidden="true" />}{r.status}
                        </Badge>
                      </div>
                      {(r.status === "running" || r.total) ? (
                        <div className="grid gap-1">
                          <Progress value={pct} aria-label={`Run ${r.id} progress`} />
                          <span className="text-xs text-muted-foreground">{r.total ? `${r.done ?? 0} of ${r.total} done` : "Starting…"}</span>
                        </div>
                      ) : null}
                      {scope?.length ? <p className="text-xs text-muted-foreground">Scope: {scope.join(", ")}</p> : null}
                      <p className="text-xs text-muted-foreground">Started {when(r.started_at)}{r.finished_at ? ` · finished ${when(r.finished_at)}` : ""}</p>
                      {runFound(r) && <p>{runFound(r)}</p>}
                      {r.note && <p className="rounded bg-muted px-2 py-1 text-xs">{r.note}</p>}
                      {r.error && <p className="rounded bg-destructive/10 px-2 py-1 text-xs text-destructive" role="alert">{r.error}</p>}
                    </li>
                  )
                })}
              </ol>
            )}
          {agent?.agent === "starter" && (
            <section className="grid gap-2" aria-label="Results">
              <h3 className="font-semibold">Results · {orgs.data?.length ?? 0} organizations</h3>
              <ul className="grid gap-1 text-sm">
                {(orgs.data ?? []).slice(0, 50).map(o => (
                  <li key={o.url + o.name} className="flex justify-between gap-2 border-b py-1">
                    <span>{o.name} <span className="text-muted-foreground">· {o.state}</span></span>
                    <span className="text-muted-foreground">fit {o.fit || "–"}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

async function getStatus(): Promise<{ agents: AgentStatus[]; ui: string }> {
  const res = await fetch("/api/hyko-agents/status")
  if (res.status === 404) throw new Error("not-configured")
  if (!res.ok) throw new Error("The agents service is unavailable. Check that hyko-agents is running.")
  const data = await res.json()
  return { agents: Array.isArray(data?.agents) ? data.agents : [], ui: res.headers.get("X-Hyko-Agents-UI") ?? "" }
}

/** Pause stops an agent's own schedule and its Run button; resume brings both back. */
async function pauseAgent({ agent, pause }: { agent: string; pause: boolean }) {
  const res = await fetch(`/api/hyko-agents/${encodeURIComponent(agent)}/pause`, { method: pause ? "PUT" : "DELETE" })
  if (!res.ok) throw new Error(pause ? "Could not pause the agent" : "Could not resume the agent")
}

async function runAgent(agent: string) {
  const res = await fetch(`/api/hyko-agents/${encodeURIComponent(agent)}/run`, { method: "POST" })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(typeof body?.detail === "string" ? body.detail : "Could not start the agent")
  }
}

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "never"
}

export default function HykoAgentsPage() {
  const qc = useQueryClient()
  const [openAgent, setOpenAgent] = useState<string | null>(null)
  const [chatAgent, setChatAgent] = useState<string | null>(null)
  // Every 3 s while an agent runs (the chat and cards show its progress), else every 10 s.
  const status = useQuery({ queryKey: ["hyko-agents", "status"], queryFn: getStatus, retry: false,
    refetchInterval: q => q.state.data?.agents.some(a => a.running) ? 3_000 : 10_000 })
  const run = useMutation({
    mutationFn: runAgent,
    onSuccess: (_, agent) => { toast.success("Agent started"); setOpenAgent(agent); void qc.invalidateQueries({ queryKey: ["hyko-agents"] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  const pause = useMutation({
    mutationFn: pauseAgent,
    onSuccess: (_, v) => { toast.success(v.pause ? "Agent paused" : "Agent resumed"); void qc.invalidateQueries({ queryKey: ["hyko-agents"] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  // The importer creates these workbooks per workspace the first time an agent finds something.
  const workbooks = useQuery({ queryKey: ["hyko-agents", "workbooks"], queryFn: fetchWorkbooks, staleTime: 30_000 })
  const workbookId = (agent: string) => workbooks.data?.workbooks.find(w => w.name === WORKBOOK[agent])?.id

  const header = <PageHeader title="Hyko agents" description="Hyko's research agents: run them, chat with each one, and find their results in workbooks." />
  if (status.isLoading) return <div className="workbench-page">{header}<Loading rows={6} /></div>
  if (status.error?.message === "not-configured") return <div className="workbench-page">{header}
    <Empty title="Agents are not connected" description="Set HYKO_AGENTS_URL (for example http://hyko-agents:8000) on the API and restart it." /></div>
  if (status.isError) return <div className="workbench-page">{header}<ErrorState error={status.error} onRetry={() => void status.refetch()} /></div>

  const { agents, ui } = status.data!
  return (
    <div className="workbench-page">
      <PageHeader title="Hyko agents" description="Hyko's research agents: run them, chat with each one, and find their results in workbooks."
        actions={ui ? <a className="inline-flex items-center gap-1 text-sm underline" href={ui} target="_blank" rel="noreferrer">Open Issue Radar <ExternalLink className="size-4" aria-hidden="true" /></a> : undefined} />
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-label="Agents">
        {agents.map(a => (
          <li key={a.agent} className="grid gap-2 rounded-lg border bg-card p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-semibold">{a.name}</h2>
              {a.running ? <Badge>Running {a.total ? `${a.done}/${a.total}` : ""}</Badge>
                : a.asleep ? <Badge variant="secondary">Hibernating</Badge>
                : <Badge variant={a.last_status === "failed" ? "destructive" : "outline"}>{a.last_status ?? "Not run"}</Badge>}
            </div>
            <p className="text-sm text-muted-foreground">{ABOUT[a.agent] ?? ""}</p>
            <p className="text-xs text-muted-foreground">
              Last run: {when(a.last_finished_at)}{CADENCE[a.agent] ? ` · runs ${CADENCE[a.agent]}${a.asleep ? " (paused)" : ""}` : ""}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={a.running || a.asleep || run.isPending} onClick={() => run.mutate(a.agent)}>
                {run.isPending && run.variables === a.agent ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Play aria-hidden="true" />} Run now
              </Button>
              <Button size="sm" onClick={() => setChatAgent(a.agent)}>
                <MessageSquare aria-hidden="true" /> Chat
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setOpenAgent(a.agent)}>
                <History aria-hidden="true" /> {a.running ? "View progress" : "Runs & results"}
              </Button>
              <Button size="sm" variant="ghost" disabled={pause.isPending} onClick={() => pause.mutate({ agent: a.agent, pause: !a.asleep })}>
                {a.asleep ? <Play aria-hidden="true" /> : <Pause aria-hidden="true" />} {a.asleep ? "Resume" : "Pause"}
              </Button>
              {workbookId(a.agent) && (
                <Button size="sm" variant="ghost" render={<Link to={`/workbooks/${workbookId(a.agent)}`} />} nativeButton={false}>
                  <Table2 aria-hidden="true" /> {WORKBOOK[a.agent]}
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
      <Competitors />
      <RunPanel agent={agents.find(a => a.agent === openAgent) ?? null} onClose={() => setOpenAgent(null)} />
      <AgentChat agent={agents.find(a => a.agent === chatAgent) ?? null} onClose={() => setChatAgent(null)} />
    </div>
  )
}
