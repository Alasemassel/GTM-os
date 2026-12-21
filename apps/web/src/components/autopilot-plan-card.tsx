import { Plan, PlanAction, PlanContent, PlanDescription, PlanFooter, PlanHeader, PlanTitle, PlanTrigger } from "@/components/ai-elements/plan"

/**
 * Renders an Autopilot plan (the argument of an `execute_plan` confirmation)
 * with the AI Elements Plan: goal, ordered steps. Used inside the confirmation
 * gate, whose Approve/Deny buttons run or skip it.
 */
export interface AutopilotPlan {
  goal?: string
  estimated_rows?: number | null
  steps?: Array<{ kind: string; description?: string; params?: Record<string, unknown> }>
}

const KIND_LABEL: Record<string, string> = {
  create_source_workbook: "Source companies",
  add_agent_column: "Enrich (agent)",
  set_workbook_refresh: "Keep fresh",
  report: "Report",
}

export function AutopilotPlanCard({ plan }: { plan: AutopilotPlan }) {
  const steps = plan.steps ?? []
  return (
    <Plan defaultOpen>
      <PlanHeader>
        <PlanTitle>Autopilot plan</PlanTitle>
        {plan.goal && <PlanDescription className="text-xs">{plan.goal}</PlanDescription>}
        <PlanAction><PlanTrigger /></PlanAction>
      </PlanHeader>
      <PlanContent>
        <ol className="space-y-1.5">
          {steps.map((s, i) => (
            <li key={i} className="flex items-start gap-2.5 text-sm">
              <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-medium text-primary">{i + 1}</span>
              <div className="min-w-0 flex-1">
                <div className="text-xs tracking-wider text-muted-foreground uppercase">{KIND_LABEL[s.kind] ?? s.kind}</div>
                <div>{s.description ?? s.kind}</div>
              </div>
            </li>
          ))}
        </ol>
      </PlanContent>
      <PlanFooter className="text-xs text-muted-foreground">
        {plan.estimated_rows ? `~${plan.estimated_rows} companies · ` : ""}Approve to build the workbook and start sourcing + enrichment.
      </PlanFooter>
    </Plan>
  )
}
