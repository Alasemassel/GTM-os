import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ExternalLink, Loader2, RefreshCw } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Empty, ErrorState, Loading } from "@/components/states"
import { PageHeader } from "@/design-system/patterns/workbench"
import { toast } from "@/lib/notify"

// This week & decisions, and the SEO hub: the agents engine's triage and Search Console work, read and changed
// through the allowlisted /api/hyko-agents proxy (internal/api/agentsviews.go).

async function getView<T>(view: string): Promise<T> {
  const res = await fetch(`/api/hyko-agents/views/${view}`)
  if (!res.ok) throw new Error("The agents service is unavailable")
  return res.json() as Promise<T>
}

async function send(method: string, path: string, body?: unknown) {
  const res = await fetch(`/api/hyko-agents/${path}`, {
    method, headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const out = await res.json().catch(() => null)
  if (!res.ok) throw new Error(typeof out?.detail === "string" ? out.detail : "That did not work")
  return out
}

interface WeekItem { key: string; title: string; detail: string; why: string; url: string }
interface WeekAgent { id: string; name: string; items: WeekItem[]; left: number; results: { label: string; count: number }[] }

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="grid gap-3"><h2 className="text-base font-semibold">{title}</h2>{children}</section>
}

function WeekView() {
  const qc = useQueryClient()
  const week = useQuery({ queryKey: ["agents-insights", "week"], queryFn: () => getView<{ agents: WeekAgent[] }>("week") })
  const refresh = () => void qc.invalidateQueries({ queryKey: ["agents-insights"] })
  const decide = useMutation({
    mutationFn: ({ agent, key, action }: { agent: string; key: string; action: string }) => send("POST", `week/${agent}/${encodeURIComponent(key)}`, { action }),
    onSuccess: refresh, onError: (e: Error) => toast.error(e.message),
  })
  if (week.isLoading) return <Loading rows={6} />
  if (week.isError) return <ErrorState error={week.error} onRetry={() => void week.refetch()} />
  const agents = (week.data?.agents ?? []).filter(a => a.items.length)
  return (
    <div className="grid gap-8">
      <Section title="This week">
        {!agents.length ? <Empty title="Nothing to triage" description="New finds show here for a decision: act on them, look again later, or drop them." />
          : agents.map(a => (
            <div key={a.id} className="grid gap-2">
              <h3 className="text-sm font-medium text-muted-foreground">{a.name} · {a.items.length} to decide</h3>
              <ul className="grid gap-2">
                {a.items.map(item => (
                  <li key={item.key} className="grid gap-2 rounded-lg border p-3 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{item.title}</span>
                      {item.url && <a href={item.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs underline">Source <ExternalLink className="size-3" aria-hidden="true" /></a>}
                    </div>
                    <p className="text-muted-foreground">{item.detail}</p>
                    {item.why && <p>{item.why}</p>}
                    <div className="flex gap-2">
                      {[["act", "Act"], ["later", "Later"], ["drop", "Drop"]].map(([action, label]) => (
                        <Button key={action} size="sm" variant={action === "act" ? "default" : "outline"} disabled={decide.isPending}
                          onClick={() => decide.mutate({ agent: a.id, key: item.key, action })}>{label}</Button>
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ))}
      </Section>
    </div>
  )
}

interface SeoStatus { connected: boolean; site: string; service_email: string; pull: { status: string; finished_at: string | null; error: string } | null; stale: boolean }
interface Signal { level: string; title: string; detail: string }
interface Topic { key: string; title: string; kind: string; angle: string; action: string; score: number }
interface Post { id: number; title: string; keyword: string; status: string; words: number }

function SeoView() {
  const qc = useQueryClient()
  const status = useQuery({ queryKey: ["agents-insights", "seo-status"], queryFn: () => getView<SeoStatus>("seo-status"),
    refetchInterval: q => q.state.data?.pull?.status === "running" ? 3_000 : false })
  const dashboard = useQuery({ queryKey: ["agents-insights", "seo-dashboard"], queryFn: () => getView<{ signals: Signal[] }>("seo-dashboard") })
  const priorities = useQuery({ queryKey: ["agents-insights", "seo-priorities"], queryFn: () => getView<{ topics: Topic[] }>("seo-priorities") })
  const posts = useQuery({ queryKey: ["agents-insights", "seo-posts"], queryFn: () => getView<Post[]>("seo-posts") })
  const refresh = () => void qc.invalidateQueries({ queryKey: ["agents-insights"] })
  const pull = useMutation({ mutationFn: () => send("POST", "seo/pulls"), onSuccess: () => { toast.success("Reading Search Console"); refresh() }, onError: (e: Error) => toast.error(e.message) })
  const write = useMutation({ mutationFn: (id: number) => send("POST", `seo/posts/${id}/write`, {}), onSuccess: () => { toast.success("Draft written"); refresh() }, onError: (e: Error) => toast.error(e.message) })
  if (status.isLoading) return <Loading rows={6} />
  if (status.isError) return <ErrorState error={status.error} onRetry={() => void status.refetch()} />
  const s = status.data!
  return (
    <div className="grid gap-8">
      <Section title="Search Console">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
          <div className="grid gap-1">
            <span className="font-medium">{s.connected ? s.site : "Not connected"}</span>
            <span className="text-muted-foreground">
              {s.connected ? (s.pull ? `Last read: ${s.pull.status}${s.pull.finished_at ? `, ${new Date(s.pull.finished_at).toLocaleString()}` : ""}` : "Not read yet")
                : "Add the service account key and the property in Settings → Integrations → Research agents."}
            </span>
          </div>
          <Button size="sm" disabled={!s.connected || pull.isPending || s.pull?.status === "running"} onClick={() => pull.mutate()}>
            {pull.isPending || s.pull?.status === "running" ? <Loader2 className="animate-spin" aria-hidden="true" /> : <RefreshCw aria-hidden="true" />} Read Google data
          </Button>
        </div>
        {(dashboard.data?.signals ?? []).map(sig => (
          <div key={sig.title} className="rounded-lg border p-3 text-sm">
            <Badge variant={sig.level === "bad" ? "destructive" : "secondary"}>{sig.level}</Badge> <span className="font-medium">{sig.title}</span>
            <p className="text-muted-foreground">{sig.detail}</p>
          </div>
        ))}
      </Section>
      <Section title="What to write next">
        {priorities.isLoading ? <Loading rows={4} /> : !(priorities.data?.topics ?? []).length ? <Empty title="No priorities yet" description="Content questions and Search Console data rank topics here." />
          : (
            <ol className="grid gap-2" aria-label="Priorities">
              {priorities.data!.topics.slice(0, 15).map(t => (
                <li key={t.key} className="grid gap-1 rounded-lg border p-3 text-sm">
                  <div className="flex items-center justify-between gap-2"><span className="font-medium">{t.title}</span><Badge variant="outline">{t.action} · {t.score.toFixed(1)}</Badge></div>
                  {t.angle && <p className="text-muted-foreground">{t.angle}</p>}
                </li>
              ))}
            </ol>
          )}
      </Section>
      <Section title="Blog posts">
        {posts.isLoading ? <Loading rows={3} /> : !(posts.data ?? []).length ? <Empty title="No posts planned" description="Posts planned from the priorities show here, with a first draft one click away." />
          : (
            <ul className="grid gap-2" aria-label="Posts">
              {posts.data!.map(p => (
                <li key={p.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
                  <div className="grid gap-1"><span className="font-medium">{p.title}</span><span className="text-muted-foreground">{p.keyword} · {p.status} · {p.words} words</span></div>
                  <Button size="sm" variant="outline" disabled={write.isPending || p.words > 0} onClick={() => write.mutate(p.id)}>
                    {write.isPending && write.variables === p.id ? <Loader2 className="animate-spin" aria-hidden="true" /> : null} {p.words > 0 ? "Drafted" : "Write draft"}
                  </Button>
                </li>
              ))}
            </ul>
          )}
      </Section>
    </div>
  )
}

export default function AgentsInsightsPage({ view }: { view: "week" | "seo" }) {
  return (
    <div className="workbench-page">
      {view === "week"
        ? <PageHeader title="This week & decisions" description="Triage the agents' new finds: act on them, look again later, or drop them." />
        : <PageHeader title="SEO hub" description="Search Console, what to write next, and blog drafts from the content agent." />}
      {view === "week" ? <WeekView /> : <SeoView />}
    </div>
  )
}
