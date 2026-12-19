import { tableFeatures, createSortedRowModel, sortFns, columnVisibilityFeature, rowSelectionFeature, rowSortingFeature } from "@tanstack/react-table"
import type { AiColumnPreset, WorkbookView } from "@/lib/workbook-api"

export const publicDemo = import.meta.env.VITE_PUBLIC_DEMO === "true"

// TanStack Table v9 only exposes APIs for explicitly registered features.
// The full built-in sort registry keeps v8's `"auto"` sortFn resolution.
export const workbookTableFeatures = tableFeatures({
  columnVisibilityFeature,
  rowSelectionFeature,
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns,
})
export type WorkbookTableFeatures = typeof workbookTableFeatures

export type WorkbookEditorProps = {
  id: string
  availableProviders?: { name: string; maturity: string; capabilities: string[] }[]
  views?: WorkbookView[]
  aiPresets?: AiColumnPreset[]
}
