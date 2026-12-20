import { SectionDisclosure } from "@/components/section-disclosure"
import { useState } from "react"
import { getActiveWorkspace } from "@/lib/auth"
import { draftStore, useConnectivity } from "@/lib/offline"
import { emailParagraph } from "@/lib/offline/outreach-drafts"
import { deliveryError, MAX_DAILY_LIMIT, MAX_DELAY_HOURS, MAX_STEPS, stepError } from "@/features/outreach/sequence-validation"
import { Link } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { fetchSharedRecord } from "@/lib/records"
import { factText, safeExternalURL } from "@/features/records/collection/facts"
import { useLeaveConfirmation, useLeaveGuard } from "@/features/navigation/leave-guard-provider"
import { toast } from "@/lib/notify"
import { Plus, Trash2, MoreHorizontal, Mail, Loader2, Zap, Timer, AlertTriangle, ExternalLink } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { StatusDot } from "@/components/status-dot"
import { Loading, Empty, ErrorState } from "@/components/states"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { Gate, useCanRole } from "@/components/gate"
import { useCreateSequence, useDeleteSequence, useUpdateSequence } from "@/lib/automation-hooks"
import type { Sequence, SeqStep } from "@/lib/api"
import { publicDemo, useDraftScope, CONSENT_BASES, fmtConsent, type AccountBrief } from "./shared"

export function SequenceList({
  rows, unavailable, isLoading, isError, error, onRetry, onOpen, onCreate,
}: {
  rows: Sequence[]
  /** Offline and never loaded on this device: not the same as having none. */
  unavailable: boolean
  isLoading: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  onOpen: (id: string) => void
  onCreate: () => void
}) {
  const { allowed: canAdmin } = useCanRole("admin")
  const { online } = useConnectivity()
  const scope = useDraftScope()
  const unsaved = publicDemo ? null : new Set(draftStore.list(scope).map((draft) => draft.sequenceId))
  const [confirmDelete, setConfirmDelete] = useState<Sequence | null>(null)
  const del = useDeleteSequence({
    onSuccess: () => {
      toast.success("Sequence deleted")
      setConfirmDelete(null)
    },
  })

  if (isLoading) return <Loading rows={4} />
  if (isError) return <ErrorState error={error} onRetry={onRetry} />
  if (unavailable) {
    return <Empty icon={Mail} title="Reconnect to load sequences" />
  }
  if (rows.length === 0) {
    return (
      <Empty
        icon={Mail}
        title="No sequences yet"
        action={
          <Gate need="admin">
            <Button size="sm" onClick={onCreate} disabled={!online} className="gap-1">
              <Plus className="size-3.5" /> New sequence
            </Button>
          </Gate>
        }
      />
    )
  }

  return (
    <>
      <div className="divide-y divide-border">
        {rows.map((seq) => (
          <div key={seq.id} className="flex items-center gap-2 px-2 hover:bg-muted/40">
            <Button type="button" variant="ghost" className="h-auto shrink justify-start whitespace-normal font-normal text-inherit hover:text-inherit hover:bg-transparent select-auto rounded-none px-0 flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1 py-3 text-left" onClick={() => onOpen(seq.id)}>
              <span className="min-w-0 flex-1 basis-52 text-sm font-medium [overflow-wrap:anywhere]">{seq.name}</span>
              {unsaved?.has(seq.id) && <Badge variant="secondary" className="text-xs">Unsaved edits</Badge>}
              <span className="text-xs text-muted-foreground">
                {seq.steps.length} {seq.steps.length === 1 ? "step" : "steps"}
                {seq.consent_basis && " · " + fmtConsent(seq.consent_basis)}
              </span>
              {seq.auto_paused ? (
                <Badge variant="secondary" className="gap-1 text-xs text-[var(--gtm-warning)]">
                  <AlertTriangle className="size-3" /> Auto-paused
                </Badge>
              ) : <StatusDot status={seq.status} />}
            </Button>
            {!publicDemo && <DropdownMenu>
              <DropdownMenuTrigger render={
                <Button variant="ghost" size="icon" aria-label={`Actions for ${seq.name}`} />
              }>
                <MoreHorizontal className="size-4" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={() => onOpen(seq.id)}>View details</DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  className="text-destructive"
                  disabled={!canAdmin || !online}
                  onClick={() => setConfirmDelete(seq)}
                >
                  Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>}
          </div>
        ))}
      </div>

      <ConfirmDialog
        open={!!confirmDelete}
        onOpenChange={(o) => !o && setConfirmDelete(null)}
        title="Delete sequence?"
        description={
          confirmDelete
            ? `Permanently delete “${confirmDelete.name}” and its enrollments?`
            : undefined
        }
        confirmLabel="Delete"
        destructive
        pending={del.isPending}
        onConfirm={() => confirmDelete && del.mutate(confirmDelete.id)}
      />
    </>
  )
}

// ── Creator ───────────────────────────────────────────────────────────────

export function CompanySequenceCreator({ workspace, id, onCancel, onCreated }: {
  workspace: string; id: string; onCancel: () => void; onCreated: (id: string) => void
}) {
  const company = useQuery({
    queryKey: ["record-inspect", workspace, "company", id],
    queryFn: ({ signal }) => fetchSharedRecord("company", id, signal),
    retry: false
  })
  if (company.isLoading) return <Loading rows={3} />
  if (company.isError || !company.data) return <div className="space-y-2">
    <ErrorState error={company.error} onRetry={() => company.refetch()} />
    <Button variant="outline" onClick={onCancel}>Back to outreach</Button>
  </div>
  const fields = company.data.fields
  const companyName = factText(fields.name) || factText(fields.domain)
  const name = publicDemo ? companyName.replace(/\.(?=\w)/g, " ") : companyName
  const savedDraft = factText(fields.outreach_draft)
  const source = publicDemo ? "" : safeExternalURL(factText(savedDraft ? fields.research_source_url : fields.source_url)) || ""
  const brief = { workspace, companyId: id, name: name || "Company", savedDraft: !!savedDraft, source,
    checkedAt: savedDraft ? factText(fields.research_checked_at) : "",
    draft: savedDraft || `Hi {{name}},\n\nWho would be the right person${name ? " at " + name : " on your team"} for a short introduction?` }
  return <SequenceCreator brief={brief} onCreated={onCreated} onCancel={onCancel} />
}

export function SequenceCreator({
  onCreated, onCancel: close, brief: initialBrief, existing,
}: {
  brief?: AccountBrief
  existing?: Sequence
  onCreated: (id: string) => void
  onCancel: () => void
}) {
  // Keep provenance paired with the text the operator started editing.
  const [brief] = useState(initialBrief)
  const [name, setName] = useState(existing?.name ?? (brief ? brief.name + " introduction" : ""))
  const [description, setDescription] = useState(brief?.companyId
    ? [`Company record: ${brief.name} (${brief.companyId})`, brief.source].filter(Boolean).join(" · ") : brief?.source || "")
  const [consentBasis, setConsentBasis] = useState(brief ? "" : "existing_customer")
  const [dailyLimit, setDailyLimit] = useState(brief ? "5" : "50")
  const [windowStart, setWindowStart] = useState("9")
  const [windowEnd, setWindowEnd] = useState("17")
  const [tz, setTz] = useState("UTC")
  const { online } = useConnectivity()
  const [steps, setSteps] = useState<SeqStep[]>(existing?.steps ?? [
    { step_number: 0, subject: brief ? "Introduction to " + brief.name : "", body_html: brief?.draft || "", delay_hours: 0 },
  ])

  const create = useCreateSequence({
    onSuccess: (data) => {
      const id = (data as { id: string }).id
      releaseDraft()
      toast.success(`Sequence "${name}" created`)
      onCreated(id)
    },
  })
  const update = useUpdateSequence({
    onSuccess: () => {
      releaseDraft()
      toast.success("Draft updated")
      close()
    },
  })
  const pending = create.isPending || update.isPending
  const revision = JSON.stringify([name, description, steps, consentBasis, dailyLimit, windowStart, windowEnd, tz])
  const [initialRevision] = useState(revision)
  const releaseDraft = useLeaveGuard({ dirty: initialRevision !== revision, busy: pending })
  const { request } = useLeaveConfirmation()
  const onCancel = async () => {
    if (await request("Discard draft changes")) {
      releaseDraft()
      close()
    }
  }

  const addStep = () =>
    setSteps([
      ...steps,
      {
        step_number: steps.length,
        subject: "",
        body_html: "",
        delay_hours: steps.length === 1 ? 72 : 168,
      },
    ])

  const updateStep = (idx: number, field: keyof SeqStep, value: string | number) => {
    setSteps((prev) =>
      prev.map((s, i) => (i === idx ? { ...s, [field]: value } : s)),
    )
  }

  const removeStep = (idx: number) => {
    if (steps.length <= 1) return
    setSteps((prev) =>
      prev.filter((_, i) => i !== idx).map((s, i) => ({ ...s, step_number: i, delay_hours: publicDemo && !i ? 0 : s.delay_hours })),
    )
  }

  const handleCreate = () => {
    if (brief && brief.workspace !== getActiveWorkspace()) return toast.error("Open the company in its original workspace")
    const error = stepError(steps) ?? deliveryError(dailyLimit, windowStart, windowEnd)
    if (error) return toast.error(error)
    if (!name.trim()) return toast.error("Enter a sequence name")
    if (publicDemo) {
      const body = { name: name.trim(), consent_basis: "", steps }
      if (existing) update.mutate({ id: existing.id, body })
      else create.mutate(body)
      return
    }
    if (!brief && !consentBasis) return toast.error("Choose a consent basis")
    create.mutate({
      name: name.trim(),
      description: description.trim(),
      consent_basis: consentBasis,
      steps: brief ? steps.map(step => ({
        ...step,
        body_html: emailParagraph(step.body_html)
      })) : steps,
      daily_limit: Number(dailyLimit),
      send_window_start: Number(windowStart),
      send_window_end: Number(windowEnd),
      send_window_tz: tz.trim() || "UTC",
    })
  }

  const messageEditor = (
    <div className="space-y-3">
      {steps.map((step, idx) => (
        <Card key={idx}>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2 text-xs font-medium">
                <span className="flex size-5 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary">
                  {idx + 1}
                </span>
                {idx === 0 ? "First email" : `Follow-up ${idx}`}
              </CardTitle>
              <div className="flex items-center gap-2">
                {idx > 0 && (
                  <div className="flex items-center gap-1 text-xs text-muted-foreground">
                    <Timer className="size-3" />
                    <Input
                      type="number"
                      min={0}
                      max={MAX_DELAY_HOURS}
                      aria-label={`Delay hours before step ${idx + 1}`}
                      value={step.delay_hours}
                      onChange={(e) =>
                        updateStep(idx, "delay_hours", Number(e.target.value))
                      }
                      className="h-6 w-14 text-center text-xs"
                    />
                    <span>hours later</span>
                  </div>
                )}
                {steps.length > 1 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={`Remove step ${idx + 1}`}
                    onClick={() => removeStep(idx)}
                    className="size-6 p-0"
                  >
                    <Trash2 className="size-3 text-muted-foreground" />
                  </Button>
                )}
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            <div className="space-y-1">
              <Label htmlFor={`step-subj-${idx}`} className="text-xs text-muted-foreground">
                Subject
              </Label>
              <Input
                id={`step-subj-${idx}`}
                maxLength={publicDemo ? 160 : undefined}
                placeholder="A question for {{company}}"
                value={step.subject}
                onChange={(e) => updateStep(idx, "subject", e.target.value)}
                className="text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor={`step-body-${idx}`} className="text-xs text-muted-foreground">
                Body
              </Label>
              <Textarea
                id={`step-body-${idx}`}
                maxLength={publicDemo ? 1900 : undefined}
                placeholder="Hi {{name}},"
                value={step.body_html}
                onChange={(e) => updateStep(idx, "body_html", e.target.value)}
                className={brief ? "account-draft-body" : "min-h-[100px] font-mono text-xs"}
              />
            </div>
          </CardContent>
        </Card>
      ))}

      {!publicDemo && <details className="text-xs text-muted-foreground">
        <summary className="w-fit cursor-pointer py-1">Personalization fields</summary>
        <code className="block py-1">{"{{company}} {{name}} {{city}} {{website}}"}</code>
      </details>}

      <Button
        variant="outline"
        size="sm"
        onClick={addStep}
        disabled={steps.length >= (publicDemo ? 5 : MAX_STEPS)}
        className="h-8 w-full gap-1 border-dashed text-xs"
      >
        <Plus className="size-3" /> Add follow-up
      </Button>
    </div>
  )

  const basics = (
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="seq-name" className="text-xs">Sequence name</Label>
          <Input
            id="seq-name"
            maxLength={publicDemo ? 120 : undefined}
            placeholder="SaaS founders"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="text-sm"
          />
        </div>
        {publicDemo ? <p className="self-end text-xs text-muted-foreground">
          Plain text only. No links, email addresses or HTML. Nothing will be sent.
        </p> : <div className="space-y-1.5">
          <Label htmlFor="seq-consent" className="text-xs">Consent basis</Label>
          <Select value={consentBasis} onValueChange={(v) => setConsentBasis(v ?? "")}>
            <SelectTrigger id="seq-consent" className="w-full">
              <SelectValue placeholder="Select…" />
            </SelectTrigger>
            <SelectContent>
              {CONSENT_BASES.map((c) => (
                <SelectItem key={c} value={c} className="text-xs capitalize">
                  {fmtConsent(c)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>}
      </div>
  )

  const delivery = (
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5 sm:col-span-2">
          <Label htmlFor="seq-desc" className="text-xs">Description</Label>
          <Input
            id="seq-desc"
            placeholder="Optional internal note"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="text-xs"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="seq-limit" className="text-xs">Daily limit</Label>
          <Input
            id="seq-limit"
            type="number"
            min={1}
            max={MAX_DAILY_LIMIT}
            value={dailyLimit}
            onChange={(e) => setDailyLimit(e.target.value)}
            className="h-8 text-xs"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="seq-ws" className="text-xs">Start hour</Label>
          <Input
            id="seq-ws"
            type="number"
            min={0}
            max={23}
            value={windowStart}
            onChange={(e) => setWindowStart(e.target.value)}
            className="h-8 text-xs"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="seq-we" className="text-xs">End hour</Label>
          <Input
            id="seq-we"
            type="number"
            min={1}
            max={23}
            value={windowEnd}
            onChange={(e) => setWindowEnd(e.target.value)}
            className="h-8 text-xs"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="seq-tz" className="text-xs">Timezone</Label>
          <Input
            id="seq-tz"
            placeholder="UTC"
            value={tz}
            onChange={(e) => setTz(e.target.value)}
            className="h-8 max-w-xs text-xs"
          />
        </div>
      </div>
  )

  return (
    <fieldset disabled={pending} className={brief ? "account-draft-composer min-w-0" : "mx-auto w-full min-w-0 max-w-2xl space-y-4"}>
      {!brief?.companyId && <div className="flex items-center gap-2">
        <Button variant="ghost" size="sm" onClick={onCancel}>← Back</Button>
        <h2 className="text-sm font-medium">{existing ? "Edit draft" : brief ? "Draft outreach" : "New sequence"}</h2>
      </div>}

      {brief?.companyId && <section aria-label="Draft source" className="account-draft-source">
        <Link className="account-draft-company" to={`/companies?record=${encodeURIComponent(brief.companyId)}`}>{brief.name}</Link>
        <div>
          <span>{brief.savedDraft ? "Saved brief" : "Template: general introduction"}</span>
          {brief.source && <a href={brief.source} target="_blank" rel="noopener noreferrer">
            {brief.savedDraft ? "Research source" : "Company source"}<ExternalLink aria-hidden="true" /></a>}
          {brief.checkedAt && <span>Checked {brief.checkedAt}</span>}
        </div>
      </section>}
      {(!brief || publicDemo) && basics}
      {messageEditor}
      {publicDemo ? null : brief ? <details className="account-draft-delivery">
        <summary>Sequence settings</summary>
        {basics}
        {delivery}
      </details> : (
        <SectionDisclosure label={
          <span className="flex min-w-0 flex-wrap gap-x-3">
            Delivery
            <span className="text-muted-foreground [overflow-wrap:anywhere]">
              {deliveryError(dailyLimit, windowStart, windowEnd)
                ? "Check delivery settings"
                : dailyLimit + "/day · " + windowStart + ":00–" + windowEnd + ":00 " + (tz.trim() || "UTC")}
            </span>
          </span>
        }>
          {delivery}
        </SectionDisclosure>
      )}

      <div className="flex items-center gap-2 pt-2">
        <Gate need="admin">
          <Button onClick={handleCreate} disabled={pending || !online || (!!existing && initialRevision === revision)} className="gap-1">
            {pending ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Zap className="size-3.5" />
            )}
            {existing ? "Save changes" : brief || publicDemo ? "Save draft sequence" : "Create sequence"}
          </Button>
        </Gate>
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
      {!online && <p className="text-xs text-muted-foreground" role="status">Keep this page open. Reconnect to save.</p>}
      {brief && !publicDemo && <p className="text-xs text-muted-foreground">Saving won’t enroll leads or send email.</p>}
    </fieldset>
  )
}

// ── Detail ────────────────────────────────────────────────────────────────
