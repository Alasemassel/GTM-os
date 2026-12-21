package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/config"
)

func TestClaudeConnectionProxy(t *testing.T) {
	var gotCode string
	runner := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Runner-Token") != "tok-123" {
			http.Error(w, `{"error":"unauthorized"}`, 401)
			return
		}
		switch r.Method + " " + r.URL.Path {
		case "POST /auth/start":
			_, _ = w.Write([]byte(`{"url":"https://claude.ai/oauth/authorize?x=1"}`))
		case "POST /auth/code":
			b := make([]byte, 100)
			n, _ := r.Body.Read(b)
			gotCode = string(b[:n])
			if strings.Contains(gotCode, "good") {
				_, _ = w.Write([]byte(`{"connected":true,"account":"a@b.co"}`))
				return
			}
			http.Error(w, `{"error":"Couldn't log in: That code wasn't accepted"}`, 400)
		case "GET /auth/status":
			http.Error(w, `{"error":"boom"}`, 500)
		default:
			http.Error(w, `{"error":"No Claude login in progress"}`, 409)
		}
	}))
	defer runner.Close()
	h := newClaudeRoutes(Deps{Config: config.APIConfig{ClaudeRunnerURL: runner.URL, ClaudeRunnerToken: "tok-123"}})
	call := func(hf http.HandlerFunc, body string) (int, string) {
		rec := httptest.NewRecorder()
		hf(rec, httptest.NewRequest("POST", "/x", strings.NewReader(body)))
		return rec.Code, rec.Body.String()
	}
	for _, tc := range []struct {
		name string
		hf   http.HandlerFunc
		body string
		code int
		want string
	}{
		{"start", h.connection("POST", "/auth/start", false, ""), "", 200, "https://claude.ai/oauth/authorize?x=1"},
		{"code ok", h.connection("POST", "/auth/code", true, "claude.connect"), `{"code":"good"}`, 200, `"account":"a@b.co"`},
		{"code bad", h.connection("POST", "/auth/code", true, "claude.connect"), `{"code":"bad"}`, 400, "wasn't accepted"},
		{"code not json", h.connection("POST", "/auth/code", true, ""), `nope`, 422, "invalid JSON"},
		{"no pending", h.connection("POST", "/auth/other", false, ""), "", 409, "No Claude login"},
		{"runner fault", h.connection("GET", "/auth/status", false, ""), "", 502, "Claude runner error (500)"},
	} {
		code, out := call(tc.hf, tc.body)
		if code != tc.code || !strings.Contains(out, tc.want) {
			t.Errorf("%s: %d %s", tc.name, code, out)
		}
	}
	if gotCode != `{"code":"bad"}` {
		t.Errorf("code forwarded as %q", gotCode)
	}
	bad := newClaudeRoutes(Deps{Config: config.APIConfig{ClaudeRunnerURL: runner.URL, ClaudeRunnerToken: "wrong"}})
	if code, _ := call(bad.connection("POST", "/auth/start", false, ""), ""); code != 502 {
		t.Errorf("token mismatch: %d want 502", code)
	}
	down := newClaudeRoutes(Deps{Config: config.APIConfig{ClaudeRunnerURL: "http://127.0.0.1:1", ClaudeRunnerToken: "tok-123"}})
	if code, _ := call(down.connection("POST", "/auth/start", false, ""), ""); code != 502 {
		t.Errorf("runner down: %d want 502", code)
	}
	if code, _ := call(newClaudeRoutes(Deps{}).connection("GET", "/auth/status", false, ""), ""); code != 503 {
		t.Errorf("unset: %d want 503", code)
	}
}
