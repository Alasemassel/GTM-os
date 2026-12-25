package api

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/config"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/egress"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/llm"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/secrets"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/settings"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/tenancy"
)

// The agents engine (apps/agents) makes every model call through this OpenAI-compatible endpoint, so the
// workspace's AI mode serves the agents too:
//   - provider mode: the request goes as is (tools included) to the workspace's OpenAI-compatible providers, in
//     their failover order, with GTM OS's keys;
//   - claude_code mode: one call on the Claude Code runner (POST /complete, no tools); a request with tools gets
//     them described in the prompt and the reply's {"tool_call": ...} turned back into OpenAI tool_calls, so the
//     engine's research agents keep running their own search tools.
// Spend lands in the workspace's AI usage (and, in Claude Code mode, its monthly budget). nginx answers 404 for
// /internal/; the engine reaches the API on the internal network with INTERNAL_SERVICE_TOKEN.

const agentsAIMaxBody = 8 << 20

type agentsAI struct {
	d       Deps
	runner  *http.Client
	now     func() time.Time
	imports *hykoImporter // nil without a database: /finished then only answers
}

// registerAgentsAI registers the engine's internal routes and returns the AI path the agent chats use too
// (nil without a database or INTERNAL_SERVICE_TOKEN).
func registerAgentsAI(r *httpx.Router, d Deps, imports *hykoImporter) *agentsAI {
	if d.Pool == nil || d.Config.ClaudeRunnerToken.Reveal() == "" {
		return nil
	}
	a := &agentsAI{d: d, now: time.Now, imports: imports}
	if u, err := url.Parse(d.Config.ClaudeRunnerURL); err == nil && u.Host != "" {
		a.runner = egress.NewOperatorClient(append(append([]string(nil), d.Config.EgressAllowHosts...), u.Host))
		a.runner.Timeout = 15 * time.Minute
	}
	r.Handle("POST /internal/agents/v1/chat/completions", http.HandlerFunc(a.complete))
	r.Handle("GET /internal/agents/v1/settings", http.HandlerFunc(a.settings))
	r.Handle("POST /internal/agents/v1/finished", http.HandlerFunc(a.finished))
	return a
}

// finished is the engine saying an agent's run ended: that agent's finds are copied into its workbook now, in the
// background, instead of at the next five-minute pass.
func (a agentsAI) finished(w http.ResponseWriter, r *http.Request) {
	if !a.authorized(r) {
		openAIError(w, http.StatusUnauthorized, "unauthorized")
		return
	}
	var in struct {
		Agent string `json:"agent"`
	}
	if json.NewDecoder(io.LimitReader(r.Body, 4<<10)).Decode(&in) != nil || !hykoAgentIDs[in.Agent] {
		httpx.Detail(w, http.StatusUnprocessableEntity, "Unknown agent")
		return
	}
	if a.imports != nil {
		go a.imports.run(in.Agent)
	}
	w.WriteHeader(http.StatusAccepted)
}

// agentsKeys are the Research agents and Agents integrations' fields, by the engine's own setting name: the keys
// (Research agents) and how the agents run and what their drafts must stay true to (Agents).
var agentsKeys = map[string]string{
	"TAVILY_API_KEY": "tavily_api_key", "FIRECRAWL_API_KEY": "firecrawl_api_key", "YOUTUBE_API_KEY": "youtube_api_key",
	"APIFY_API_TOKEN": "apify_api_token", "REDDIT_CLIENT_ID": "reddit_client_id", "REDDIT_CLIENT_SECRET": "reddit_client_secret",
	"SEARCH_CONSOLE_KEY": "search_console_key", "SEARCH_CONSOLE_SITE": "search_console_site",
	"AGENTS_SCHEDULE_ENABLED": "schedule_enabled", "AGENTS_SCHEDULE_TIME": "schedule_time",
	"AGENTS_LINKEDIN_BUDGET": "linkedin_budget", "AGENTS_FIRST_RUN_YEARS": "first_run_years", "AGENTS_SEARCH_AUTOMATION": "search_automation",
	"HYKO_STAGE": "app_stage", "HYKO_ABOUT": "app_about", "HYKO_DOES": "app_does", "HYKO_DOESNT": "app_doesnt", "HYKO_LINK": "app_link",
}

func (a agentsAI) authorized(r *http.Request) bool {
	want := "Bearer " + a.d.Config.ClaudeRunnerToken.Reveal()
	return subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte(want)) == 1
}

// settings answers the engine's keys and settings, set in Settings → Integrations → Research agents and Agents
// (workspace, then global, then environment), by the engine's setting names; unset ones are left out.
func (a agentsAI) settings(w http.ResponseWriter, r *http.Request) {
	if !a.authorized(r) {
		openAIError(w, http.StatusUnauthorized, "unauthorized")
		return
	}
	wss, err := gen.New(a.d.Pool).ListWorkspaceIDs(r.Context())
	if err != nil || len(wss) == 0 {
		openAIError(w, http.StatusServiceUnavailable, "no workspace")
		return
	}
	res := secrets.NewResolver(a.d.Envelope, secrets.NewPgStore(a.d.Pool), a.d.getenv())
	out := map[string]string{}
	for k, name := range agentsKeys {
		v, _, err := res.Get(r.Context(), wss[0], k)
		if err != nil {
			openAIError(w, http.StatusInternalServerError, "could not read the agents' settings")
			return
		}
		if v != "" {
			out[name] = v
		}
	}
	httpx.WriteJSON(w, http.StatusOK, out)
}

// openAIError answers in the shape OpenAI clients read; the engine treats 429 as "wait and retry", and a 429 whose
// message says "per day" as a used-up allowance (it then carries on with its keyword rules).
func openAIError(w http.ResponseWriter, status int, msg string) {
	if status == http.StatusTooManyRequests {
		w.Header().Set("Retry-After", "5")
	}
	httpx.WriteJSON(w, status, map[string]any{"error": map[string]any{"message": msg, "type": "gtm_os"}})
}

func (a agentsAI) complete(w http.ResponseWriter, r *http.Request) {
	if !a.authorized(r) {
		openAIError(w, http.StatusUnauthorized, "unauthorized")
		return
	}
	var body map[string]any
	dec := json.NewDecoder(io.LimitReader(r.Body, agentsAIMaxBody))
	dec.UseNumber()
	if err := dec.Decode(&body); err != nil {
		openAIError(w, http.StatusBadRequest, "invalid JSON")
		return
	}
	ctx := r.Context()
	// ponytail: the agents serve the install's first workspace (an install runs one); pass a workspace id from the engine
	// if GTM OS ever hosts several.
	wss, err := gen.New(a.d.Pool).ListWorkspaceIDs(ctx)
	if err != nil || len(wss) == 0 {
		openAIError(w, http.StatusServiceUnavailable, "no workspace")
		return
	}
	a.serve(w, ctx, wss[0], body)
}

// serve answers one OpenAI chat request on workspace ws's AI mode.
func (a agentsAI) serve(w http.ResponseWriter, ctx context.Context, ws string, body map[string]any) {
	var (
		s    aiSettings
		cost int64
	)
	if err := tenancy.InWorkspace(ctx, a.d.Pool, ws, func(tx pgx.Tx) error {
		var e error
		s, cost, e = loadAISettings(ctx, tx, ws, a.now())
		return e
	}); err != nil {
		openAIError(w, http.StatusInternalServerError, "could not read the AI mode")
		return
	}
	if s.Mode == "claude_code" {
		a.viaClaude(w, ctx, ws, s, cost, body)
		return
	}
	a.viaProvider(w, ctx, ws, body)
}

func (a agentsAI) viaProvider(w http.ResponseWriter, ctx context.Context, ws string, body map[string]any) {
	cfg, err := config.LLMFrom(a.d.getenv())
	if err != nil {
		cfg, _ = config.LLMFrom(func(string) string { return "" })
	}
	app := &settings.App{Store: secrets.NewPgStore(a.d.Pool), Env: a.d.Envelope, Secret: a.d.Registry.SecretSet(), Getenv: a.d.getenv()}
	httpc := llm.OperatorClient(a.d.EgressAllowHosts, app)
	c := llm.New(llm.Options{Settings: app, HTTP: httpc, WorkspaceID: ws, Config: cfg, Registry: a.d.Registry, Log: a.d.logger()})
	delete(body, "stream")
	status, msg := http.StatusServiceUnavailable, "No AI provider key is set in GTM OS: add one in Settings → Integrations, or switch the AI mode to Claude Code."
	for _, p := range c.Providers(ctx) {
		if p.Native { // Anthropic's own API is not OpenAI-shaped; the next provider serves
			continue
		}
		body["model"] = p.Model
		for k, v := range p.ExtraBody {
			body[k] = v
		}
		raw, _ := json.Marshal(body)
		pctx, cancel := context.WithTimeout(ctx, 3*time.Minute)
		req, _ := http.NewRequestWithContext(pctx, http.MethodPost, strings.TrimRight(p.BaseURL, "/")+"/chat/completions", bytes.NewReader(raw))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+p.APIKey)
		resp, err := httpc.Do(req)
		if err != nil {
			cancel()
			status, msg = http.StatusBadGateway, p.ID+" could not be reached"
			continue
		}
		out, rerr := io.ReadAll(io.LimitReader(resp.Body, agentsAIMaxBody))
		resp.Body.Close()
		cancel()
		if rerr != nil || resp.StatusCode == http.StatusTooManyRequests || resp.StatusCode >= 500 {
			status, msg = resp.StatusCode, p.ID+": "+strings.TrimSpace(string(out))
			if rerr != nil || status < 400 {
				status = http.StatusBadGateway
			}
			continue // the next provider in the failover order
		}
		var u struct {
			Usage struct {
				Prompt     int `json:"prompt_tokens"`
				Completion int `json:"completion_tokens"`
			} `json:"usage"`
		}
		if json.Unmarshal(out, &u) == nil && u.Usage.Prompt+u.Usage.Completion > 0 {
			rec := &llm.PgUsage{Pool: a.d.Pool}
			if e := rec.Record(ctx, ws, llm.UsageRecord{Provider: p.ID, Model: p.Model, PromptTokens: u.Usage.Prompt, CompletionTokens: u.Usage.Completion}); e != nil {
				a.d.logger().Error("agents ai: record usage failed", "err_type", errTypeName(e))
			}
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(resp.StatusCode)
		_, _ = w.Write(out)
		return
	}
	openAIError(w, status, msg)
}

func (a agentsAI) viaClaude(w http.ResponseWriter, ctx context.Context, ws string, s aiSettings, cost int64, body map[string]any) {
	m, ok := findClaudeModel(s.Model)
	switch {
	case a.runner == nil:
		openAIError(w, http.StatusServiceUnavailable, "Claude runner is not configured")
		return
	case !ok:
		openAIError(w, http.StatusServiceUnavailable, "unknown Claude model in Settings → AI mode")
		return
	case microToUSD(cost) >= s.BudgetUSD:
		openAIError(w, http.StatusTooManyRequests, "GTM OS's monthly Claude budget is used up (per day limit until it is raised in Settings → AI mode).")
		return
	}
	system, prompt, tools := claudePrompt(body)
	raw, _ := json.Marshal(map[string]any{"system": system, "prompt": prompt, "model": m.ID})
	req, _ := http.NewRequestWithContext(ctx, http.MethodPost, strings.TrimRight(a.d.Config.ClaudeRunnerURL, "/")+"/complete", bytes.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Runner-Token", a.d.Config.ClaudeRunnerToken.Reveal())
	resp, err := a.runner.Do(req)
	if err != nil {
		openAIError(w, http.StatusBadGateway, "Claude runner could not be reached")
		return
	}
	defer resp.Body.Close()
	var res struct {
		Text    string      `json:"text"`
		IsError bool        `json:"is_error"`
		Error   string      `json:"error"`
		Usage   claudeUsage `json:"usage"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, agentsAIMaxBody)).Decode(&res); err != nil || resp.StatusCode != http.StatusOK {
		status := resp.StatusCode
		if status == http.StatusOK {
			status = http.StatusBadGateway
		}
		openAIError(w, status, "Claude Code: "+res.Error)
		return
	}
	if delta := costMicroUSD(m, res.Usage); delta > 0 {
		pctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
		err := tenancy.InWorkspace(pctx, a.d.Pool, ws, func(tx pgx.Tx) error {
			_, e := gen.New(tx).AddWorkspaceSettingInt(pctx, gen.AddWorkspaceSettingIntParams{WorkspaceID: ws, Key: aiCostKey(a.now()), Delta: delta})
			return e
		})
		if err == nil {
			err = (&llm.PgUsage{Pool: a.d.Pool}).Record(pctx, ws, llm.UsageRecord{Provider: "claude-code", Model: m.ID,
				PromptTokens:     int(res.Usage.InputTokens + res.Usage.CacheReadInputTokens + res.Usage.CacheCreationInputTokens),
				CompletionTokens: int(res.Usage.OutputTokens)})
		}
		cancel()
		if err != nil {
			a.d.logger().Error("agents ai: record Claude spend failed", "err_type", errTypeName(err))
		}
	}
	if res.IsError {
		openAIError(w, http.StatusBadGateway, "Claude Code: "+res.Error)
		return
	}
	message, finish := map[string]any{"role": "assistant", "content": res.Text}, "stop"
	if name, args, ok := toolCallFrom(res.Text, tools); ok {
		message = map[string]any{"role": "assistant", "content": "", "tool_calls": []any{map[string]any{
			"id": fmt.Sprintf("call_%d", a.now().UnixNano()), "type": "function",
			"function": map[string]any{"name": name, "arguments": args},
		}}}
		finish = "tool_calls"
	}
	in, out := int(res.Usage.InputTokens+res.Usage.CacheReadInputTokens+res.Usage.CacheCreationInputTokens), int(res.Usage.OutputTokens)
	httpx.WriteJSON(w, http.StatusOK, map[string]any{
		"id": "gtmos-" + strconv.FormatInt(a.now().UnixNano(), 36), "object": "chat.completion", "created": a.now().Unix(), "model": m.ID,
		"choices": []any{map[string]any{"index": 0, "message": message, "finish_reason": finish}},
		"usage":   map[string]any{"prompt_tokens": in, "completion_tokens": out, "total_tokens": in + out},
	})
}

// messageText is an OpenAI message's content as text: a string, or the text parts of a list.
func messageText(content any) string {
	switch c := content.(type) {
	case string:
		return c
	case []any:
		var parts []string
		for _, p := range c {
			if m, ok := p.(map[string]any); ok {
				if t, ok := m["text"].(string); ok {
					parts = append(parts, t)
				}
			}
		}
		return strings.Join(parts, "\n")
	}
	return ""
}

const toolProtocol = `To call a tool, reply with ONLY one JSON object and nothing else:
{"tool_call": {"name": "<tool name>", "arguments": {<arguments>}}}
Call one tool at a time; its result comes back in the next message. When you have what you need, give your final
answer exactly as your instructions ask, without the tool_call wrapper.`

// claudePrompt turns an OpenAI chat request into a system prompt and one prompt for a single Claude call. Tools are
// described in the system prompt (see toolProtocol); it returns their names.
func claudePrompt(body map[string]any) (system, prompt string, tools []string) {
	var sys, turns []string
	msgs, _ := body["messages"].([]any)
	for _, raw := range msgs {
		m, _ := raw.(map[string]any)
		role, _ := m["role"].(string)
		text := messageText(m["content"])
		switch role {
		case "system", "developer":
			sys = append(sys, text)
		case "assistant":
			if text != "" {
				turns = append(turns, "Assistant: "+text)
			}
			calls, _ := m["tool_calls"].([]any)
			for _, c := range calls {
				f, _ := c.(map[string]any)["function"].(map[string]any)
				name, _ := f["name"].(string)
				args, _ := f["arguments"].(string)
				turns = append(turns, fmt.Sprintf("Assistant called the tool %s with %s", name, args))
			}
		case "tool":
			turns = append(turns, "Tool result:\n"+text)
		default:
			turns = append(turns, "User: "+text)
		}
	}
	defs, _ := body["tools"].([]any)
	if len(defs) > 0 {
		lines := []string{"You can use these tools:"}
		for _, d := range defs {
			f, _ := d.(map[string]any)["function"].(map[string]any)
			name, _ := f["name"].(string)
			if name == "" {
				continue
			}
			desc, _ := f["description"].(string)
			params, _ := json.Marshal(f["parameters"])
			lines = append(lines, fmt.Sprintf("- %s: %s Arguments (JSON schema): %s", name, strings.TrimSpace(desc), params))
			tools = append(tools, name)
		}
		sys = append(sys, strings.Join(lines, "\n")+"\n\n"+toolProtocol)
	}
	if len(turns) == 1 && strings.HasPrefix(turns[0], "User: ") {
		prompt = strings.TrimPrefix(turns[0], "User: ")
	} else {
		prompt = strings.Join(turns, "\n\n")
	}
	return strings.Join(sys, "\n\n"), prompt, tools
}

// toolCallFrom finds a {"tool_call": {"name", "arguments"}} object in a reply and returns the call with its
// arguments as a JSON string, as OpenAI's tool_calls carry them. Only a tool the request offered counts.
func toolCallFrom(text string, tools []string) (name, args string, ok bool) {
	if len(tools) == 0 {
		return "", "", false
	}
	i := strings.Index(text, `"tool_call"`)
	if i < 0 {
		return "", "", false
	}
	start := strings.LastIndex(text[:i], "{")
	if start < 0 {
		return "", "", false
	}
	var v struct {
		ToolCall struct {
			Name      string          `json:"name"`
			Arguments json.RawMessage `json:"arguments"`
		} `json:"tool_call"`
	}
	if json.NewDecoder(strings.NewReader(text[start:])).Decode(&v) != nil {
		return "", "", false
	}
	for _, t := range tools {
		if t == v.ToolCall.Name {
			a := string(v.ToolCall.Arguments)
			if a == "" || a == "null" {
				a = "{}"
			}
			return t, a, true
		}
	}
	return "", "", false
}
