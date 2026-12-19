import { ArrowLeft } from "lucide-react"
import {
  FeatureDisabledFromError,
  isFeatureDisabledError,
} from "@/components/feature-disabled"
import { Empty, ErrorState, Loading } from "@/components/states"
import { StatusDot } from "@/components/status-dot"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useRun } from "@/lib/automation-hooks"
import { FEATURE, ACTION_TYPE_LABELS, usd, isRunActive } from "./shared"

export function RunDetail({ runId, onBack }: { runId: string; onBack: () => void }) {
  const run = useRun(runId)

  if (isFeatureDisabledError(run.error)) {
    return <FeatureDisabledFromError error={run.error} feature={FEATURE} />
  }

  const r = run.data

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
        <h1 className="text-base font-semibold">Run detail</h1>
        {r && (
          <div className="ml-1">
            <StatusDot status={r.status} />
          </div>
        )}
      </header>
      <Separator />

      {run.isLoading ? (
        <Loading rows={4} />
      ) : run.isError ? (
        <ErrorState error={run.error} onRetry={() => run.refetch()} />
      ) : !r ? null : (
        <>
          {/* Counts */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <Stat label="Matched" value={String(r.matched_rows)} />
            <Stat label="Attempted" value={String(r.actions_attempted)} />
            <Stat label="Succeeded" value={String(r.actions_succeeded)} />
            <Stat label="Skipped" value={String(r.actions_skipped)} />
            <Stat label="Failed" value={String(r.actions_failed)} />
          </div>
          <div className="flex items-center gap-2 text-sm">
            <span className="text-muted-foreground">Total charged</span>
            <span className="font-semibold">{usd(r.total_charged_usd)}</span>
            {isRunActive(r.status) && (
              <Badge variant="secondary" className="text-xs">
                live · refreshing
              </Badge>
            )}
          </div>
          {r.error && (
            <p className="rounded-md border border-destructive/40 p-2 text-xs text-destructive">
              {r.error}
            </p>
          )}

          {/* Action results */}
          <div className="flex flex-col gap-2">
            <h2 className="text-sm font-medium">Action results</h2>
            {r.action_results.length === 0 ? (
              <Empty title={isRunActive(r.status) ? "Waiting for results…" : "No results"} />
            ) : (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="text-xs">#</TableHead>
                      <TableHead className="text-xs">Action</TableHead>
                      <TableHead className="text-xs">Status</TableHead>
                      <TableHead className="text-right text-xs">Charge</TableHead>
                      <TableHead className="text-xs">Summary</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {r.action_results.map((ar) => (
                      <TableRow key={ar.id}>
                        <TableCell className="text-xs">
                          {ar.action_index + 1}
                        </TableCell>
                        <TableCell className="text-xs">
                          {ACTION_TYPE_LABELS[ar.action_type] ?? ar.action_type}
                        </TableCell>
                        <TableCell className="text-xs">
                          <StatusDot status={ar.status} />
                        </TableCell>
                        <TableCell className="text-right text-xs">
                          {usd(ar.charged_usd)}
                        </TableCell>
                        <TableCell className="max-w-[280px] truncate text-xs text-muted-foreground">
                          {ar.error ||
                            ar.skip_reason ||
                            ar.result_summary ||
                            "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}

export function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col rounded-lg border p-2">
      <span className="text-xs uppercase tracking-wide text-muted-foreground">
        {label}
      </span>
      <span className="text-lg font-semibold">{value}</span>
    </div>
  )
}
