import { useState } from "react"
import { MoreHorizontal, Pause, Play, Trash2 } from "lucide-react"
import { toast } from "@/lib/notify"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { StatusDot } from "@/components/status-dot"
import { useCanRole } from "@/components/gate"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  useDeleteTrigger,
  usePauseTrigger,
  useResumeTrigger,
} from "@/lib/automation-hooks"
import { type Trigger } from "@/lib/api"
import { TRIGGER_TYPE_LABELS, relativeTime } from "./shared"

export function TriggerList({
  triggers,
  onOpen,
}: {
  triggers: Trigger[]
  onOpen: (id: string) => void
}) {
  const { allowed: canAdmin, reason } = useCanRole("admin")
  const pause = usePauseTrigger()
  const resume = useResumeTrigger()
  const del = useDeleteTrigger()
  const [confirmDelete, setConfirmDelete] = useState<Trigger | null>(null)

  return (
    <>
      <div className="divide-y divide-border">
        {triggers.map((t) => (
          <div
            key={t.id}
            className="flex items-center gap-2 px-2 text-sm transition-colors hover:bg-muted/50"
          >
            <button
              type="button"
              className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-3 text-left sm:grid-cols-[minmax(0,1fr)_auto_auto_6rem]"
              onClick={() => onOpen(t.id)}
            >
              <span className="min-w-0 font-medium [overflow-wrap:anywhere] max-sm:col-span-2">
                {t.name}
              </span>
              <span className="text-xs text-muted-foreground">
                {TRIGGER_TYPE_LABELS[t.trigger_type] ?? t.trigger_type}
              </span>
              <StatusDot status={t.enabled ? "enabled" : "disabled"} />
              <span className="hidden w-24 shrink-0 text-right text-xs text-muted-foreground sm:inline">
                {t.last_fired_at
                  ? `fired ${relativeTime(t.last_fired_at)}`
                  : "never fired"}
              </span>
            </button>
            <DropdownMenu>
              <DropdownMenuTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-9"
                    aria-label={`Actions for ${t.name}`}
                  />
                }
              >
                <MoreHorizontal aria-hidden="true" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={() => onOpen(t.id)}>
                  Open
                </DropdownMenuItem>
                {t.enabled ? (
                  <DropdownMenuItem
                    disabled={!canAdmin || pause.isPending}
                    onClick={() => pause.mutate(t.id)}
                  >
                    <Pause className="size-3.5" /> Pause
                  </DropdownMenuItem>
                ) : (
                  <DropdownMenuItem
                    disabled={!canAdmin || resume.isPending}
                    onClick={() => resume.mutate(t.id)}
                  >
                    <Play className="size-3.5" /> Enable
                  </DropdownMenuItem>
                )}
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  disabled={!canAdmin}
                  className="text-destructive"
                  onClick={() => setConfirmDelete(t)}
                >
                  <Trash2 className="size-3.5" /> Delete
                </DropdownMenuItem>
                {!canAdmin && (
                  <p className="px-2 py-1 text-xs text-muted-foreground">
                    {reason}
                  </p>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        ))}
      </div>

      <ConfirmDialog
        open={!!confirmDelete}
        onOpenChange={(o) => !o && setConfirmDelete(null)}
        title="Delete rule?"
        description={
          confirmDelete
            ? `Permanently delete “${confirmDelete.name}” and its run history reference?`
            : undefined
        }
        destructive
        confirmLabel="Delete"
        pending={del.isPending}
        onConfirm={() => {
          if (!confirmDelete) return
          const id = confirmDelete.id
          del.mutate(id, {
            onSuccess: () => {
              toast.success("Rule deleted")
              setConfirmDelete(null)
            },
          })
        }}
      />
    </>
  )
}
