import { useEffect, useState } from "react"
import { ArrowLeft, Pause, Play } from "lucide-react"
import {
  FeatureDisabledFromError,
  isFeatureDisabledError,
} from "@/components/feature-disabled"
import { Empty, ErrorState, Loading } from "@/components/states"
import { StatusDot } from "@/components/status-dot"
import { Gate, useCanRole } from "@/components/gate"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Separator } from "@/components/ui/separator"
import {
  usePauseTrigger,
  useResumeTrigger,
  useRuns,
  useTrigger,
} from "@/lib/automation-hooks"
import { type TriggerRun } from "@/lib/api"
import {
  FEATURE,
  TRIGGER_TYPE_LABELS,
  ACTION_TYPE_LABELS,
  usd,
  relativeTime,
  isRunActive,
} from "./shared"

export function TriggerDetail({
  triggerId,
  pendingFireKey,
  onBack,
  onEdit,
  onOpenRun,
}: {
  triggerId: string
  pendingFireKey?: string
  onBack: () => void
  onEdit: () => void
  onOpenRun: (runId: string) => void
}) {
  const trigger = useTrigger(triggerId)
  const runs = useRuns(triggerId)
  const pause = usePauseTrigger()
  const resume = useResumeTrigger()
  const { allowed: canAdmin } = useCanRole("admin")
  const [autoOpened, setAutoOpened] = useState(false)

  // Save & Run → match the new TriggerRun by fire_key, then open it.
  useEffect(() => {
    if (!pendingFireKey || autoOpened || !runs.data) return
    const match = runs.data.find((r) => r.fire_key === pendingFireKey)
    if (match) {
      setAutoOpened(true)
      onOpenRun(match.id)
    }
  }, [pendingFireKey, autoOpened, runs.data, onOpenRun])

  if (isFeatureDisabledError(trigger.error)) {
    return <FeatureDisabledFromError error={trigger.error} feature={FEATURE} />
  }

  const t = trigger.data

  // Synthetic pending row while the run materializes.
  const runList: TriggerRun[] = runs.data ?? []
  const showPending =
    !!pendingFireKey && !runList.some((r) => r.fire_key === pendingFireKey)

  return (
    <div className="flex flex-col gap-3 p-3">
      <header className="flex items-center gap-2">
        <Button
          variant="ghost"
          size="icon"
          className="size-7"
          aria-label="Back"
          onClick={onBack}
        >
          <ArrowLeft className="size-4" />
        </Button>
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-base font-semibold">
            {t?.name ?? "Rule"}
          </h1>
          {t && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <StatusDot status={t.enabled ? "enabled" : "disabled"} />
              <span>
                {TRIGGER_TYPE_LABELS[t.trigger_type] ?? t.trigger_type}
              </span>
            </div>
          )}
        </div>
        {t && (
          <div className="flex items-center gap-1.5">
            <Gate need="admin">
              <Button
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={onEdit}
              >
                Edit
              </Button>
            </Gate>
            {t.enabled ? (
              <Gate need="admin">
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 text-xs"
                  disabled={pause.isPending}
                  onClick={() => pause.mutate(triggerId)}
                >
                  <Pause className="size-3" /> Pause
                </Button>
              </Gate>
            ) : (
              <Gate need="admin">
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 text-xs"
                  disabled={resume.isPending}
                  onClick={() => resume.mutate(triggerId)}
                >
                  <Play className="size-3" /> Enable
                </Button>
              </Gate>
            )}
          </div>
        )}
      </header>
      <Separator />

      {trigger.isLoading ? (
        <Loading rows={4} />
      ) : trigger.isError ? (
        <ErrorState error={trigger.error} onRetry={() => trigger.refetch()} />
      ) : !t ? null : (
        <>
          {/* Rule summary */}
          <Card className="flex flex-col gap-2 p-3 text-xs">
            <div className="flex flex-wrap gap-x-6 gap-y-1">
              <span>
                <span className="text-muted-foreground">Condition: </span>
                {t.condition || "—"}
              </span>
              <span>
                <span className="text-muted-foreground">Workbooks: </span>
                {t.scope_workbook_ids.length}
              </span>
              <span>
                <span className="text-muted-foreground">Max $/day: </span>
                {t.max_spend_usd_per_day != null
                  ? usd(t.max_spend_usd_per_day)
                  : "—"}
              </span>
              <span>
                <span className="text-muted-foreground">Stop on error: </span>
                {t.stop_on_error ? "yes" : "no"}
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {t.actions.map((a, i) => (
                <Badge key={i} variant="secondary" className="text-xs">
                  {i + 1}. {ACTION_TYPE_LABELS[a.type] ?? a.type}
                </Badge>
              ))}
            </div>
          </Card>

          {/* Recent runs */}
          <div className="flex flex-col gap-2">
            <h2 className="text-sm font-medium">Recent runs</h2>
            {runs.isLoading ? (
              <Loading rows={3} />
            ) : runs.isError ? (
              <ErrorState error={runs.error} onRetry={() => runs.refetch()} />
            ) : runList.length === 0 && !showPending ? (
              <Empty
                title="No runs yet"
                description={canAdmin ? "Test via Edit → Save & Run." : undefined}
              />
            ) : (
              <div className="flex flex-col gap-1.5">
                {showPending && (
                  <div className="flex items-center gap-3 rounded-lg border border-dashed p-3 text-sm text-muted-foreground">
                    <StatusDot status="queued" />
                    <span className="flex-1">Starting…</span>
                    <span className="text-xs">just now</span>
                  </div>
                )}
                {runList.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className="flex items-center gap-3 rounded-lg border p-3 text-left text-sm transition-colors hover:bg-muted/50"
                    onClick={() => onOpenRun(r.id)}
                  >
                    <StatusDot status={r.status} />
                    <span className="flex-1 truncate">
                      {r.fire_source}
                      {isRunActive(r.status) && (
                        <span className="ml-2 text-xs text-muted-foreground">
                          running…
                        </span>
                      )}
                    </span>
                    <span className="hidden text-xs text-muted-foreground sm:inline">
                      {r.matched_rows} matched · {usd(r.total_charged_usd)}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {relativeTime(r.started_at ?? r.finished_at)}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
