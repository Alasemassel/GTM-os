import { useEffect, useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { disconnectClaude, fetchAiMode, fetchClaudeConnection, finishClaudeConnection, startClaudeConnection, updateAiMode, type AiModeSettings } from "@/lib/api"
import { describeConnection, EFFORTS, monthSpend, showsEffort } from "@/lib/ai-usage"
import { queryClient } from "@/lib/query-client"
import { useRole } from "@/lib/automation-hooks"
import { toast } from "@/lib/notify"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect } from "@/components/ui/native-select"
import { Progress } from "@/components/ui/progress"

export const AI_MODE_KEY = ["settings", "ai-mode"] as const

export function useAiMode() {
  return useQuery({ queryKey: AI_MODE_KEY, queryFn: fetchAiMode, staleTime: 30_000, retry: 0 })
}

const MODES = {
  provider: { title: "LLM providers", detail: "Chat uses your provider API keys below (OpenRouter, OpenAI, …) and the model set on the default provider." },
  claude_code: { title: "Claude Code", detail: "Chat uses Claude through the server's Claude Code login, with the model and effort below." },
} as const

export function AiModeCard() {
  const { data, isLoading, isError } = useAiMode()
  const { canAdmin } = useRole()
  const [draft, setDraft] = useState<Pick<AiModeSettings, "mode" | "model" | "effort"> & { budget: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (data) setDraft({ mode: data.mode, model: data.model, effort: data.effort, budget: String(data.monthly_budget_usd) })
  }, [data])
  const save = useMutation({
    mutationFn: updateAiMode,
    onSuccess: next => { queryClient.setQueryData(AI_MODE_KEY, next); setError(null); toast.success("AI mode saved") },
    onError: err => setError(err instanceof Error ? err.message : "Could not save AI mode"),
  })

  if (isLoading) return null
  if (isError || !data || !draft) return <p className="text-sm text-muted-foreground">AI mode settings are unavailable.</p>

  const readOnly = !canAdmin
  const budget = Number(draft.budget)
  const pct = data.monthly_budget_usd > 0 ? Math.min(100, (data.month_cost_usd / data.monthly_budget_usd) * 100) : 0
  const submit = () => {
    if (!Number.isFinite(budget) || budget < 0) { setError("Monthly budget must be a number of 0 or more."); return }
    save.mutate({ mode: draft.mode, model: draft.model, effort: draft.effort, monthly_budget_usd: budget })
  }

  return (
    <section aria-label="AI mode" className="space-y-3 rounded-lg border p-4">
      <div>
        <h2 className="text-sm font-medium">AI mode</h2>
        {readOnly && <p className="text-xs text-muted-foreground">Only admins can change these settings.</p>}
      </div>
      <div role="radiogroup" aria-label="AI mode" className="grid gap-2 sm:grid-cols-2">
        {(["provider", "claude_code"] as const).map(m => {
          const on = draft.mode === m
          const ready = m === "provider" || data.runner_configured
          return (
            <Button key={m} type="button" variant="outline" role="radio" aria-checked={on} disabled={readOnly || save.isPending}
              onClick={() => {
                if (on) return
                setDraft({ ...draft, mode: m })
                // One click switches: the choice is saved at once, the other mode stays configured.
                save.mutate({ mode: m, model: draft.model, effort: draft.effort, monthly_budget_usd: Number(draft.budget) || 0 })
              }}
              className={`h-auto justify-start whitespace-normal flex items-start gap-3 rounded-md border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60 ${on ? "border-primary bg-primary/5" : "hover:bg-muted/50"}`}>
              <span aria-hidden="true" className={`mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border ${on ? "border-primary" : ""}`}>
                {on && <span className="size-2 rounded-full bg-primary" />}
              </span>
              <span className="min-w-0 space-y-0.5">
                <span className="block text-sm font-medium">{MODES[m].title}{on && " · in use"}</span>
                <span className="block text-xs text-muted-foreground">{MODES[m].detail}</span>
                {!ready && <span className="block text-xs text-amber-700 dark:text-amber-400">Not ready: connect Claude below (admins).</span>}
              </span>
            </Button>
          )
        })}
      </div>

      {draft.mode === "claude_code" && <>
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="space-y-1">
          <Label htmlFor="ai-mode-model">Default model</Label>
          <NativeSelect id="ai-mode-model" value={draft.model} disabled={readOnly}
            onChange={e => setDraft({ ...draft, model: e.target.value })}>
            {data.models.map(m => <option key={m.id} value={m.id}>{m.label} (${m.input_per_mtok} in / ${m.output_per_mtok} out per MTok)</option>)}
          </NativeSelect>
        </div>
        {showsEffort(draft.model, data.models) && <div className="space-y-1">
          <Label htmlFor="ai-mode-effort">Effort</Label>
          <NativeSelect id="ai-mode-effort" value={draft.effort} disabled={readOnly}
            onChange={e => setDraft({ ...draft, effort: e.target.value as AiModeSettings["effort"] })}>
            {EFFORTS.map(e => <option key={e} value={e}>{e}</option>)}
          </NativeSelect>
        </div>}
        <div className="space-y-1">
          <Label htmlFor="ai-mode-budget">Monthly budget (USD)</Label>
          <Input id="ai-mode-budget" type="number" min={0} step="1" inputMode="decimal" value={draft.budget} disabled={readOnly}
            aria-invalid={!!error || undefined} onChange={e => setDraft({ ...draft, budget: e.target.value })} />
        </div>
      </div>

      <div className="space-y-1">
        <p className="text-xs text-muted-foreground">This month: {monthSpend(data.month_cost_usd, data.monthly_budget_usd)}</p>
        <Progress value={pct} aria-label="Monthly Claude spend" />
      </div>
      {canAdmin
        ? <ClaudeConnectionBlock />
        : <p className="text-xs" role="status">
          {data.runner_configured
            ? "Claude Code runner configured."
            : <span className="text-amber-700 dark:text-amber-400">Claude is not connected: ask an admin to connect it here.</span>}
        </p>}
      {!readOnly && <Button size="sm" onClick={submit} disabled={save.isPending}>{save.isPending ? "Saving…" : "Save Claude settings"}</Button>}
      </>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </section>
  )
}

const CONNECTION_KEY = ["settings", "claude-connection"] as const

/** Connect Claude: start a login on the runner, open Claude's sign-in page, paste back the code it shows. */
function ClaudeConnectionBlock() {
  const conn = useQuery({ queryKey: CONNECTION_KEY, queryFn: fetchClaudeConnection, retry: 0 })
  const [url, setUrl] = useState<string | null>(null)
  const [code, setCode] = useState("")
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: CONNECTION_KEY })
    void queryClient.invalidateQueries({ queryKey: AI_MODE_KEY })
  }
  const fail = (err: unknown) => setError(err instanceof Error ? err.message : "Claude connection failed")
  const start = useMutation({
    mutationFn: async () => {
      // Open the tab inside the click so pop-up blockers allow it; point it at Claude once the link is back.
      const tab = window.open("about:blank", "_blank")
      try {
        const r = await startClaudeConnection()
        if (tab) { tab.opener = null; tab.location.href = r.url }
        return r
      } catch (e) { tab?.close(); throw e }
    },
    onSuccess: r => { setUrl(r.url); setCode(""); setError(null) },
    onError: fail,
  })
  const finish = useMutation({
    mutationFn: () => finishClaudeConnection(code.trim()),
    onSuccess: () => { setUrl(null); setCode(""); setError(null); refresh(); toast.success("Claude connected") },
    onError: fail,
  })
  const disconnect = useMutation({
    mutationFn: disconnectClaude,
    onSuccess: () => { setConfirming(false); setError(null); refresh(); toast.success("Claude disconnected") },
    onError: fail,
  })

  if (conn.isLoading) return null
  if (conn.isError || !conn.data) return <p className="text-xs text-muted-foreground" role="status">{conn.error instanceof Error ? conn.error.message : "Claude connection status is unavailable."}</p>
  const { text, envManaged } = describeConnection(conn.data)
  const busy = start.isPending || finish.isPending || disconnect.isPending

  return (
    <div className="space-y-2 rounded-md border p-3" aria-label="Claude connection">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={conn.data.connected ? "default" : "outline"}>{conn.data.connected ? "Connected" : "Not connected"}</Badge>
        <span className="text-xs text-muted-foreground" role="status">{text}</span>
      </div>
      {!envManaged && conn.data.connected && (confirming
        ? <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs">Disconnect Claude? Chat in Claude Code mode stops until someone connects again.</span>
          <Button size="sm" variant="destructive" disabled={busy} onClick={() => disconnect.mutate()}>{disconnect.isPending ? "Disconnecting…" : "Disconnect"}</Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => setConfirming(false)}>Cancel</Button>
        </div>
        : <Button size="sm" variant="outline" disabled={busy} onClick={() => setConfirming(true)}>Disconnect</Button>)}
      {!envManaged && !conn.data.connected && !url &&
        <Button size="sm" disabled={busy} onClick={() => start.mutate()}>{start.isPending ? "Starting…" : "Connect Claude"}</Button>}
      {url && <form className="space-y-2" onSubmit={e => { e.preventDefault(); if (code.trim()) finish.mutate() }}>
        <p className="text-xs text-muted-foreground">
          Sign in on the Claude tab that opened (or <a href={url} target="_blank" rel="noopener noreferrer" className="underline">open the sign-in page</a>), then copy the code Claude shows.
        </p>
        <Label htmlFor="claude-code">Paste the code Claude shows you</Label>
        <div className="flex gap-2">
          <Input id="claude-code" value={code} autoComplete="off" spellCheck={false} disabled={finish.isPending}
            aria-invalid={!!error || undefined} onChange={e => setCode(e.target.value.replace(/[\r\n]/g, ""))} />
          <Button size="sm" type="submit" disabled={!code.trim() || finish.isPending}>{finish.isPending ? "Finishing…" : "Finish"}</Button>
          <Button size="sm" type="button" variant="ghost" disabled={finish.isPending} onClick={() => { setUrl(null); setError(null) }}>Cancel</Button>
        </div>
      </form>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </div>
  )
}
