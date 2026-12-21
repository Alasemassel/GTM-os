import { expect, test } from "bun:test"
import { renderToString } from "react-dom/server"
import { MemoryRouter } from "react-router-dom"
import { Renderer } from "@openuidev/react-lang"
import { yupchLibrary } from "../src/lib/openui-library"

// The library passes { props, renderNode }: components that read flat props render nothing.
test("OpenUI components render their props and Root renders its children", () => {
  const dsl = `root = Root([table])\n\ntable = LeadTable([{ company: "Al Rajhi Bank", city: "Riyadh, Saudi Arabia" }])`
  const html = renderToString(<MemoryRouter><Renderer response={dsl} library={yupchLibrary} isStreaming={false} /></MemoryRouter>)
  expect(html).toContain("<table")
  expect(html).toContain("Al Rajhi Bank")
})

test("SimpleBarChart and SimplePieChart render inside a shadcn ChartContainer", () => {
  for (const dsl of [
    `root = Root([c])\n\nc = SimpleBarChart("Leads by City", ["Riyadh", "Dubai"], [161, 44])`,
    `root = Root([c])\n\nc = SimplePieChart("Lead Tiers", ["Hot", "Warm", "Cold"], [21, 105, 152])`,
  ]) {
    const html = renderToString(<MemoryRouter><Renderer response={dsl} library={yupchLibrary} isStreaming={false} /></MemoryRouter>)
    expect(html).toContain('data-slot="chart"')
    expect(html).toContain("--color-")
  }
})
