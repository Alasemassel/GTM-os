import { SectionDisclosure } from "@/components/section-disclosure"
import { useState } from "react"
import { draftStore, useConnectivity } from "@/lib/offline"
import { plainDraftBody, type LocalDraft } from "@/lib/offline/outreach-drafts"
import { refreshedLabel } from "@/lib/offline/query-persistence"
import { SequenceDraftEditor } from "@/features/outreach/sequence-draft-editor"
import { useNavigate } from "react-router-dom"
import { toast } from "@/lib/notify"
import { Send, Play, Pause, Clock, Users, Loader2, Timer, AlertCircle, AlertTriangle, Settings as SettingsIcon } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Separator } from "@/components/ui/separator"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { StatusDot } from "@/components/status-dot"
import { Loading, Empty, ErrorState } from "@/components/states"
import { LeadPicker } from "@/components/lead-picker"
import { Gate } from "@/components/gate"
import { useSequences, useSequence, useSmtpStatus, useStartSequence, usePauseSequence, useUpdateSequence, useEnrollLeads, useExecuteSequence, useRole } from "@/lib/automation-hooks"
import type { Sequence, SeqStep, SeqStats } from "@/lib/api"
import { ApiError } from "@/lib/api"
import { OFFLINE_ACTIONS, publicDemo, useDraftScope, CONSENT_BASES, CONSENT_SOURCES, fmtConsent } from "./shared"
import { SequenceCreator } from "./sequence-list"
import { SendsLog, SuppressionsView } from "./sends-suppressions"

export const STAT_CARDS: { key: keyof SeqStats | "total"; label: string }[] = [
  { key: "total", label: "Enrolled" },
  { key: "pending", label: "Pending" },
  { key: "scheduled", label: "Scheduled" },
  { key: "sent", label: "Sent" },
  { key: "opened", label: "Opened" },
  { key: "replied", label: "Replied" },
  { key: "bounced", label: "Bounced" },
  { key: "failed", label: "Failed" },
  { key: "skipped", label: "Skipped" },
  { key: "suppressed", label: "Suppressed" },
  { key: "completed", label: "Completed" },
]

export function SequenceDetailView({ id, onBack, readOnly }: { id: string; onBack: () => void; readOnly: boolean }) {
  const seqQuery = useSequence(id)
  const listed = useSequences().data?.sequences.find((row) => row.id === id)
  const { canAdmin } = useRole()
  const { online } = useConnectivity()
  const scope = useDraftScope()
  const [editing, setEditing] = useState<{ sequence: Sequence; restored: LocalDraft | null } | null>(null)

  const [pickerOpen, setPickerOpen] = useState(false)
  const [consentSource, setConsentSource] = useState("existing_customer")

  // The shared hook onError already toasts apiErrorMessage(detail). For the
  // SMTP-not-configured 400 we additionally surface an inline Settings CTA
  // (the SmtpStartHint banner) — no second toast, to avoid double-toasting.
  const [startSmtpError, setStartSmtpError] = useState(false)
  const updateBasis = useUpdateSequence()
  const start = useStartSequence({
    onSuccess: () => {
      setStartSmtpError(false)
      toast.success("Sequence activated")
    },
    onError: (err) => {
      setStartSmtpError(err instanceof ApiError && err.status === 400 && /smtp/i.test(err.detail))
    },
  })
  const pause = usePauseSequence({ onSuccess: () => toast.success("Sequence paused") })
  const resume = useUpdateSequence({
    onSuccess: () => toast.success("Sequence resumed"),
  })
  const execute = useExecuteSequence({
    onSuccess: (data) => {
      const n = (data as { enqueued: number }).enqueued ?? 0
      toast.success(`Enqueued ${n} email${n === 1 ? "" : "s"}`)
    },
  })
  const enroll = useEnrollLeads({
    onSuccess: (data) => {
      const r = data as { enrolled: number; skipped: { lead_id: number }[] }
      const skipped = r.skipped?.length ?? 0
      toast.success(
        `Enrolled ${r.enrolled} lead${r.enrolled === 1 ? "" : "s"}` +
          (skipped ? ` · ${skipped} skipped` : ""),
      )
      setPickerOpen(false)
    },
  })

  // An open editor holds edits in progress. It stays mounted while the
  // sequence loads again, as it does when the connection returns after the
  // editor was opened from the list's copy.
  if (publicDemo && editing && canAdmin) return <SequenceCreator existing={editing.sequence}
    onCreated={() => setEditing(null)} onCancel={() => setEditing(null)} />
  if (editing && canAdmin) return <SequenceDraftEditor sequence={editing.sequence} restored={editing.restored} scope={scope}
    onClose={() => { setEditing(null); if (online) void seqQuery.refetch() }}
    onSaved={() => { setEditing(null); void seqQuery.refetch() }} />
  if (seqQuery.isLoading && !listed) return <Loading rows={3} />
  if (seqQuery.isError && !(seqQuery.data ?? listed)) {
    if (seqQuery.error instanceof ApiError && seqQuery.error.status === 404) {
      toast.error("Sequence not found")
      onBack()
      return null
    }
    return <ErrorState error={seqQuery.error} onRetry={() => seqQuery.refetch()} />
  }
  // Without a connection the list's copy stands in for a detail that was never opened.
  const seq: (Sequence & { stats?: SeqStats }) | undefined = seqQuery.data ?? listed
  if (!seq) {
    return online ? null : <div className="space-y-2">
      <p role="status" className="text-sm text-muted-foreground">
        Not available offline. Reconnect to open this sequence.
      </p>
      <Button variant="outline" onClick={onBack}>Back to outreach</Button>
    </div>
  }

  if (publicDemo) return <div className="max-w-3xl space-y-3 [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-center gap-2">
      <Button variant="ghost" size="sm" onClick={onBack}>← Back</Button>
      <h2 className="text-sm font-medium">{seq.name}</h2>
      <StatusDot status={seq.status} />
      {canAdmin && !readOnly && <Button size="sm" variant="outline"
        onClick={() => setEditing({ sequence: seq, restored: null })}>Edit draft</Button>}
    </div>
    <StepsView steps={seq.steps} />
  </div>

  const stats = seq.stats ?? ({} as SeqStats)
  const isActive = seq.status === "active"
  const stored = draftStore.load(scope, seq.id)

  const statValue = (k: keyof SeqStats | "total"): number => {
    if (k === "sent") return Number(stats.sent ?? stats.emails_sent ?? 0)
    const v = stats[k]
    return typeof v === "number" ? v : 0
  }

  return (
    <div className="max-w-3xl space-y-3">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Button variant="ghost" size="sm" onClick={onBack} className="h-7 text-xs">
            ← Back
          </Button>
          <h2 className="text-sm font-medium [overflow-wrap:anywhere]">{seq.name}</h2>
          <StatusDot status={seq.status} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canAdmin && seq.status === "draft" && seq.steps.length > 0 && <Button size="sm" variant="outline"
            onClick={() => setEditing({ sequence: seq, restored: stored })}>Edit draft</Button>}
          <Gate need="admin">
            <Button
              size="sm"
              variant={isActive ? "destructive" : "default"}
              onClick={() => (isActive ? pause.mutate(seq.id) : start.mutate(seq.id))}
              disabled={!online || start.isPending || pause.isPending || (!isActive && !seq.consent_basis?.trim())}
              aria-describedby={online ? undefined : "outreach-offline-reason"}
              className="h-7 gap-1 text-xs"
            >
              {isActive ? (
                <><Pause className="size-3" /> Pause</>
              ) : (
                <><Play className="size-3" /> Activate</>
              )}
            </Button>
          </Gate>
          <Gate need="admin">
            <Button
              size="sm"
              variant="outline"
              onClick={() => execute.mutate(seq.id)}
              disabled={!online || execute.isPending || !isActive}
              aria-describedby={online ? undefined : "outreach-offline-reason"}
              className="h-7 gap-1 text-xs"
            >
              {execute.isPending ? (
                <Loader2 className="size-3 animate-spin" />
              ) : (
                <Send className="size-3" />
              )}
              Send now
            </Button>
          </Gate>
        </div>
      </div>

      {seq.description?.trim() && (
        <details className="text-sm text-muted-foreground">
          <summary className="w-fit cursor-pointer py-1">Sequence description</summary>
          <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{seq.description}</p>
        </details>
      )}

      {!online && <p id="outreach-offline-reason" role="status" className="sequence-draft-note">{OFFLINE_ACTIONS}</p>}

      {stored && canAdmin && <div className="sequence-draft-note" role="status">
        <p>Unsaved edits on this device only · {refreshedLabel(stored.savedAt, Date.now())}</p>
        <Button variant="outline" onClick={() => setEditing({ sequence: seq, restored: stored })}>Resume editing</Button>
      </div>}

      {/* Auto-paused banner (spec §1.1) */}
      {seq.auto_paused && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-[var(--gtm-warning-surface)] px-3 py-2 text-xs text-[var(--gtm-warning)]">
          <span className="flex items-center gap-2">
            <AlertTriangle className="size-3.5" />
            Auto-paused after delivery issues ({seq.bounce_count} bounces ·{" "}
            {seq.complaint_count} complaints). Resolve, then resume.
          </span>
          <Gate need="admin">
            <Button
              size="sm"
              variant="outline"
              onClick={() => resume.mutate({ id: seq.id, body: { status: "active" } })}
              disabled={!online || resume.isPending}
              className="h-6 gap-1 text-xs"
            >
              <Play className="size-3" /> Resume
            </Button>
          </Gate>
        </div>
      )}

      {!isActive && !seq.consent_basis?.trim() && canAdmin &&
        <div className="flex flex-wrap items-center gap-2">
          <Label htmlFor="activation-basis">Consent basis for activation</Label>
          <Select value="" disabled={!online || updateBasis.isPending} onValueChange={value => {
            if (value) updateBasis.mutate({ id: seq.id, body: { consent_basis: value } })
          }}>
            <SelectTrigger id="activation-basis"><SelectValue placeholder="Select…" /></SelectTrigger>
            <SelectContent>{CONSENT_BASES.map(value =>
              <SelectItem key={value} value={value}>{fmtConsent(value)}</SelectItem>)}</SelectContent>
          </Select>
        </div>
      }
      {/* SMTP-not-configured hint for activation */}
      <SmtpStartHint force={startSmtpError} />

      {seq.stats && (seq.status !== "draft" || STAT_CARDS.some(({ key }) => statValue(key) > 0)) && (
        <SectionDisclosure label={
          <span className="flex flex-wrap gap-x-3">
            Delivery
            <span className="text-muted-foreground">{statValue("sent")} sent · {statValue("replied")} replied</span>
            {!!(statValue("failed") + statValue("bounced")) && (
              <span className="text-destructive">{statValue("failed")} failed · {statValue("bounced")} bounced</span>
            )}
          </span>
        }>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-6">
            {STAT_CARDS.map(({ key, label }) => (
              <div key={label}>
                <div className="font-semibold tabular-nums">{statValue(key)}</div>
                <span className="text-xs text-muted-foreground">{label}</span>
              </div>
            ))}
          </div>
        </SectionDisclosure>
      )}

      {/* Enroll row */}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => setPickerOpen(true)}
          disabled={!online}
          aria-describedby={online ? undefined : "outreach-offline-reason"}
          className="h-7 gap-1 text-xs"
        >
          <Users className="size-3" /> Pick leads…
        </Button>
        <div className="flex items-center gap-1.5">
          <Label htmlFor="enroll-consent" className="text-xs text-muted-foreground">
            Consent
          </Label>
          <Select value={consentSource} onValueChange={(v) => setConsentSource(v ?? "")}>
            <SelectTrigger id="enroll-consent" className="h-7 w-[150px] text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {CONSENT_SOURCES.map((c) => (
                <SelectItem key={c} value={c} className="text-xs capitalize">
                  {fmtConsent(c)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <LeadPicker
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        pending={enroll.isPending}
        onConfirm={(leadIds) => {
          if (!consentSource) {
            toast.error("Choose a consent basis before enrolling")
            return
          }
          enroll.mutate({ id: seq.id, body: { lead_ids: leadIds, consent_source: consentSource } })
        }}
      />

      <Separator />

      {/* Tabs */}
      <Tabs defaultValue="steps">
        <TabsList>
          <TabsTrigger value="steps">Steps</TabsTrigger>
          <TabsTrigger value="sends">Sends log</TabsTrigger>
          <TabsTrigger value="suppressions">Suppressions</TabsTrigger>
        </TabsList>

        <TabsContent value="steps" className="mt-3">
          <StepsView steps={seq.steps} />
        </TabsContent>

        <TabsContent value="sends" className="mt-3">
          <SendsLog id={seq.id} />
        </TabsContent>

        <TabsContent value="suppressions" className="mt-3">
          <SuppressionsView canAdmin={canAdmin} />
        </TabsContent>
      </Tabs>
    </div>
  )
}

export function SmtpStartHint({ force }: { force?: boolean }) {
  const navigate = useNavigate()
  const smtp = useSmtpStatus()
  if (!force && smtp.data?.configured !== false) return null
  return (
    <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-[var(--gtm-warning-surface)] px-3 py-2 text-xs text-[var(--gtm-warning)]">
      <span className="flex items-center gap-2">
        <AlertCircle className="size-3.5" /> Activation requires SMTP.
      </span>
      <Button
        size="sm"
        variant="outline"
        onClick={() => navigate("/settings?tab=email")}
        className="h-6 gap-1 text-xs"
      >
        <SettingsIcon className="size-3" /> Configure SMTP
      </Button>
    </div>
  )
}

export function StepsView({ steps }: { steps: SeqStep[] }) {
  if (steps.length === 0) {
    return <Empty icon={Clock} title="No steps" />
  }
  return (
    <div className="space-y-2">
      {steps.map((step, idx) => (
        <div key={idx} className="flex items-start gap-3">
          <div className="flex flex-col items-center gap-1 pt-1">
            <span className="flex size-6 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary">
              {idx + 1}
            </span>
            {idx < steps.length - 1 && <div className="h-8 w-px bg-border" />}
          </div>
          <div className="flex-1 rounded-lg border px-3 py-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium">{step.subject || "(No subject)"}</span>
              {idx > 0 && (
                <span className="flex items-center gap-1 text-xs text-muted-foreground">
                  <Timer className="size-3" /> +{step.delay_hours}h
                </span>
              )}
            </div>
            <pre className="mt-1 whitespace-pre-wrap break-words font-sans text-sm text-muted-foreground">
              {plainDraftBody(step.body_html) ?? step.body_html}
            </pre>
          </div>
        </div>
      ))}
    </div>
  )
}
