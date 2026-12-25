import { test } from "node:test"
import assert from "node:assert/strict"

import { decide, eventsFor, paragraphJoiner, parseComplete, parseTurn, promptFrom, supportsEffort } from "./runner.mjs"

const ok = { messages: [{ role: "user", content: "hi" }], model: "claude-sonnet-5-5", effort: "medium", mcp: { url: "http://mcp:3100/sse", token: "ycp_x" } }

test("gated OpenGTM tools are refused, read tools and web research allowed, everything else denied", () => {
  for (const t of ["mcp__opengtm__send_email", "mcp__opengtm__enroll_leads", "mcp__opengtm__create_automation", "mcp__opengtm__delete_workbook"]) {
    assert.equal(decide(t).behavior, "deny", t)
  }
  for (const t of ["mcp__opengtm__search_companies", "mcp__opengtm__set_cells", "WebSearch", "WebFetch"]) assert.equal(decide(t).behavior, "allow", t)
  for (const t of ["Bash", "Write", "Edit", "Read", "mcp__other__thing"]) assert.equal(decide(t).behavior, "deny", t)
  // A question ends the turn: GTM OS shows it as a form.
  assert.match(decide("AskUserQuestion").message, /shown to the user as a form/)
})

test("turn validation", () => {
  assert.equal(parseTurn(ok)[1], null)
  assert.match(parseTurn({ ...ok, model: "gpt-x" })[1], /model/)
  assert.match(parseTurn({ ...ok, effort: "huge" })[1], /effort/)
  assert.match(parseTurn({ ...ok, messages: [] })[1], /messages/)
  assert.match(parseTurn({ ...ok, messages: [{ role: "assistant", content: "x" }] })[1], /last message/)
  assert.match(parseTurn({ ...ok, mcp: { url: "x" } })[1], /mcp/)
  assert.equal(parseTurn({ ...ok, model: "claude-haiku-4-5", effort: "high" })[0].effort, undefined)
  assert.equal(supportsEffort("claude-opus-5-5"), true)
})

test("prompt carries earlier turns as context", () => {
  assert.equal(promptFrom([{ role: "user", content: "q" }]), "q")
  const p = promptFrom([{ role: "user", content: "a" }, { role: "assistant", content: "b" }, { role: "user", content: "c" }])
  assert.match(p, /User: a/)
  assert.match(p, /Assistant: b/)
  assert.match(p, /Now the user says:\n\nc$/)
})

test("SDK messages become stream events", () => {
  assert.deepEqual(eventsFor({ type: "assistant", message: { content: [{ type: "text", text: "Hello" }, { type: "tool_use", name: "mcp__opengtm__find_leads", input: { q: 1 } }] } }),
    [{ type: "text", text: "Hello" }, { type: "tool", name: "mcp__opengtm__find_leads", input: { q: 1 } }])
  const [r] = eventsFor({ type: "result", is_error: false, num_turns: 2, total_cost_usd: 0.0123, usage: { input_tokens: 10, output_tokens: 5, cache_read_input_tokens: 3 } })
  assert.equal(r.cost_usd, 0.0123)
  assert.deepEqual(r.usage, { input_tokens: 10, output_tokens: 5, cache_read_input_tokens: 3, cache_creation_input_tokens: 0 })
  assert.equal(eventsFor({ type: "system" }).length, 0)
  assert.deepEqual(eventsFor({ type: "assistant", message: { content: [{ type: "thinking", thinking: "Hmm" }, { type: "thinking", thinking: "" }] } }),
    [{ type: "reasoning", text: "Hmm" }])
})

test("text split by a tool call becomes separate paragraphs", () => {
  const join = paragraphJoiner()
  assert.deepEqual(join([{ type: "text", text: "SMBs." }, { type: "tool", name: "x", input: {} }]), [{ type: "text", text: "SMBs." }, { type: "tool", name: "x", input: {} }])
  assert.deepEqual(join([{ type: "text", text: "Pick" }]), [{ type: "text", text: "\n\nPick" }])
})

test("login helpers", async () => {
  const { authorizeURL, stripAnsi, cliMessage, checkCode, authMethod, accountFrom } = await import("./runner.mjs")
  const out = "\x1b[1mIf the browser didn't open, visit:\x1b[0m\nhttps://claude.ai/oauth/authorize?code=true&x=1\nPaste code here if prompted >"
  assert.equal(authorizeURL(out), "https://claude.ai/oauth/authorize?code=true&x=1")
  assert.equal(authorizeURL("visit https://evil.example/claude.ai/ now"), null)
  assert.equal(authorizeURL("https://claude.ai.evil.com/x"), null)
  assert.equal(authorizeURL("https://console.anthropic.com/oauth/x"), "https://console.anthropic.com/oauth/x")
  assert.equal(stripAnsi("\x1b[31mred\x1b[0m"), "red")
  assert.equal(cliMessage("  \x1b[31mCouldn't log in: That code wasn't accepted\x1b[0m\n"), "Couldn't log in: That code wasn't accepted")
  assert.equal(cliMessage("x".repeat(400)).length, 300)
  assert.equal(checkCode("abc#def"), "")
  for (const bad of ["", "  ", "a\nb", 5, null, "x".repeat(2001), "bad", "a#", "#b", "a b#c"]) assert.notEqual(checkCode(bad), "", String(bad))
  assert.equal(authMethod({ ANTHROPIC_API_KEY: "k", CLAUDE_CODE_OAUTH_TOKEN: "t" }, true), "api_key")
  assert.equal(authMethod({ CLAUDE_CODE_OAUTH_TOKEN: "t" }, true), "oauth_token")
  assert.equal(authMethod({}, true), "login")
  assert.equal(authMethod({}, false), null)
  assert.equal(accountFrom('{"loggedIn":true,"email":"a@b.co"}'), "a@b.co")
  assert.equal(accountFrom('{"loggedIn":false}'), undefined)
  assert.equal(accountFrom("nope"), undefined)
})

test("complete validation", () => {
  assert.deepEqual(parseComplete({ prompt: "Sort these", system: "You sort.", model: "claude-haiku-4-5" }),
    [{ prompt: "Sort these", system: "You sort.", model: "claude-haiku-4-5" }, null])
  assert.equal(parseComplete({ prompt: "Sort", model: "claude-haiku-4-5" })[0].system, "")
  assert.match(parseComplete({ prompt: " ", model: "claude-haiku-4-5" })[1], /prompt/)
  assert.match(parseComplete({ prompt: "x", model: "gpt-5" })[1], /model/)
  assert.match(parseComplete({ prompt: "x", system: 3, model: "claude-haiku-4-5" })[1], /system/)
})
