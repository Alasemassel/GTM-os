package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/config"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
)

func TestWasatAgentsPassesOnlyAllowlistedPaths(t *testing.T) {
	var hits []string
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != "localhost" {
			t.Errorf("Host %q, want localhost", r.Host)
		}
		hits = append(hits, r.Method+" "+r.URL.RequestURI())
		w.WriteHeader(http.StatusAccepted)
		_, _ = w.Write([]byte(`{"ok":true}`))
	}))
	defer up.Close()
	h := wasatAgents{base: up.URL, public: "http://localhost:8010", client: up.Client()}

	cases := []struct {
		name, agent, kind string
		call              func(http.ResponseWriter, *http.Request)
		code              int
		upstream          string
	}{
		{"status", "", "", h.status, 202, "GET /api/agents/status"},
		{"run msa", "msa", "", h.run, 202, "POST /api/agents/msa/run"},
		{"run unknown", "../admin", "", h.run, 404, ""},
		{"orgs mosque", "", "mosque", h.orgs, 202, "GET /api/outreach/mosque/orgs"},
		{"orgs unknown", "", "x?y=1", h.orgs, 404, ""},
		{"events", "", "", h.events, 202, "GET /api/conferences/board"},
		{"runs radar", "radar", "", h.runs, 202, "GET /api/runs"},
		{"runs mosque", "mosque", "", h.runs, 202, "GET /api/outreach/mosque/searches"},
		{"runs unknown", "x", "", h.runs, 404, ""},
	}
	for _, c := range cases {
		hits = nil
		req := httptest.NewRequest("GET", "/api/wasat-agents/x?extra=1", nil)
		req.SetPathValue("agent", c.agent)
		req.SetPathValue("kind", c.kind)
		rec := httptest.NewRecorder()
		c.call(rec, req)
		if rec.Code != c.code {
			t.Errorf("%s: code %d, want %d (%s)", c.name, rec.Code, c.code, rec.Body.String())
		}
		got := strings.Join(hits, ",")
		if got != c.upstream {
			t.Errorf("%s: upstream %q, want %q", c.name, got, c.upstream)
		}
	}
}

func TestWasatAgentsUpstreamDownIs502(t *testing.T) {
	up := httptest.NewServer(http.NotFoundHandler())
	up.Close()
	h := wasatAgents{base: up.URL, client: http.DefaultClient}
	rec := httptest.NewRecorder()
	h.status(rec, httptest.NewRequest("GET", "/api/wasat-agents/status", nil))
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("code %d", rec.Code)
	}
}

func TestWasatAgentsUnsetURLRegistersNothing(t *testing.T) {
	r := httpx.NewRouter()
	RegisterWasatAgents(r, Deps{Config: config.APIConfig{}})
	rec := httptest.NewRecorder()
	r.Handler().ServeHTTP(rec, httptest.NewRequest("GET", "/api/wasat-agents/status", nil))
	if rec.Code != http.StatusNotFound {
		t.Fatalf("code %d", rec.Code)
	}
}

// Registering with a URL set must not panic on overlapping patterns (it did once: {agent}/runs vs orgs/{kind}).
func TestWasatAgentsRoutesRegister(t *testing.T) {
	r := httpx.NewRouter()
	RegisterWasatAgents(r, Deps{Config: config.APIConfig{WasatAgentsURL: "http://wasat-agents:8000"}})
}
