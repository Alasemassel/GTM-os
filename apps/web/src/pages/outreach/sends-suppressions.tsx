import { useState } from "react"
import { toast } from "@/lib/notify"
import { Send, XCircle, Ban } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Badge } from "@/components/ui/badge"
import { StatusDot } from "@/components/status-dot"
import { Loading, Empty, ErrorState } from "@/components/states"
import { Gate } from "@/components/gate"
import { useSequenceSends, useSuppressions, useAddSuppression, useRemoveSuppression } from "@/lib/automation-hooks"
import type { Suppression } from "@/lib/api"

export const PAGE_SIZE = 25

export function SendsLog({ id }: { id: string }) {
  const [page, setPage] = useState(0)
  const sends = useSequenceSends(id)

  if (sends.isLoading) return <Loading rows={4} />
  if (sends.isError) return <ErrorState error={sends.error} onRetry={() => sends.refetch()} />

  const all = sends.data?.sends ?? []
  if (all.length === 0) {
    return <Empty icon={Send} title="No sends yet" />
  }

  const pages = Math.ceil(all.length / PAGE_SIZE)
  const rows = all.slice(page * PAGE_SIZE, page * PAGE_SIZE + PAGE_SIZE)

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-xs">
          <thead className="bg-muted/40 text-xs text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left font-medium">To</th>
              <th className="px-3 py-2 text-left font-medium">Step</th>
              <th className="px-3 py-2 text-left font-medium">Subject</th>
              <th className="px-3 py-2 text-left font-medium">Status</th>
              <th className="px-3 py-2 text-left font-medium">Sent</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {rows.map((s) => (
              <tr key={s.id} className="hover:bg-muted/20">
                <td className="px-3 py-1.5">{s.to_email}</td>
                <td className="px-3 py-1.5 tabular-nums">{s.step_number + 1}</td>
                <td className="max-w-[220px] truncate px-3 py-1.5">{s.subject}</td>
                <td className="px-3 py-1.5">
                  <StatusDot status={s.status} />
                  {s.skip_reason && (
                    <span className="ml-1 text-xs text-muted-foreground">({s.skip_reason})</span>
                  )}
                </td>
                <td className="px-3 py-1.5 text-muted-foreground">
                  {s.sent_at ? new Date(s.sent_at).toLocaleString() : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 text-xs text-muted-foreground">
          <Button
            size="sm"
            variant="outline"
            className="h-6 text-xs"
            disabled={page === 0}
            onClick={() => setPage((p) => p - 1)}
          >
            Prev
          </Button>
          <span>
            {page + 1} / {pages}
          </span>
          <Button
            size="sm"
            variant="outline"
            className="h-6 text-xs"
            disabled={page >= pages - 1}
            onClick={() => setPage((p) => p + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  )
}

export function SuppressionsView({ canAdmin }: { canAdmin: boolean }) {
  const supp = useSuppressions()
  const [email, setEmail] = useState("")
  const add = useAddSuppression({
    onSuccess: () => {
      toast.success("Suppression added")
      setEmail("")
    },
  })
  const remove = useRemoveSuppression({
    onSuccess: () => toast.success("Suppression removed"),
  })

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <div className="flex-1 space-y-1">
          <Label htmlFor="supp-email" className="text-xs text-muted-foreground">
            Suppress an email
          </Label>
          <Input
            id="supp-email"
            type="email"
            placeholder="address@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="h-8 max-w-xs text-xs"
          />
        </div>
        <Gate need="admin">
          <Button
            size="sm"
            variant="outline"
            className="h-8 gap-1 text-xs"
            disabled={!email.trim() || add.isPending}
            onClick={() => add.mutate(email.trim())}
          >
            <Ban className="size-3" /> Add
          </Button>
        </Gate>
      </div>

      {supp.isLoading ? (
        <Loading rows={3} />
      ) : supp.isError ? (
        <ErrorState error={supp.error} onRetry={() => supp.refetch()} />
      ) : (supp.data?.suppressions ?? []).length === 0 ? (
        <Empty icon={Ban} title="No suppressed addresses" />
      ) : (
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full text-xs">
            <thead className="bg-muted/40 text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 text-left font-medium">Email</th>
                <th className="px-3 py-2 text-left font-medium">Reason</th>
                <th className="px-3 py-2 text-left font-medium">Source</th>
                <th className="px-3 py-2 text-right font-medium" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {(supp.data?.suppressions ?? []).map((s: Suppression) => (
                <tr key={s.id} className="hover:bg-muted/20">
                  <td className="px-3 py-1.5">{s.email}</td>
                  <td className="px-3 py-1.5 text-muted-foreground">{s.reason || "—"}</td>
                  <td className="px-3 py-1.5 text-muted-foreground">
                    {s.source || "—"}
                    {s.locked && (
                      <Badge variant="secondary" className="ml-1.5 text-xs">locked</Badge>
                    )}
                  </td>
                  <td className="px-3 py-1.5 text-right">
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Remove suppression ${s.email}`}
                      className="size-6 p-0"
                      disabled={!canAdmin || s.locked || remove.isPending}
                      title={s.locked ? "Locked (unsubscribe/complaint) and cannot be removed." : "Remove"}
                      onClick={() => remove.mutate(s.email)}
                    >
                      <XCircle className="size-3.5 text-muted-foreground" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
