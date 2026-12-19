// Automations (rules) + run detail slice (spec §1.2).
//
// View machine (mirrors outreach.tsx): list | create | edit | detail | run.
//   * AUTOMATIONS_ENABLED off → /api/automations/* 404 → <FeatureDisabled flag-off>
//     (also proactively via useFlags, to avoid a flash).
//   * TriggerList: useTriggers + enable/pause/delete (admin-gated).
//   * RuleBuilder: name · trigger (on_signal|on_row_changed|on_row_added|
//     on_schedule[interval]) · scope workbooks (useWorkbooks) · condition
//     (ConditionFieldPicker) · ordered actions (ActionRow) · caps · dry-run
//     preview (client-side spend-cap compare, NO server 402) · Save / Save & Run.
//   * Save & Run returns a fire_key handle → navigate to the rule's run history,
//     match the new TriggerRun by fire_key (fall back to the runs list).
//   * TriggerDetail: recent runs (useRuns, polls while running).
//   * RunDetail: useRun (polls while running) + action_results table.

import { useState } from "react"
import { Plus, Zap } from "lucide-react"
import { PageHeader } from "@/design-system/patterns/workbench"
import {
  FeatureDisabled,
  FeatureDisabledFromError,
  isFeatureDisabledError,
} from "@/components/feature-disabled"
import { Empty, ErrorState, Loading } from "@/components/states"
import { Gate } from "@/components/gate"
import { Button } from "@/components/ui/button"
import { useFlags, useTriggers } from "@/lib/automation-hooks"
import { RuleBuilder } from "./automations/rule-builder"
import { RunDetail } from "./automations/run-detail"
import { FEATURE } from "./automations/shared"
import { TriggerDetail } from "./automations/trigger-detail"
import { TriggerList } from "./automations/trigger-list"

// ════════════════════════════════ Page ═════════════════════════════════════

type View =
  | { name: "list" }
  | { name: "create" }
  | { name: "edit"; triggerId: string }
  | { name: "detail"; triggerId: string; pendingFireKey?: string }
  | { name: "run"; triggerId: string; runId: string }

export default function AutomationsPage() {
  const flags = useFlags()
  const triggers = useTriggers(undefined, flags.data?.automations_enabled === true)
  const [view, setView] = useState<View>({ name: "list" })

  // Flag-off (404) → feature-disabled screen, driven by the page query error.
  if (isFeatureDisabledError(triggers.error)) {
    return <FeatureDisabledFromError error={triggers.error} feature={FEATURE} />
  }
  // Belt-and-suspenders: proactive flag check (avoids a flash before the query).
  if (flags.data && !flags.data.automations_enabled) {
    return <FeatureDisabled variant="flag-off" feature={FEATURE} />
  }

  if (view.name === "create") {
    return (
      <RuleBuilder
        onCancel={() => setView({ name: "list" })}
        onSaved={(id) => setView({ name: "detail", triggerId: id })}
        onRan={(id, fireKey) =>
          setView({ name: "detail", triggerId: id, pendingFireKey: fireKey })
        }
      />
    )
  }

  if (view.name === "edit") {
    return (
      <RuleBuilder
        editTriggerId={view.triggerId}
        onCancel={() => setView({ name: "detail", triggerId: view.triggerId })}
        onSaved={(id) => setView({ name: "detail", triggerId: id })}
        onRan={(id, fireKey) =>
          setView({ name: "detail", triggerId: id, pendingFireKey: fireKey })
        }
      />
    )
  }

  if (view.name === "detail") {
    return (
      <TriggerDetail
        triggerId={view.triggerId}
        pendingFireKey={view.pendingFireKey}
        onBack={() => setView({ name: "list" })}
        onEdit={() => setView({ name: "edit", triggerId: view.triggerId })}
        onOpenRun={(runId) =>
          setView({ name: "run", triggerId: view.triggerId, runId })
        }
      />
    )
  }

  if (view.name === "run") {
    return (
      <RunDetail
        runId={view.runId}
        onBack={() => setView({ name: "detail", triggerId: view.triggerId })}
      />
    )
  }

  // list
  return (
    <div className="flex flex-col">
      <PageHeader title="Automations" actions={
        !!triggers.data?.length && (
          <Gate need="admin">
            <Button
              size="sm"
              className="h-7 gap-1 text-xs"
              onClick={() => setView({ name: "create" })}
            >
              <Plus className="size-3" /> New rule
            </Button>
          </Gate>
        )
      } />
      <div className="p-4">
        {flags.isError && !flags.data ? (
          <ErrorState error={flags.error} onRetry={() => flags.refetch()} />
        ) : flags.isPending || triggers.isLoading ? (
          <Loading rows={4} />
        ) : triggers.isError ? (
          <ErrorState error={triggers.error} onRetry={() => triggers.refetch()} />
        ) : !triggers.data || triggers.data.length === 0 ? (
          <Empty
            icon={Zap}
            title="No rules yet"
            action={
              <Gate need="admin">
                <Button
                  size="sm"
                  className="h-7 gap-1 text-xs"
                  onClick={() => setView({ name: "create" })}
                >
                  <Plus className="size-3" /> New rule
                </Button>
              </Gate>
            }
          />
        ) : (
          <TriggerList
            triggers={triggers.data}
            onOpen={(id) => setView({ name: "detail", triggerId: id })}
          />
        )}
      </div>
    </div>
  )
}
