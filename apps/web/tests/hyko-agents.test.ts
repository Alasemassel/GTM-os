import { expect, test } from "bun:test"

import { WORKBOOK } from "../src/pages/hyko-agents"

// The names must match the workbooks the API's importer (internal/api/hykoimport.go) creates, or the links vanish.
test("each agent links the workbook the importer keeps its finds in", () => {
  expect(WORKBOOK).toEqual({
    radar: "Competitor issues", linkedin: "LinkedIn leads", starter: "Starter Pack prospects", content: "Content ideas", conferences: "Events",
  })
})
