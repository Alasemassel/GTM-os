package api

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/chathistory"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/egress"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/identity"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/llm"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/ssestream"
)

// Claude Code mode (roadmap A7/A8): chat turns run in the claude-runner sidecar (Claude Agent SDK), which reaches
// this workspace's data through the MCP server with a short-lived token minted per turn. Settings are plain
// workspace_settings values; the month's spend is the micro-USD integer under ai_cost_<YYYY-MM>.

const (
	aiKeyMode   = "ai_mode"
	aiKeyModel  = "ai_model"
	aiKeyEffort = "ai_effort"
	aiKeyBudget = "ai_monthly_budget_usd"

	claudeMaxMessage  = 20000
	claudeTurnTimeout = 15 * time.Minute
	claudeTokenTTL    = 15 * time.Minute
	claudeHealthTTL   = 30 * time.Second
	claudeMaxLine     = 4 << 20
)

type claudeModel struct {
	ID             string  `json:"id"`
	Label          string  `json:"label"`
	InputPerMTok   float64 `json:"input_per_mtok"`
	OutputPerMTok  float64 `json:"output_per_mtok"`
	SupportsEffort bool    `json:"supports_effort"`
}

var claudeModels = []claudeModel{
	{"claude-opus-5-5", "Claude Opus 5.5", 4, 20, true},
	{"claude-sonnet-5-5", "Claude Sonnet 5.5", 2, 10, true},
	{"claude-haiku-4-5", "Claude Haiku 4.5", 1, 5, false},
	{"claude-fable-5-1", "Claude Fable 5.1", 10, 50, true},
}

var claudeEfforts = map[string]bool{"low": true, "medium": true, "high": true, "xhigh": true, "max": true}

var claudeTurnCaps = []string{"records:read", "leads:read", "workbooks:write"}

func findClaudeModel(id string) (claudeModel, bool) {
	for _, m := range claudeModels {
		if m.ID == id {
			return m, true
		}
	}
	return claudeModel{}, false
}

type claudeUsage struct {
	InputTokens              int64 `json:"input_tokens"`
	OutputTokens             int64 `json:"output_tokens"`
	CacheReadInputTokens     int64 `json:"cache_read_input_tokens"`
	CacheCreationInputTokens int64 `json:"cache_creation_input_tokens"`
}

// costMicroUSD prices a turn from our table (price per MTok == micro-USD per token): cache reads at 0.1x and
// cache writes at 1.25x the input price.
func costMicroUSD(m claudeModel, u claudeUsage) int64 {
	c := float64(u.InputTokens)*m.InputPerMTok + float64(u.OutputTokens)*m.OutputPerMTok +
		float64(u.CacheReadInputTokens)*m.InputPerMTok*0.1 + float64(u.CacheCreationInputTokens)*m.InputPerMTok*1.25
	return int64(math.Ceil(c))
}

func microToUSD(m int64) float64 { return float64(m) / 1e6 }

func aiCostKey(t time.Time) string { return "ai_cost_" + t.UTC().Format("2006-01") }

// aiReservedKey holds the micro-USD reserved by turns in flight this month (never shown as spend).
func aiReservedKey(t time.Time) string { return "ai_reserved_" + t.UTC().Format("2006-01") }

// overBudget reports whether actual spend plus all open reservations (including the one just taken) would
// exceed the monthly budget.
func overBudget(costMicro, reservedMicro int64, budgetUSD float64) bool {
	return float64(costMicro+reservedMicro) > budgetUSD*1e6
}

var errClaudeOverBudget = errors.New("claude budget reservation refused")

type aiSettings struct {
	Mode      string
	Model     string
	Effort    string
	BudgetUSD float64
}

func defaultAISettings() aiSettings {
	return aiSettings{Mode: "provider", Model: "claude-sonnet-5-5", Effort: "medium", BudgetUSD: 20}
}

// aiPatch is the PUT body; nil fields are left unchanged.
type aiPatch struct {
	Mode      *string  `json:"mode"`
	Model     *string  `json:"model"`
	Effort    *string  `json:"effort"`
	BudgetUSD *float64 `json:"monthly_budget_usd"`
}

func (p aiPatch) validate() string {
	switch {
	case p.Mode != nil && *p.Mode != "provider" && *p.Mode != "claude_code":
		return "mode must be provider or claude_code"
	case p.Model != nil:
		if _, ok := findClaudeModel(*p.Model); !ok {
			return "unknown model"
		}
	}
	if p.Effort != nil && !claudeEfforts[*p.Effort] {
		return "effort must be one of low, medium, high, xhigh, max"
	}
	if p.BudgetUSD != nil && (math.IsNaN(*p.BudgetUSD) || *p.BudgetUSD < 0 || *p.BudgetUSD > 10000) {
		return "monthly_budget_usd must be between 0 and 10000"
	}
	return ""
}

// loadAISettings reads the settings and this month's cost inside tx (a tenancy.InWorkspace transaction).
func loadAISettings(ctx context.Context, tx pgx.Tx, ws string, now time.Time) (aiSettings, int64, error) {
	s := defaultAISettings()
	q := gen.New(tx)
	get := func(key string) (string, error) {
		v, err := q.GetWorkspaceSetting(ctx, gen.GetWorkspaceSettingParams{WorkspaceID: ws, Key: key})
		if errors.Is(err, pgx.ErrNoRows) {
			return "", nil
		}
		return v, err
	}
	for key, dst := range map[string]*string{aiKeyMode: &s.Mode, aiKeyModel: &s.Model, aiKeyEffort: &s.Effort} {
		v, err := get(key)
		if err != nil {
			return s, 0, fmt.Errorf("read %s: %w", key, err)
		}
		if v != "" {
			*dst = v
		}
	}
	v, err := get(aiKeyBudget)
	if err != nil {
		return s, 0, fmt.Errorf("read budget: %w", err)
	}
	if f, perr := strconv.ParseFloat(v, 64); perr == nil {
		s.BudgetUSD = f
	}
	v, err = get(aiCostKey(now))
	if err != nil {
		return s, 0, fmt.Errorf("read month cost: %w", err)
	}
	cost, _ := strconv.ParseInt(v, 10, 64)
	return s, cost, nil
}

type claudeRoutes struct {
	d      Deps
	client *http.Client
	now    func() time.Time

	mu        sync.Mutex
	healthAt  time.Time
	healthy   bool
	healthFor func(ctx context.Context) bool // tests may replace

	// Same stream caps and turn rate limits as /api/copilotkit; reserve is the per-turn budget reservation.
	caps               *ssestream.Caps
	userLimit, wsLimit func(w http.ResponseWriter, key string) bool
	reserve            int64
}

// RegisterClaudeCode registers the AI-mode settings (always, so the UI can show "not configured") and the
// Claude Code chat turn (answers 503 while CLAUDE_RUNNER_URL is unset).
func RegisterClaudeCode(r *httpx.Router, d Deps) {
	if d.Pool == nil {
		return
	}
	h := newClaudeRoutes(d)
	authn := identity.Authenticate(d.Signer, d.Identity)
	ws := identity.Workspace(d.Identity)
	r.Handle("GET /api/settings/ai-mode", http.HandlerFunc(h.getSettings), authn, ws)
	r.Handle("PUT /api/settings/ai-mode", http.HandlerFunc(h.putSettings), authn, ws, identity.RequireAdmin())
	admin := identity.RequireAdmin()
	r.Handle("GET /api/claude/connection", h.connection(http.MethodGet, "/auth/status", false, ""), authn, ws, admin)
	r.Handle("POST /api/claude/connection/start", h.connection(http.MethodPost, "/auth/start", false, ""), authn, ws, admin)
	r.Handle("POST /api/claude/connection/code", h.connection(http.MethodPost, "/auth/code", true, "claude.connect"), authn, ws, admin)
	r.Handle("DELETE /api/claude/connection", h.connection(http.MethodPost, "/auth/logout", false, "claude.disconnect"), authn, ws, admin)
	r.Handle("POST /api/claude/turn", http.HandlerFunc(h.turn), authn, ws, identity.RequireRole("tables.write", "editor", "admin"))
}

func newClaudeRoutes(d Deps) *claudeRoutes {
	h := &claudeRoutes{d: d, now: time.Now}
	if u, err := url.Parse(d.Config.ClaudeRunnerURL); err == nil && u.Host != "" {
		// Operator-configured sidecar: its exact host:port skips the private-address block.
		h.client = egress.NewOperatorClient(append(append([]string(nil), d.Config.EgressAllowHosts...), u.Host))
	}
	h.healthFor = h.probeHealth
	maxTurn := d.Config.ClaudeMaxTurnUSD
	if maxTurn <= 0 {
		maxTurn = 1
	}
	h.reserve = int64(math.Ceil(maxTurn * 1e6))
	cs := d.Flags.Copilot
	if h.caps = d.ChatStreams; h.caps == nil {
		perUser, global := cs.MaxStreamsPerUser, d.SSEMaxStreams
		if perUser <= 0 {
			perUser = chatDefaultPerUser
		}
		if global <= 0 {
			global = defaultSSEMaxStreams
		}
		h.caps = ssestream.NewCaps(global, perUser)
	}
	if d.Limiter != nil {
		if cs.ChatPerUserPerMinute > 0 {
			h.userLimit = d.Limiter.Keyed(strconv.Itoa(cs.ChatPerUserPerMinute) + "/minute")
		}
		if cs.ChatPerWorkspacePerMinute > 0 {
			h.wsLimit = d.Limiter.Keyed(strconv.Itoa(cs.ChatPerWorkspacePerMinute) + "/minute")
		}
	}
	return h
}

func (h *claudeRoutes) runnerConfigured(ctx context.Context) bool {
	if h.client == nil {
		return false
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if time.Since(h.healthAt) < claudeHealthTTL {
		return h.healthy
	}
	h.healthy, h.healthAt = h.healthFor(ctx), time.Now()
	return h.healthy
}

func (h *claudeRoutes) probeHealth(ctx context.Context) bool {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, h.d.Config.ClaudeRunnerURL+"/health", nil)
	if err != nil {
		return false
	}
	req.Header.Set("X-Runner-Token", h.d.Config.ClaudeRunnerToken.Reveal())
	resp, err := h.client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	var body struct {
		Configured bool `json:"configured"`
	}
	return resp.StatusCode == http.StatusOK && json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&body) == nil && body.Configured
}

func (h *claudeRoutes) fail(w http.ResponseWriter, what string, err error) {
	h.d.logger().Error("claude code: "+what+" failed", "err_type", errTypeName(err))
	httpx.Detail(w, http.StatusInternalServerError, "Internal Server Error")
}

func (h *claudeRoutes) settingsOut(ctx context.Context, s aiSettings, cost int64) map[string]any {
	return map[string]any{
		"mode": s.Mode, "model": s.Model, "effort": s.Effort, "monthly_budget_usd": s.BudgetUSD,
		"runner_configured": h.runnerConfigured(ctx), "month_cost_usd": microToUSD(cost), "models": claudeModels,
	}
}

func (h *claudeRoutes) getSettings(w http.ResponseWriter, r *http.Request) {
	c, _ := identity.WorkspaceFrom(r.Context())
	var (
		s    aiSettings
		cost int64
	)
	err := c.Tx(r.Context(), func(tx pgx.Tx) (e error) {
		s, cost, e = loadAISettings(r.Context(), tx, c.WorkspaceID, h.now())
		return e
	})
	if err != nil {
		h.fail(w, "load settings", err)
		return
	}
	httpx.WriteJSON(w, http.StatusOK, h.settingsOut(r.Context(), s, cost))
}

func (h *claudeRoutes) putSettings(w http.ResponseWriter, r *http.Request) {
	var p aiPatch
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<16))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&p); err != nil {
		httpx.Detail(w, http.StatusUnprocessableEntity, "invalid JSON body")
		return
	}
	if msg := p.validate(); msg != "" {
		httpx.Detail(w, http.StatusUnprocessableEntity, msg)
		return
	}
	c, _ := identity.WorkspaceFrom(r.Context())
	set := map[string]string{}
	if p.Mode != nil {
		set[aiKeyMode] = *p.Mode
	}
	if p.Model != nil {
		set[aiKeyModel] = *p.Model
	}
	if p.Effort != nil {
		set[aiKeyEffort] = *p.Effort
	}
	if p.BudgetUSD != nil {
		set[aiKeyBudget] = strconv.FormatFloat(*p.BudgetUSD, 'f', -1, 64)
	}
	var (
		s    aiSettings
		cost int64
	)
	err := c.Tx(r.Context(), func(tx pgx.Tx) (e error) {
		q := gen.New(tx)
		for k, v := range set {
			if e = q.UpsertWorkspaceSetting(r.Context(), gen.UpsertWorkspaceSettingParams{WorkspaceID: c.WorkspaceID, Key: k, Value: v}); e != nil {
				return e
			}
		}
		s, cost, e = loadAISettings(r.Context(), tx, c.WorkspaceID, h.now())
		return e
	})
	if err != nil {
		h.fail(w, "save settings", err)
		return
	}
	httpx.WriteJSON(w, http.StatusOK, h.settingsOut(r.Context(), s, cost))
}

type claudeTurnBody struct {
	Message        string `json:"message"`
	ConversationID string `json:"conversation_id"`
	// ReplaceFrom (edit / regenerate): the saved message this turn replaces; it and later ones are dropped.
	ReplaceFrom string `json:"replace_from"`
	Model          string `json:"model"`
	Effort         string `json:"effort"`
}

type runnerMessage struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

func (h *claudeRoutes) turn(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	c, _ := identity.WorkspaceFrom(ctx)
	uid := c.User.ID
	// Turns per minute (shared keys with /api/copilotkit, 429 with Retry-After), before any side effect.
	if h.userLimit != nil && !h.userLimit(w, "copilot-user:"+strconv.Itoa(int(uid))) {
		return
	}
	if h.wsLimit != nil && !h.wsLimit(w, "copilot-ws:"+c.WorkspaceID) {
		return
	}
	var b claudeTurnBody
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&b); err != nil {
		httpx.Detail(w, http.StatusUnprocessableEntity, "invalid JSON body")
		return
	}
	if n := utf8.RuneCountInString(b.Message); strings.TrimSpace(b.Message) == "" || n > claudeMaxMessage {
		httpx.Detail(w, http.StatusUnprocessableEntity, "message must be 1 to 20000 characters")
		return
	}
	if b.Model != "" {
		if _, ok := findClaudeModel(b.Model); !ok {
			httpx.Detail(w, http.StatusUnprocessableEntity, "unknown model")
			return
		}
	}
	if b.Effort != "" && !claudeEfforts[b.Effort] {
		httpx.Detail(w, http.StatusUnprocessableEntity, "effort must be one of low, medium, high, xhigh, max")
		return
	}
	if badConvID(b.ConversationID) {
		httpx.Detail(w, http.StatusNotFound, "Conversation not found")
		return
	}
	release, err := h.caps.Acquire(ctx, c.WorkspaceID, uid)
	if err != nil {
		var ce *ssestream.CapError
		if errors.As(err, &ce) {
			httpx.Detail(w, ce.Status, ce.Detail)
		}
		return
	}
	defer release()
	now := h.now()

	// One transaction: settings gate, budget gate, conversation, user message and the turn's MCP token.
	var (
		s        aiSettings
		cost     int64
		convID   = b.ConversationID
		history  []runnerMessage
		mcpToken string
		status   int
		detail   string
	)
	err = c.Tx(ctx, func(tx pgx.Tx) error {
		var e error
		if s, cost, e = loadAISettings(ctx, tx, c.WorkspaceID, now); e != nil {
			return e
		}
		switch {
		case s.Mode != "claude_code":
			status, detail = http.StatusConflict, "AI mode is not Claude Code"
		case h.client == nil:
			status, detail = http.StatusServiceUnavailable, "Claude runner is not configured"
		case microToUSD(cost) >= s.BudgetUSD:
			status, detail = http.StatusPaymentRequired, "Monthly Claude budget reached"
		}
		if status != 0 {
			return nil
		}
		// Reserve the per-turn maximum; the upsert row-locks the reservation so concurrent turns serialize here.
		v, e := gen.New(tx).AddWorkspaceSettingInt(ctx, gen.AddWorkspaceSettingIntParams{WorkspaceID: c.WorkspaceID, Key: aiReservedKey(now), Delta: h.reserve})
		if e != nil {
			return e
		}
		if reserved, _ := strconv.ParseInt(v, 10, 64); overBudget(cost, reserved, s.BudgetUSD) {
			status, detail = http.StatusPaymentRequired, "Monthly Claude budget reached"
			return errClaudeOverBudget // roll the reservation back
		}
		if convID == "" {
			conv, e := chathistory.Create(ctx, tx, c.WorkspaceID, &uid, chathistory.AutoTitle(b.Message))
			if e != nil {
				return e
			}
			convID = conv.ID
		} else {
			conv, e := chathistory.Get(ctx, tx, convID, c.WorkspaceID, &uid)
			if e != nil {
				return e
			}
			if conv == nil {
				status, detail = http.StatusNotFound, "Conversation not found"
				return nil
			}
			if b.ReplaceFrom != "" {
				if _, e = chathistory.TruncateFrom(ctx, tx, convID, b.ReplaceFrom, c.WorkspaceID, &uid); e != nil {
					return e
				}
			}
			msgs, e := chathistory.Messages(ctx, tx, convID, c.WorkspaceID, &uid)
			if e != nil {
				return e
			}
			for _, m := range msgs {
				if (m.Role == "user" || m.Role == "assistant") && m.Content != "" {
					history = append(history, runnerMessage{m.Role, m.Content})
				}
			}
		}
		if e = chathistory.AddMessage(ctx, tx, convID, "user", b.Message, nil, c.WorkspaceID, &uid); e != nil {
			return e
		}
		expires := pgtype.Timestamptz{Time: now.UTC().Add(claudeTokenTTL), Valid: true}
		_, mcpToken, e = mintMCPToken(ctx, tx, c.WorkspaceID, uid, "claude-chat", claudeTurnCaps, expires)
		return e
	})
	if status != 0 {
		httpx.Detail(w, status, detail)
		return
	}
	if err != nil {
		h.fail(w, "start turn", err)
		return
	}
	// The reservation is committed: settle it (release + actual cost) in the persist step below, or release it
	// here on any early exit, panic or failed persist.
	settled := false
	defer func() {
		if settled {
			return
		}
		rctx, rcancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
		defer rcancel()
		if e := c.Tx(rctx, func(tx pgx.Tx) error {
			_, e := gen.New(tx).AddWorkspaceSettingInt(rctx, gen.AddWorkspaceSettingIntParams{WorkspaceID: c.WorkspaceID, Key: aiReservedKey(now), Delta: -h.reserve})
			return e
		}); e != nil {
			h.d.logger().Error("claude code: release reservation failed", "err_type", errTypeName(e))
		}
	}()
	history = append(history, runnerMessage{"user", b.Message})

	model := s.Model
	if b.Model != "" {
		model = b.Model
	}
	effort := s.Effort
	if b.Effort != "" {
		effort = b.Effort
	}
	m, ok := findClaudeModel(model)
	if !ok { // a stored model that left the table: fall back to the default
		m, _ = findClaudeModel(defaultAISettings().Model)
	}
	if !m.SupportsEffort {
		effort = ""
	}

	ssestream.Headers(w)
	w.WriteHeader(http.StatusOK)
	sw, err := ssestream.New(w, nil)
	if err != nil {
		return
	}
	_ = sw.Event(ssestream.Obj{{Key: "conversation_id", Val: convID}})

	tctx, cancel := context.WithTimeout(ctx, claudeTurnTimeout)
	defer cancel()
	payload := map[string]any{"messages": history, "model": m.ID, "system": "",
		"mcp": map[string]string{"url": h.d.Config.ClaudeMCPURL, "token": mcpToken}}
	if effort != "" {
		payload["effort"] = effort
	}
	res := h.callRunner(tctx, payload, sw)

	// Persist with a fresh context so a client that left mid-turn still has its turn and spend recorded.
	pctx, pcancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
	defer pcancel()
	delta := costMicroUSD(m, res.usage)
	monthCost := cost
	err = c.Tx(pctx, func(tx pgx.Tx) error {
		if res.text != "" {
			if e := chathistory.AddMessage(pctx, tx, convID, "assistant", res.text, nil, c.WorkspaceID, &uid); e != nil {
				return e
			}
		}
		v, e := gen.New(tx).AddWorkspaceSettingInt(pctx, gen.AddWorkspaceSettingIntParams{WorkspaceID: c.WorkspaceID, Key: aiCostKey(now), Delta: delta})
		if e != nil {
			return e
		}
		monthCost, _ = strconv.ParseInt(v, 10, 64)
		_, e = gen.New(tx).AddWorkspaceSettingInt(pctx, gen.AddWorkspaceSettingIntParams{WorkspaceID: c.WorkspaceID, Key: aiReservedKey(now), Delta: -h.reserve})
		return e
	})
	if err == nil {
		settled = true
	} else {
		h.d.logger().Error("claude code: record turn failed", "err_type", errTypeName(err))
	}
	if res.usage != (claudeUsage{}) {
		rec := &llm.PgUsage{Pool: h.d.Pool}
		if e := rec.Record(pctx, c.WorkspaceID, llm.UsageRecord{Provider: "claude-code", Model: m.ID,
			PromptTokens:     int(res.usage.InputTokens + res.usage.CacheReadInputTokens + res.usage.CacheCreationInputTokens),
			CompletionTokens: int(res.usage.OutputTokens)}); e != nil {
			h.d.logger().Error("claude code: record usage failed", "err_type", errTypeName(e))
		}
	}
	_ = sw.Event(ssestream.Obj{{Key: "usage", Val: ssestream.Obj{
		{Key: "model", Val: m.ID}, {Key: "effort", Val: effort},
		{Key: "input_tokens", Val: res.usage.InputTokens}, {Key: "output_tokens", Val: res.usage.OutputTokens},
		{Key: "cache_read_input_tokens", Val: res.usage.CacheReadInputTokens},
		{Key: "cache_creation_input_tokens", Val: res.usage.CacheCreationInputTokens},
		{Key: "cost_usd", Val: microToUSD(delta)}, {Key: "month_cost_usd", Val: microToUSD(monthCost)},
		{Key: "monthly_budget_usd", Val: s.BudgetUSD},
	}}})
	_ = sw.Done()
}

type runnerResult struct {
	text  string
	usage claudeUsage
}

// callRunner posts the turn and relays its NDJSON as chat SSE events (text -> content, tool -> tool_call, a
// failed result or transport error -> error). It returns the assistant text and the reported usage.
func (h *claudeRoutes) callRunner(ctx context.Context, payload map[string]any, sw *ssestream.Writer) runnerResult {
	var out runnerResult
	body, _ := json.Marshal(payload)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, h.d.Config.ClaudeRunnerURL+"/turn", bytes.NewReader(body))
	if err != nil {
		_ = sw.Event(ssestream.Obj{{Key: "error", Val: "Claude runner unavailable"}})
		return out
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Runner-Token", h.d.Config.ClaudeRunnerToken.Reveal())
	resp, err := h.client.Do(req)
	if err != nil {
		_ = sw.Event(ssestream.Obj{{Key: "error", Val: "Claude runner unavailable"}})
		return out
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		var e struct {
			Error string `json:"error"`
		}
		_ = json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&e)
		if e.Error == "" {
			e.Error = "Claude runner error (" + strconv.Itoa(resp.StatusCode) + ")"
		}
		_ = sw.Event(ssestream.Obj{{Key: "error", Val: e.Error}})
		return out
	}
	var text strings.Builder
	sc := bufio.NewScanner(resp.Body)
	sc.Buffer(make([]byte, 64<<10), claudeMaxLine)
	gotResult := false
	for sc.Scan() {
		var ev struct {
			Type    string          `json:"type"`
			Text    string          `json:"text"`
			Name    string          `json:"name"`
			Input   json.RawMessage `json:"input"`
			IsError bool            `json:"is_error"`
			Error   string          `json:"error"`
			Usage   claudeUsage     `json:"usage"`
		}
		if len(bytes.TrimSpace(sc.Bytes())) == 0 || json.Unmarshal(sc.Bytes(), &ev) != nil {
			continue
		}
		switch ev.Type {
		case "text":
			if ev.Text != "" {
				text.WriteString(ev.Text)
				_ = sw.Event(ssestream.Obj{{Key: "content", Val: ev.Text}})
			}
		case "reasoning":
			if ev.Text != "" {
				_ = sw.Event(ssestream.Obj{{Key: "reasoning", Val: ev.Text}})
			}
		case "tool":
			args := bytes.TrimSpace(ev.Input)
			if len(args) == 0 || args[0] != '{' {
				args = []byte("{}")
			}
			// Relayed raw (key order and integer literals kept); ev.Input is already valid JSON.
			frame, _ := json.Marshal(map[string]any{"tool_call": struct {
				Name string          `json:"name"`
				Args json.RawMessage `json:"args"`
			}{ev.Name, args}})
			_ = sw.EventRaw(frame)
		case "result":
			gotResult = true
			out.usage = ev.Usage
			if ev.IsError {
				msg := ev.Error
				if msg == "" {
					msg = "Claude turn failed"
				}
				_ = sw.Event(ssestream.Obj{{Key: "error", Val: msg}})
			}
		}
	}
	if !gotResult {
		_ = sw.Event(ssestream.Obj{{Key: "error", Val: "Claude runner ended the turn early"}})
	}
	out.text = text.String()
	return out
}
