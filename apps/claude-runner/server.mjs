// Claude Code runner for GTM OS (roadmap A9). One HTTP endpoint, POST /turn, runs one chat turn with the
// Claude Agent SDK and streams NDJSON events: {type:"text"}, {type:"tool"}, then {type:"result"} with usage
// and cost. Only the GTM OS API calls it (shared X-Runner-Token). It needs a Claude credential: ANTHROPIC_API_KEY,
// CLAUDE_CODE_OAUTH_TOKEN, or a Claude login saved in CLAUDE_CONFIG_DIR (made from GTM OS through /auth/*).

import { execFile, spawn } from "node:child_process"
import { existsSync, rmSync } from "node:fs"
import http from "node:http"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"
import { query } from "@anthropic-ai/claude-agent-sdk"
import { accountFrom, authMethod, authorizeURL, checkCode, cliMessage, BUILTIN_TOOLS, decide, eventsFor, paragraphJoiner, parseComplete, parseTurn, promptFrom, supportsEffort, systemPrompt } from "./runner.mjs"

const PORT = Number(process.env.PORT || 8080)
const TOKEN = process.env.RUNNER_TOKEN || ""
const MAX_CONCURRENT = Number(process.env.RUNNER_MAX_CONCURRENT || 2)
const TURN_TIMEOUT_MS = Number(process.env.RUNNER_TURN_TIMEOUT_SECONDS || 180) * 1000
const MAX_TURN_USD = Number(process.env.RUNNER_MAX_TURN_USD || 1)
const MAX_COMPLETE = Number(process.env.RUNNER_MAX_COMPLETE || 3)
const MAX_BODY = 2 << 20
let running = 0
let completing = 0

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
  if (!configured()) return send(res, 503, { error: "Claude Code is not connected: an admin connects Claude in Settings → AI mode, or set ANTHROPIC_API_KEY." })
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

/** One model call for the agents engine: no tools, one turn, the caller's own system prompt. Its own slots, so
 * agent runs never take the chat's. Answers JSON: {text, is_error, error, cost_usd, usage}. */
async function complete(req, res) {
  if (!TOKEN || req.headers["x-runner-token"] !== TOKEN) return send(res, 401, { error: "unauthorized" })
  if (!configured()) return send(res, 503, { error: "Claude Code is not connected: an admin connects Claude in Settings → AI mode." })
  if (completing >= MAX_COMPLETE) return send(res, 429, { error: "Claude Code is busy; try again in a moment." })
  let body
  try { body = await readJSON(req) } catch { return send(res, 400, { error: "invalid JSON" }) }
  const [c, err] = parseComplete(body)
  if (err) return send(res, 422, { error: err })
  completing++
  const abort = new AbortController()
  const timer = setTimeout(() => abort.abort(), TURN_TIMEOUT_MS)
  req.on("close", () => { if (!res.writableEnded) abort.abort() })
  let text = ""
  let result = { type: "result", is_error: true, error: "no result", cost_usd: 0, usage: {} }
  try {
    const q = query({
      prompt: c.prompt,
      options: {
        model: c.model, systemPrompt: c.system, tools: [], canUseTool: async () => ({ behavior: "deny", message: "No tools here." }),
        settingSources: [], persistSession: false, maxTurns: 1, maxBudgetUsd: MAX_TURN_USD, abortController: abort, cwd: "/tmp",
      },
    })
    for await (const msg of q) {
      for (const ev of eventsFor(msg)) {
        if (ev.type === "text") text += ev.text
        else if (ev.type === "result") result = ev
      }
    }
  } catch (e) {
    result = { ...result, error: abort.signal.aborted ? "call timed out or was cancelled" : String(e?.message || e).slice(0, 300) }
  } finally {
    clearTimeout(timer)
    completing--
  }
  send(res, 200, { text, is_error: result.is_error && !text, error: result.error, cost_usd: result.cost_usd, usage: result.usage })
}

// ── Claude login from GTM OS: the admin opens the authorize URL, then pastes the code Claude shows. ──

const LOGIN_DIR = process.env.CLAUDE_CONFIG_DIR || ""
const CRED_FILE = LOGIN_DIR && join(LOGIN_DIR, ".credentials.json")
const PKG_DIR = join(dirname(fileURLToPath(import.meta.url)), "node_modules", "@anthropic-ai")
/** The CLI bundled with the Agent SDK for this platform (linux-arm64, linux-x64, their -musl builds, ...). */
const CLAUDE_BIN = process.env.CLAUDE_BIN || [`${process.platform}-${process.arch}`, `${process.platform}-${process.arch}-musl`]
  .map(p => join(PKG_DIR, `claude-agent-sdk-${p}`, "claude")).find(existsSync) || "claude"
const cliEnv = () => ({ ...process.env, CLAUDE_CONFIG_DIR: LOGIN_DIR, BROWSER: "/bin/false" })
/** One login at a time: { proc, out, busy, timer }. */
let pending = null

function endPending() {
  if (!pending) return
  clearTimeout(pending.timer)
  pending.proc.kill("SIGKILL")
  pending = null
}

const runCLI = (args, ms = 15000) => new Promise(resolve =>
  execFile(CLAUDE_BIN, args, { env: cliEnv(), timeout: ms, maxBuffer: 1 << 20 }, (err, stdout) => resolve({ ok: !err, out: String(stdout || "") })))

/** Resolves when out matches or the process exits; false on timeout or exit. */
const waitFor = (p, ms, done) => new Promise(resolve => {
  const finish = v => { clearInterval(iv); clearTimeout(t); p.proc.off("exit", onExit); resolve(v) }
  const onExit = () => finish(done(true))
  const iv = setInterval(() => { const v = done(false); if (v) finish(v) }, 100)
  const t = setTimeout(() => finish(false), ms)
  p.proc.once("exit", onExit)
})

async function authStart(res) {
  endPending()
  const proc = spawn(CLAUDE_BIN, ["auth", "login", "--claudeai"], { env: cliEnv(), stdio: ["pipe", "pipe", "pipe"] })
  const p = pending = { proc, out: "", busy: false, exited: null }
  const take = c => { p.out = (p.out + c).slice(-20000) }
  proc.stdout.on("data", take)
  proc.stderr.on("data", take)
  proc.on("error", () => { p.exited = -1 })
  proc.on("exit", code => { p.exited = code ?? -1; if (pending === p) { clearTimeout(p.timer); pending = null } })
  p.timer = setTimeout(() => { if (pending === p) endPending() }, 10 * 60 * 1000)
  const url = await waitFor(p, 20000, () => authorizeURL(p.out))
  if (!url) {
    if (pending === p) endPending()
    return send(res, 502, { error: "Claude did not return a sign-in link" })
  }
  send(res, 200, { url })
}

async function authCode(req, res) {
  let body
  try { body = await readJSON(req) } catch { return send(res, 400, { error: "invalid JSON" }) }
  const bad = checkCode(body?.code)
  if (bad) return send(res, 400, { error: bad })
  const p = pending
  if (!p || p.busy) return send(res, 409, { error: "No Claude login in progress: start again." })
  p.busy = true
  const mark = p.out.length
  p.proc.stdin.write(body.code.trim() + "\n")
  const exited = await waitFor(p, 60000, ended => ended && true)
  const code = p.exited
  if (pending === p) endPending()
  if (!exited || code !== 0) return send(res, 400, { error: exited ? cliMessage(p.out.slice(mark)) : "Claude login timed out: start again." })
  const st = await runCLI(["auth", "status"])
  send(res, 200, { connected: true, account: accountFrom(st.out) })
}

async function authStatus(res) {
  const method = authMethod(process.env, !!CRED_FILE && existsSync(CRED_FILE))
  const out = { connected: configured(), method }
  if (method === "login") out.account = accountFrom((await runCLI(["auth", "status"], 5000)).out)
  send(res, 200, out)
}

async function authLogout(res) {
  endPending()
  await runCLI(["auth", "logout"])
  if (CRED_FILE) rmSync(CRED_FILE, { force: true })
  send(res, 200, { connected: configured(), method: authMethod(process.env, false) })
}

function auth(req, res) {
  if (!TOKEN || req.headers["x-runner-token"] !== TOKEN) return send(res, 401, { error: "unauthorized" })
  if (!LOGIN_DIR) return send(res, 503, { error: "CLAUDE_CONFIG_DIR is not set on the runner" })
  const route = `${req.method} ${req.url}`
  const h = { "POST /auth/start": () => authStart(res), "POST /auth/code": () => authCode(req, res),
    "GET /auth/status": () => authStatus(res), "POST /auth/logout": () => authLogout(res) }[route]
  if (!h) return send(res, 404, { error: "not found" })
  h().catch(() => { if (!res.headersSent) send(res, 500, { error: "Claude login failed" }) })
}

http.createServer((req, res) => {
  if (req.url?.startsWith("/auth/")) return auth(req, res)
  if (req.method === "GET" && req.url === "/health") return send(res, 200, { ok: true, configured: configured(), running })
  if (req.method === "POST" && req.url === "/turn") return void turn(req, res)
  if (req.method === "POST" && req.url === "/complete") return void complete(req, res)
  send(res, 404, { error: "not found" })
}).listen(PORT, () => console.log(`claude-runner listening on ${PORT}`))
