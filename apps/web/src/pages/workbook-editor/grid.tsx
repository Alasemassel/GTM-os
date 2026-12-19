import { flexRender } from "@tanstack/react-table"
import { Plus, Upload, Sparkles, Brain, Globe, Loader2, X, FileSpreadsheet, Mail, MailCheck, Smartphone, Building2, Users, ChartColumn, Target, PenLine, Lightbulb } from "lucide-react"
import { LinkedInIcon } from "@/components/semantic-icons"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import { WorkbookGridCell } from "@/components/workbooks/grid-cell"
import { Dialog } from "@/design-system/primitives"
import { DndContext, closestCenter } from "@dnd-kit/core"
import { SortableContext, horizontalListSortingStrategy } from "@dnd-kit/sortable"
import { publicDemo } from "./table-features"
import { COL_TYPE_META, ColumnProgressBar, RecordPreviewButton, SortableColumnHeader } from "./cells"
import type { WorkbookEditorView } from "./view"

export function WorkbookGrid({ s }: { s: WorkbookEditorView }) {
  const { availableProviders, aiPresets, activeViewId, globalFilter, setGlobalFilter, scopeChanging,
    addColumnMut, addingColumn, persistNewColumn, tableContainerRef, fileInputRef, showColPicker,
    setShowColPicker, newColName, setNewColName, newColType, setNewColType, newColHttpUrl, setNewColHttpUrl,
    newColHttpMethod, setNewColHttpMethod, newColHttpExtract, setNewColHttpExtract, newColHttpBody,
    setNewColHttpBody, newColFormula, setNewColFormula, newColLeadField, setNewColLeadField, newColPrompt,
    setNewColPrompt, newColCondition, setNewColCondition, hiddenColumns, newColProvider, setNewColProvider,
    newColWaterfall, setNewColWaterfall, newColTargetField, setNewColTargetField, newColDest, setNewColDest,
    newColCrmType, setNewColCrmType, newColAirtableBase, setNewColAirtableBase, newColAirtableTable,
    setNewColAirtableTable, newColSheetId, setNewColSheetId, newColSheetRange, setNewColSheetRange,
    newColWebhookUrl, setNewColWebhookUrl, newColWebhookBody, setNewColWebhookBody, newColSequenceId,
    setNewColSequenceId, newColMaxSteps, setNewColMaxSteps, nlInstruction, setNlInstruction, nlBusy,
    nlExplanation, setNlExplanation, activeCell, setActiveCell, selectionAnchor, setSelectionAnchor,
    queryTotalRows, handleGenerateColumn, rows, columns, resetScope, handleSelectView, columnMovement,
    getColWidth, handleResizeKey, handleResizeStart, table, getVirtualItems, getTotalSize, horizontalViewport,
    visibleGridColumns, compactGrid, previewOnly, identityColumnWidth, gridColumnWidths, columnWindow,
    gridColumnCount, editField, stepAfterEdit, previewRow, handleGridKeyDown, handleGridPaste, isRunning,
    filterDesc } = s
  return (
    <>
      {/* ── Table ───────────────────────────────────────────────────────── */}
      <DndContext {...columnMovement} collisionDetection={closestCenter}>
        <SortableContext
          items={columns.filter(c => !hiddenColumns.has(c.id)).map(c => c.id)}
          strategy={horizontalListSortingStrategy}
        >
      <div id="workbook-grid" ref={tableContainerRef} tabIndex={-1} inert={scopeChanging} aria-busy={scopeChanging} aria-label="Workbook grid region" className="flex-1 overflow-auto">
        <table className="workbook-grid border-collapse text-sm" data-compact={compactGrid} role="grid" aria-readonly={publicDemo || undefined} aria-label="Workbook data grid, loaded page" aria-rowcount={table.getRowModel().rows.length + 1} aria-colcount={gridColumnCount} style={{ tableLayout: "fixed", width: Math.max(horizontalViewport.width, gridColumnWidths.reduce((sum, width) => sum + width, publicDemo ? 0 : 40)) }}>
          <caption className="sr-only">{rows.length} {rows.length === 1 ? "row" : "rows"} loaded on this page, {queryTotalRows} matching {queryTotalRows === 1 ? "row" : "rows"}. {publicDemo ? "Use arrows to move and Space to preview a company." : "Use arrows to move, Enter to edit an input, and Space to preview. Workbook shortcuts are under More."}</caption>
          <thead className="sticky top-0 z-10 bg-muted">
            {table.getHeaderGroups().map(headerGroup => (
              <tr key={headerGroup.id} aria-rowindex={1}>
                {headerGroup.headers.filter(h => h.id === "_select" || h.id === "_index" || h.id === "_identity").map(header => {
                  const colConfig = columns.find(c => c.id === header.id)
                  const w = header.id === "_index" ? 50 : header.id === "_identity" ? identityColumnWidth : (header.id === "_select" ? 36 : getColWidth(header.id, colConfig?.width || 180))
                  return (
                    <th key={header.id} data-col-id={header.id} scope="col" aria-colindex={visibleGridColumns.findIndex(column => column.id === header.id) + 1}
                      className="text-left font-normal border-b border-r h-8 whitespace-nowrap overflow-hidden relative"
                      style={{ width: w, maxWidth: w }}>
                      {header.id === "_identity" && previewOnly ? "Preview"
                        : header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                    </th>
                  )
                })}
                {headerGroup.headers.filter(h => h.id !== "_select" && h.id !== "_index" && h.id !== "_identity").map(header => {
                  const colConfig = columns.find(c => c.id === header.id)
                  const w = getColWidth(header.id, colConfig?.width || 180)
                  return (
                    <SortableColumnHeader
                      key={header.id}
                      id={header.id}
                      w={w}
                      aria-sort={header.column.getIsSorted()==="asc"?"ascending":header.column.getIsSorted()==="desc"?"descending":"none"}
                      data-col-id={header.id} scope="col" aria-colindex={visibleGridColumns.findIndex(column => column.id === header.id) + 1}
                      className={`text-left font-normal border-b border-r last:border-r-0 h-8 whitespace-nowrap overflow-hidden relative group/th ${
                        isRunning && colConfig && (colConfig.type === 'enrichment' || colConfig.type === 'waterfall' || colConfig.type === 'ai_formula') ? 'col-running' : ''
                      }`}
                    >
                      {header.isPlaceholder
                        ? null
                        : flexRender(header.column.columnDef.header, header.getContext())}
                      {/* Column progress bar for enrichment columns */}
                      {colConfig && (colConfig.type === 'enrichment' || colConfig.type === 'waterfall' || colConfig.type === 'ai_formula') && (
                        <ColumnProgressBar rows={rows} colId={header.id} />
                      )}
                      {!publicDemo && <div
                        role="separator"
                        tabIndex={0}
                        aria-label={`Resize ${colConfig?.name || header.id} column`}
                        aria-orientation="vertical"
                        aria-valuemin={80}
                        aria-valuemax={600}
                        aria-valuenow={w}
                        aria-valuetext={`${w} pixels`}
                        title="Resize: Left/Right 10px, Shift 50px, Home minimum, End maximum"
                        onKeyDown={e => handleResizeKey(header.id, w, e)}
                        onPointerDown={e => e.stopPropagation()}
                        onMouseDown={(e) => { e.stopPropagation(); handleResizeStart(header.id, e) }}
                        className="absolute right-0 top-0 bottom-0 w-1 cursor-col-resize hover:bg-primary/40 active:bg-primary/60 focus-visible:bg-primary focus-visible:outline-2 focus-visible:outline-ring focus-visible:-outline-offset-2 transition-colors z-[5]"
                      />}
                    </SortableColumnHeader>
                  )
                })}
                {/* Add Column Button + Picker */}
                {!publicDemo && <th scope="col" aria-colindex={visibleGridColumns.length + 1} className="border-b relative" style={{width:Math.max(40,horizontalViewport.width-gridColumnWidths.reduce((sum,width)=>sum+width,0))}}>
                  <button
                    onClick={() => setShowColPicker(!showColPicker)}
                    className="size-8 inline-flex items-center justify-center rounded hover:bg-muted-foreground/10 transition-colors"
                    aria-label="Add column" title="Add column"
                  >
                    <Plus className="size-3.5 text-muted-foreground" />
                  </button>
                  {showColPicker && (
                    <Dialog.Root open onOpenChange={(open, details) => {
                      if (addingColumn.current) { details.cancel(); return }
                      if (!open) setShowColPicker(false)
                    }}>
                    <Dialog.Popup size="lg" className="gtm-column-add">
                      <Dialog.Title>Add column</Dialog.Title>
                      {addColumnMut.isPending && <p role="status" className="text-xs text-muted-foreground">Saving column…</p>}
                      {addColumnMut.isError && <p role="alert" className="text-xs text-destructive">{addColumnMut.error.message} Your draft has been kept.</p>}
                      <fieldset disabled={addColumnMut.isPending} className="space-y-2.5 disabled:opacity-60">

                      {/* ── Generate with AI (NL → column) ── */}
                      <div className="space-y-1">
                        <div className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Generate with AI</div>
                        <div className="flex gap-1">
                          <input
                            value={nlInstruction}
                            onChange={e => setNlInstruction(e.target.value)}
                            onKeyDown={e => { if (e.key === "Enter") handleGenerateColumn() }}
                            placeholder="Describe it: extract the domain from the website URL"
                            className="flex-1 px-2.5 py-1.5 rounded-md border bg-background text-xs focus:outline-none focus:ring-1 focus:ring-primary/50"
                          />
                          <Button
                            variant="outline"
                            size="icon-sm"
                            onClick={handleGenerateColumn}
                            disabled={nlBusy || !nlInstruction.trim()}
                            title="Generate a column config from your description"
                            aria-label="Generate column from description"
                          >
                            {nlBusy ? <Loader2 className="animate-spin" /> : <Sparkles />}
                          </Button>
                        </div>
                        {nlExplanation && (
                          <p className="px-0.5 text-xs text-muted-foreground">
                            <Sparkles className="inline size-2.5 mr-0.5 text-primary" />
                            {nlExplanation} — review the pre-filled config below, then Add Column.
                          </p>
                        )}
                      </div>

                      {/* ── Quick Presets (Clay-style) ── */}
                      <div className="space-y-1.5">
                        <div className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Quick Add — Enrichment</div>
                        <div className="grid grid-cols-2 gap-1">
                          {[
                            { label: "Find Email", icon: Mail, target: "email", providers: ["hunter_io", "apollo_io", "crosslinked", "ddg_email"], desc: "4-provider waterfall" },
                            { label: "Find Phone", icon: Smartphone, target: "phone", providers: ["apollo_io", "website_scraper"], desc: "2-provider waterfall" },
                            { label: "Find LinkedIn", icon: LinkedInIcon, target: "linkedin_url", providers: ["social_finder", "crosslinked"], desc: "Profile lookup" },
                            { label: "Verify Email", icon: MailCheck, target: "email", providers: ["mailscout"], desc: "SMTP verification" },
                            { label: "Company Info", icon: Building2, target: "description", providers: ["website_scraper", "ddg_company"], desc: "Website + DDG" },
                            { label: "Decision Makers", icon: Users, target: "decision_makers", providers: ["crosslinked", "decision_maker"], desc: "Find contacts" },
                            { label: "Hiring Signals", icon: ChartColumn, target: "hiring_signals", providers: ["jobspy_signals"], desc: "Job postings" },
                            { label: "Social Profiles", icon: Globe, target: "facebook_url", providers: ["social_finder", "facebook_pages"], desc: "FB + socials" },
                          ].map(preset => (
                            <button
                              key={preset.label}
                              onClick={async () => {
                                const colId = preset.label.toLowerCase().replace(/\s+/g, "_")
                                const newCol: any = {
                                  id: colId, name: preset.label, type: "waterfall",
                                  width: 200, waterfall: preset.providers,
                                  target_field: preset.target,
                                }
                                if (await persistNewColumn(newCol)) setShowColPicker(false)
                              }}
                              className="flex items-start gap-2 p-2 rounded-md text-left hover:bg-accent border border-transparent hover:border-border transition-colors"
                            >
                              <preset.icon aria-hidden="true" className="size-3.5 mt-0.5 shrink-0 text-muted-foreground" />
                              <div className="min-w-0">
                                <div className="text-xs font-medium truncate">{preset.label}</div>
                                <div className="text-xs text-muted-foreground">{preset.desc}</div>
                              </div>
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* ── AI Presets ── */}
                      <div className="space-y-1.5">
                        <div className="text-xs font-medium text-muted-foreground uppercase tracking-wider">AI Columns</div>
                        <div className="grid grid-cols-2 gap-1">
                          {[
                            { label: "AI Research", prompt: "Research {company} at {website}. Write a 2-sentence summary of what they do, their size, and key products.", icon: Brain },
                            { label: "ICP Match", prompt: "Score how well {company} ({specialization}, {company_size}) matches an ideal customer profile for a B2B SaaS tool. Return: High/Medium/Low with one reason.", icon: Target },
                            { label: "Personalized Intro", prompt: "Write a personalized 1-sentence intro for a cold email to {contact_person} at {company}. Reference their {specialization} work.", icon: PenLine },
                            { label: "Pain Points", prompt: "Based on {company}'s industry ({specialization}) and size ({company_size}), list their top 3 likely business pain points in bullet form.", icon: Lightbulb },
                          ].map(preset => (
                            <button
                              key={preset.label}
                              onClick={async () => {
                                const colId = preset.label.toLowerCase().replace(/\s+/g, "_")
                                const newCol: any = {
                                  id: colId, name: preset.label, type: "ai_formula",
                                  width: 300, prompt: preset.prompt,
                                }
                                if (await persistNewColumn(newCol)) setShowColPicker(false)
                              }}
                              className="flex items-center gap-2 p-2 rounded-md text-left hover:bg-accent border border-transparent hover:border-border transition-colors"
                            >
                              <preset.icon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
                              <div className="text-xs font-medium truncate">{preset.label}</div>
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* ── Divider ── */}
                      <div className="flex items-center gap-2">
                        <div className="flex-1 h-px bg-border" />
                        <span className="text-xs text-muted-foreground uppercase">or build custom</span>
                        <div className="flex-1 h-px bg-border" />
                      </div>

                      {/* ── Custom Column Builder ── */}
                      <input
                        placeholder="Column name..."
                        value={newColName}
                        onChange={e => setNewColName(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-md border bg-background text-sm focus:outline-none focus:ring-1 focus:ring-primary/50"
                      />

                      <div className="grid grid-cols-2 gap-1">
                        {(["lead_field", "enrichment", "waterfall", "ai_formula", "research", "formula", "http", "output"] as const).map(t => {
                          const m = COL_TYPE_META[t]
                          const Icon = m.icon
                          return (
                            <button key={t} onClick={() => setNewColType(t)}
                              className={`flex items-center gap-1.5 px-2 py-1 rounded-md text-xs transition-colors ${
                                newColType === t ? "bg-primary/10 border border-primary/30" : "hover:bg-muted border border-transparent"
                              }`}
                            >
                              <Icon className={`size-3 ${m.color}`} />
                              {m.label}
                            </button>
                          )
                        })}
                      </div>

                      {newColType === "lead_field" && (
                        <NativeSelect value={newColLeadField} onChange={e => setNewColLeadField(e.target.value)}
                          className="w-full">
                          <option value="">Map to field...</option>
                          {["company","website","email","phone","contact_person","contact_title","decision_makers","city","state","address","specialization","company_size","description","linkedin_url","twitter_url","facebook_url","hiring_signals","score","score_tier","status","notes"].map(f => (
                            <option key={f} value={f}>{f.replace(/_/g, " ")}</option>
                          ))}
                        </NativeSelect>
                      )}

                      {newColType === "ai_formula" && (
                        <div className="space-y-1">
                          {aiPresets.filter(p => p.column_type === "ai_formula").length > 0 && (
                            <NativeSelect value="" onChange={e => {
                                const p = aiPresets.find(x => x.id === e.target.value)
                                if (p) { setNewColPrompt(p.prompt); if (!newColName.trim()) setNewColName(p.name) }
                              }} className="w-full">
                              <option value="">Start from a preset…</option>
                              {aiPresets.filter(p => p.column_type === "ai_formula").map(p => (
                                <option key={p.id} value={p.id}>{p.name} — {p.description}</option>
                              ))}
                            </NativeSelect>
                          )}
                          <textarea value={newColPrompt} onChange={e => setNewColPrompt(e.target.value)}
                            placeholder="Summarize what {company} does based on {website}"
                            rows={3} className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs resize-none" />
                        </div>
                      )}

                      {newColType === "research" && (
                        <div className="space-y-1">
                          {aiPresets.filter(p => p.column_type === "research").length > 0 && (
                            <NativeSelect value="" onChange={e => {
                                const p = aiPresets.find(x => x.id === e.target.value)
                                if (p) { setNewColPrompt(p.prompt); if (!newColName.trim()) setNewColName(p.name) }
                              }} className="w-full">
                              <option value="">Start from a preset…</option>
                              {aiPresets.filter(p => p.column_type === "research").map(p => (
                                <option key={p.id} value={p.id}>{p.name} — {p.description}</option>
                              ))}
                            </NativeSelect>
                          )}
                          <textarea value={newColPrompt} onChange={e => setNewColPrompt(e.target.value)}
                            placeholder="Does {company} use Kubernetes? Cite a source."
                            rows={2} className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs resize-none" />
                          <label className="flex items-center justify-between text-xs text-muted-foreground px-0.5">
                            <span>Max web steps (search/fetch)</span>
                            <input type="number" min={1} max={6} value={newColMaxSteps}
                              onChange={e => setNewColMaxSteps(Math.max(1, Math.min(6, Number(e.target.value) || 4)))}
                              className="w-14 px-1.5 py-0.5 rounded border bg-background text-xs text-right" />
                          </label>
                          <p className="px-0.5 text-xs text-muted-foreground">Agent searches the web + reads pages to answer per row. Higher steps = deeper but slower/costlier.</p>
                        </div>
                      )}

                      {newColType === "formula" && (
                        <div className="space-y-1">
                          <input value={newColFormula} onChange={e => setNewColFormula(e.target.value)}
                            placeholder={'{Email}.split("@")[1]'}
                            className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                          <p className="px-0.5 text-xs text-muted-foreground">Compute from other columns. Supports split/upper/lower/replace/default()/concat + math. Safe — no code execution.</p>
                        </div>
                      )}

                      {newColType === "http" && (
                        <div className="space-y-1">
                          <div className="flex gap-1">
                            <NativeSelect value={newColHttpMethod} onChange={e => setNewColHttpMethod(e.target.value as any)}
                            >
                              <option value="GET">GET</option>
                              <option value="POST">POST</option>
                            </NativeSelect>
                            <input value={newColHttpUrl} onChange={e => setNewColHttpUrl(e.target.value)}
                              placeholder="https://api.example.com/find?domain={website}"
                              className="flex-1 px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                          </div>
                          {newColHttpMethod === "POST" && (
                            <textarea value={newColHttpBody} onChange={e => setNewColHttpBody(e.target.value)}
                              placeholder='JSON body, e.g. {"company": "{company}"}'
                              rows={2} className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono resize-none" />
                          )}
                          <input value={newColHttpExtract} onChange={e => setNewColHttpExtract(e.target.value)}
                            placeholder="Extract: $.data.email (JSONPath; blank = raw text)"
                            className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                          <p className="px-0.5 text-xs text-muted-foreground">Calls an API per row. {'{column}'} placeholders resolve to row values. URLs are SSRF-guarded.</p>
                        </div>
                      )}

                      {newColType === "enrichment" && (
                        <NativeSelect value={newColProvider} onChange={e => setNewColProvider(e.target.value)}
                          className="w-full">
                          <option value="">Select provider...</option>
                          {availableProviders.map(p => (
                            <option key={p.name} value={p.name}>{p.name} · {p.maturity} ({p.capabilities.join(", ")})</option>
                          ))}
                        </NativeSelect>
                      )}

                      {newColType === "waterfall" && (
                        <div className="space-y-1">
                          {newColWaterfall.map((pName, i) => (
                            <div key={pName} className="flex items-center gap-1 px-2 py-0.5 rounded bg-muted/50 text-xs">
                              <span className="text-muted-foreground w-3">{i+1}.</span>
                              <span className="flex-1 truncate">{pName}</span>
                              <button onClick={() => setNewColWaterfall(prev => prev.filter((_, j) => j !== i))} className="p-0.5 hover:text-destructive"><X className="size-2.5" /></button>
                            </div>
                          ))}
                          <NativeSelect value="" onChange={e => { if (e.target.value && !newColWaterfall.includes(e.target.value)) setNewColWaterfall(prev => [...prev, e.target.value]) }}
                            className="w-full">
                            <option value="">+ Add provider...</option>
                            {availableProviders.filter(p => !newColWaterfall.includes(p.name)).map(p => (
                              <option key={p.name} value={p.name}>{p.name}</option>
                            ))}
                          </NativeSelect>
                        </div>
                      )}

                      {(newColType === "enrichment" || newColType === "waterfall") && (
                        <NativeSelect value={newColTargetField} onChange={e => setNewColTargetField(e.target.value)}
                          className="w-full">
                          <option value="">Target field (writes to Lead)...</option>
                          {["email","phone","website","contact_person","contact_title","linkedin_url","twitter_url","facebook_url","description","company_size","decision_makers","hiring_signals"].map(f => (
                            <option key={f} value={f}>{f.replace(/_/g, " ")}</option>
                          ))}
                        </NativeSelect>
                      )}

                      {newColType === "output" && (
                        <div className="space-y-1">
                          <NativeSelect value={newColDest} onChange={e => setNewColDest(e.target.value as any)}
                            className="w-full">
                            <option value="webhook">Webhook (HTTP POST)</option>
                            <option value="crm">CRM (HubSpot / Salesforce)</option>
                            <option value="sequencer">Email sequencer</option>
                            <option value="airtable">Airtable</option>
                            <option value="sheets">Google Sheets</option>
                          </NativeSelect>
                          {newColDest === "webhook" && (
                            <>
                              <input value={newColWebhookUrl} onChange={e => setNewColWebhookUrl(e.target.value)}
                                placeholder="https://hooks.example.com/{company}"
                                className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                              <textarea value={newColWebhookBody} onChange={e => setNewColWebhookBody(e.target.value)}
                                placeholder={'Optional JSON body, e.g. {"co": "{company}", "email": "{email}"}'}
                                rows={2} className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono resize-none" />
                            </>
                          )}
                          {newColDest === "crm" && (
                            <>
                              <NativeSelect value={newColCrmType} onChange={e => setNewColCrmType(e.target.value as any)}
                                className="w-full">
                                <option value="hubspot">HubSpot</option>
                                <option value="salesforce">Salesforce</option>
                              </NativeSelect>
                              <p className="px-1 text-xs text-muted-foreground">
                                Pushes the row as a {newColCrmType === "hubspot" ? "HubSpot contact" : "Salesforce lead"} (set the token in Settings).
                              </p>
                            </>
                          )}
                          {newColDest === "sequencer" && (
                            <input value={newColSequenceId} onChange={e => setNewColSequenceId(e.target.value)}
                              placeholder="Sequence ID to enroll the lead into"
                              className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                          )}
                          {newColDest === "airtable" && (
                            <>
                              <input value={newColAirtableBase} onChange={e => setNewColAirtableBase(e.target.value)}
                                placeholder="Base ID (appXXXXXXXX)"
                                className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                              <input value={newColAirtableTable} onChange={e => setNewColAirtableTable(e.target.value)}
                                placeholder="Table name or ID"
                                className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                              <p className="px-1 text-xs text-muted-foreground">Appends Company/Email/Phone/Website/City (set AIRTABLE_TOKEN in Settings).</p>
                            </>
                          )}
                          {newColDest === "sheets" && (
                            <>
                              <input value={newColSheetId} onChange={e => setNewColSheetId(e.target.value)}
                                placeholder="Spreadsheet ID"
                                className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                              <input value={newColSheetRange} onChange={e => setNewColSheetRange(e.target.value)}
                                placeholder="Sheet/tab name (e.g. Sheet1)"
                                className="w-full px-2.5 py-1.5 rounded-md border bg-background text-xs font-mono" />
                              <p className="px-1 text-xs text-muted-foreground">Appends a row (set GOOGLE_SHEETS_TOKEN in Settings).</p>
                            </>
                          )}
                        </div>
                      )}

                      {newColType !== "lead_field" && (
                        <input value={newColCondition} onChange={e => setNewColCondition(e.target.value)}
                          placeholder='Run if: {email} == "" AND {website} != ""'
                          className="w-full px-2.5 py-1 rounded-md border bg-background text-xs font-mono" />
                      )}

                      <div className="flex gap-2 justify-end pt-0.5">
                        <Button variant="ghost" size="sm" onClick={() => { setShowColPicker(false); setNewColName(""); setNewColPrompt(""); setNewColCondition(""); setNewColLeadField(""); setNlInstruction(""); setNlExplanation("") }}>Cancel</Button>
                        <Button
                          size="sm"
                          onClick={async () => {
                            if (!newColName.trim()) return
                            const colId = newColName.toLowerCase().replace(/\s+/g, "_")
                            const newCol: any = { id: colId, name: newColName.trim(), type: newColType, width: newColType === "ai_formula" ? 300 : 200 }
                            if (newColType === "lead_field" && newColLeadField) newCol.lead_field = newColLeadField
                            if (newColType === "enrichment" && newColProvider) newCol.provider = newColProvider
                            if (newColType === "waterfall" && newColWaterfall.length > 0) newCol.waterfall = newColWaterfall
                            if ((newColType === "enrichment" || newColType === "waterfall") && newColTargetField) newCol.target_field = newColTargetField
                            if (newColType === "ai_formula" && newColPrompt.trim()) newCol.prompt = newColPrompt.trim()
                            if (newColType === "research") {
                              newCol.prompt = newColPrompt.trim()
                              newCol.max_steps = newColMaxSteps
                              newCol.width = 320
                            }
                            if (newColType === "formula" && newColFormula.trim()) newCol.formula = newColFormula.trim()
                            if (newColType === "http" && newColHttpUrl.trim()) {
                              newCol.http_url = newColHttpUrl.trim()
                              newCol.http_method = newColHttpMethod
                              if (newColHttpExtract.trim()) newCol.http_extract = newColHttpExtract.trim()
                              if (newColHttpMethod === "POST" && newColHttpBody.trim()) {
                                try { newCol.http_body = JSON.parse(newColHttpBody) } catch { newCol.http_body = newColHttpBody }
                              }
                            }
                            if (newColType === "output") {
                              newCol.destination = newColDest
                              if (newColDest === "webhook") {
                                const cfg: any = { url: newColWebhookUrl.trim() }
                                if (newColWebhookBody.trim()) {
                                  try { cfg.body = JSON.parse(newColWebhookBody) } catch { cfg.body = newColWebhookBody }
                                }
                                newCol.destination_config = cfg
                              } else if (newColDest === "crm") {
                                newCol.destination_config = { type: newColCrmType }
                              } else if (newColDest === "sequencer") {
                                newCol.destination_config = { sequence_id: newColSequenceId.trim() }
                              } else if (newColDest === "airtable") {
                                newCol.destination_config = { base_id: newColAirtableBase.trim(), table: newColAirtableTable.trim() }
                              } else if (newColDest === "sheets") {
                                newCol.destination_config = { spreadsheet_id: newColSheetId.trim(), range: newColSheetRange.trim() || "Sheet1" }
                              }
                            }
                            if (newColCondition.trim()) newCol.condition = newColCondition.trim()
                            if (!await persistNewColumn(newCol)) return
                            setShowColPicker(false); setNewColName(""); setNewColPrompt(""); setNewColCondition("")
                            setNewColFormula(""); setNewColHttpUrl(""); setNewColHttpExtract(""); setNewColHttpBody("")
                            setNewColLeadField(""); setNewColType("lead_field"); setNewColProvider(""); setNewColWaterfall([]); setNewColTargetField("")
                            setNewColDest("webhook"); setNewColWebhookUrl(""); setNewColWebhookBody(""); setNewColSequenceId(""); setNewColMaxSteps(4)
                            setNewColCrmType("hubspot"); setNewColAirtableBase(""); setNewColAirtableTable(""); setNewColSheetId(""); setNewColSheetRange("Sheet1")
                            setNlInstruction(""); setNlExplanation("")
                          }}
                          disabled={!newColName.trim() || addColumnMut.isPending}
                        >Add Column</Button>
                      </div>
                      </fieldset>
                    </Dialog.Popup>
                    </Dialog.Root>
                  )}
                </th>}
              </tr>
            ))}
          </thead>

          <tbody>
            {/* Virtual padding top */}
            {getVirtualItems().length > 0 && getVirtualItems()[0].start > 0 && (
              <tr aria-hidden="true"><td colSpan={gridColumnCount} style={{ height: getVirtualItems()[0].start }} /></tr>
            )}

            {getVirtualItems().map(virtualRow => {
              const row = table.getRowModel().rows[virtualRow.index]
              if (!row) return null
              return (
                <tr
                  key={row.id}
                  aria-rowindex={virtualRow.index + 2}
                  className="group"
                >
                  {columnWindow.map(segment => {
                    if (segment.kind === "spacer") return <td key={`spacer-${segment.start}`} aria-hidden="true" role="presentation" colSpan={segment.end - segment.start} style={{ width: segment.width }} className="border-b p-0" />
                    const cellIndex = segment.index
                    const cell = row.getVisibleCells()[cellIndex]
                    const colConfig = columns.find(c => c.id === cell.column.id)
                    const w = cell.column.id === "_select" ? 36 : cell.column.id === "_index" ? 50 : cell.column.id === "_identity" ? identityColumnWidth : getColWidth(cell.column.id, colConfig?.width || 180)
                    return (
                    <WorkbookGridCell
                      key={cell.id}
                      field={publicDemo ? undefined : editField(row.original, colConfig)}
                      lastCell={cellIndex === visibleGridColumns.length - 1 && virtualRow.index === table.getRowModel().rows.length - 1}
                      onStep={(key, reverse) => stepAfterEdit(virtualRow.index, cellIndex, key, reverse)}
                      data-col-id={cell.column.id}
                      data-grid-row={virtualRow.index}
                      data-grid-column={cellIndex}
                      aria-colindex={cellIndex + 1}
                      tabIndex={cell.column.id!=="_select" && activeCell.row === virtualRow.index && activeCell.column === cellIndex ? 0 : -1}
                      onPointerDown={event => {
                        if (event.shiftKey) setSelectionAnchor(current => current ?? activeCell)
                        else setSelectionAnchor(null)
                      }}
                      onFocus={event => {
                        const input=event.target instanceof HTMLInputElement && event.target.type==="checkbox"?event.target:null
                        tableContainerRef.current?.querySelectorAll<HTMLInputElement>('tbody input[type="checkbox"][tabindex="0"]').forEach(other=>{if(other!==input)other.tabIndex=-1})
                        if(input)input.tabIndex=0
                        setActiveCell(current=>current.row===virtualRow.index&&current.column===cellIndex?current:{row:virtualRow.index,column:cellIndex})
                      }}
                      onKeyDown={event => handleGridKeyDown(event, virtualRow.index, cellIndex)}
                      onPaste={publicDemo ? undefined : event => handleGridPaste(event, virtualRow.index, cellIndex)}
                      className={`border-b border-r last:border-r-0 h-9 p-0 overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-inset ${
                        selectionAnchor && virtualRow.index >= Math.min(selectionAnchor.row, activeCell.row)
                          && virtualRow.index <= Math.max(selectionAnchor.row, activeCell.row)
                          && cellIndex >= Math.min(selectionAnchor.column, activeCell.column)
                          && cellIndex <= Math.max(selectionAnchor.column, activeCell.column)
                          ? "bg-primary/10" : activeCell.row === virtualRow.index && activeCell.column === cellIndex ? "bg-primary/[0.04]" : ""
                      }`}
                      style={{ width: w, maxWidth: w }}
                    >
                      {cell.column.id === "_identity"
                        ? <RecordPreviewButton row={row.original} condensed={previewOnly} onPreview={() => previewRow(virtualRow.index, cellIndex)} />
                        : flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </WorkbookGridCell>
                    )
                  })}
                  {!publicDemo && <td aria-colindex={visibleGridColumns.length+1} className="border-b p-0" style={{width:Math.max(40,horizontalViewport.width-gridColumnWidths.reduce((sum,width)=>sum+width,0))}} />}
                </tr>
              )
            })}

            {/* Virtual padding bottom */}
            {getVirtualItems().length > 0 && (
              <tr aria-hidden="true">
                <td colSpan={gridColumnCount} style={{
                  height: getTotalSize() - (getVirtualItems()[getVirtualItems().length - 1]?.end ?? 0),
                }} />
              </tr>
            )}
          </tbody>
        </table>

        {/* Empty State */}
        {rows.length === 0 && (
          <div className="sticky left-0 flex flex-col items-center justify-center gap-3 py-16 text-center">
            <FileSpreadsheet aria-hidden="true" className="size-8 text-muted-foreground" />
            {globalFilter || activeViewId ? <>
              <p role="status" className="text-sm">{globalFilter ? "No matching rows" : "No rows in this view"}</p>
              <Button variant="outline" onClick={() => {
                if (globalFilter) { setGlobalFilter(""); resetScope() }
                else handleSelectView(null)
              }}>{globalFilter ? "Clear search" : "Show all rows"}</Button>
            </> : <>
              <p role="status" className="text-sm">{filterDesc ? "No rows match this filter" : "This workbook is empty"}</p>
              {!publicDemo && <Button onClick={() => fileInputRef.current?.click()}><Upload /> Import CSV</Button>}
            </>}
          </div>
        )}
      </div>
        </SortableContext>
      </DndContext>
    </>
  )
}
