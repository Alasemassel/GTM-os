import { Plus, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { type UIAction } from "./rule-actions"
import { CRM_TYPES, WEBHOOK_METHODS } from "./shared"

// ── Per-action config sub-form ──────────────────────────────────────────────

export function ActionConfigForm({
  action,
  scopedColumns,
  onChange,
}: {
  action: UIAction
  scopedColumns: { id: string; name: string }[]
  onChange: (next: UIAction) => void
}) {
  if (action.readOnly) {
    return (
      <p className="text-xs text-muted-foreground">
        Enable legacy outreach to edit this action.
      </p>
    )
  }

  if (action.type === "re_enrich") {
    return (
      <div className="flex flex-col gap-1.5">
        <span className="text-xs text-muted-foreground">
          Columns to enrich
        </span>
        {scopedColumns.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            Select workbooks first.
          </p>
        ) : (
          <div className="flex flex-wrap gap-x-4 gap-y-1.5">
            {scopedColumns.map((col) => {
              const checked = action.columnIds.includes(col.id)
              return (
                <label
                  key={col.id}
                  className="flex items-center gap-1.5 text-xs"
                >
                  <Checkbox
                    checked={checked}
                    onCheckedChange={(c) =>
                      onChange({
                        ...action,
                        columnIds: c
                          ? [...action.columnIds, col.id]
                          : action.columnIds.filter((x) => x !== col.id),
                      })
                    }
                  />
                  {col.name}
                </label>
              )
            })}
          </div>
        )}
      </div>
    )
  }

  if (action.type === "push_crm") {
    return (
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground">CRM</span>
          <Select
            value={action.crmType}
            onValueChange={(v) =>
              onChange({ ...action, crmType: v ?? "hubspot" })
            }
          >
            <SelectTrigger className="h-7 w-[150px] text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {CRM_TYPES.map((c) => (
                <SelectItem key={c} value={c}>
                  {c}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <span className="text-xs text-muted-foreground">
          CRM field ← column or token
        </span>
        <div className="flex flex-col gap-1.5">
          {action.crmFields.map((row, ri) => (
            <div key={ri} className="flex items-center gap-1.5">
              <Input
                  aria-label={`CRM field ${ri + 1}`}
                value={row.k}
                onChange={(e) =>
                  onChange({
                    ...action,
                    crmFields: action.crmFields.map((r, j) =>
                      j === ri ? { ...r, k: e.target.value } : r,
                    ),
                  })
                }
                placeholder="crm_field"
                className="h-7 flex-1 text-xs"
              />
              <span className="text-muted-foreground">←</span>
              <Input
                  aria-label={`Source field ${ri + 1}`}
                value={row.v}
                onChange={(e) =>
                  onChange({
                    ...action,
                    crmFields: action.crmFields.map((r, j) =>
                      j === ri ? { ...r, v: e.target.value } : r,
                    ),
                  })
                }
                placeholder="{email}"
                className="h-7 flex-1 text-xs"
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7 text-destructive"
                aria-label="Remove field mapping"
                onClick={() =>
                  onChange({
                    ...action,
                    crmFields: action.crmFields.filter((_, j) => j !== ri),
                  })
                }
              >
                <Trash2 className="size-3.5" />
              </Button>
            </div>
          ))}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 w-fit gap-1 text-xs"
            onClick={() =>
              onChange({
                ...action,
                crmFields: [...action.crmFields, { k: "", v: "" }],
              })
            }
          >
            <Plus className="size-3" /> Add mapping
          </Button>
        </div>
      </div>
    )
  }

  // webhook
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Select
          value={action.webhookMethod}
          onValueChange={(v) =>
            onChange({ ...action, webhookMethod: v ?? "POST" })
          }
        >
          <SelectTrigger aria-label="Webhook method" className="h-7 w-[90px] text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {WEBHOOK_METHODS.map((m) => (
              <SelectItem key={m} value={m}>
                {m}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Input
          aria-label="Webhook URL"
          value={action.webhookUrl}
          onChange={(e) => onChange({ ...action, webhookUrl: e.target.value })}
          placeholder="https://example.com/hook"
          className="h-7 min-w-0 flex-[1_1_200px] text-xs"
        />
      </div>
      <Textarea
        aria-label="Webhook body"
        value={action.webhookBody}
        onChange={(e) => onChange({ ...action, webhookBody: e.target.value })}
        placeholder="JSON body (optional)"
        className="min-h-16 font-mono text-xs"
      />
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs text-muted-foreground">
          Header secret ref
        </span>
        <Input
          aria-label="Header secret reference"
          value={action.webhookSecretRef}
          onChange={(e) =>
            onChange({ ...action, webhookSecretRef: e.target.value })
          }
          placeholder="my_webhook_secret"
          className="h-7 max-w-[220px] text-xs"
        />
      </div>
      <p className="text-xs text-muted-foreground">
        Reference only. Never paste a secret.
      </p>
    </div>
  )
}
