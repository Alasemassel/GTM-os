// OpenGTM (not an AI Elements registry item), styled with the same Radix shadcn primitives as the originals.
// Questionnaire: the agent's AskUserQuestion as a card, one question at a time (back / next), each with
// options, multi-select when asked, and a free-text "Other". Submitting sends the answers as the next message.
import { useState } from "react"
import { ChevronLeft, ChevronRight, MessageCircleQuestion } from "lucide-react"
import { Badge } from "@/components/ui-radix/badge"
import { Button } from "@/components/ui-radix/button"
import { Input } from "@/components/ui-radix/input"
import { cn } from "@/lib/utils"

export type QuestionOption = { label: string; description?: string }
export type Question = { question: string; header?: string; options: QuestionOption[]; multiSelect?: boolean }

/** AskUserQuestion's input → questions; anything malformed is dropped. */
export function parseQuestions(args: unknown): Question[] {
  const raw = (args as { questions?: unknown })?.questions
  if (!Array.isArray(raw)) return []
  return raw.flatMap((q: Record<string, unknown>) => typeof q?.question !== "string" ? [] : [{
    question: q.question,
    header: typeof q.header === "string" ? q.header.slice(0, 24) : undefined,
    multiSelect: q.multiSelect === true,
    options: Array.isArray(q.options) ? (q.options as Record<string, unknown>[])
      .filter(o => typeof o?.label === "string")
      .map(o => ({ label: o.label as string, description: typeof o.description === "string" ? o.description : undefined })) : [],
  }])
}

/** The answers as the reply the agent reads: one line per question. */
export function formatAnswers(questions: Question[], answers: string[][]): string {
  return ["My answers:", ...questions.map((q, i) => `- ${q.question} → ${answers[i]?.length ? answers[i].join(", ") : "(skipped)"}`)].join("\n")
}

export function Questionnaire({ questions, onSubmit, onDismiss, disabled }: {
  questions: Question[]
  onSubmit: (text: string) => void
  onDismiss?: () => void
  disabled?: boolean
}) {
  const [step, setStep] = useState(0)
  const [picked, setPicked] = useState<string[][]>(() => questions.map(() => []))
  const [other, setOther] = useState<string[]>(() => questions.map(() => ""))
  const q = questions[step]
  const last = step === questions.length - 1
  const answers = picked.map((p, i) => other[i].trim() ? [...p, other[i].trim()] : p)

  const toggle = (label: string) => setPicked(prev => prev.map((p, i) => i !== step ? p
    : q.multiSelect ? (p.includes(label) ? p.filter(x => x !== label) : [...p, label]) : (p[0] === label ? [] : [label])))

  return (
    <section aria-label="Questions from the assistant" className="not-prose w-full rounded-lg border bg-background p-4 text-sm">
      <header className="mb-3 flex items-center gap-2">
        <MessageCircleQuestion className="size-4 text-primary" aria-hidden="true" />
        {q.header && <Badge variant="secondary">{q.header}</Badge>}
        <span className="ml-auto text-xs tabular-nums text-muted-foreground" aria-live="polite">
          {step + 1} / {questions.length}
        </span>
      </header>

      <p id={`q-${step}`} className="mb-3 text-sm font-medium text-foreground">{q.question}</p>
      <div role={q.multiSelect ? "group" : "radiogroup"} aria-labelledby={`q-${step}`} className="grid gap-2 sm:grid-cols-2">
        {q.options.map(o => {
          const on = picked[step].includes(o.label)
          return (
            <Button key={o.label} type="button" variant="outline" disabled={disabled}
              role={q.multiSelect ? "checkbox" : "radio"} aria-checked={on} onClick={() => toggle(o.label)}
              className={cn("h-auto flex-col items-start gap-0.5 whitespace-normal px-3 py-2.5 text-left",
                on && "border-primary bg-primary/10 hover:bg-primary/15")}>
              <span className="text-sm font-medium">{o.label}</span>
              {o.description && <span className="text-xs font-normal text-muted-foreground">{o.description}</span>}
            </Button>
          )
        })}
      </div>
      <Input aria-label="Other answer" placeholder="Other…" className="mt-2" value={other[step]} disabled={disabled}
        onChange={e => setOther(prev => prev.map((v, i) => i === step ? e.target.value : v))} />
      {q.multiSelect && <p className="mt-1 text-xs text-muted-foreground">Pick any that apply.</p>}

      <footer className="mt-4 flex items-center gap-2">
        {onDismiss && <Button type="button" variant="ghost" size="sm" onClick={onDismiss} disabled={disabled}>Skip</Button>}
        <div className="ml-auto flex items-center gap-2">
          <Button type="button" variant="outline" size="sm" disabled={step === 0 || disabled} onClick={() => setStep(s => s - 1)}>
            <ChevronLeft /> Back
          </Button>
          {last
            ? <Button type="button" size="sm" disabled={disabled} onClick={() => onSubmit(formatAnswers(questions, answers))}>Send answers</Button>
            : <Button type="button" size="sm" disabled={disabled} onClick={() => setStep(s => s + 1)}>Next <ChevronRight /></Button>}
        </div>
      </footer>
    </section>
  )
}
