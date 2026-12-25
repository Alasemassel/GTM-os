// Pure parts of the Claude Code runner: what may run, and how SDK messages become stream events.
// Kept apart from server.mjs so they can be tested without an API key.

/** Models the workspace may pick (roadmap A11). Others are refused. */
export const MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5", "claude-fable-5-1"]
export const EFFORTS = ["low", "medium", "high", "xhigh", "max"]
/** Haiku 4.5 has no effort setting. */
export const supportsEffort = model => model !== "claude-haiku-4-5"

/** OpenGTM tools that reach people or remove data: a person does these in GTM OS, never the chat agent. */
const GATED = /^mcp__opengtm__(send_email|enroll_leads|create_automation|delete_.*)$/
/** Built-in Claude Code tools the agent gets: research only, no shell, no files. */
export const BUILTIN_TOOLS = ["WebSearch", "WebFetch", "AskUserQuestion"]
/** A turn is one HTTP request, so a question ends it: GTM OS shows the form and the answers come back as the next message. */
const QUESTION_HANDOFF = "Your questions are now shown to the user as a form below your reply. End your turn now with one short sentence that does not describe where the form is; do not answer them yourself. Their answers arrive as the next message."

/** canUseTool decision: OpenGTM tools (minus gated ones) and web research only. */
export function decide(toolName) {
  if (GATED.test(toolName)) {
    return { behavior: "deny", message: "This action needs a person: approve it in GTM OS (sends, enrolments, automations and deletes are never done by the chat agent)." }
  }
  if (toolName === "AskUserQuestion") return { behavior: "deny", message: QUESTION_HANDOFF }
  if (toolName.startsWith("mcp__opengtm__") || BUILTIN_TOOLS.includes(toolName)) return { behavior: "allow" }
  return { behavior: "deny", message: `Tool ${toolName} is not available in GTM OS chat.` }
}

/** Validates a /turn body; returns [value, error]. */
export function parseTurn(body) {
  if (!body || typeof body !== "object") return [null, "body must be a JSON object"]
  const { messages, model, effort, mcp, system } = body
  if (!Array.isArray(messages) || !messages.length || messages.length > 200) return [null, "messages must hold 1 to 200 items"]
  for (const m of messages) {
    if (!m || (m.role !== "user" && m.role !== "assistant") || typeof m.content !== "string") return [null, "each message needs role user|assistant and string content"]
  }
  if (messages.at(-1).role !== "user") return [null, "the last message must be from the user"]
  if (!MODELS.includes(model)) return [null, `model must be one of ${MODELS.join(", ")}`]
  if (effort != null && !EFFORTS.includes(effort)) return [null, `effort must be one of ${EFFORTS.join(", ")}`]
  if (!mcp || typeof mcp.url !== "string" || typeof mcp.token !== "string" || !mcp.token) return [null, "mcp.url and mcp.token are required"]
  return [{ messages, model, effort: supportsEffort(model) ? effort ?? undefined : undefined, mcp, system: typeof system === "string" ? system : "" }, null]
}

/** Validates a /complete body (one model call for the agents engine, no tools); returns [value, error]. */
export function parseComplete(body) {
  if (!body || typeof body !== "object") return [null, "body must be a JSON object"]
  const { prompt, system, model } = body
  if (typeof prompt !== "string" || !prompt.trim() || prompt.length > 400000) return [null, "prompt must be a non-empty string under 400000 characters"]
  if (system != null && typeof system !== "string") return [null, "system must be a string"]
  if (!MODELS.includes(model)) return [null, `model must be one of ${MODELS.join(", ")}`]
  return [{ prompt, system: system || "", model }, null]
}

/** The conversation so far as one prompt: the SDK gets the earlier turns as context, then the new question. */
export function promptFrom(messages) {
  const earlier = messages.slice(0, -1).slice(-20)
  const last = messages.at(-1).content
  if (!earlier.length) return last
  const transcript = earlier.map(m => `${m.role === "user" ? "User" : "Assistant"}: ${m.content}`).join("\n\n")
  return `Earlier in this conversation:\n\n${transcript}\n\nNow the user says:\n\n${last}`
}

/** Text blocks from separate assistant messages (split by tool calls) are separate paragraphs:
 * returns a stateful mapper that prefixes "\n\n" to the first text of a later message. */
export function paragraphJoiner() {
  let wrote = false
  return events => {
    let first = true
    return events.map(ev => {
      if (ev.type !== "text") return ev
      const out = wrote && first ? { ...ev, text: "\n\n" + ev.text } : ev
      wrote = true
      first = false
      return out
    })
  }
}

/** Maps one SDK message to zero or more stream events for GTM OS. */
export function eventsFor(msg) {
  if (msg?.type === "assistant") {
    const out = []
    for (const block of msg.message?.content ?? []) {
      if (block.type === "text" && block.text) out.push({ type: "text", text: block.text })
      else if (block.type === "thinking" && block.thinking) out.push({ type: "reasoning", text: block.thinking })
      else if (block.type === "tool_use") out.push({ type: "tool", name: block.name, input: block.input ?? {} })
    }
    return out
  }
  if (msg?.type === "result") {
    const u = msg.usage ?? {}
    return [{
      type: "result",
      is_error: !!msg.is_error,
      error: msg.is_error ? (msg.errors?.[0] ?? msg.subtype ?? "error") : "",
      num_turns: msg.num_turns ?? 0,
      cost_usd: Number.isFinite(msg.total_cost_usd) ? msg.total_cost_usd : 0,
      usage: {
        input_tokens: u.input_tokens ?? 0,
        output_tokens: u.output_tokens ?? 0,
        cache_read_input_tokens: u.cache_read_input_tokens ?? 0,
        cache_creation_input_tokens: u.cache_creation_input_tokens ?? 0,
      },
    }]
  }
  return []
}

/** The system prompt: Hyko rules, then the workspace's own instructions. */
export function systemPrompt(extra) {
  return [
    "You are the GTM OS assistant for Hyko (hyko.ai), a no-code AI agent builder by Bigmama technology. You work inside the GTM OS workspace through the opengtm tools and may research public web pages.",
    "White label (from the Hyko team, not yet on hyko.ai): an enterprise can run Hyko for its own staff, not for resale, under its own logo and brand colours, self-hosted in its own infrastructure. Say only that: no price, delivery time, named customers or reseller terms; the call to action is Talk to sales.",
    "Rules: use only facts from hyko.ai and the white label line above. Testimonial figures are one person's result; never promise outcomes (the Starter Pack goal is a goal, not a guarantee); never invent customers, logos or certifications; never attack competitors. Never look up or store a private person's email or phone without a lawful basis under gtm/RULES.md. You never send, enroll, delete or create automations: draft and let a person act in GTM OS.",
    "When you need the user to choose (segment, country, tone, which accounts…), ask with the AskUserQuestion tool (2-4 options per question) instead of writing questions in text, then stop.",
    "Cite the GTM OS record or the web page behind every fact. Be concise.",
    extra || "",
  ].filter(Boolean).join("\n\n")
}

// ── Claude login from GTM OS (POST /auth/*): pure helpers ──

const ANSI = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g
export const stripAnsi = s => String(s ?? "").replace(ANSI, "")

const AUTH_HOSTS = ["https://claude.ai/", "https://console.anthropic.com/"]
/** The authorize URL the CLI printed, only when it points at Claude's own sign-in pages. */
export function authorizeURL(output) {
  for (const m of stripAnsi(output).matchAll(/https:\/\/\S+/g)) {
    if (AUTH_HOSTS.some(h => m[0].startsWith(h))) return m[0]
  }
  return null
}

/** The CLI's own message for the UI: no escape codes, one short paragraph. */
export const cliMessage = s => stripAnsi(s).trim().slice(-300) || "Claude login failed"

/** Validates the pasted code; returns an error message or "". */
export function checkCode(code) {
  if (typeof code !== "string" || !code.trim() || code.length > 2000) return "code must be 1 to 2000 characters"
  if (/[\r\n]/.test(code)) return "code must be a single line"
  // Claude's paste-back code is "<code>#<state>"; anything else makes the CLI wait instead of failing.
  if (!/^[^#\s]+#[^#\s]+$/.test(code.trim())) return "Paste the whole code Claude shows you (it contains a #)."
  return ""
}

/** How the runner is signed in: env keys win over the login file, as in the CLI. */
export function authMethod(env, hasLogin) {
  if (env.ANTHROPIC_API_KEY) return "api_key"
  if (env.CLAUDE_CODE_OAUTH_TOKEN) return "oauth_token"
  return hasLogin ? "login" : null
}

/** The account email from `claude auth status` output (JSON), if it shows one. */
export function accountFrom(output) {
  try {
    const j = JSON.parse(stripAnsi(output))
    const e = j?.email ?? j?.account?.email ?? j?.emailAddress
    if (typeof e === "string" && e.includes("@")) return e
  } catch { /* not JSON */ }
  return undefined
}
