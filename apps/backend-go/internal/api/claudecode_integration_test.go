//go:build integration

package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/audit"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/config"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/identity"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/tenancy"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/testpg"
)

type claudeEnv struct {
	mcpEnv
	turns   atomic.Int32
	started chan struct{} // with gate: one send per turn that reached the runner
}

// newClaudeEnv wires the Claude Code routes against a fake runner that checks the turn's MCP token in the DB.
// Each turn reserves $0.20.
func newClaudeEnv(t *testing.T) *claudeEnv { return newClaudeEnvWith(t, 0.2, nil) }

// newClaudeEnvWith: maxTurn is CLAUDE_MAX_TURN_USD; a non-nil gate blocks each runner turn until it is closed.
func newClaudeEnvWith(t *testing.T, maxTurn float64, gate chan struct{}) *claudeEnv {
	t.Helper()
	pool := testpg.NewAppPool(t, 4)
	st := identity.NewStore(pool)
	e := &claudeEnv{mcpEnv: mcpEnv{pool: pool}, started: make(chan struct{}, 4)}
	runner := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Runner-Token") != "runner-secret" {
			http.Error(w, `{"error":"unauthorized"}`, 401)
			return
		}
		if r.URL.Path == "/health" {
			_, _ = w.Write([]byte(`{"configured":true}`))
			return
		}
		var body struct {
			Messages []runnerMessage `json:"messages"`
			Model    string          `json:"model"`
			MCP      struct{ URL, Token string }
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		var caps, name string
		err := pool.QueryRow(r.Context(), `SELECT capabilities::text, name FROM mcp_tokens WHERE token_hash=$1 AND expires_at < now() + interval '16 minutes'`,
			hashMCPToken(body.MCP.Token)).Scan(&caps, &name)
		if err != nil || name != "claude-chat" || !strings.Contains(caps, "workbooks:write") || body.MCP.URL != "http://mcp:3100/sse" {
			http.Error(w, `{"error":"bad mcp token"}`, 422)
			return
		}
		e.turns.Add(1)
		if gate != nil {
			e.started <- struct{}{}
			<-gate
		}
		last := body.Messages[len(body.Messages)-1].Content
		_, _ = w.Write([]byte(`{"type":"text","text":"echo:` + last + `"}` + "\n" +
			`{"type":"tool","name":"list_signals","input":{}}` + "\n" +
			`{"type":"result","is_error":false,"num_turns":1,"cost_usd":0.1,"usage":{"input_tokens":100000,"output_tokens":10000,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}}` + "\n"))
	}))
	t.Cleanup(runner.Close)
	r := httpx.NewRouter()
	r.Use(httpx.RequestID(), audit.Middleware(pool, nil))
	RegisterClaudeCode(r, Deps{Pool: pool, Signer: testSigner, Identity: st, Config: config.APIConfig{
		ClaudeRunnerURL: runner.URL, ClaudeRunnerToken: "runner-secret", ClaudeMCPURL: "http://mcp:3100/sse", ClaudeMaxTurnUSD: maxTurn}})
	e.env = env{h: r.Handler(), st: st}
	return e
}

// adminWS sets up ws with an admin and registers cleanup of the Claude Code rows.
func (e *claudeEnv) adminWS(t *testing.T, ws, name string) map[string]string {
	t.Helper()
	_, hdr := e.admin(t, ws, name)
	t.Cleanup(func() {
		c := context.Background()
		_ = tenancy.InWorkspace(c, e.pool, ws, func(tx pgx.Tx) error {
			for _, q := range []string{`DELETE FROM chat_messages WHERE workspace_id=$1`, `DELETE FROM chat_conversations WHERE workspace_id=$1`,
				`DELETE FROM workspace_settings WHERE workspace_id=$1`, `DELETE FROM llm_usage_daily WHERE workspace_id=$1`} {
				if _, err := tx.Exec(c, q, ws); err != nil {
					return err
				}
			}
			return nil
		})
	})
	return hdr
}

func (e *claudeEnv) json(t *testing.T, method, path, body string, hdr map[string]string) (int, map[string]any) {
	t.Helper()
	rec, _ := e.do(method, path, "application/json", body, hdr)
	var m map[string]any
	_ = json.Unmarshal(rec.Body.Bytes(), &m)
	return rec.Code, m
}

func TestClaudeSettingsPerWorkspace(t *testing.T) {
	e := newClaudeEnv(t)
	a := e.adminWS(t, "ws-claude-a", "claude_admin_a")
	b := e.adminWS(t, "ws-claude-b", "claude_admin_b")

	code, m := e.json(t, "GET", "/api/settings/ai-mode", "", a)
	if code != 200 || m["mode"] != "provider" || m["model"] != "claude-sonnet-5-5" || m["effort"] != "medium" ||
		m["monthly_budget_usd"] != 20.0 || m["runner_configured"] != true || m["month_cost_usd"] != 0.0 || len(m["models"].([]any)) != 4 {
		t.Fatalf("defaults: %d %v", code, m)
	}
	code, m = e.json(t, "PUT", "/api/settings/ai-mode", `{"mode":"claude_code","model":"claude-opus-5-5","effort":"high","monthly_budget_usd":5}`, a)
	if code != 200 || m["mode"] != "claude_code" || m["model"] != "claude-opus-5-5" || m["effort"] != "high" || m["monthly_budget_usd"] != 5.0 {
		t.Fatalf("put: %d %v", code, m)
	}
	for _, bad := range []string{`{"mode":"x"}`, `{"model":"gpt"}`, `{"effort":"huge"}`, `{"monthly_budget_usd":10001}`, `{"monthly_budget_usd":-1}`, `{"nope":1}`, `[`} {
		if code, _ := e.json(t, "PUT", "/api/settings/ai-mode", bad, a); code != 422 {
			t.Errorf("%s: %d want 422", bad, code)
		}
	}
	// Workspace B is untouched by A's settings.
	if _, m = e.json(t, "GET", "/api/settings/ai-mode", "", b); m["mode"] != "provider" || m["model"] != "claude-sonnet-5-5" {
		t.Fatalf("cross-workspace leak: %v", m)
	}
	// A non-admin member may read but not write.
	e.seed(t, "claude_editor_a", pythonHash, true, "user", false)
	u := e.mustUserByName(t, "claude_editor_a")
	e.member(t, "ws-claude-a", u.ID, "editor")
	ed := bearer("claude_editor_a")
	ed["X-Workspace-Id"] = "ws-claude-a"
	if code, m = e.json(t, "GET", "/api/settings/ai-mode", "", ed); code != 200 || m["mode"] != "claude_code" {
		t.Fatalf("editor get: %d %v", code, m)
	}
	if code, _ = e.json(t, "PUT", "/api/settings/ai-mode", `{"mode":"provider"}`, ed); code != 403 {
		t.Fatalf("editor put: %d want 403", code)
	}
	// Connect Claude is admin only; the fake runner has no /auth routes, so an admin gets its 404 passed through.
	for _, c := range [][2]string{{"GET", "/api/claude/connection"}, {"POST", "/api/claude/connection/start"},
		{"POST", "/api/claude/connection/code"}, {"DELETE", "/api/claude/connection"}} {
		if code, _ := e.json(t, c[0], c[1], `{"code":"x"}`, ed); code != 403 {
			t.Fatalf("editor %s %s: %d want 403", c[0], c[1], code)
		}
	}
	if code, _ := e.json(t, "POST", "/api/claude/connection/start", "", a); code == 403 {
		t.Fatal("admin must pass the role gate")
	}
}

func sseEvents(t *testing.T, body string) []map[string]any {
	t.Helper()
	var out []map[string]any
	for _, frame := range strings.Split(strings.TrimSpace(body), "\n\n") {
		data := strings.TrimPrefix(frame, "data: ")
		if data == "[DONE]" {
			out = append(out, map[string]any{"done": true})
			continue
		}
		var m map[string]any
		if err := json.Unmarshal([]byte(data), &m); err != nil {
			t.Fatalf("frame %q: %v", frame, err)
		}
		out = append(out, m)
	}
	return out
}

func TestClaudeTurnModeBudgetAndHappyPath(t *testing.T) {
	e := newClaudeEnv(t)
	a := e.adminWS(t, "ws-claude-t", "claude_turn_admin")
	other := e.adminWS(t, "ws-claude-o", "claude_turn_other")

	if code, m := e.json(t, "POST", "/api/claude/turn", `{"message":"hi"}`, a); code != 409 || m["detail"] != "AI mode is not Claude Code" {
		t.Fatalf("mode gate: %d %v", code, m)
	}
	if code, _ := e.json(t, "PUT", "/api/settings/ai-mode", `{"mode":"claude_code","model":"claude-sonnet-5-5","monthly_budget_usd":0.5}`, a); code != 200 {
		t.Fatal("put")
	}
	if code, _ := e.json(t, "POST", "/api/claude/turn", `{"message":""}`, a); code != 422 {
		t.Fatalf("empty message: %d", code)
	}

	rec, _ := e.do("POST", "/api/claude/turn", "application/json", `{"message":"hello"}`, a)
	if rec.Code != 200 || !strings.HasPrefix(rec.Header().Get("Content-Type"), "text/event-stream") {
		t.Fatalf("turn: %d %s", rec.Code, rec.Body.String())
	}
	ev := sseEvents(t, rec.Body.String())
	if len(ev) != 5 || ev[1]["content"] != "echo:hello" || ev[2]["tool_call"] == nil || ev[4]["done"] != true {
		t.Fatalf("events: %v", ev)
	}
	conv, _ := ev[0]["conversation_id"].(string)
	u := ev[3]["usage"].(map[string]any)
	// sonnet: 100k in * $2/M + 10k out * $10/M = $0.30
	if u["cost_usd"] != 0.3 || u["month_cost_usd"] != 0.3 || u["monthly_budget_usd"] != 0.5 || u["model"] != "claude-sonnet-5-5" || u["input_tokens"] != 100000.0 {
		t.Fatalf("usage: %v", u)
	}

	var nMsgs, calls int
	_ = tenancy.InWorkspace(context.Background(), e.pool, "ws-claude-t", func(tx pgx.Tx) error {
		_ = tx.QueryRow(context.Background(), `SELECT count(*) FROM chat_messages WHERE conversation_id=$1`, conv).Scan(&nMsgs)
		return tx.QueryRow(context.Background(), `SELECT calls FROM llm_usage_daily WHERE workspace_id=$1 AND provider='claude-code'`, "ws-claude-t").Scan(&calls)
	})
	if nMsgs != 2 || calls != 1 {
		t.Fatalf("stored messages=%d usage calls=%d", nMsgs, calls)
	}

	// Another workspace cannot continue this conversation.
	if code, _ := e.json(t, "PUT", "/api/settings/ai-mode", `{"mode":"claude_code"}`, other); code != 200 {
		t.Fatal("put other")
	}
	if code, _ := e.json(t, "POST", "/api/claude/turn", `{"message":"x","conversation_id":"`+conv+`"}`, other); code != 404 {
		t.Fatalf("cross-workspace conversation: %d want 404", code)
	}

	// Second turn continues the conversation and pushes the month to $0.60.
	rec, _ = e.do("POST", "/api/claude/turn", "application/json", `{"message":"again","conversation_id":"`+conv+`"}`, a)
	ev = sseEvents(t, rec.Body.String())
	if ev[0]["conversation_id"] != conv || ev[3]["usage"].(map[string]any)["month_cost_usd"] != 0.6 {
		t.Fatalf("second turn: %v", ev)
	}
	_, m := e.json(t, "GET", "/api/settings/ai-mode", "", a)
	if m["month_cost_usd"] != 0.6 {
		t.Fatalf("month cost: %v", m)
	}
	// $0.60 >= $0.50: budget reached.
	if code, m := e.json(t, "POST", "/api/claude/turn", `{"message":"more"}`, a); code != 402 || m["detail"] != "Monthly Claude budget reached" {
		t.Fatalf("budget: %d %v", code, m)
	}
	if e.turns.Load() != 2 {
		t.Fatalf("runner turns %d", e.turns.Load())
	}
}

// TestClaudeTurnBudgetReservation: with a $1.50 budget and $1 reserved per turn, a second turn is refused while
// the first is in flight, and settlement leaves the month at actual spend with no open reservation.
func TestClaudeTurnBudgetReservation(t *testing.T) {
	gate := make(chan struct{})
	e := newClaudeEnvWith(t, 1, gate)
	a := e.adminWS(t, "ws-claude-r", "claude_reserve_admin")
	if code, _ := e.json(t, "PUT", "/api/settings/ai-mode", `{"mode":"claude_code","model":"claude-sonnet-5-5","monthly_budget_usd":1.5}`, a); code != 200 {
		t.Fatal("put")
	}
	done := make(chan int)
	go func() {
		rec, _ := e.do("POST", "/api/claude/turn", "application/json", `{"message":"first"}`, a)
		done <- rec.Code
	}()
	<-e.started
	if code, m := e.json(t, "POST", "/api/claude/turn", `{"message":"second"}`, a); code != 402 || m["detail"] != "Monthly Claude budget reached" {
		close(gate)
		t.Fatalf("concurrent turn: %d %v want 402", code, m)
	}
	if _, m := e.json(t, "GET", "/api/settings/ai-mode", "", a); m["month_cost_usd"] != 0.0 {
		t.Fatalf("month cost during turn shows reservation: %v", m["month_cost_usd"])
	}
	close(gate)
	if code := <-done; code != 200 {
		t.Fatalf("first turn: %d", code)
	}
	if _, m := e.json(t, "GET", "/api/settings/ai-mode", "", a); m["month_cost_usd"] != 0.3 {
		t.Fatalf("month cost after settlement: %v want 0.3", m["month_cost_usd"])
	}
	var reserved string
	_ = tenancy.InWorkspace(context.Background(), e.pool, "ws-claude-r", func(tx pgx.Tx) error {
		return tx.QueryRow(context.Background(), `SELECT value FROM workspace_settings WHERE workspace_id=$1 AND key LIKE 'ai_reserved_%'`, "ws-claude-r").Scan(&reserved)
	})
	if reserved != "0" {
		t.Fatalf("open reservation after settlement: %q", reserved)
	}
	if e.turns.Load() != 1 {
		t.Fatalf("runner turns %d want 1", e.turns.Load())
	}
}
