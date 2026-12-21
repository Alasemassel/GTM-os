// Claude Code runner for GTM OS (roadmap A9). One HTTP endpoint, POST /turn, runs one chat turn with the
// Claude Agent SDK and streams NDJSON events: {type:"text"}, {type:"tool"}, then {type:"result"} with usage
// and cost. Only the GTM OS API calls it (shared X-Runner-Token). It needs a Claude credential: ANTHROPIC_API_KEY,
// CLAUDE_CODE_OAUTH_TOKEN, or a Claude Code login (`claude auth login`) mounted at CLAUDE_CONFIG_DIR.

import { existsSync } from "node:fs"
import http from "node:http"
import { join } from "node:path"
import { query } from "@anthropic-ai/claude-agent-sdk"
import { BUILTIN_TOOLS, decide, eventsFor, paragraphJoiner, parseTurn, promptFrom, supportsEffort, systemPrompt } from "./runner.mjs"

const PORT = Number(process.env.PORT || 8080)
const TOKEN = process.env.RUNNER_TOKEN || ""
const MAX_CONCURRENT = Number(process.env.RUNNER_MAX_CONCURRENT || 2)
const TURN_TIMEOUT_MS = Number(process.env.RUNNER_TURN_TIMEOUT_SECONDS || 180) * 1000
const MAX_TURN_USD = Number(process.env.RUNNER_MAX_TURN_USD || 1)
const MAX_BODY = 2 << 20
let running = 0

/** A credential the bundled Claude Code CLI can use. The login file is re-checked: signing in needs no restart. */
const configured = () => !!(process.env.ANTHROPIC_API_KEY || process.env.CLAUDE_CODE_OAUTH_TOKEN ||
  (process.env.CLAUDE_CONFIG_DIR && existsSync(join(process.env.CLAUDE_CONFIG_DIR, ".credentials.json"))))

function send(res, status, body) {
  res.writeHead(status, { "content-type": "application/json" })
  res.end(JSON.stringify(body))
}

async function readJSON(req) {
  let size = 0
  const chunks = []
  for await (const c of req) {
    size += c.length
    if (size > MAX_BODY) throw new Error("body too large")
    chunks.push(c)
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8") || "null")
}

async function turn(req, res) {
  if (!TOKEN || req.headers["x-runner-token"] !== TOKEN) return send(res, 401, { error: "unauthorized" })
  if (!configured()) return send(res, 503, { error: "Claude Code is not configured: run `claude auth login` on the host, or set ANTHROPIC_API_KEY." })
  if (running >= MAX_CONCURRENT) return send(res, 429, { error: "Claude Code is busy; try again in a moment." })
  let body
  try { body = await readJSON(req) } catch { return send(res, 400, { error: "invalid JSON" }) }
  const [t, err] = parseTurn(body)
  if (err) return send(res, 422, { error: err })

  running++
  const abort = new AbortController()
  const timer = setTimeout(() => abort.abort(), TURN_TIMEOUT_MS)
  req.on("close", () => { if (!res.writableEnded) abort.abort() })
  res.writeHead(200, { "content-type": "application/x-ndjson", "cache-control": "no-store" })
  const write = ev => res.write(JSON.stringify(ev) + "\n")
  try {
    const q = query({
      prompt: promptFrom(t.messages),
      options: {
        model: t.model,
        effort: t.effort,
        // Summarized thinking text for the chat's Reasoning block (the default display omits it).
        thinking: supportsEffort(t.model) ? { type: "adaptive", display: "summarized" } : undefined,
        systemPrompt: systemPrompt(t.system),
        tools: BUILTIN_TOOLS,
        mcpServers: { opengtm: { type: "http", url: t.mcp.url, headers: { Authorization: `Bearer ${t.mcp.token}` } } },
        strictMcpConfig: true,
        settingSources: [],
        persistSession: false,
        canUseTool: async name => decide(name),
        maxTurns: 12,
        maxBudgetUsd: MAX_TURN_USD,
        abortController: abort,
        cwd: "/tmp",
        env: { ...process.env, CLAUDE_CODE_ENABLE_ASK_USER_QUESTION_TOOL: "1" },
      },
    })
    let sawResult = false
    const paragraphs = paragraphJoiner()
    for await (const msg of q) {
      for (const ev of paragraphs(eventsFor(msg))) {
        if (ev.type === "result") sawResult = true
        write(ev)
      }
    }
    if (!sawResult) write({ type: "result", is_error: true, error: "no result", cost_usd: 0, usage: {} })
  } catch (e) {
    write({ type: "result", is_error: true, error: abort.signal.aborted ? "turn timed out or was cancelled" : String(e?.message || e).slice(0, 300), cost_usd: 0, usage: {} })
  } finally {
    clearTimeout(timer)
    running--
    res.end()
  }
}

http.createServer((req, res) => {
  if (req.method === "GET" && req.url === "/health") return send(res, 200, { ok: true, configured: configured(), running })
  if (req.method === "POST" && req.url === "/turn") return void turn(req, res)
  send(res, 404, { error: "not found" })
}).listen(PORT, () => console.log(`claude-runner listening on ${PORT}`))
