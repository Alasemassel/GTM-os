package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestClaudePromptAndToolCalls(t *testing.T) {
	body := map[string]any{
		"messages": []any{
			map[string]any{"role": "system", "content": "You group complaints."},
			map[string]any{"role": "user", "content": "Read Acme's reviews."},
			map[string]any{"role": "assistant", "content": "", "tool_calls": []any{map[string]any{
				"id": "call_1", "type": "function", "function": map[string]any{"name": "search_web", "arguments": `{"query":"Acme complaints"}`},
			}}},
			map[string]any{"role": "tool", "tool_call_id": "call_1", "content": []any{map[string]any{"type": "text", "text": "No results."}}},
		},
		"tools": []any{map[string]any{"type": "function", "function": map[string]any{
			"name": "search_web", "description": "Search the web.", "parameters": map[string]any{"type": "object"},
		}}},
	}
	system, prompt, tools := claudePrompt(body)
	if !strings.HasPrefix(system, "You group complaints.") || !strings.Contains(system, "- search_web: Search the web.") || !strings.Contains(system, `"tool_call"`) {
		t.Fatalf("system: %q", system)
	}
	for _, want := range []string{"User: Read Acme's reviews.", `Assistant called the tool search_web with {"query":"Acme complaints"}`, "Tool result:\nNo results."} {
		if !strings.Contains(prompt, want) {
			t.Fatalf("prompt lacks %q: %q", want, prompt)
		}
	}
	if len(tools) != 1 || tools[0] != "search_web" {
		t.Fatalf("tools: %v", tools)
	}

	if _, p, _ := claudePrompt(map[string]any{"messages": []any{map[string]any{"role": "user", "content": "Sort these."}}}); p != "Sort these." {
		t.Fatalf("single prompt: %q", p)
	}

	name, args, ok := toolCallFrom("Let me look.\n{\"tool_call\": {\"name\": \"search_web\", \"arguments\": {\"query\": \"Acme\"}}}", tools)
	if !ok || name != "search_web" || args != `{"query": "Acme"}` {
		t.Fatalf("tool call: %v %q %q", ok, name, args)
	}
	for _, reply := range []string{`[{"n": 1}]`, `{"tool_call": {"name": "rm_rf", "arguments": {}}}`, `{"tool_call": broken`} {
		if _, _, ok := toolCallFrom(reply, tools); ok {
			t.Fatalf("not a tool call: %q", reply)
		}
	}
	if _, _, ok := toolCallFrom(`{"tool_call": {"name": "search_web"}}`, nil); ok {
		t.Fatal("no tools offered: never a tool call")
	}
}

func TestAgentsFinishedRoute(t *testing.T) {
	a := agentsAI{d: Deps{}}
	a.d.Config.ClaudeRunnerToken = "tok"
	for _, c := range []struct {
		auth, body string
		code       int
	}{
		{"", `{"agent":"starter"}`, http.StatusUnauthorized},
		{"Bearer nope", `{"agent":"starter"}`, http.StatusUnauthorized},
		{"Bearer tok", `{"agent":"../admin"}`, http.StatusUnprocessableEntity},
		{"Bearer tok", `{"agent":"starter"}`, http.StatusAccepted},
	} {
		req := httptest.NewRequest("POST", "/internal/agents/v1/finished", strings.NewReader(c.body))
		if c.auth != "" {
			req.Header.Set("Authorization", c.auth)
		}
		rec := httptest.NewRecorder()
		a.finished(rec, req)
		if rec.Code != c.code {
			t.Errorf("%q %s: %d, want %d", c.auth, c.body, rec.Code, c.code)
		}
	}
}
