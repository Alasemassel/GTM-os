package api

import (
	"encoding/json"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
)

// The This week, Decisions and SEO pages read a fixed set of the engine's views and take a few actions; like the
// rest of the proxy, only these paths reach the engine, and each action's body is rebuilt from checked fields.

var agentViews = map[string]string{
	"week": "/api/week", "decisions": "/api/decisions",
	"seo-status": "/api/seo/status", "seo-dashboard": "/api/seo/dashboard", "seo-priorities": "/api/seo/priorities",
	"seo-posts": "/api/seo/posts",
}

var (
	weekKey    = regexp.MustCompile(`^[A-Za-z0-9_.:-]{1,64}$`)
	weekAction = map[string]bool{"act": true, "later": true, "drop": true}
	periods    = map[string]bool{"week": true, "year": true, "all": true}
	// competitorKinds are the kinds of app Issues Radar reads complaints about.
	competitorKinds = map[string]bool{"agent_builder": true, "automation": true}
)

func registerAgentViews(r *httpx.Router, h hykoAgents, read, write []httpx.Middleware) {
	r.Handle("GET /api/hyko-agents/views/{view}", http.HandlerFunc(h.view), read...)
	r.Handle("POST /api/hyko-agents/week/{agent}/{key}", http.HandlerFunc(h.weekDecide), write...)
	r.Handle("POST /api/hyko-agents/seo/pulls", http.HandlerFunc(h.seoPull), write...)
	r.Handle("POST /api/hyko-agents/seo/posts/{id}/write", http.HandlerFunc(h.seoWrite), write...)
	// Issues Radar's competitors: the agent builders and automation platforms whose complaints it reads.
	r.Handle("GET /api/hyko-agents/competitors", http.HandlerFunc(h.competitors), read...)
	r.Handle("POST /api/hyko-agents/competitors", http.HandlerFunc(h.addCompetitor), write...)
	r.Handle("POST /api/hyko-agents/competitors/{id}/delete", http.HandlerFunc(h.removeCompetitor), write...)
}

func (h hykoAgents) competitors(w http.ResponseWriter, r *http.Request) {
	code, out, err := h.call(r.Context(), http.MethodGet, "/api/apps", nil)
	relay(w, code, out, err)
}

func (h hykoAgents) addCompetitor(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Name string `json:"name"`
		Kind string `json:"kind"`
	}
	name := ""
	if decodeSmall(r, &in) {
		name = strings.Join(strings.Fields(in.Name), " ")
	}
	if in.Kind == "" {
		in.Kind = "agent_builder"
	}
	if name == "" || len(name) > 100 || !competitorKinds[in.Kind] {
		httpx.Detail(w, http.StatusUnprocessableEntity, "Give the competitor's name (up to 100 characters) and kind agent_builder or automation")
		return
	}
	code, out, err := h.call(r.Context(), http.MethodPost, "/api/apps", map[string]any{"name": name, "kind": in.Kind})
	relay(w, code, out, err)
}

func (h hykoAgents) removeCompetitor(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil || id < 1 {
		httpx.Detail(w, http.StatusUnprocessableEntity, "Unknown app")
		return
	}
	code, out, cerr := h.call(r.Context(), http.MethodDelete, "/api/apps/"+strconv.FormatInt(id, 10), nil)
	if cerr == nil && code == http.StatusNoContent {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	relay(w, code, out, cerr)
}

// relay answers with the engine's status and JSON body.
func relay(w http.ResponseWriter, code int, out []byte, err error) {
	if err != nil {
		httpx.Detail(w, http.StatusBadGateway, "Agents service unavailable")
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_, _ = w.Write(out)
}

func (h hykoAgents) view(w http.ResponseWriter, r *http.Request) {
	path, ok := agentViews[r.PathValue("view")]
	if !ok {
		httpx.Detail(w, http.StatusNotFound, "Unknown view")
		return
	}
	if p := r.URL.Query().Get("period"); p != "" && r.PathValue("view") == "decisions" {
		if !periods[p] {
			httpx.Detail(w, http.StatusUnprocessableEntity, "period must be week, year or all")
			return
		}
		path += "?period=" + p
	}
	code, out, err := h.call(r.Context(), http.MethodGet, path, nil)
	relay(w, code, out, err)
}

// decode reads a small JSON body into v.
func decodeSmall(r *http.Request, v any) bool {
	return json.NewDecoder(io.LimitReader(r.Body, 16<<10)).Decode(v) == nil
}

func (h hykoAgents) weekDecide(w http.ResponseWriter, r *http.Request) {
	agent, key := r.PathValue("agent"), r.PathValue("key")
	var in struct {
		Action string `json:"action"`
	}
	if !hykoAgentIDs[agent] || !weekKey.MatchString(key) || !decodeSmall(r, &in) || !weekAction[in.Action] {
		httpx.Detail(w, http.StatusUnprocessableEntity, "Unknown agent, item or action")
		return
	}
	code, out, err := h.call(r.Context(), http.MethodPost, "/api/week/"+agent+"/"+key, map[string]any{"action": in.Action})
	relay(w, code, out, err)
}

func (h hykoAgents) seoPull(w http.ResponseWriter, r *http.Request) {
	code, out, err := h.call(r.Context(), http.MethodPost, "/api/seo/pulls", nil)
	relay(w, code, out, err)
}

func (h hykoAgents) seoWrite(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	var in struct {
		Length  *int `json:"length"`
		Replace bool `json:"replace"`
	}
	if err != nil || id < 1 || !decodeSmall(r, &in) || (in.Length != nil && (*in.Length < 1 || *in.Length > 10000)) {
		httpx.Detail(w, http.StatusUnprocessableEntity, "Unknown post or length")
		return
	}
	body := map[string]any{"replace": in.Replace}
	if in.Length != nil {
		body["length"] = *in.Length
	}
	code, out, cerr := h.call(r.Context(), http.MethodPost, "/api/seo/posts/"+strconv.FormatInt(id, 10)+"/write", body)
	relay(w, code, out, cerr)
}
