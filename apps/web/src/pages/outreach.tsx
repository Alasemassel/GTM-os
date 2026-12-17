import "./outreach-composer.css"
// Sequences (Outreach) — rewired onto the scaffold React Query hooks (spec §1.1).
//
// Replaces the old raw-fetch page. Key fixes vs the prior code:
//  - CREATE posts the FULL CreateSequenceRequest (name/description/consent_basis/
//    steps/daily_limit/send_window_start/end/tz), not just {name, steps}.
//  - ENROLL sends EnrollLeadsRequest{lead_ids, consent_source} via the LeadPicker.
//  - /execute result is read as {enqueued:n} (not data.results.sent).
//  - Admin-only mutations (create/start/pause/execute/delete/suppression) are
//    gated with <Gate>/useCanRole; members can view + enroll only (member banner).
//  - Stats grid covers every per-status key; detail has Steps | Sends log |
//    Suppressions tabs; auto-paused banner + Resume; 400/403 detail surfaced.

import { PageHeader } from "@/design-system/patterns/workbench"
import { useState } from "react"
import { getActiveWorkspace } from "@/lib/auth"
import { useConnectivity } from "@/lib/offline"
import { Link, useLocation, useSearchParams } from "react-router-dom"
import { Plus, CheckCircle2, AlertCircle, Info } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Loading } from "@/components/states"
import { Gate, useCanRole } from "@/components/gate"
import { useSequences, useSmtpStatus, useRole } from "@/lib/automation-hooks"
import { publicDemo, type AccountBrief } from "./outreach/shared"
import { GroundedDraftList, GroundedDraftDetail } from "./outreach/grounded-drafts"
import { SequenceList, CompanySequenceCreator, SequenceCreator } from "./outreach/sequence-list"
import { SequenceDetailView } from "./outreach/sequence-detail"

export default function OutreachPage() {
  const location = useLocation()
  const candidate = publicDemo ? undefined : location.state?.brief as AccountBrief | undefined
  const [brief,setBrief] = useState(() => candidate?.workspace === getActiveWorkspace() && typeof candidate?.draft === "string" && typeof candidate.name === "string" ? candidate : undefined)
  const [view, setView] = useState<"list" | "create" | "detail">(brief ? "create" : "list")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [searchParams, setSearchParams] = useSearchParams()
  const draftId = publicDemo ? null : searchParams.get("draft")
  const companyId = searchParams.get("company")
  const workspace = getActiveWorkspace()

  const sequences = useSequences()
  const { isOwner, canAdmin: confirmedAdmin, isLoading: roleLoading } = useRole()
  const { allowed: canAdmin } = useCanRole("admin")
  const { online } = useConnectivity()

  const rows = sequences.data?.sequences ?? []
  const readOnly = publicDemo && !!sequences.data && "saves_remaining" in sequences.data && sequences.data.saves_remaining === 0
  const full = publicDemo && rows.length >= 5
  const limitMessage = readOnly ? "All 25 saves used. You can still read your drafts." : "Five drafts saved. Open a draft to edit it."

  const openDetail = (id: string) => {
    setSelectedId(id)
    setView("detail")
  }

  const openDraft = (id: string) => {
    setView("list")
    setSelectedId(null)
    setSearchParams({ draft: id })
  }

  if (companyId && !draftId) {
    const back = () => setSearchParams({}, { replace: true })
    const sameWorkspace = !!workspace && workspace === searchParams.get("workspace")
    return <div className="flex flex-col">
      <PageHeader title="Draft outreach" />
      <div className="account-draft-workspace">
        {full || readOnly ? <div className="space-y-2">
          <p>{limitMessage}</p>
          <Button variant="outline" onClick={back}>Back to outreach</Button>
        </div> : sameWorkspace && roleLoading ? <Loading rows={2} />
          : sameWorkspace && confirmedAdmin ? <CompanySequenceCreator key={workspace + ":" + companyId} workspace={workspace} id={companyId}
            onCancel={back} onCreated={id => { back(); openDetail(id) }} />
          : <div className="space-y-2"><p role="alert">{sameWorkspace
            ? "Only workspace administrators can create sequences."
            : "Open this company in its original workspace."}</p>
            <Button variant="outline" onClick={back}>Back to outreach</Button></div>}
      </div>
    </div>
  }

  return (
    <div className="flex flex-col">
      <PageHeader
        title="Outreach"
        actions={
          <>
          {!publicDemo && !draftId && view === "list" && <SmtpIndicator />}
          {!draftId && view === "list" && rows.length > 0 && !full && !readOnly && (
            <Gate need="admin">
              <Button
                variant="outline"
                disabled={!online}
                title={online ? undefined : "Reconnect to create a sequence."}
                onClick={() => { setBrief(undefined); setView("create") }}
              >
                <Plus /> New sequence
              </Button>
            </Gate>
          )}
          </>
        }
      />
      <div className="flex flex-col gap-3 p-4">
      {/* Member banner — enroll-yes / activate-no asymmetry (spec §6) */}
      {!draftId && !roleLoading && !canAdmin && !isOwner && (
        <div className="flex items-start gap-2 rounded-md border border-sky-400/20 bg-sky-400/5 px-3 py-2 text-xs text-sky-700 dark:text-sky-300">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          <span>You can enroll leads. Admins activate and send.</span>
        </div>
      )}

      {draftId ? (
        <GroundedDraftDetail
          id={draftId}
          onBack={() => setSearchParams({}, { replace: true })}
        />
      ) : view === "list" ? (
        <div className="space-y-4">
          {publicDemo ? <p className="text-sm text-muted-foreground">
            {full || readOnly ? limitMessage : "Save up to five drafts for this session."} No recipients or sending.
          </p> : <GroundedDraftList onOpen={openDraft} />}
          <section aria-labelledby="sequences-heading" className="space-y-3">
            <h2 id="sequences-heading" className={rows.length ? "text-sm font-medium" : "sr-only"}>
              Sequences{rows.length > 0 && <span className="ml-2 text-muted-foreground">{rows.length}</span>}
            </h2>
            <SequenceList
              rows={rows}
              unavailable={!online && !sequences.data}
              isLoading={sequences.isLoading}
              isError={sequences.isError}
              error={sequences.error}
              onRetry={() => sequences.refetch()}
              onOpen={openDetail}
              onCreate={() => { setBrief(undefined); setView("create") }}
            />
          </section>
        </div>
      ) : null}

      {!draftId && view === "create" && confirmedAdmin && (
        <SequenceCreator
          brief={brief}
          onCreated={(id) => openDetail(id)}
          onCancel={() => setView("list")}
        />
      )}

      {!draftId && view === "detail" && selectedId && (
        <SequenceDetailView
          id={selectedId}
          readOnly={readOnly}
          onBack={() => {
            setView("list")
            setSelectedId(null)
          }}
        />
      )}
      </div>
    </div>
  )
}

function SmtpIndicator() {
  const { data } = useSmtpStatus()
  if (!data) return null
  return data.configured ? (
    <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
      <CheckCircle2 aria-hidden="true" className="size-3.5 shrink-0 text-[var(--gtm-success)]" />
      <span className="truncate">{data.email || "SMTP ready"}</span>
    </span>
  ) : (
    <Link className="flex items-center gap-1.5 rounded-md py-2 text-xs text-[var(--gtm-warning)] hover:underline pointer-coarse:min-h-11" to="/settings?tab=email">
      <AlertCircle aria-hidden="true" className="size-3.5" />
      Set up SMTP
    </Link>
  )
}

// ── Grounded drafts ──────────────────────────────────────────────────────
