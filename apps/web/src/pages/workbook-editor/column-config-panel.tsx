import { X, Trash2, Zap } from "lucide-react"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import { ColumnWidthEditor } from "@/components/workbooks/column-width-editor"
import { ColumnOrderEditor } from "@/components/workbooks/column-order-editor"
import { Dialog } from "@/design-system/primitives"
import { toast } from "@/lib/notify"
import { COL_TYPE_META } from "./cells"
import type { WorkbookEditorView } from "./view"

export function ColumnConfigPanel({ s }: { s: WorkbookEditorView }) {
  const { id, availableProviders, refetch, settingsSave, settingsSubmitting, tableContainerRef,
    configPanelColId, setConfigPanelColId, configTrigger, columnWidthsRef, forceResizeRender, columns,
    getColWidth, handleDeleteColumn, handleRunSingleColumn } = s
  return (
    <>
      {/* ── Column Config Side Panel ─────────────────────────────────── */}
      {configPanelColId && (() => {
        const col = columns.find(c => c.id === configPanelColId)
        if (!col) return null
        const meta = COL_TYPE_META[col.type] || COL_TYPE_META.lead_field
        const Icon = meta.icon

        const updateCol = (updates: Partial<typeof col>) => {
          if (settingsSubmitting.current || settingsSave.isError) return
          const changes = Object.fromEntries(Object.entries(updates).map(([key, value]) => [key, value ?? null]))
          const expected = Object.fromEntries(Object.keys(changes).map(key => [key, col[key as keyof typeof col] ?? null]))
          settingsSubmitting.current = true
          settingsSave.mutate({ columnId: col.id, changes, expected }, {
            onError: error => toast.error(error.message),
            onSettled: () => { settingsSubmitting.current = false },
          })
        }

        return (
          <Dialog.Root open onOpenChange={open => { if (!open) setConfigPanelColId(null) }}>
          <Dialog.Popup className="gtm-column-settings" finalFocus={() => {
            const header = Array.from(tableContainerRef.current?.querySelectorAll<HTMLElement>("th[data-col-id]") || [])
              .find(element => element.dataset.colId === col.id)
            return header?.querySelector<HTMLElement>("[data-column-settings-trigger]")
              || (configTrigger.current?.isConnected ? configTrigger.current : tableContainerRef.current)
          }}>
            {/* Header */}
            <div className="flex items-center justify-between px-3 py-3 border-b">
              <div className="flex items-center gap-2">
                <Icon className={`size-4 ${meta.color}`} />
                <Dialog.Title className="text-sm font-semibold truncate">{col.name} column settings</Dialog.Title>
              </div>
              <button aria-label="Close column settings" onClick={() => setConfigPanelColId(null)}
                className="size-8 inline-flex items-center justify-center rounded hover:bg-muted"><X className="size-4" /></button>
            </div>

            {/* Body */}
            <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
              <ColumnWidthEditor key={`${id}:${col.id}`} workbookId={id!} columnId={col.id}
                width={getColWidth(col.id, col.width || 180)} onSaved={width => {
                  columnWidthsRef.current[col.id] = width
                  forceResizeRender(n => n + 1)
                }} />
              <ColumnOrderEditor key={`order:${id}:${col.id}`} workbookId={id!} columnId={col.id} columns={columns} />
              {/* Type badge */}
              <div className="flex items-center gap-2">
                <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium ${meta.color} bg-muted/50`}>
                  <Icon className="size-3" /> {meta.label}
                </span>
                <span className="text-xs text-muted-foreground">ID: {col.id}</span>
              </div>

              {/* Column Name */}
              {settingsSave.isSuccess && settingsSave.variables?.columnId === col.id && <p role="status" className="text-xs text-muted-foreground">Column settings saved.</p>}
              {settingsSave.isPending && <p role="status" className="text-xs text-muted-foreground">Saving column settings…</p>}
              {settingsSave.isError && <div className="space-y-2">
                <p role="alert" className="text-xs text-destructive">{settingsSave.error.message} Submitted values for column {settingsSave.variables?.columnId} are retained for retry.</p>
                <Button variant="outline" size="xs" onClick={() => {
                  if (settingsSave.variables && !settingsSubmitting.current) {
                    settingsSubmitting.current = true
                    settingsSave.mutate(settingsSave.variables, { onSettled: () => { settingsSubmitting.current = false } })
                  }
                }}>Retry settings save</Button>
                <Button variant="link" size="xs" className="block" onClick={async () => {
                  const result = await refetch()
                  if (result.isError) { toast.error("Could not reload settings. Your submitted values are still retained."); return }
                  settingsSave.reset()
                  setConfigPanelColId(null)
                }}>Discard submitted edit and reload settings</Button>
              </div>}
              <fieldset disabled={settingsSave.isPending || settingsSave.isError} className="space-y-3 disabled:opacity-60">
              <div className="space-y-1.5">
                <label htmlFor="column-settings-name" className="text-xs text-muted-foreground font-medium">Column Name</label>
                <input
                  id="column-settings-name"
                  defaultValue={col.name}
                  onBlur={e => { if (e.target.value.trim() && e.target.value !== col.name) updateCol({ name: e.target.value.trim() }) }}
                  className="w-full px-2.5 py-1.5 rounded-md border bg-background text-sm focus:outline-none focus:ring-1 focus:ring-primary/50"
                />
              </div>

              {/* Lead Field mapping */}
              {(col.type === "lead_field" || col.type === "input") && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-mapped-field" className="text-xs text-muted-foreground font-medium">Mapped Lead Field</label>
                  <NativeSelect
                    id="column-settings-mapped-field"
                    defaultValue={col.lead_field || ""}
                    onChange={e => updateCol({ lead_field: e.target.value })}
                    className="w-full"
                  >
                    <option value="">None</option>
                    {["company", "website", "email", "phone", "contact_person", "contact_title",
                      "city", "state", "specialization", "company_size", "description",
                      "linkedin_url", "twitter_url", "facebook_url", "score", "score_tier",
                      "status", "source", "notes"].map(f => (
                      <option key={f} value={f}>{f.replace(/_/g, " ")}</option>
                    ))}
                  </NativeSelect>
                </div>
              )}

              {/* Provider (enrichment) */}
              {col.type === "enrichment" && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-provider" className="text-xs text-muted-foreground font-medium">Provider</label>
                  <NativeSelect
                    id="column-settings-provider"
                    defaultValue={col.provider || ""}
                    onChange={e => updateCol({ provider: e.target.value })}
                    className="w-full"
                  >
                    <option value="">Select provider...</option>
                    {availableProviders.map(p => (
                      <option key={p.name} value={p.name}>{p.name} · {p.maturity} ({p.capabilities.join(", ")})</option>
                    ))}
                  </NativeSelect>
                </div>
              )}

              {/* Waterfall chain (waterfall) */}
              {col.type === "waterfall" && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-chain" className="text-xs text-muted-foreground font-medium">
                    Provider Chain <span className="text-muted-foreground">(first match wins)</span>
                  </label>
                  <div className="space-y-1">
                    {(col.waterfall || []).map((pName: string, i: number) => (
                      <div key={pName} className="flex items-center gap-1.5 px-2 py-1.5 rounded-md bg-muted/50 text-xs">
                        <span className="text-xs text-muted-foreground tabular-nums w-4">{i + 1}.</span>
                        <span className="flex-1 truncate">{pName}</span>
                        <button
                          aria-label={`Remove ${pName} from provider chain`}
                          onClick={() => {
                            const chain = [...(col.waterfall || [])]
                            chain.splice(i, 1)
                            updateCol({ waterfall: chain })
                          }}
                          className="min-h-7 min-w-7 inline-flex items-center justify-center rounded hover:bg-destructive/10 hover:text-destructive"
                        >
                          <X className="size-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                  <NativeSelect
                    id="column-settings-chain"
                    value=""
                    onChange={e => {
                      if (e.target.value) {
                      updateCol({ waterfall: [...(col.waterfall || []), e.target.value] })
                    }
                    }}
                    className="w-full"
                  >
                    <option value="">+ Add provider...</option>
                    {availableProviders
                      .filter(p => !(col.waterfall || []).includes(p.name))
                      .map(p => (
                        <option key={p.name} value={p.name}>{p.name} · {p.maturity} ({p.capabilities.join(", ")})</option>
                      ))}
                  </NativeSelect>
                </div>
              )}

              {/* Target field (enrichment/waterfall) */}
              {(col.type === "enrichment" || col.type === "waterfall") && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-target-field" className="text-xs text-muted-foreground font-medium">Target Lead Field</label>
                  <NativeSelect
                    id="column-settings-target-field"
                    defaultValue={col.target_field || ""}
                    onChange={e => updateCol({ target_field: e.target.value || undefined })}
                    className="w-full"
                  >
                    <option value="">Same as column name</option>
                    {["email", "phone", "website", "contact_person", "contact_title",
                      "linkedin_url", "twitter_url", "facebook_url",
                      "description", "company_size", "industry_tags",
                      "decision_makers", "hiring_signals"].map(f => (
                      <option key={f} value={f}>{f.replace(/_/g, " ")}</option>
                    ))}
                  </NativeSelect>
                </div>
              )}

              {/* AI Prompt (ai_formula) */}
              {col.type === "ai_formula" && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-prompt" className="text-xs text-muted-foreground font-medium">
                    AI Prompt <span className="text-muted-foreground">— use {"{column}"} placeholders</span>
                  </label>
                  <textarea
                    id="column-settings-prompt"
                    defaultValue={col.prompt || ""}
                    onBlur={e => updateCol({ prompt: e.target.value })}
                    placeholder="Summarize what {company} does based on {website}"
                    rows={4}
                    className="w-full px-2.5 py-1.5 rounded-md border bg-background text-sm focus:outline-none focus:ring-1 focus:ring-primary/50 resize-none font-mono text-xs"
                  />
                </div>
              )}

              {/* Condition (all non-lead_field) */}
              {col.type !== "lead_field" && col.type !== "input" && (
                <div className="space-y-1.5">
                  <label htmlFor="column-settings-condition" className="text-xs text-muted-foreground font-medium">Only Run If</label>
                  <input
                    id="column-settings-condition"
                    aria-describedby="column-settings-condition-help"
                    defaultValue={col.condition || ""}
                    onBlur={e => updateCol({ condition: e.target.value || undefined })}
                    placeholder='{email} == "" AND {website} != ""'
                    className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono focus:outline-none focus:ring-1 focus:ring-primary/50"
                  />
                  <p id="column-settings-condition-help" className="text-xs text-muted-foreground">
                    Leave empty to always run. Supports ==, !=, &gt;, &lt;, AND, OR.
                  </p>
                </div>
              )}

              {/* Reactive dependency policy */}
              {col.type !== "lead_field" && col.type !== "input" && (
                <div className="space-y-1.5 rounded-md border p-2.5">
                  <label className="flex items-center gap-2 text-xs font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      aria-describedby="column-settings-reactive-help"
                      checked={col.reactive ?? col.type !== "output"}
                      onChange={e => updateCol({ reactive: e.target.checked })}
                      className="size-3.5 rounded border-muted-foreground/40 accent-primary"
                    />
                    Recompute after API edits
                  </label>
                  <p id="column-settings-reactive-help" className="text-xs leading-relaxed text-muted-foreground">
                    Applies to API updates with recompute enabled. Grid edits only save inputs. Review a run to refresh results.
                  </p>
                </div>
              )}

              </fieldset>
            </div>

            {/* Footer */}
            <div className="px-3 py-3 border-t flex items-center justify-between">
              <Button
                variant="destructive"
                size="sm"
                disabled={settingsSave.isPending || settingsSave.isError}
                onClick={() => handleDeleteColumn(configPanelColId)}
              >
                <Trash2 /> Delete
              </Button>
              {["enrichment", "waterfall", "ai_formula"].includes(col.type) && (
                <Button
                  size="sm"
                  disabled={settingsSave.isPending || settingsSave.isError}
                  onClick={() => { handleRunSingleColumn(configPanelColId); setConfigPanelColId(null) }}
                >
                  <Zap /> Run Column
                </Button>
              )}
            </div>
          </Dialog.Popup>
          </Dialog.Root>
        )
      })()}

    </>
  )
}
