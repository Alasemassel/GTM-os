
import type { WorkbookEditorState } from "./use-editor-state"
import type { WorkbookEditorGrid } from "./use-editor-grid"

export type WorkbookEditorView = WorkbookEditorState & WorkbookEditorGrid & {
  workbook: NonNullable<WorkbookEditorState["workbook"]>
  isRunning: boolean
  emailReviewBusy: boolean
  connectorRun: NonNullable<WorkbookEditorState["connectorRunsData"]>["runs"][number] | undefined
  connectorActive: boolean
  filterDesc: string
}
