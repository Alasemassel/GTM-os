// Reusable signal feed row list (spec §4). Contract: `WatchSignal[]` (the full
// shape the watches `/signals` endpoint returns — description/source_url/weight/
// numeric created_at/read 0|1). Extracted from signals.tsx's row loop so the
// Watches slice and the Signals page can share one layout. Optional fields are
// still guarded (`description &&`, `source_url &&`).

import {
  Activity,
  BarChart3,
  Code,
  ExternalLink,
  Globe,
  MessageSquare,
  Newspaper,
  TrendingUp,
  Users,
} from "lucide-react"
import { useState } from "react"
import { Lightbulb, Sparkles } from "lucide-react"
import { safeExternalURL } from "@/features/records/collection/facts"
import type { WatchSignal } from "@/lib/api"
import { briefSignal, type SignalTopic } from "@/lib/signal-brief"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"

const TOPIC_TONE: Record<SignalTopic, string> = {
  competitor: "text-amber-500 bg-amber-500/10", event: "text-violet-400 bg-violet-400/10",
  campus: "text-sky-400 bg-sky-400/10", community: "text-rose-400 bg-rose-400/10",
  employers: "text-emerald-400 bg-emerald-400/10", crypto: "text-orange-400 bg-orange-400/10",
  market: "text-teal-400 bg-teal-400/10", news: "text-muted-foreground bg-muted",
}

/** The reading card: clean headline, topic, why it matters for Wasat and a next step. */
function SignalCard({ signal, onClose }: { signal: WatchSignal | null; onClose: () => void }) {
  const brief = signal ? briefSignal(signal) : null
  const source = signal?.source_url ? safeExternalURL(signal.source_url) : null
  return (
    <Sheet open={!!signal} onOpenChange={open => { if (!open) onClose() }}>
      <SheetContent style={{ width: "min(480px, 100vw)" }} className="max-w-full overflow-y-auto sm:max-w-[480px]">
        {signal && brief && <>
          <SheetHeader>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span className={`rounded-md px-2 py-0.5 font-medium ${TOPIC_TONE[brief.topic]}`}>{brief.topicLabel}</span>
              {signal.company && <Badge variant="outline">{signal.company}</Badge>}
              <span>{formatSignalTime(signal.created_at)}</span>
            </div>
            <SheetTitle className="text-lg leading-snug">{brief.headline}</SheetTitle>
            <SheetDescription>{brief.publisher ? `Reported by ${brief.publisher}` : "From a Wasat watch"}</SheetDescription>
          </SheetHeader>
          <div className="grid gap-3 px-4 pb-6 text-sm">
            {brief.summary && <p className="text-muted-foreground">{brief.summary}</p>}
            <section className="grid gap-1 rounded-lg border p-3">
              <h3 className="flex items-center gap-1.5 font-semibold"><Sparkles className="size-4" aria-hidden="true" />Why it matters for Wasat</h3>
              <p>{brief.why}</p>
            </section>
            <section className="grid gap-1 rounded-lg border border-dashed p-3">
              <h3 className="flex items-center gap-1.5 font-semibold"><Lightbulb className="size-4" aria-hidden="true" />Suggested next step</h3>
              <p>{brief.next}</p>
            </section>
            <p className="text-xs text-muted-foreground">Suggestions come from simple rules on the headline, not from reading the article. Check the source before acting.</p>
            {source && (
              <Button render={<a href={source} target="_blank" rel="noopener noreferrer" />} className="w-fit">
                <ExternalLink aria-hidden="true" /> Read the article
              </Button>
            )}
          </div>
        </>}
      </SheetContent>
    </Sheet>
  )
}

export const SIGNAL_ICONS: Record<
  string,
  React.ComponentType<{ className?: string }>
> = {
  hiring: Users,
  hiring_surge: Users,
  funding: TrendingUp,
  company_funded: TrendingUp,
  executive_hired: Users,
  tech_change: Code,
  new_tech_adopted: Code,
  website_change: Globe,
  news: Newspaper,
  growth: BarChart3,
  social_activity: MessageSquare,
}

export const SIGNAL_COLORS: Record<string, string> = {
  hiring: "text-blue-400 bg-blue-400/10",
  hiring_surge: "text-blue-400 bg-blue-400/10",
  funding: "text-emerald-400 bg-emerald-400/10",
  company_funded: "text-emerald-400 bg-emerald-400/10",
  executive_hired: "text-violet-400 bg-violet-400/10",
  tech_change: "text-purple-400 bg-purple-400/10",
  new_tech_adopted: "text-purple-400 bg-purple-400/10",
  website_change: "text-amber-400 bg-amber-400/10",
  news: "text-rose-400 bg-rose-400/10",
  growth: "text-sky-400 bg-sky-400/10",
  social_activity: "text-indigo-400 bg-indigo-400/10",
}

export function formatSignalTime(ts: number): string {
  if (!Number.isFinite(ts)) return "Time unavailable"
  const d = new Date(ts * 1000)
  const diff = Date.now() - d.getTime()
  if (diff < 0) return d.toLocaleDateString()
  if (diff < 60000) return "Just now"
  if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`
  return d.toLocaleDateString()
}

export function SignalFeed({ signals, onOpen }: { signals: WatchSignal[]; onOpen?: (signal: WatchSignal) => void }) {
  const [open, setOpen] = useState<WatchSignal | null>(null)
  return (
    <div className="space-y-1.5">
      <SignalCard signal={open} onClose={() => setOpen(null)} />
      {signals.map((signal) => {
        const source = signal.source_url && safeExternalURL(signal.source_url)
        const Icon = Object.hasOwn(SIGNAL_ICONS, signal.signal_type) ? SIGNAL_ICONS[signal.signal_type] : Activity
        const colorClass =
          SIGNAL_COLORS[signal.signal_type] || "text-muted-foreground bg-muted"
        const brief = briefSignal(signal)
        return (
          <div
            key={signal.id}
            className={`flex items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors ${
              signal.read ? "opacity-60" : "border-border/50"
            }`}
          >
            <div
              className={`mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md ${colorClass}`}
            >
              <Icon className="size-3.5" />
            </div>
            <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <div className="flex items-start gap-2">
                {!signal.read && <span aria-label="Unread" role="img" className="mt-2 size-1.5 shrink-0 rounded-full bg-blue-500" />}
                <Button variant="link" className="h-auto min-h-6 whitespace-normal p-0 text-left text-sm font-medium text-foreground pointer-coarse:min-h-10"
                  onClick={() => { setOpen(signal); onOpen?.(signal) }}>
                  {brief.headline}
                </Button>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                <span className={`rounded px-1.5 py-0.5 ${TOPIC_TONE[brief.topic]}`}>{brief.topicLabel}</span>
                <span>{signal.company}</span>
                {brief.publisher && <span>{brief.publisher}</span>}
                {source && (
                  <a
                    href={source}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="flex items-center gap-0.5 rounded-sm hover:underline pointer-coarse:min-h-10"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <ExternalLink className="size-2.5" /> Source
                  </a>
                )}
                <span className="ml-auto">{formatSignalTime(signal.created_at)}</span>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {Array.from({ length: Math.min(5, Math.ceil(signal.weight / 2)) }).map(
                (_, i) => (
                  <span
                    key={i}
                    className={`size-1 rounded-full ${
                      i < Math.ceil(signal.weight / 2) ? "bg-amber-400" : "bg-muted"
                    }`}
                  />
                ),
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
