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
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"

export const AI_MODE_KEY = ["settings", "ai-mode"] as const

export function useAiMode() {
  return useQuery({ queryKey: AI_MODE_KEY, queryFn: fetchAiMode, staleTime: 30_000, retry: 0 })
}

const MODES = {
  provider: "Provider API key: chat runs on the AI provider configured below.",
  claude_code: "Claude Code: chat runs through the Claude Agent SDK runner on the server, billed per token.",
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
      <ToggleGroup aria-label="AI mode" value={[draft.mode]} disabled={readOnly}
        onValueChange={(v: string[]) => v[0] && setDraft({ ...draft, mode: v[0] as AiModeSettings["mode"] })}>
        <ToggleGroupItem value="provider">Provider API key</ToggleGroupItem>
        <ToggleGroupItem value="claude_code">Claude Code</ToggleGroupItem>
      </ToggleGroup>
      <p className="text-xs text-muted-foreground">{MODES[draft.mode]}</p>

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
          : <span className="text-amber-700 dark:text-amber-400">Claude Code runner not configured (needs ANTHROPIC_API_KEY on the server)</span>}
      </p>
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      {!readOnly && <Button size="sm" onClick={submit} disabled={save.isPending}>{save.isPending ? "Saving…" : "Save"}</Button>}
    </section>
  )
}
