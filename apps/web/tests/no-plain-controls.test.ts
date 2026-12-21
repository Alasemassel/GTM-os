import { expect, test } from "bun:test"
import { readdirSync, readFileSync, writeFileSync } from "node:fs"
import { join, relative } from "node:path"

// ESLint cannot parse TypeScript here (typescript-eslint does not support TS 7),
// so this blocks new raw <button>/<input> JSX outside src/components/ui (the shadcn
// primitives). Existing uses are counted in a baseline that may only go down.
// Regenerate after removing some: UPDATE_PLAIN_CONTROLS=1 bun test tests/no-plain-controls.test.ts
const PLAIN = /<(?:button|input)(?=[\s>/])/g
const SRC = join(import.meta.dir, "../src")
const BASELINE = join(import.meta.dir, "no-plain-controls.baseline.json")

function files(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? files(join(dir, e.name)) : e.name.endsWith(".tsx") ? [join(dir, e.name)] : [])
}

// Vendored third-party code kept verbatim: the Radix shadcn primitives and the Vercel AI Elements
// (all of components/ai-elements except our own questionnaire). Fixing them would fork the originals.
export function isVendored(rel: string) {
  return rel.startsWith("components/ui-radix/") || (rel.startsWith("components/ai-elements/") && rel !== "components/ai-elements/questionnaire.tsx")
}

function stripComments(src: string) {
  return src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1")
}

function counts() {
  const out: Record<string, number> = {}
  for (const file of files(SRC)) {
    const rel = relative(SRC, file).split("\\").join("/")
    if (rel.startsWith("components/ui/") || isVendored(rel)) continue
    const n = stripComments(readFileSync(file, "utf8")).match(PLAIN)?.length ?? 0
    if (n) out[rel] = n
  }
  return out
}

test("detector flags raw controls and ignores the shadcn components", () => {
  expect("<button onClick={f}>".match(PLAIN)?.length).toBe(1)
  expect('<input\n  type="text" /><input/>'.match(PLAIN)?.length).toBe(2)
  expect("<Button><Input /><buttonGroup>".match(PLAIN)).toBeNull()
})

test("no new plain <button>/<input> outside components/ui (use <Button>/<Input>)", () => {
  const now = counts()
  if (process.env.UPDATE_PLAIN_CONTROLS) writeFileSync(BASELINE, JSON.stringify(now, null, 2) + "\n")
  const baseline: Record<string, number> = JSON.parse(readFileSync(BASELINE, "utf8"))
  const over = Object.entries(now).filter(([f, n]) => n > (baseline[f] ?? 0)).map(([f, n]) => `${f}: ${n} > baseline ${baseline[f] ?? 0}`)
  const lower = Object.entries(baseline).filter(([f, n]) => (now[f] ?? 0) < n)
  if (lower.length) console.info(`no-plain-controls: ${lower.length} file(s) below baseline; lower it with UPDATE_PLAIN_CONTROLS=1`)
  expect(over).toEqual([])
})
