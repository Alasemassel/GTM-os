import { useEffect, useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { fetchAiMode, updateAiMode, type AiModeSettings } from "@/lib/api"
import { EFFORTS, monthSpend, showsEffort } from "@/lib/ai-usage"
import { queryClient } from "@/lib/query-client"
import { useRole } from "@/lib/automation-hooks"
import { toast } from "@/lib/notify"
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
                {!ready && <span className="block text-xs text-amber-700 dark:text-amber-400">Not ready: run `claude auth login` on the server, or set ANTHROPIC_API_KEY.</span>}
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
      <p className="text-xs" role="status">
        {data.runner_configured
          ? "Claude Code runner configured."
          : <span className="text-amber-700 dark:text-amber-400">Claude Code runner not configured (run `claude auth login` on the server, or set ANTHROPIC_API_KEY)</span>}
      </p>
      {!readOnly && <Button size="sm" onClick={submit} disabled={save.isPending}>{save.isPending ? "Saving…" : "Save Claude settings"}</Button>}
      </>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </section>
  )
}
