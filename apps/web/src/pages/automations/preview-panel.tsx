import { useEffect, useState } from "react"
import { BoolMark } from "@/components/semantic-icons"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { Badge } from "@/components/ui/badge"
import { Card } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Switch } from "@/components/ui/switch"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { type PreviewResult } from "@/lib/api"
import { ACTION_TYPE_LABELS, usd } from "./shared"

// ── Preview panel ───────────────────────────────────────────────────────────

export function PreviewPanel({
  result,
  cap,
  overCap,
}: {
  result: PreviewResult
  cap: number | null
  overCap: boolean
}) {
  return (
    <Card className="flex flex-col gap-2 p-3">
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium">Dry-run preview</span>
        <span className="text-xs text-muted-foreground">
          {result.matched} matched
        </span>
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-xs text-muted-foreground">Projected total</span>
        <span
          className={`text-base font-semibold ${
            overCap ? "text-destructive" : ""
          }`}
        >
          {usd(result.projected_total_usd)}
        </span>
        {overCap && cap != null && (
          <Badge variant="destructive" className="text-xs">
            over daily cap ({usd(cap)})
          </Badge>
        )}
      </div>
      {result.sample.length > 0 && (
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="text-xs">Row</TableHead>
                <TableHead className="text-xs">Pass</TableHead>
                <TableHead className="text-xs">Action</TableHead>
                <TableHead className="text-right text-xs">
                  Would charge
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.sample.slice(0, 10).flatMap((row) =>
                row.actions.length === 0
                  ? [
                      <TableRow key={row.row_id}>
                        <TableCell className="text-xs">{row.row_id}</TableCell>
                        <TableCell className="text-xs">
                          <BoolMark value={row.condition_pass} label={row.condition_pass ? "Condition passed" : "Condition failed"} />
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground">
                          —
                        </TableCell>
                        <TableCell className="text-right text-xs">—</TableCell>
                      </TableRow>,
                    ]
                  : row.actions.map((a, ai) => (
                      <TableRow key={`${row.row_id}-${ai}`}>
                        <TableCell className="text-xs">
                          {ai === 0 ? row.row_id : ""}
                        </TableCell>
                        <TableCell className="text-xs">
                          {ai === 0 ? <BoolMark value={row.condition_pass} label={row.condition_pass ? "Condition passed" : "Condition failed"} /> : null}
                        </TableCell>
                        <TableCell className="text-xs">
                          {ACTION_TYPE_LABELS[a.type] ?? a.type}
                        </TableCell>
                        <TableCell className="text-right text-xs">
                          {usd(a.would_charge_usd)}
                        </TableCell>
                      </TableRow>
                    )),
              )}
            </TableBody>
          </Table>
        </div>
      )}
    </Card>
  )
}

// ── Run confirm dialog ──────────────────────────────────────────────────────

export function RunConfirmDialog({
  open,
  onOpenChange,
  preview,
  cap,
  overCap,
  pending,
  canAdmin,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  preview: PreviewResult | null
  cap: number | null
  overCap: boolean
  pending: boolean
  canAdmin: boolean
  onConfirm: (dryRun: boolean) => void
}) {
  const [dryRun, setDryRun] = useState(true)
  const [understood, setUnderstood] = useState(false)

  // reset when (re)opened
  useEffect(() => {
    if (open) {
      setDryRun(true)
      setUnderstood(false)
    }
  }, [open])

  const needAck = !dryRun && overCap
  const confirmDisabled = !canAdmin || (needAck && !understood)

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Run rule"
      description="Rule saved."
      confirmLabel={dryRun ? "Start dry run" : "Run for real"}
      destructive={!dryRun}
      confirmDisabled={confirmDisabled}
      pending={pending}
      onConfirm={() => onConfirm(dryRun)}
    >
      <div className="flex flex-col gap-3 text-sm">
        {preview ? (
          <div className="flex items-baseline gap-2">
            <span className="text-xs text-muted-foreground">
              Projected total
            </span>
            <span
              className={`font-semibold ${overCap ? "text-destructive" : ""}`}
            >
              {usd(preview.projected_total_usd)}
            </span>
            <span className="text-xs text-muted-foreground">
              · {preview.matched} matched
            </span>
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            Preview to estimate costs.
          </p>
        )}
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={dryRun} onCheckedChange={(c) => setDryRun(c)} />
          Dry run (no charges, no side effects)
        </label>
        {needAck && cap != null && preview && (
          <label className="flex items-start gap-2 rounded-md border border-destructive/40 p-2 text-xs">
            <Checkbox
              checked={understood}
              onCheckedChange={(c) => setUnderstood(!!c)}
            />
            <span>
              Projected {usd(preview.projected_total_usd)} exceeds the daily cap
              of {usd(cap)}. I understand and want to run for real.
            </span>
          </label>
        )}
        {!canAdmin && (
          <p className="text-xs text-destructive">
            Only workspace admins can run rules.
          </p>
        )}
      </div>
    </ConfirmDialog>
  )
}
