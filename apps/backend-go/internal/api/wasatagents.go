package api

import (
	"context"
	"io"
	"net/http"
	"net/url"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/egress"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/identity"
)

// wasat-agents (Issue Radar) is a separate service on the internal network. These routes pass a fixed,
// allowlisted set of its endpoints through, so the browser never talks to it and no path or query from the
// request reaches it. Unset WASAT_AGENTS_URL leaves the routes unregistered (404), which hides the section.

// wasatAgentIDs are the agents Issue Radar runs (hibernate.py AgentId).
var wasatAgentIDs = map[string]bool{"radar": true, "screen": true, "conferences": true, "content": true, "msa": true, "mosque": true}

// wasatRunPaths maps each agent to its run history in Issue Radar (latest first, with progress and notes).
var wasatRunPaths = map[string]string{
	"radar": "/api/runs", "screen": "/api/screen/runs", "conferences": "/api/conferences/searches",
	"content": "/api/content/searches", "msa": "/api/outreach/msa/searches", "mosque": "/api/outreach/mosque/searches",
}

// wasatOrgKinds are the outreach finders whose organizations can be read.
var wasatOrgKinds = map[string]bool{"msa": true, "mosque": true}

const wasatMaxBody = 8 << 20 // 8 MiB: org lists stay far below this

type wasatAgents struct {
	base, public string
	client       *http.Client
}

// RegisterWasatAgents registers /api/wasat-agents/* when WASAT_AGENTS_URL is set.
func RegisterWasatAgents(r *httpx.Router, d Deps) {
	if d.Config.WasatAgentsURL == "" {
		return
	}
	u, err := url.Parse(d.Config.WasatAgentsURL)
	if err != nil || u.Host == "" {
		return
	}
	// Operator-configured target only: its exact host:port skips the private-address block.
	allow := append(append([]string(nil), d.Config.EgressAllowHosts...), u.Host)
	client := egress.NewOperatorClient(allow)
	client.Timeout = 30 * time.Second
	h := wasatAgents{base: d.Config.WasatAgentsURL, public: d.Config.WasatAgentsPublicURL, client: client}
	authn := identity.Authenticate(d.Signer, d.Identity)
	read := []httpx.Middleware{authn, identity.Workspace(d.Identity)}
	write := []httpx.Middleware{authn, identity.Workspace(d.Identity), identity.RequireRole("tables.write", "editor", "admin")}
	r.Handle("GET /api/wasat-agents/status", http.HandlerFunc(h.status), read...)
	r.Handle("POST /api/wasat-agents/{agent}/run", http.HandlerFunc(h.run), write...)
	r.Handle("GET /api/wasat-agents/runs/{agent}", http.HandlerFunc(h.runs), read...)
	r.Handle("GET /api/wasat-agents/orgs/{kind}", http.HandlerFunc(h.orgs), read...)
	r.Handle("GET /api/wasat-agents/events", http.HandlerFunc(h.events), read...)
}

func (h wasatAgents) status(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("X-Wasat-Agents-UI", h.public)
	h.pass(w, r.Context(), http.MethodGet, "/api/agents/status")
}

func (h wasatAgents) run(w http.ResponseWriter, r *http.Request) {
	agent := r.PathValue("agent")
	if !wasatAgentIDs[agent] {
		httpx.Detail(w, http.StatusNotFound, "Unknown agent")
		return
	}
	h.pass(w, r.Context(), http.MethodPost, "/api/agents/"+agent+"/run")
}

func (h wasatAgents) runs(w http.ResponseWriter, r *http.Request) {
	path, ok := wasatRunPaths[r.PathValue("agent")]
	if !ok {
		httpx.Detail(w, http.StatusNotFound, "Unknown agent")
		return
	}
	h.pass(w, r.Context(), http.MethodGet, path)
}

func (h wasatAgents) orgs(w http.ResponseWriter, r *http.Request) {
	kind := r.PathValue("kind")
	if !wasatOrgKinds[kind] {
		httpx.Detail(w, http.StatusNotFound, "Unknown organization kind")
		return
	}
	h.pass(w, r.Context(), http.MethodGet, "/api/outreach/"+kind+"/orgs")
}

func (h wasatAgents) events(w http.ResponseWriter, r *http.Request) {
	h.pass(w, r.Context(), http.MethodGet, "/api/conferences/board")
}

// pass calls one fixed Issue Radar path and copies its status and JSON body back.
func (h wasatAgents) pass(w http.ResponseWriter, ctx context.Context, method, path string) {
	req, err := http.NewRequestWithContext(ctx, method, h.base+path, nil)
	if err != nil {
		httpx.Detail(w, http.StatusBadGateway, "Agents service unavailable")
		return
	}
	req.Header.Set("Accept", "application/json")
	// Issue Radar's local mode refuses any Host but localhost (its guard against DNS rebinding in a browser).
	// This is a fixed server-to-server call on the internal network, so it names itself as local. A hosted
	// Issue Radar (ISSUE_RADAR_PASSWORD set) also needs a session, which this proxy does not hold yet.
	req.Host = "localhost"
	resp, err := h.client.Do(req)
	if err != nil {
		httpx.Detail(w, http.StatusBadGateway, "Agents service unavailable")
		return
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, wasatMaxBody+1))
	if err != nil || len(body) > wasatMaxBody {
		httpx.Detail(w, http.StatusBadGateway, "Agents service response too large or unreadable")
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(body)
}
