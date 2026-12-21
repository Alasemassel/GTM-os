// Turns a raw signal (often a Google News RSS item) into something a GTM person can read in five seconds:
// a clean headline, its publisher, a topic, why it matters for Hyko and a next step. Rules only, no AI call,
// so it is free, instant and the same for everyone.

import type { WatchSignal } from "@/lib/api"

/** Text of an HTML fragment (RSS descriptions are HTML); entities decoded, whitespace collapsed. */
export function plainText(html: string | null | undefined): string {
  if (!html) return ""
  const text = html
    .replace(/<[^>]*>/g, " ")
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
  return text.replace(/\s+/g, " ").trim()
}

/** "Headline - Publisher" (Google News style) split in two; no publisher when there is no " - " suffix. */
export function splitHeadline(title: string): { headline: string; publisher: string } {
  const i = title.lastIndexOf(" - ")
  if (i <= 0 || title.length - i > 60) return { headline: title.trim(), publisher: "" }
  return { headline: title.slice(0, i).trim(), publisher: title.slice(i + 3).trim() }
}

export type SignalTopic = "competitor" | "sovereignty" | "leadership" | "hiring" | "event" | "ai" | "news"

export interface SignalBrief {
  headline: string
  publisher: string
  summary: string
  topic: SignalTopic
  topicLabel: string
  why: string
  next: string
}

// Other AI agent and automation builders, for neutral tracking only (never to attack).
const ALTERNATIVES = /\b(n8n|uipath|lindy|relevance ai|copilot studio|agentforce|dust\.tt)\b/i

const TOPICS: { topic: SignalTopic; label: string; test: RegExp; why: string; next: string }[] = [
  { topic: "sovereignty", label: "Data sovereignty",
    test: /sovereign|data residency|\bgdpr\b|\bnis ?2\b|\bdora\b|ai act|on-?prem|air-?gapped|cloud act/i,
    why: "Data location and control are in the news. This is the self-hosting conversation: Hyko can run on AWS, GCP, Azure, a VPC, on-prem or air-gapped.",
    next: "Relevant for CIOs and regulated sectors. Save the source for the account brief; never claim certifications." },
  { topic: "competitor", label: "Alternatives", test: ALTERNATIVES,
    why: "Another AI agent or automation tool is in the news: a launch, a pricing change or a review that buyers will read.",
    next: "Note what changed, with source and date, in the alternatives workbook. Never attack; explain what Hyko does (Learning mode, Hyko Browser, self-hosting)." },
  { topic: "leadership", label: "New leader",
    test: /\bnew (cio|coo|cto|cfo|chief)\b|appoints?|appointed|named (cio|coo|cfo|chief)|joins as/i,
    why: "A new CIO, COO or department head often reviews tools and processes in the first months.",
    next: "Check the account is in a workbook and run the pre-call account brief before any outreach." },
  { topic: "event", label: "Event", test: /conference|summit|forum|expo|meetup|symposium|salon|convention/i,
    why: "An event where ops, IT and AI-curious leaders gather.",
    next: "Check dates and the call for speakers. Events in consent-required countries go through official forms only." },
  { topic: "hiring", label: "Ops & automation hiring",
    test: /hiring|recruit|job opening|automation (engineer|specialist|lead)|operations manager|revops/i,
    why: "Hiring for ops or automation roles points to repetitive work a team wants to scale.",
    next: "Match the department use case (finance, sales, HR, marketing) and draft an opener for a person to review." },
  { topic: "ai", label: "AI at work", test: /\bai\b|artificial intelligence|agentic|\bllms?\b|generative|automation/i,
    why: "A company or sector is talking about AI initiatives or automation plans: a timely reason to talk about agents their own experts can build.",
    next: "Tie it to one Hyko use case, with the source. No outcome promises." },
]

/** A short, rule-based reading card for one signal. */
export function briefSignal(signal: Pick<WatchSignal, "title" | "description" | "company" | "signal_type">): SignalBrief {
  const { headline, publisher } = splitHeadline(signal.title || signal.signal_type || "Signal")
  let summary = plainText(signal.description)
  // Google News descriptions repeat the headline and publisher; that adds nothing.
  if (!summary || summary.startsWith(headline) || headline.startsWith(summary.replace(publisher, "").trim())) summary = ""
  const haystack = `${headline} ${summary} ${signal.company ?? ""}`
  const hit = TOPICS.find(t => t.test.test(haystack))
  if (hit) return { headline, publisher, summary, topic: hit.topic, topicLabel: hit.label, why: hit.why, next: hit.next }
  return {
    headline, publisher, summary, topic: "news", topicLabel: "Industry news",
    why: "General news picked up by one of the Hyko watches.",
    next: "Skim it. If it is not useful, mark it read; if it keeps showing up, tighten the watch.",
  }
}
