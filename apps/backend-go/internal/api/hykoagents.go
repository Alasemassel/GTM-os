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

// hyko-agents (the research agents engine, apps/agents) is a separate service on the internal network. These routes
// pass a fixed, allowlisted set of its endpoints through, so the browser never talks to it and no path or query from
// the request reaches it. Unset HYKO_AGENTS_URL leaves the routes unregistered (404), which hides the section.

// hykoAgentIDs are the agents the engine runs (hibernate.py AgentId).
var hykoAgentIDs = map[string]bool{"radar": true, "linkedin": true, "starter": true, "content": true, "conferences": true}

// hykoRunPaths maps each agent to its run history in the engine (latest first, with progress and notes).
var hykoRunPaths = map[string]string{
	"radar": "/api/runs", "linkedin": "/api/linkedin/searches", "starter": "/api/outreach/starter/searches",
	"content": "/api/content/searches", "conferences": "/api/conferences/searches",
}

// hykoOrgKinds are the outreach finders whose organizations can be read.
var hykoOrgKinds = map[string]bool{"starter": true}

const hykoMaxBody = 8 << 20 // 8 MiB: org lists stay far below this

type hykoAgents struct {
	base, public string
	client       *http.Client
}

// RegisterHykoAgents registers /api/hyko-agents/* when HYKO_AGENTS_URL is set.
func RegisterHykoAgents(r *httpx.Router, d Deps) {
	if d.Config.HykoAgentsURL == "" {
		return
	}
	u, err := url.Parse(d.Config.HykoAgentsURL)
	if err != nil || u.Host == "" {
		return
	}
	// Operator-configured target only: its exact host:port skips the private-address block.
	allow := append(append([]string(nil), d.Config.EgressAllowHosts...), u.Host)
	client := egress.NewOperatorClient(allow)
	client.Timeout = 30 * time.Second
	h := hykoAgents{base: d.Config.HykoAgentsURL, public: d.Config.HykoAgentsPublicURL, client: client}
	authn := identity.Authenticate(d.Signer, d.Identity)
	read := []httpx.Middleware{authn, identity.Workspace(d.Identity)}
	write := []httpx.Middleware{authn, identity.Workspace(d.Identity), identity.RequireRole("tables.write", "editor", "admin")}
	r.Handle("GET /api/hyko-agents/status", http.HandlerFunc(h.status), read...)
	r.Handle("POST /api/hyko-agents/{agent}/run", http.HandlerFunc(h.run), write...)
	r.Handle("PUT /api/hyko-agents/{agent}/pause", http.HandlerFunc(h.pause), write...)
	r.Handle("DELETE /api/hyko-agents/{agent}/pause", http.HandlerFunc(h.pause), write...)
	r.Handle("GET /api/hyko-agents/runs/{agent}", http.HandlerFunc(h.runs), read...)
	r.Handle("GET /api/hyko-agents/orgs/{kind}", http.HandlerFunc(h.orgs), read...)
	r.Handle("GET /api/hyko-agents/events", http.HandlerFunc(h.events), read...)
	registerAgentViews(r, h, read, write)
	var imports *hykoImporter
	if d.Pool != nil {
		imports = newHykoImporter(h, d)
		go imports.loop()
	}
	if ai := registerAgentsAI(r, d, imports); ai != nil {
		r.Handle("POST /api/hyko-agents/{agent}/chat", http.HandlerFunc(h.chatWith(ai)), write...)
	}
}

func (h hykoAgents) status(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("X-Hyko-Agents-UI", h.public)
	h.pass(w, r.Context(), http.MethodGet, "/api/agents/status")
}

func (h hykoAgents) run(w http.ResponseWriter, r *http.Request) {
	agent := r.PathValue("agent")
	if !hykoAgentIDs[agent] {
		httpx.Detail(w, http.StatusNotFound, "Unknown agent")
		return
	}
	h.pass(w, r.Context(), http.MethodPost, "/api/agents/"+agent+"/run")
}

// pause stops (PUT) or resumes (DELETE) an agent's own schedule and its Run button: the engine's hibernation.
func (h hykoAgents) pause(w http.ResponseWriter, r *http.Request) {
	agent := r.PathValue("agent")
	if !hykoAgentIDs[agent] {
		httpx.Detail(w, http.StatusNotFound, "Unknown agent")
		return
	}
	h.pass(w, r.Context(), r.Method, "/api/agents/"+agent+"/hibernate")
}

func (h hykoAgents) runs(w http.ResponseWriter, r *http.Request) {
	path, ok := hykoRunPaths[r.PathValue("agent")]
	if !ok {
		httpx.Detail(w, http.StatusNotFound, "Unknown agent")
		return
	}
	h.pass(w, r.Context(), http.MethodGet, path)
}

func (h hykoAgents) orgs(w http.ResponseWriter, r *http.Request) {
	kind := r.PathValue("kind")
	if !hykoOrgKinds[kind] {
		httpx.Detail(w, http.StatusNotFound, "Unknown organization kind")
		return
	}
	h.pass(w, r.Context(), http.MethodGet, "/api/outreach/"+kind+"/orgs")
}

func (h hykoAgents) events(w http.ResponseWriter, r *http.Request) {
	h.pass(w, r.Context(), http.MethodGet, "/api/conferences/board")
}

// pass calls one fixed engine path and copies its status and JSON body back.
func (h hykoAgents) pass(w http.ResponseWriter, ctx context.Context, method, path string) {
	req, err := http.NewRequestWithContext(ctx, method, h.base+path, nil)
	if err != nil {
		httpx.Detail(w, http.StatusBadGateway, "Agents service unavailable")
		return
	}
	req.Header.Set("Accept", "application/json")
	// The engine's local mode refuses any Host but localhost (its guard against DNS rebinding in a browser).
	// This is a fixed server-to-server call on the internal network, so it names itself as local.
	req.Host = "localhost"
	resp, err := h.client.Do(req)
	if err != nil {
		httpx.Detail(w, http.StatusBadGateway, "Agents service unavailable")
		return
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, hykoMaxBody+1))
	if err != nil || len(body) > hykoMaxBody {
		httpx.Detail(w, http.StatusBadGateway, "Agents service response too large or unreadable")
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(body)
}
