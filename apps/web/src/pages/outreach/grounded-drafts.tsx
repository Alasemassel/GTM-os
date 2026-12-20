import { useState } from "react"
import { toast } from "@/lib/notify"
import { ChevronRight, AlertTriangle, FileText, ShieldCheck, Copy, ExternalLink } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { Badge } from "@/components/ui/badge"
import { Loading, ErrorState } from "@/components/states"
import { useGroundedDraft, useGroundedDrafts } from "@/lib/automation-hooks"
import type { DraftEvidenceSource } from "@/lib/api"
import { copyText } from "@/lib/insecure-context"

export function GroundedDraftList({ onOpen }: { onOpen: (id: string) => void }) {
  const drafts = useGroundedDrafts()
  if (drafts.isLoading) return <Loading rows={2} />
  if (drafts.isError) {
    return <ErrorState error={drafts.error} onRetry={() => drafts.refetch()} />
  }
  const rows = drafts.data?.drafts ?? []
  if (rows.length === 0) return null

  return (
    <section aria-labelledby="grounded-drafts-heading" className="space-y-3">
      <h2 id="grounded-drafts-heading" className="text-sm font-medium">Drafts <span className="ml-1 text-muted-foreground">{rows.length}</span></h2>
      <div className="divide-y divide-border">
        {rows.map((draft) => (
          <Button
            key={draft.id}
            type="button"
            variant="ghost"
            onClick={() => onOpen(draft.id)}
            className="h-auto shrink justify-start whitespace-normal font-normal text-inherit hover:text-inherit select-auto rounded-none flex w-full cursor-pointer items-center gap-3 px-2 py-3 text-left transition-colors hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
              <FileText aria-hidden="true" className="size-4" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2">
                <span className="truncate text-sm font-medium">{draft.subject}</span>
              </span>
              <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                {draft.person_name} · {draft.to_email}
              </span>
            </span>
            <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          </Button>
        ))}
      </div>
    </section>
  )
}

export function GroundedDraftDetail({ id, onBack }: { id: string; onBack: () => void }) {
  const draft = useGroundedDraft(id)
  const [copied, setCopied] = useState(false)

  if (draft.isLoading) return <Loading rows={4} />
  if (draft.isError) {
    return <ErrorState error={draft.error} onRetry={() => draft.refetch()} />
  }
  if (!draft.data) return null

  const row = draft.data
  const personalized = (row.sentence_evidence ?? []).filter((item) => item.personalized)
  const sources = uniqueEvidence(personalized.flatMap((item) => item.evidence))
  const created = row.created_at ? new Date(row.created_at).toLocaleString() : "Unknown"

  const copyDraft = async () => {
    try {
      if (!await copyText(`Subject: ${row.subject}\n\n${row.body_text}`)) return toast.error("Could not copy the draft")
      setCopied(true)
      toast.success("Draft copied")
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      toast.error("Could not copy the draft")
    }
  }

  return (
    <article className="max-w-4xl space-y-3" aria-labelledby="draft-subject">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <Button variant="ghost" size="sm" onClick={onBack} className="h-8 px-2 text-xs">
            ← Back to outreach
          </Button>
          <div>
            <div className="mb-1.5 flex flex-wrap items-center gap-2">
              <Badge variant="secondary">Unsent draft</Badge>
              <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                <ShieldCheck aria-hidden="true" className="size-3.5" />
                {row.contact_status === "verified" ? "Verified address" : "Risky address approved"}
              </span>
            </div>
            <h2 id="draft-subject" className="text-lg font-semibold leading-snug">{row.subject}</h2>
            <p className="mt-1 text-xs text-muted-foreground">Saved {created}</p>
          </div>
        </div>
        <Button variant="outline" size="sm" onClick={copyDraft} className="gap-1.5">
          <Copy aria-hidden="true" className="size-3.5" />
          {copied ? "Copied" : "Copy draft"}
        </Button>
      </div>

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.35fr)_minmax(260px,0.65fr)]">
        <Card>
          <CardHeader className="space-y-2 pb-3">
            <div className="grid gap-2 text-xs sm:grid-cols-[72px_1fr]">
              <span className="text-muted-foreground">To</span>
              <span className="min-w-0 break-words font-medium">{row.person_name} &lt;{row.to_email}&gt;</span>
              <span className="text-muted-foreground">Role</span>
              <span>{row.title ? row.title + " at " : ""}{row.company}</span>
            </div>
          </CardHeader>
          <Separator />
          <CardContent className="pt-4">
            <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-6 text-foreground">
              {row.body_text}
            </pre>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <ShieldCheck aria-hidden="true" className="size-4 text-primary" /> Evidence check
            </CardTitle>
            <p className="text-xs leading-5 text-muted-foreground">
              {personalized.length} personalized {personalized.length === 1 ? "line" : "lines"} · {sources.length} {sources.length === 1 ? "source" : "sources"}
            </p>
          </CardHeader>
          <CardContent className="space-y-3">
            {personalized.map((item) => (
              <div key={item.sentence_id} className="rounded-md border p-3">
                <p className="text-xs leading-5">{item.text}</p>
                <p className="mt-2 font-mono text-xs text-muted-foreground">
                  {item.claim_ids.join(" · ")}
                </p>
              </div>
            ))}
            <Separator />
            <div className="space-y-2">
              {sources.map((source) => (
                <a
                  key={source.source_url}
                  href={source.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="block rounded-md border p-3 transition-colors hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="flex items-start justify-between gap-2 text-xs font-medium">
                    <span>{source.label || "Public evidence"}</span>
                    <ExternalLink aria-hidden="true" className="mt-0.5 size-3 shrink-0" />
                  </span>
                  <span className="mt-1 block break-words text-xs leading-4 text-muted-foreground">
                    Observed {new Date(source.observed_at).toLocaleString()} · {Math.round(source.confidence * 100)}% confidence
                  </span>
                </a>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {(row.send_performed || row.generic_inbox || row.is_role_address) && (
        <div role="alert" className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
          <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          Safety check failed. Don’t use this draft until someone reviews the saved record.
        </div>
      )}
    </article>
  )
}

export function uniqueEvidence(rows: DraftEvidenceSource[]): DraftEvidenceSource[] {
  const seen = new Set<string>()
  return rows.filter((row) => {
    if (seen.has(row.source_url)) return false
    seen.add(row.source_url)
    return true
  })
}

// ── List ──────────────────────────────────────────────────────────────────
