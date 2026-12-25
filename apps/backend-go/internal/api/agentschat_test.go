package api

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestAgentRunBody(t *testing.T) {
	cases := []struct {
		agent   string
		args    map[string]any
		path    string
		refused string
	}{
		{"starter", nil, "/api/agents/starter/run", ""},
		{"starter", map[string]any{"states": []any{"fr", " gb "}}, "/api/outreach/starter/searches", ""},
		{"starter", map[string]any{"states": []any{"France"}}, "", "two-letter"},
		{"starter", map[string]any{"states": []any{}}, "", "states must list"},
		{"conferences", map[string]any{"countries": []any{"France"}}, "", "together"},
		{"conferences", map[string]any{"countries": []any{"France"}, "date_from": "2027-01-01", "date_to": "2027/12/31"}, "", "YYYY-MM-DD"},
		{"conferences", map[string]any{"countries": []any{"France"}, "date_from": "2027-01-01", "date_to": "2027-12-31"}, "/api/conferences/searches", ""},
		{"content", map[string]any{"audiences": []any{1}, "topics": []any{"ai_agents"}}, "/api/content/searches", ""},
		{"linkedin", map[string]any{"topics": []any{"agents"}}, "", "confirm"},
		{"linkedin", map[string]any{"topics": []any{"agents"}, "confirm": true}, "/api/linkedin/searches", ""},
		{"linkedin", map[string]any{"confirm": true}, "/api/agents/linkedin/run", ""},
		{"radar", map[string]any{"states": []any{"FR"}}, "/api/agents/radar/run", ""}, // radar takes no options
	}
	for _, c := range cases {
		path, body, refused := agentRunBody(c.agent, c.args)
		if path != c.path || (c.refused == "") != (refused == "") || !strings.Contains(refused, c.refused) {
			t.Errorf("%s %v: got %q %v %q", c.agent, c.args, path, body, refused)
		}
		if _, ok := body["confirm"]; ok {
			t.Errorf("%s: confirm must not reach the engine", c.agent)
		}
	}
	_, body, _ := agentRunBody("starter", map[string]any{"states": []any{"fr"}})
	if body["states"].([]any)[0] != "FR" {
		t.Fatalf("states are upper-cased: %v", body)
	}
}

func TestAgentToolsAndActions(t *testing.T) {
	names := func(agent string) string {
		var out []string
		for _, tl := range agentTools(agent) {
			out = append(out, tl.(map[string]any)["function"].(map[string]any)["name"].(string))
		}
		return strings.Join(out, ",")
	}
	if got := names("content"); got != "run_agent,stop_agent,pause_agent,write_draft" {
		t.Fatalf("content tools %q", got)
	}
	if got := names("linkedin"); got != "run_agent,stop_agent,pause_agent" {
		t.Fatalf("linkedin tools %q", got)
	}
	formats := func(agent string) any {
		for _, tl := range agentTools(agent) {
			f := tl.(map[string]any)["function"].(map[string]any)
			if f["name"] == "write_draft" {
				return f["parameters"].(map[string]any)["properties"].(map[string]any)["format"].(map[string]any)["enum"]
			}
		}
		return nil
	}
	if fmt.Sprint(formats("content")) != "[blog video post]" || fmt.Sprint(formats("starter")) != "[email]" ||
		fmt.Sprint(formats("radar")) != "[brief]" || fmt.Sprint(formats("conferences")) != "[plan]" {
		t.Fatalf("draft formats: content %v starter %v radar %v conferences %v", formats("content"), formats("starter"), formats("radar"), formats("conferences"))
	}
	for agent := range hykoAgentIDs {
		if agentAbout[agent] == "" {
			t.Errorf("%s: no chat description", agent)
		}
	}
	if len(agentAbout) != len(hykoAgentIDs) {
		t.Errorf("chat descriptions for unknown agents: %v", agentAbout)
	}

	var hits []string
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits = append(hits, r.Method+" "+r.URL.Path)
		if r.URL.Path == "/api/outreach/starter/searches" && r.Method == http.MethodGet {
			_, _ = w.Write([]byte(`[{"id": 9, "status": "running"}, {"id": 8, "status": "completed"}]`))
			return
		}
		w.WriteHeader(http.StatusAccepted)
		_, _ = w.Write([]byte(`{}`))
	}))
	defer up.Close()
	h := hykoAgents{base: up.URL, client: up.Client()}
	ctx := httptest.NewRequest("GET", "/", nil).Context()
	for _, c := range []struct {
		name string
		args map[string]any
		done string
	}{
		{"run_agent", map[string]any{"states": []any{"FR"}}, "Started a run"},
		{"stop_agent", nil, "Stopped the run"},
		{"pause_agent", map[string]any{"pause": true}, "Paused the agent"},
		{"write_draft", map[string]any{"item_id": 3, "format": "email"}, "Wrote a draft"},
		{"rm", nil, ""},
	} {
		if _, done := h.act(ctx, "starter", c.name, c.args); done != c.done {
			t.Errorf("%s: done %q, want %q", c.name, done, c.done)
		}
	}
	want := "POST /api/outreach/starter/searches,GET /api/outreach/starter/searches,POST /api/outreach/starter/searches/9/stop,PUT /api/agents/starter/hibernate,POST /api/drafts"
	if got := strings.Join(hits, ","); got != want {
		t.Fatalf("engine calls\n got %s\nwant %s", got, want)
	}
}

func TestAgentViewsRebuildBodies(t *testing.T) {
	var hits []string
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b := make([]byte, 512)
		n, _ := r.Body.Read(b)
		hits = append(hits, r.Method+" "+r.URL.RequestURI()+" "+string(b[:n]))
		_, _ = w.Write([]byte(`{}`))
	}))
	defer up.Close()
	h := hykoAgents{base: up.URL, client: up.Client()}
	do := func(call func(http.ResponseWriter, *http.Request), method, body string, vals map[string]string) int {
		req := httptest.NewRequest(method, "/x?period=week", strings.NewReader(body))
		for k, v := range vals {
			req.SetPathValue(k, v)
		}
		rec := httptest.NewRecorder()
		call(rec, req)
		return rec.Code
	}
	codes := []int{
		do(h.view, "GET", "", map[string]string{"view": "decisions"}),
		do(h.view, "GET", "", map[string]string{"view": "../admin"}),
		do(h.weekDecide, "POST", `{"action":"act","extra":1}`, map[string]string{"agent": "radar", "key": "42"}),
		do(h.weekDecide, "POST", `{"action":"nuke"}`, map[string]string{"agent": "radar", "key": "42"}),
		do(h.weekDecide, "POST", `{"action":"exclude"}`, map[string]string{"agent": "radar", "key": "42"}),
		do(h.weekDecide, "POST", `{"action":"act"}`, map[string]string{"agent": "screen", "key": "42"}),
		do(h.seoWrite, "POST", `{"length":800}`, map[string]string{"id": "4"}),
		do(h.seoWrite, "POST", `{}`, map[string]string{"id": "x"}),
		do(h.addCompetitor, "POST", `{"name":"  Relevance   AI ","extra":1}`, nil),
		do(h.addCompetitor, "POST", `{"name":"n8n","kind":"automation"}`, nil),
		do(h.addCompetitor, "POST", `{"name":"","kind":"agent_builder"}`, nil),
		do(h.addCompetitor, "POST", `{"name":"X","kind":"robo"}`, nil),
		do(h.removeCompetitor, "POST", ``, map[string]string{"id": "3"}),
		do(h.removeCompetitor, "POST", ``, map[string]string{"id": "../1"}),
	}
	if want := []int{200, 404, 200, 422, 422, 422, 200, 422, 200, 200, 422, 422, 200, 422}; fmt.Sprint(codes) != fmt.Sprint(want) {
		t.Fatalf("codes %v, want %v", codes, want)
	}
	want := []string{
		"GET /api/decisions?period=week ",
		`POST /api/week/radar/42 {"action":"act"}`,
		`POST /api/seo/posts/4/write {"length":800,"replace":false}`,
		`POST /api/apps {"kind":"agent_builder","name":"Relevance AI"}`,
		`POST /api/apps {"kind":"automation","name":"n8n"}`,
		"DELETE /api/apps/3 ",
	}
	if strings.Join(hits, "\n") != strings.Join(want, "\n") {
		t.Fatalf("engine calls\n%s\nwant\n%s", strings.Join(hits, "\n"), strings.Join(want, "\n"))
	}
}

func TestBestFirst(t *testing.T) {
	raw := []byte(`{"counts": {"new": 3}, "orgs": [{"name": "C", "fit": 3}, {"name": "A", "fit": 5}, {"name": "B", "fit": 4}]}`)
	got := bestFirst(raw, 1000)
	if a, b, c := strings.Index(got, `"A"`), strings.Index(got, `"B"`), strings.Index(got, `"C"`); !(a >= 0 && a < b && b < c) {
		t.Fatalf("not best first: %s", got)
	}
	if !strings.Contains(got, `"counts"`) {
		t.Fatalf("the rest of the reply is kept: %s", got)
	}
	short := bestFirst(raw, 60)
	if !strings.Contains(short, `"A"`) || strings.Contains(short, `"C"`) || !strings.Contains(short, "more finds not shown") {
		t.Fatalf("a short budget keeps the best and counts the rest: %s", short)
	}
	if got := bestFirst([]byte(`[{"q": 1}]`), 100); !strings.Contains(got, `{"q":1}`) {
		t.Fatalf("a bare list works too: %s", got)
	}
}
