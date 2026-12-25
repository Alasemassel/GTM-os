import { expect, test } from "bun:test"

import { tabForPath } from "../src/components/app-shell/navigation"

test("pages open the sidebar tab that holds them", () => {
  expect(tabForPath("/chat")).toBe("chat")
  expect(tabForPath("/hyko-agents")).toBe("agents")
  expect(tabForPath("/hyko-agents/seo")).toBe("agents")
  expect(tabForPath("/agents/job-1")).toBe("agents")
  expect(tabForPath("/automations")).toBe("agents")
  expect(tabForPath("/workbooks/wb-1")).toBe("apps")
  expect(tabForPath("/signals")).toBe("apps")
})
