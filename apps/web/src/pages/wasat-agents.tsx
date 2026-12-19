import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { ExternalLink, History, Loader2, Play, Upload } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Empty, ErrorState, Loading } from "@/components/states"
import { PageHeader } from "@/design-system/patterns/workbench"
import { toast } from "@/lib/notify"
import { createWorkbook, fetchWorkbook, fetchWorkbooks, importLeads } from "@/lib/workbook-api"

// wasat-agents (Issue Radar) runs Achref's research agents. GTM OS shows their status, starts runs and imports
// the MSA and mosque finders' organizations into workbooks, all through /api/wasat-agents (an allowlisted proxy).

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
  name: string; school?: string; city?: string; state: string; size?: string
  fit?: number; why?: string; contact?: string; url: string; status?: string
}

const ABOUT: Record<string, string> = {
  radar: "Competitor complaints (Wahed, Betterment, Sarwa, Wealthfront, Musaffa) grouped into issues.",
  screen: "Screens SPUS holdings over a date range; rulings are recorded in Issue Radar.",
  conferences: "Islamic finance and Muslim-founder events in the US, UAE, Qatar and KSA.",
  content: "Real questions people ask, per audience, for blog posts and videos.",
  msa: "Muslim Student Associations per US state, with fit and their own general contact.",
  mosque: "Mosques with young congregations per US state.",
}
const WORKBOOK: Record<string, string> = { msa: "MSAs", mosque: "Mosques" }

/** One run or search as Issue Radar lists it; the count field differs per agent. */
interface Run {
  id: number; status: string; started_at: string; finished_at: string | null
  done?: number; total?: number; note?: string; error?: string; trigger?: string
  found?: number; new_orgs?: number; new_questions?: number; with_findings?: number
  states?: string[]; countries?: string[]; audiences?: string[]
}

async function getRuns(agent: string): Promise<Run[]> {
  const res = await fetch(`/api/wasat-agents/runs/${encodeURIComponent(agent)}`)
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

function RunPanel({ agent, onClose }: { agent: AgentStatus | null; onClose: () => void }) {
  const runs = useQuery({
    queryKey: ["wasat-agents", "runs", agent?.agent],
    queryFn: () => getRuns(agent!.agent),
    enabled: !!agent,
    // Poll fast while something runs, slowly otherwise.
    refetchInterval: q => (q.state.data ?? []).some(r => r.status === "running") ? 3_000 : 15_000,
  })
  const orgs = useQuery({
    queryKey: ["wasat-agents", "orgs", agent?.agent],
    queryFn: async () => ((await (await fetch(`/api/wasat-agents/orgs/${agent!.agent}`)).json())?.orgs ?? []) as Org[],
    enabled: !!agent && !!WORKBOOK[agent.agent],
    refetchInterval: 15_000,
  })
  return (
    <Sheet open={!!agent} onOpenChange={open => { if (!open) onClose() }}>
      <SheetContent style={{ width: "min(520px, 100vw)" }} className="max-w-full overflow-y-auto sm:max-w-[520px]">
        <SheetHeader>
          <SheetTitle>{agent?.name ?? ""}</SheetTitle>
          <SheetDescription>Runs, progress and notes from Issue Radar. Updates live while a run is going.</SheetDescription>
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
          {WORKBOOK[agent?.agent ?? ""] && (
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
  const res = await fetch("/api/wasat-agents/status")
  if (res.status === 404) throw new Error("not-configured")
  if (!res.ok) throw new Error("The agents service is unavailable. Check that wasat-agents is running.")
  const data = await res.json()
  return { agents: Array.isArray(data?.agents) ? data.agents : [], ui: res.headers.get("X-Wasat-Agents-UI") ?? "" }
}

async function runAgent(agent: string) {
  const res = await fetch(`/api/wasat-agents/${encodeURIComponent(agent)}/run`, { method: "POST" })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(typeof body?.detail === "string" ? body.detail : "Could not start the agent")
  }
}

/** "Princeton Muslim Students' Association" and "Princeton Muslim Students Association" are the same org. */
export const orgKey = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "")
/** MSAs are one per campus, so the same university in the same state is the same org whatever it is called. */
export const schoolKey = (school: string | undefined, state: string | undefined) =>
  school?.trim() ? `${orgKey(school)}|${(state ?? "").toUpperCase()}` : ""

async function existingOrgKeys(id: string): Promise<Set<string>> {
  const keys = new Set<string>()
  for (let page = 1; ; page++) {
    const wb = await fetchWorkbook(id, page, 500)
    for (const row of wb.rows) {
      const data = (row.data ?? {}) as Record<string, unknown>
      if (typeof data.company === "string") keys.add(orgKey(data.company))
      const school = schoolKey(typeof data.university === "string" ? data.university : "", typeof data.state === "string" ? data.state : "")
      if (school) keys.add(school)
    }
    if (!wb.has_more) return keys
  }
}

/** Imports a finder's organizations into its workbook (created if missing), skipping orgs already there by name. */
async function importOrgs(kind: string): Promise<{ added: number; total: number; name: string }> {
  const res = await fetch(`/api/wasat-agents/orgs/${kind}`)
  if (!res.ok) throw new Error("Could not read the organizations")
  const orgs: Org[] = (await res.json())?.orgs ?? []
  if (!orgs.length) return { added: 0, total: 0, name: WORKBOOK[kind]! }
  const name = WORKBOOK[kind]!
  const existing = (await fetchWorkbooks()).workbooks.find(w => w.name === name)
  const id = existing?.id ?? (await createWorkbook({ name, description: `${name} found by the wasat-agents finder. Organization-level contacts only.`, source: "empty" })).id
  const seen = existing ? await existingOrgKeys(id) : new Set<string>()
  const fresh = orgs.filter(o => !seen.has(orgKey(o.name)) && !seen.has(schoolKey(o.school, o.state)))
  if (!fresh.length) return { added: 0, total: orgs.length, name }
  const rows = fresh.map(o => {
    const contact = o.contact ?? ""
    return {
      Organization: o.name, University: o.school ?? "", City: o.city ?? "", State: o.state,
      "Size / activity": o.size ?? "", "Fit (1-5)": o.fit ? String(o.fit) : "", "Fit reasons": o.why ?? "",
      Website: contact.includes("@") ? "" : contact, "General email": contact.includes("@") ? contact : "",
      Status: "Identified", "Source URL": o.url,
    }
  })
  const out = await importLeads(id, { rows, create_columns: true, dedupe: true, file_name: `wasat-agents-${kind}.json` })
  return { added: out.added, total: orgs.length, name }
}

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "never"
}

export default function WasatAgentsPage() {
  const qc = useQueryClient()
  const [openAgent, setOpenAgent] = useState<string | null>(null)
  const status = useQuery({ queryKey: ["wasat-agents", "status"], queryFn: getStatus, refetchInterval: 10_000, retry: false })
  const run = useMutation({
    mutationFn: runAgent,
    onSuccess: (_, agent) => { toast.success("Agent started"); setOpenAgent(agent); void qc.invalidateQueries({ queryKey: ["wasat-agents"] }) },
    onError: (e: Error) => toast.error(e.message),
  })
  const imp = useMutation({
    mutationFn: importOrgs,
    onSuccess: r => toast.success(r.total ? `${r.added} new of ${r.total} added to ${r.name}` : "No organizations found yet"),
    onError: (e: Error) => toast.error(e.message),
  })

  const header = <PageHeader title="Wasat agents" description="Achref's research agents (Issue Radar): run them and bring their results into workbooks." />
  if (status.isLoading) return <div className="workbench-page">{header}<Loading rows={6} /></div>
  if (status.error?.message === "not-configured") return <div className="workbench-page">{header}
    <Empty title="Agents are not connected" description="Set WASAT_AGENTS_URL (for example http://wasat-agents:8000) on the API and restart it." /></div>
  if (status.isError) return <div className="workbench-page">{header}<ErrorState error={status.error} onRetry={() => void status.refetch()} /></div>

  const { agents, ui } = status.data!
  return (
    <div className="workbench-page">
      <PageHeader title="Wasat agents" description="Achref's research agents (Issue Radar): run them and bring their results into workbooks."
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
            <p className="text-xs text-muted-foreground">Last run: {when(a.last_finished_at)}</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={a.running || a.asleep || run.isPending} onClick={() => run.mutate(a.agent)}>
                {run.isPending && run.variables === a.agent ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Play aria-hidden="true" />} Run now
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setOpenAgent(a.agent)}>
                <History aria-hidden="true" /> {a.running ? "View progress" : "Runs & results"}
              </Button>
              {WORKBOOK[a.agent] && (
                <Button size="sm" variant="outline" disabled={imp.isPending} onClick={() => imp.mutate(a.agent)}>
                  {imp.isPending && imp.variables === a.agent ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Upload aria-hidden="true" />} Import to {WORKBOOK[a.agent]}
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
      <RunPanel agent={agents.find(a => a.agent === openAgent) ?? null} onClose={() => setOpenAgent(null)} />
    </div>
  )
}
