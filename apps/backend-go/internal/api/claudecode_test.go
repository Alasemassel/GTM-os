package api

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/config"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/ssestream"
)

func TestClaudeCostMicroUSD(t *testing.T) {
	sonnet, _ := findClaudeModel("claude-sonnet-5-5")
	haiku, _ := findClaudeModel("claude-haiku-4-5")
	for _, tc := range []struct {
		m    claudeModel
		u    claudeUsage
		want int64
	}{
		{sonnet, claudeUsage{InputTokens: 1_000_000}, 2_000_000},
		{sonnet, claudeUsage{OutputTokens: 1000}, 10_000},
		{sonnet, claudeUsage{CacheReadInputTokens: 1000, CacheCreationInputTokens: 1000}, 200 + 2500},
		{haiku, claudeUsage{InputTokens: 3, OutputTokens: 1}, 8},
		{haiku, claudeUsage{}, 0},
	} {
		if got := costMicroUSD(tc.m, tc.u); got != tc.want {
			t.Errorf("%s %+v: got %d want %d", tc.m.ID, tc.u, got, tc.want)
		}
	}
	if haiku.SupportsEffort {
		t.Error("haiku must not support effort")
	}
	if got := aiCostKey(time.Date(2026, 3, 31, 23, 0, 0, 0, time.FixedZone("x", -5*3600))); got != "ai_cost_2026-04" {
		t.Errorf("cost key uses UTC month: %s", got)
	}
}

func TestAIPatchValidate(t *testing.T) {
	s := func(v string) *string { return &v }
	f := func(v float64) *float64 { return &v }
	for _, tc := range []struct {
		p  aiPatch
		ok bool
	}{
		{aiPatch{}, true},
		{aiPatch{Mode: s("claude_code"), Model: s("claude-opus-5-5"), Effort: s("xhigh"), BudgetUSD: f(0)}, true},
		{aiPatch{BudgetUSD: f(10000)}, true},
		{aiPatch{Mode: s("openai")}, false},
		{aiPatch{Model: s("gpt-9")}, false},
		{aiPatch{Effort: s("extreme")}, false},
		{aiPatch{BudgetUSD: f(-1)}, false},
		{aiPatch{BudgetUSD: f(10000.01)}, false},
	} {
		if got := tc.p.validate() == ""; got != tc.ok {
			t.Errorf("%+v: ok=%v want %v", tc.p, got, tc.ok)
		}
	}
}

func fakeRunnerRoutes(t *testing.T, status int, body string) *claudeRoutes {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Runner-Token") != "tok-123" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
	}))
	t.Cleanup(srv.Close)
	return newClaudeRoutes(Deps{Config: config.APIConfig{ClaudeRunnerURL: srv.URL, ClaudeRunnerToken: "tok-123"}})
}

func runFake(t *testing.T, h *claudeRoutes) (runnerResult, string) {
	t.Helper()
	rec := httptest.NewRecorder()
	sw, err := ssestream.New(rec, nil)
	if err != nil {
		t.Fatal(err)
	}
	res := h.callRunner(context.Background(), map[string]any{"messages": []any{}}, sw)
	return res, rec.Body.String()
}

func TestClaudeRunnerNDJSONToSSE(t *testing.T) {
	h := fakeRunnerRoutes(t, 200, `{"type":"reasoning","text":"plan"}
{"type":"text","text":"Hel"}
{"type":"tool","name":"list_signals","input":{"limit":5}}

not json
{"type":"text","text":"lo"}
{"type":"result","is_error":false,"num_turns":2,"cost_usd":0.01,"usage":{"input_tokens":10,"output_tokens":4,"cache_read_input_tokens":2,"cache_creation_input_tokens":1}}
`)
	res, out := runFake(t, h)
	want := `data: {"reasoning": "plan"}

data: {"content": "Hel"}

data: {"tool_call": {"name": "list_signals", "args": {"limit": 5}}}

data: {"content": "lo"}

`
	if out != want {
		t.Fatalf("sse:\n%q\nwant\n%q", out, want)
	}
	if res.text != "Hello" || res.usage != (claudeUsage{10, 4, 2, 1}) {
		t.Fatalf("result %+v", res)
	}
}

func TestClaudeRunnerErrors(t *testing.T) {
	for _, tc := range []struct {
		status int
		body   string
		want   string
	}{
		{429, `{"error":"rate limited"}`, `{"error": "rate limited"}`},
		{503, `oops`, `{"error": "Claude runner error (503)"}`},
		{200, `{"type":"result","is_error":true,"error":"boom","usage":{}}`, `{"error": "boom"}`},
		{200, `{"type":"text","text":"x"}`, `{"error": "Claude runner ended the turn early"}`},
	} {
		_, out := runFake(t, fakeRunnerRoutes(t, tc.status, tc.body))
		if !strings.Contains(out, tc.want) {
			t.Errorf("%d %s: got %q", tc.status, tc.body, out)
		}
	}
}

func TestClaudeRunnerUnsetIsNotConfigured(t *testing.T) {
	h := newClaudeRoutes(Deps{})
	if h.client != nil || h.runnerConfigured(context.Background()) {
		t.Fatal("no runner URL must mean not configured")
	}
}

func TestClaudeOverBudget(t *testing.T) {
	for _, c := range []struct {
		cost, reserved int64
		budget         float64
		want           bool
	}{
		{0, 1_000_000, 1.5, false},       // first $1 reservation fits
		{0, 2_000_000, 1.5, true},        // a second one does not
		{300_000, 1_000_000, 1.5, false}, // after settlement at $0.30 actual
		{500_000, 1_000_000, 1.5, false}, // exactly at budget is allowed
		{500_001, 1_000_000, 1.5, true},  // one micro-USD over
		{0, 1_000_000, 0, true},          // zero budget refuses everything
	} {
		if got := overBudget(c.cost, c.reserved, c.budget); got != c.want {
			t.Errorf("overBudget(%d, %d, %v) = %v want %v", c.cost, c.reserved, c.budget, got, c.want)
		}
	}
}
