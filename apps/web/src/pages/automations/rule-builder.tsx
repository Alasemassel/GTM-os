import { useEffect, useMemo, useState } from "react"
import { AlertTriangle, ArrowLeft, Plus } from "lucide-react"
import { toast } from "@/lib/notify"
import {
  ConditionFieldPicker,
  CONDITION_OPERATORS,
  ActionRow,
} from "@/components/builder-primitives"
import {
  FeatureDisabledFromError,
  isFeatureDisabledError,
} from "@/components/feature-disabled"
import { ErrorState, Loading } from "@/components/states"
import { Gate, useCanRole } from "@/components/gate"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Separator } from "@/components/ui/separator"
import { Switch } from "@/components/ui/switch"
import {
  apiErrorMessage,
  useCreateTrigger,
  useFlags,
  usePatchTrigger,
  usePreviewTrigger,
  useRunTrigger,
  useTrigger,
} from "@/lib/automation-hooks"
import {
  DEFAULT_ACTION_TYPES,
  LEGACY_ACTION_TYPES,
  type ActionType,
  type CreateTriggerRequest,
  type PreviewResult,
  type RuleAction,
  type Trigger,
  type TriggerType,
} from "@/lib/api"
import { useWorkbooks } from "@/lib/workbook-hooks"
import { ActionConfigForm } from "./action-config-form"
import { PreviewPanel, RunConfirmDialog } from "./preview-panel"
import {
  type UIAction,
  emptyAction,
  actionToUI,
  uiToAction,
  move,
} from "./rule-actions"
import {
  FEATURE,
  TRIGGER_TYPE_LABELS,
  ACTION_TYPE_LABELS,
  SCHEDULE_INTERVALS,
} from "./shared"

export function RuleBuilder({
  editTriggerId,
  onCancel,
  onSaved,
  onRan,
}: {
  editTriggerId?: string
  onCancel: () => void
  onSaved: (id: string) => void
  onRan: (id: string, fireKey: string) => void
}) {
  const flags = useFlags()
  const allowLegacy = flags.data?.allow_legacy_outreach ?? false
  const workbooks = useWorkbooks()
  const existing = useTrigger(editTriggerId ?? null)
  const create = useCreateTrigger()
  const patch = usePatchTrigger()
  const preview = usePreviewTrigger()
  const run = useRunTrigger()
  const { allowed: canAdmin } = useCanRole("admin")

  // form state
  const [name, setName] = useState("")
  const [triggerType, setTriggerType] = useState<TriggerType>("on_row_added")
  const [interval, setIntervalVal] = useState<string>("daily")
  const [scopeIds, setScopeIds] = useState<string[]>([])
  const [condition, setCondition] = useState("")
  const [actions, setActions] = useState<UIAction[]>([])
  const [maxSpend, setMaxSpend] = useState<string>("")
  const [maxActions, setMaxActions] = useState<string>("")
  const [stopOnError, setStopOnError] = useState(true)

  // derived
  const [savedId, setSavedId] = useState<string | null>(editTriggerId ?? null)
  const [previewResult, setPreviewResult] = useState<PreviewResult | null>(null)
  const [conditionError, setConditionError] = useState<string | null>(null)
  const [runOpen, setRunOpen] = useState(false)
  const [hydrated, setHydrated] = useState(!editTriggerId)

  // hydrate when editing
  useEffect(() => {
    if (!editTriggerId || hydrated || !existing.data) return
    const t = existing.data
    setName(t.name)
    setTriggerType(t.trigger_type)
    const cfgInterval = t.trigger_config?.interval
    if (typeof cfgInterval === "string") setIntervalVal(cfgInterval)
    setScopeIds(t.scope_workbook_ids ?? [])
    setCondition(t.condition ?? "")
    setActions((t.actions ?? []).map((a) => actionToUI(a, allowLegacy)))
    setMaxSpend(
      t.max_spend_usd_per_day != null ? String(t.max_spend_usd_per_day) : "",
    )
    setMaxActions(
      t.max_actions_per_day != null ? String(t.max_actions_per_day) : "",
    )
    setStopOnError(t.stop_on_error)
    setSavedId(t.id)
    setHydrated(true)
  }, [editTriggerId, hydrated, existing.data, allowLegacy])

  // scoped columns from selected workbooks (for condition fields + re_enrich)
  const scopedColumns = useMemo(() => {
    const wbs = workbooks.data?.workbooks ?? []
    const seen = new Set<string>()
    const out: { id: string; name: string }[] = []
    for (const wb of wbs) {
      if (!scopeIds.includes(wb.id)) continue
      for (const col of wb.columns_config ?? []) {
        if (seen.has(col.id)) continue
        seen.add(col.id)
        out.push({ id: col.id, name: col.name })
      }
    }
    return out
  }, [workbooks.data, scopeIds])

  const cap = maxSpend.trim() === "" ? null : Number(maxSpend)
  const overCap =
    cap != null &&
    !Number.isNaN(cap) &&
    previewResult != null &&
    previewResult.projected_total_usd > cap

  const addActionTypes: ActionType[] = [
    ...DEFAULT_ACTION_TYPES,
    ...(allowLegacy ? LEGACY_ACTION_TYPES : []),
  ]

  // ── validation + serialization ────────────────────────────────────────────
  function buildRequest(): { body?: CreateTriggerRequest; error?: string } {
    if (!name.trim()) return { error: "Name is required." }
    if (triggerType === "on_schedule" && !interval)
      return { error: "Scheduled rules need an interval." }
    if (actions.length === 0) return { error: "Add at least one action." }
    const serialized: RuleAction[] = []
    for (const a of actions) {
      const { action, error } = uiToAction(a)
      if (error) return { error }
      if (action) serialized.push(action)
    }
    // re_enrich columns must be within scope
    const scopeColIds = new Set(scopedColumns.map((c) => c.id))
    for (const a of actions) {
      if (a.type === "re_enrich") {
        for (const cid of a.columnIds) {
          if (!scopeColIds.has(cid))
            return {
              error: "A re-enrich column is no longer in the scoped workbooks.",
            }
        }
      }
    }
    const body: CreateTriggerRequest = {
      name: name.trim(),
      trigger_type: triggerType,
      trigger_config: triggerType === "on_schedule" ? { interval } : {},
      condition: condition.trim(),
      actions: serialized,
      scope_workbook_ids: scopeIds,
      stop_on_error: stopOnError,
      max_spend_usd_per_day: cap != null && !Number.isNaN(cap) ? cap : null,
      max_actions_per_day: maxActions.trim() === "" ? null : Number(maxActions),
    }
    return { body }
  }

  /** Persist (create or patch); resolves to the trigger id, or null on error. */
  function persist(): Promise<string | null> {
    const { body, error } = buildRequest()
    if (error) {
      toast.error(error)
      return Promise.resolve(null)
    }
    setConditionError(null)
    return new Promise((resolve) => {
      const onErr = (err: unknown) => {
        if (
          err &&
          typeof err === "object" &&
          "status" in err &&
          (err as { status: number }).status === 422 &&
          /condition/i.test(apiErrorMessage(err))
        ) {
          setConditionError(apiErrorMessage(err))
        }
        resolve(null)
      }
      if (savedId) {
        patch.mutate(
          { id: savedId, body: body as CreateTriggerRequest },
          {
            onSuccess: (t) => {
              setSavedId((t as Trigger).id)
              resolve((t as Trigger).id)
            },
            onError: onErr,
          },
        )
      } else {
        create.mutate(body as CreateTriggerRequest, {
          onSuccess: (t) => {
            setSavedId((t as Trigger).id)
            resolve((t as Trigger).id)
          },
          onError: onErr,
        })
      }
    })
  }

  async function handleSave() {
    const id = await persist()
    if (id) {
      toast.success("Rule saved")
      onSaved(id)
    }
  }

  async function handlePreview() {
    const id = await persist()
    if (!id) return
    preview.mutate(
      { id, body: { limit: 25 } },
      { onSuccess: (res) => setPreviewResult(res as PreviewResult) },
    )
  }

  async function handleOpenRun() {
    // ensure saved + a fresh preview for cost display
    const id = await persist()
    if (!id) return
    preview.mutate(
      { id, body: { limit: 25 } },
      { onSuccess: (res) => setPreviewResult(res as PreviewResult) },
    )
    setRunOpen(true)
  }

  function doRun(dryRun: boolean) {
    if (!savedId) return
    run.mutate(
      { id: savedId, body: { dry_run: dryRun } },
      {
        onSuccess: (h) => {
          toast.success(dryRun ? "Dry run queued" : "Run queued")
          setRunOpen(false)
          onRan(savedId, (h as { fire_key: string }).fire_key)
        },
      },
    )
  }

  const saving = create.isPending || patch.isPending
  const loadingEdit = !!editTriggerId && existing.isLoading

  if (editTriggerId && isFeatureDisabledError(existing.error)) {
    return <FeatureDisabledFromError error={existing.error} feature={FEATURE} />
  }

  return (
    <div className="flex flex-col gap-3 p-3">
      <header className="flex items-center gap-2">
        <Button
          variant="ghost"
          size="icon"
          className="size-7"
          aria-label="Back"
          onClick={onCancel}
        >
          <ArrowLeft className="size-4" />
        </Button>
        <h1 className="text-base font-semibold">
          {editTriggerId ? "Edit rule" : "New rule"}
        </h1>
      </header>
      <Separator />

      {loadingEdit ? (
        <Loading rows={5} />
      ) : editTriggerId && existing.isError ? (
        <ErrorState error={existing.error} onRetry={() => existing.refetch()} />
      ) : (
        <div className="flex max-w-3xl flex-col gap-5">
          {/* Name */}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="rule-name">Name</Label>
            <Input
              id="rule-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Re-enrich new rows"
              className="h-8 max-w-md text-sm"
            />
          </div>

          {/* Trigger */}
          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1.5 text-sm font-medium">Trigger</legend>
            <div className="flex flex-wrap items-center gap-2">
              <Select
                value={triggerType}
                onValueChange={(v) =>
                  setTriggerType((v ?? "on_row_added") as TriggerType)
                }
              >
                <SelectTrigger aria-label="Trigger" className="h-8 w-[200px] text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(TRIGGER_TYPE_LABELS) as TriggerType[]).map(
                    (tt) => (
                      <SelectItem key={tt} value={tt}>
                        {TRIGGER_TYPE_LABELS[tt]}
                      </SelectItem>
                    ),
                  )}
                </SelectContent>
              </Select>
              {triggerType === "on_schedule" && (
                <Select
                  value={interval}
                  onValueChange={(v) => setIntervalVal(v ?? "daily")}
                >
                  <SelectTrigger aria-label="Interval" className="h-8 w-[140px] text-sm">
                    <SelectValue placeholder="interval" />
                  </SelectTrigger>
                  <SelectContent>
                    {SCHEDULE_INTERVALS.map((iv) => (
                      <SelectItem key={iv} value={iv}>
                        {iv}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </div>
            {triggerType === "on_signal" && (
              <p className="flex items-start gap-1 text-xs text-muted-foreground">
                <AlertTriangle className="mt-0.5 size-3 shrink-0" />
                Signal rules require the Postgres lead store.
              </p>
            )}
          </fieldset>

          {/* Scope */}
          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1.5 text-sm font-medium">
              Workbooks
            </legend>
            {workbooks.isLoading ? (
              <Loading label="Loading workbooks…" />
            ) : workbooks.isError ? (
              <ErrorState error={workbooks.error} onRetry={() => workbooks.refetch()} />
            ) : (workbooks.data?.workbooks ?? []).length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No workbooks. All in-scope rows match.
              </p>
            ) : (
              <div className="flex max-h-44 flex-col gap-1.5 overflow-y-auto p-1">
                {(workbooks.data?.workbooks ?? []).map((wb) => {
                  const checked = scopeIds.includes(wb.id)
                  return (
                    <label
                      key={wb.id}
                      className="flex items-center gap-2 text-sm"
                    >
                      <Checkbox
                        checked={checked}
                        onCheckedChange={(c) =>
                          setScopeIds((prev) =>
                            c
                              ? [...prev, wb.id]
                              : prev.filter((x) => x !== wb.id),
                          )
                        }
                      />
                      <span className="truncate">{wb.name}</span>
                    </label>
                  )
                })}
              </div>
            )}
          </fieldset>

          {/* Condition */}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="rule-condition">Condition (optional)</Label>
            <div className="flex items-start gap-2">
              <Input
                id="rule-condition"
                value={condition}
                onChange={(e) => {
                  setCondition(e.target.value)
                  setConditionError(null)
                }}
                placeholder="{score} >= 80"
                className="h-8 flex-1 text-sm"
                aria-invalid={!!conditionError}
              />
              <ConditionFieldPicker
                fields={scopedColumns}
                onInsert={(token) =>
                  setCondition((c) => (c ? `${c} ${token}` : token))
                }
              />
            </div>
            <details className="text-xs text-muted-foreground">
              <summary className="w-fit cursor-pointer py-1">Operators</summary>
              <p>{CONDITION_OPERATORS}</p>
            </details>
            {conditionError && (
              <p className="text-xs text-destructive">{conditionError}</p>
            )}
          </div>

          {/* Actions */}
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1.5 text-sm font-medium">
              Actions
            </legend>
            {actions.map((a, i) => (
              <ActionRow
                key={i}
                index={i}
                total={actions.length}
                label={
                  <span className="flex items-center gap-1.5">
                    {ACTION_TYPE_LABELS[a.type] ?? a.type}
                    {a.readOnly && (
                      <Badge variant="outline" className="text-xs">
                        legacy · read-only
                      </Badge>
                    )}
                  </span>
                }
                onMoveUp={() => setActions((prev) => move(prev, i, i - 1))}
                onMoveDown={() => setActions((prev) => move(prev, i, i + 1))}
                onRemove={() =>
                  setActions((prev) => prev.filter((_, j) => j !== i))
                }
              >
                <ActionConfigForm
                  action={a}
                  scopedColumns={scopedColumns}
                  onChange={(next) =>
                    setActions((prev) =>
                      prev.map((x, j) => (j === i ? next : x)),
                    )
                  }
                />
              </ActionRow>
            ))}
            <div className="flex items-center gap-2">
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 text-xs"
                    />
                  }
                >
                  <Plus className="size-3" /> Add action
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  {addActionTypes.map((at) => (
                    <DropdownMenuItem
                      key={at}
                      onClick={() =>
                        setActions((prev) => [...prev, emptyAction(at)])
                      }
                    >
                      {ACTION_TYPE_LABELS[at]}
                    </DropdownMenuItem>
                  ))}
                  {!allowLegacy && (
                    <p className="max-w-56 px-2 py-1 text-xs text-muted-foreground">
                      Legacy email and sequence actions are disabled.
                    </p>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </fieldset>

          {/* Caps */}
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1.5 text-sm font-medium">Daily limits</legend>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="cap-spend">Spend ($)</Label>
                <Input
                  id="cap-spend"
                  type="number"
                  min="0"
                  step="0.01"
                  value={maxSpend}
                  onChange={(e) => setMaxSpend(e.target.value)}
                  placeholder="No rule limit"
                  className="h-8 text-sm"
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="cap-actions">Actions</Label>
                <Input
                  id="cap-actions"
                  type="number"
                  min="0"
                  step="1"
                  value={maxActions}
                  onChange={(e) => setMaxActions(e.target.value)}
                  placeholder="No rule limit"
                  className="h-8 text-sm"
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="cap-stop">Stop on error</Label>
                <div className="flex h-8 items-center">
                  <Switch
                    id="cap-stop"
                    checked={stopOnError}
                    onCheckedChange={(c) => setStopOnError(c)}
                  />
                </div>
              </div>
            </div>
          </fieldset>

          {/* Preview */}
          {previewResult && (
            <PreviewPanel result={previewResult} cap={cap} overCap={overCap} />
          )}

          {/* Footer */}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              disabled={preview.isPending || saving || !workbooks.isSuccess}
              onClick={handlePreview}
            >
              {preview.isPending ? "Previewing…" : "Dry-run preview"}
            </Button>
            <div className="flex-1" />
            <Button
              variant="ghost"
              size="sm"
              className="h-8 text-xs"
              onClick={onCancel}
            >
              Cancel
            </Button>
            <Gate need="admin">
              <Button
                size="sm"
                className="h-8 text-xs"
                disabled={saving || !workbooks.isSuccess}
                onClick={handleSave}
              >
                {saving ? "Saving…" : "Save"}
              </Button>
            </Gate>
            <Gate need="admin">
              <Button
                variant="secondary"
                size="sm"
                className="h-8 text-xs"
                disabled={saving || !workbooks.isSuccess}
                onClick={handleOpenRun}
              >
                Save &amp; Run…
              </Button>
            </Gate>
          </div>
        </div>
      )}

      <RunConfirmDialog
        open={runOpen}
        onOpenChange={setRunOpen}
        preview={previewResult}
        cap={cap}
        overCap={overCap}
        pending={run.isPending}
        canAdmin={canAdmin}
        onConfirm={doRun}
      />
    </div>
  )
}
