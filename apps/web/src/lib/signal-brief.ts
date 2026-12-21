// Turns a raw signal (often a Google News RSS item) into something a GTM person can read in five seconds:
// a clean headline, its publisher, a topic, why it matters for Wasat and a next step. Rules only, no AI call,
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

export type SignalTopic = "competitor" | "event" | "campus" | "community" | "employers" | "crypto" | "market" | "news"

export interface SignalBrief {
  headline: string
  publisher: string
  summary: string
  topic: SignalTopic
  topicLabel: string
  why: string
  next: string
}

const COMPETITORS = /\b(wahed|musaffa|zoya|amana|saturna|sp funds|spus|betterment|wealthfront|shariaportfolio|manzil|islamicly|ethica)\b/i

const TOPICS: { topic: SignalTopic; label: string; test: RegExp; why: string; next: string }[] = [
  { topic: "community", label: "Community climate",
    test: /islamophob|anti-muslim|\bban\b|censure|hate|attack|off (public )?campus/i,
    why: "Something affecting Muslim students or communities. It shapes how partners feel right now.",
    next: "No marketing around this story. If it involves a partner, check in kindly before any outreach." },
  { topic: "competitor", label: "Competitor move", test: COMPETITORS,
    why: "A competitor is in the news: a launch, a fee or fund change, or a review that customers will read.",
    next: "Note what changed in the Competitors workbook. If it touches fees, screening or withdrawals, it can shape a comparison piece. Never attack, explain what Wasat is designed to do." },
  { topic: "event", label: "Event", test: /conference|summit|forum|expo|convention|symposium|gala/i,
    why: "An event where Muslim professionals, students or Islamic finance people gather.",
    next: "Check dates and the call for speakers. If it is in the US, add it to the Campaign plan. Gulf events go through official forms only." },
  { topic: "campus", label: "Campus", test: /muslim student|\bmsa\b|students? association|university|college/i,
    why: "News from campus life: a possible partner, a new board or a moment to show up for students.",
    next: "Is this MSA in the MSAs workbook? A new board or a big event is a good reason to offer the free workshop." },
  { topic: "employers", label: "Employers & retirement", test: /auto-?ira|401\(?k\)?|retirement plan|employer|payroll/i,
    why: "Retirement rules and employer plans. This is the G3 conversation: owners who must offer a plan.",
    next: "Useful talk track for Muslim-owned employers and doctors' practices. Save the source for a short explainer." },
  { topic: "crypto", label: "Crypto & Shariah", test: /bitcoin|crypto|digital asset|token/i,
    why: "Shariah-compliant crypto is drawing attention. Expect questions from younger investors.",
    next: "Content idea: where scholars differ on crypto, in plain words. Wasat does not offer crypto; do not imply it." },
  { topic: "market", label: "Market trend", test: /\betfs?\b|\bfunds?\b|sukuk|shariah|sharia|halal invest|islamic finance|zakat|purification/i,
    why: "Halal investing is moving: new products, flows or guidance that your audience reads about.",
    next: "Content idea for the blog or social: explain it simply for G1/G2, with the source, no performance claims." },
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
    why: "General news picked up by one of the Wasat watches.",
    next: "Skim it. If it is not useful, mark it read; if it keeps showing up, tighten the watch.",
  }
}
