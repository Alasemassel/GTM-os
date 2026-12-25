package api

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/identity"
)

// Agent chat: POST /api/hyko-agents/{agent}/chat talks with one agent on the workspace's AI mode (the same path
// the agents' own model calls take, so OpenRouter and Claude Code both work). Each message, the server gives the
// model that agent's live status, recent runs and latest finds, plus a few actions it may take: start a run (with
// the agent's own choices), stop it, pause or resume it, write a draft from one find. The browser keeps the
// conversation and sends it back each time.

const (
	agentChatMaxMessages = 30
	agentChatMaxRounds   = 4     // model calls per message: actions, then the reply
	agentContextChars    = 14000 // of each context block, so a long list of finds stays one prompt
)

type agentMsg struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

// agentResults is where each agent's latest finds are.
var agentResults = map[string]string{
	"radar": "/api/dashboard", "conferences": "/api/conferences/board", "content": "/api/content/questions",
	"starter": "/api/outreach/starter/orgs", "linkedin": "/api/linkedin/leads",
}

// agentStart is where a run with chosen options starts; without options /api/agents/{agent}/run starts one with
// the schedule's choices.
var agentStart = map[string]string{
	"conferences": "/api/conferences/searches", "content": "/api/content/searches",
	"starter": "/api/outreach/starter/searches", "linkedin": "/api/linkedin/searches",
}

// agentDraftKind is the drafts kind of an agent's finds (drafts are written from one find), and agentDraftFormats
// the formats the engine writes for it (drafts.FORMATS; a content "post" is a LinkedIn post): asking for another is
// refused.
var agentDraftKind = map[string]string{"radar": "issue", "content": "content", "conferences": "conference", "starter": "outreach"}

var agentDraftFormats = map[string][]any{"issue": {"brief"}, "content": {"blog", "video", "post"}, "conference": {"plan"}, "outreach": {"email"}}

// agentExtras are other reads an agent's chat needs: the content audiences and the LinkedIn topics with costs.
var agentExtras = map[string]string{"content": "/api/content/audiences", "linkedin": "/api/linkedin/topics"}

// eventCountries are the countries the events finder searches.
var eventCountries = []string{"France", "United Kingdom", "Germany", "Netherlands", "Belgium", "Spain", "Switzerland", "United States"}

var (
	countryCode = regexp.MustCompile(`^[A-Z]{2}$`)
	isoDate     = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
)

// agentChoices are the options a run of each agent takes, as JSON schema properties.
func agentChoices(agent string) (props map[string]any, required []string) {
	str := func(desc string) map[string]any { return map[string]any{"type": "string", "description": desc} }
	list := func(item, desc string) map[string]any {
		return map[string]any{"type": "array", "items": map[string]any{"type": item}, "description": desc}
	}
	switch agent {
	case "starter":
		// The engine's field keeps its name, states; it holds two-letter ISO country codes.
		return map[string]any{"states": list("string", "Two-letter ISO country codes, like FR, BE, CH, GB or US")}, []string{"states"}
	case "conferences":
		return map[string]any{"date_from": str("YYYY-MM-DD"), "date_to": str("YYYY-MM-DD"),
			"countries": list("string", "Any of: "+strings.Join(eventCountries, ", "))}, []string{"date_from", "date_to", "countries"}
	case "content":
		return map[string]any{"audiences": list("integer", "Audience ids"), "topics": list("string", "Any of: ai_agents, automation, sovereignty")}, []string{"audiences", "topics"}
	case "linkedin":
		return map[string]any{"topics": list("string", "Topic keys"),
			"confirm": map[string]any{"type": "boolean", "description": "true only after the user agreed to the cost"}}, []string{"topics"}
	}
	return nil, nil
}

// agentRunBody checks a run's chosen options and returns the engine path and body; with no options it is the
// default run. A refusal is the reason, for the model to read.
func agentRunBody(agent string, args map[string]any) (path string, body map[string]any, refusal string) {
	props, required := agentChoices(agent)
	body = map[string]any{}
	for k := range props {
		if v, ok := args[k]; ok && k != "confirm" {
			body[k] = v
		}
	}
	if agent == "linkedin" && args["confirm"] != true {
		return "", nil, "Not started: a LinkedIn search spends Apify credit. Tell the user the cost estimate for the topics and ask them to confirm; call run_agent again with confirm true only after they agree."
	}
	if len(body) == 0 {
		return "/api/agents/" + agent + "/run", nil, ""
	}
	for _, k := range required {
		if _, ok := body[k]; !ok {
			return "", nil, "Give " + strings.Join(required, ", ") + " together, or no options for the usual run."
		}
	}
	for _, k := range []string{"date_from", "date_to"} {
		if v, ok := body[k]; ok {
			if s, _ := v.(string); !isoDate.MatchString(s) {
				return "", nil, k + " must be YYYY-MM-DD"
			}
		}
	}
	if v, ok := body["states"]; ok {
		states, _ := v.([]any)
		if len(states) == 0 {
			return "", nil, "states must list country codes"
		}
		for i, s := range states {
			code, _ := s.(string)
			code = strings.ToUpper(strings.TrimSpace(code))
			if !countryCode.MatchString(code) {
				return "", nil, "states must be two-letter ISO country codes, like FR or GB"
			}
			states[i] = code
		}
	}
	return agentStart[agent], body, ""
}

// agentTools are the actions an agent's chat may take, as OpenAI tools.
func agentTools(agent string) []any {
	fn := func(name, desc string, props map[string]any, required []string) any {
		if props == nil {
			props = map[string]any{}
		}
		params := map[string]any{"type": "object", "properties": props}
		if len(required) > 0 {
			params["required"] = required
		}
		return map[string]any{"type": "function", "function": map[string]any{"name": name, "description": desc, "parameters": params}}
	}
	props, _ := agentChoices(agent)
	tools := []any{
		fn("run_agent", "Start a run. With no options it uses the usual choices (the schedule's); give options only when the user asks for specific ones.", props, nil),
		fn("stop_agent", "Stop the run in progress.", nil, nil),
		fn("pause_agent", "Pause (true) or resume (false) the agent: its schedule and its Run button.",
			map[string]any{"pause": map[string]any{"type": "boolean"}}, []string{"pause"}),
	}
	if kind, ok := agentDraftKind[agent]; ok {
		formats := agentDraftFormats[kind]
		tools = append(tools, fn("write_draft", "Write a first draft from one find, by its id from the finds above.", map[string]any{
			"item_id": map[string]any{"type": "integer"},
			"format":  map[string]any{"type": "string", "enum": formats, "description": fmt.Sprintf("The draft this agent writes: one of %v", formats)},
			"length":  map[string]any{"type": "integer", "description": "Words for a post, seconds for a video (optional)"},
		}, []string{"item_id", "format"}))
	}
	return tools
}

// call makes one request to the engine and returns its status and body.
func (h hykoAgents) call(ctx context.Context, method, path string, body any) (int, []byte, error) {
	var rd io.Reader
	if body != nil {
		raw, _ := json.Marshal(body)
		rd = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, h.base+path, rd)
	if err != nil {
		return 0, nil, err
	}
	req.Host = "localhost" // see pass
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := h.client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	out, err := io.ReadAll(io.LimitReader(resp.Body, hykoMaxBody))
	return resp.StatusCode, out, err
}

// read is a GET for the model's context: the body cut to agentContextChars, or a note when it failed.
func (h hykoAgents) read(ctx context.Context, path string) string {
	code, out, err := h.call(ctx, http.MethodGet, path, nil)
	if err != nil || code != http.StatusOK {
		return "(could not be read)"
	}
	if len(out) > agentContextChars {
		return string(out[:agentContextChars]) + " …(cut)"
	}
	return string(out)
}

// bestFirst gives the model an agent's finds within limit characters: the longest list in the reply (orgs, questions,
// events, leads, companies) sorted by fit, highest first, one find per line, the rest of the reply after it. Finds
// that do not fit are counted, not cut mid-way.
func bestFirst(raw []byte, limit int) string {
	var top map[string]any
	var list []any
	key := ""
	if json.Unmarshal(raw, &top) == nil {
		for k, v := range top {
			if l, ok := v.([]any); ok && len(l) > len(list) {
				list, key = l, k
			}
		}
	} else if json.Unmarshal(raw, &list) != nil {
		return string(raw[:min(len(raw), limit)])
	}
	fit := func(v any) float64 {
		m, _ := v.(map[string]any)
		f, _ := m["fit"].(float64)
		return f
	}
	sort.SliceStable(list, func(i, j int) bool { return fit(list[i]) > fit(list[j]) })
	var b strings.Builder
	if key != "" {
		delete(top, key)
		rest, _ := json.Marshal(top)
		if len(rest) < limit/4 {
			b.Write(rest)
			b.WriteString("\n")
		}
	}
	for i, item := range list {
		line, _ := json.Marshal(item)
		if b.Len()+len(line) > limit {
			fmt.Fprintf(&b, "(%d more finds not shown, lower fit)", len(list)-i)
			break
		}
		b.Write(line)
		b.WriteString("\n")
	}
	return b.String()
}

// latestRunID is the id of the agent's newest run (running first when one is), from its run history.
func (h hykoAgents) latestRunID(ctx context.Context, agent string, running bool) (int64, bool) {
	code, out, err := h.call(ctx, http.MethodGet, hykoRunPaths[agent], nil)
	if err != nil || code != http.StatusOK {
		return 0, false
	}
	var runs []struct {
		ID     int64  `json:"id"`
		Status string `json:"status"`
	}
	if json.Unmarshal(out, &runs) != nil {
		return 0, false
	}
	for _, r := range runs {
		if !running || r.Status == "running" {
			return r.ID, true
		}
	}
	return 0, false
}

func (h hykoAgents) agentContext(ctx context.Context, agent string) string {
	var b strings.Builder
	status := h.read(ctx, "/api/agents/status")
	var all struct {
		Agents []map[string]any `json:"agents"`
	}
	if json.Unmarshal([]byte(status), &all) == nil {
		for _, a := range all.Agents {
			if a["agent"] == agent {
				raw, _ := json.Marshal(a)
				status = string(raw)
			}
		}
	}
	fmt.Fprintf(&b, "YOUR STATUS:\n%s\n\nYOUR RECENT RUNS (newest first):\n%s\n\n", status, h.read(ctx, hykoRunPaths[agent]))
	if results := agentResults[agent]; results != "" {
		code, out, err := h.call(ctx, http.MethodGet, results, nil)
		finds := "(could not be read)"
		if err == nil && code == http.StatusOK {
			finds = bestFirst(out, agentContextChars)
		}
		fmt.Fprintf(&b, "YOUR LATEST FINDS (best fit first):\n%s\n\n", finds)
	}
	if extra, ok := agentExtras[agent]; ok {
		fmt.Fprintf(&b, "OPTIONS YOU CAN RUN WITH:\n%s\n\n", h.read(ctx, extra))
	}
	return b.String()
}

func agentSystem(agent, about, context string, today time.Time) string {
	return fmt.Sprintf(`You are the %q agent, one of Hyko's research agents inside GTM OS. %s
You talk with a Hyko team member about your work. When they ask you to run ("run", "go", "start"), call run_agent; with
no specific options it runs with your usual choices. Report progress from your status. Answer questions from your status,
runs and finds below, citing the find's name or link; never invent a find, and say so when the data does not cover the
question. Keep replies short and plain. Today is %s.
Hyko.ai is a no-code AI agent builder by Bigmama: you teach an agent a task in plain language in Learning mode, it works
with its own Hyko Browser, a person approves before anything sends, and it can be self-hosted. Never claim
certifications or results Hyko has not published, and never attack a competitor. Never look up a private person's email
or phone, and never send anything: a person sends.

%s`, agent, about, today.Format("2006-01-02"), context)
}

var agentAbout = map[string]string{
	"radar": "You are Issues Radar: you collect complaints about competing AI agent builders and automation platforms from " +
		"review sites, the web, Reddit and YouTube and group them into issues Hyko could solve as features.",
	"linkedin": "You find people on LinkedIn posting about AI agents or automating their work (leads), and agencies and " +
		"integrators (partners), through Apify, within a spending limit.",
	"starter": "You find prospects for the Hyko Starter Pack, a 6-month guided cohort for independent experts: organisations " +
		"that reach them (freelance and expert networks, professional associations, consulting boutiques) by country, with " +
		"their fit for Hyko.",
	"content":     "You find real questions people ask online, per audience and topic, for blog posts, videos and LinkedIn posts.",
	"conferences": "You find AI, automation and no-code events in France, Europe, the UK and the US.",
}

// act runs one action the model chose and returns what happened, for the model to read.
func (h hykoAgents) act(ctx context.Context, agent, name string, args map[string]any) (result, done string) {
	switch name {
	case "run_agent":
		path, body, refusal := agentRunBody(agent, args)
		if refusal != "" {
			return refusal, ""
		}
		code, out, err := h.call(ctx, http.MethodPost, path, body)
		if err != nil || code >= 300 {
			return fmt.Sprintf("Not started (%d): %s", code, out), ""
		}
		return "Started.", "Started a run"
	case "stop_agent":
		id, ok := h.latestRunID(ctx, agent, true)
		if !ok {
			return "Nothing is running.", ""
		}
		code, out, err := h.call(ctx, http.MethodPost, fmt.Sprintf("%s/%d/stop", hykoRunPaths[agent], id), nil)
		if err != nil || code >= 300 {
			return fmt.Sprintf("Could not stop (%d): %s", code, out), ""
		}
		return "Stopping.", "Stopped the run"
	case "pause_agent":
		method, did := http.MethodDelete, "Resumed"
		if args["pause"] == true {
			method, did = http.MethodPut, "Paused"
		}
		if code, out, err := h.call(ctx, method, "/api/agents/"+agent+"/hibernate", nil); err != nil || code >= 300 {
			return fmt.Sprintf("Could not change it (%d): %s", code, out), ""
		}
		return did + ".", did + " the agent"
	case "write_draft":
		kind, ok := agentDraftKind[agent]
		if !ok {
			return "This agent has no drafts.", ""
		}
		body := map[string]any{"kind": kind, "item_id": args["item_id"], "format": args["format"]}
		if l, ok := args["length"]; ok {
			body["length"] = l
		}
		code, out, err := h.call(ctx, http.MethodPost, "/api/drafts", body)
		if err != nil || code >= 300 {
			return fmt.Sprintf("No draft (%d): %s", code, out), ""
		}
		if len(out) > agentContextChars {
			out = out[:agentContextChars]
		}
		return "The draft (show it to the user):\n" + string(out), "Wrote a draft"
	}
	return "Unknown action.", ""
}

func (h hykoAgents) chatWith(ai *agentsAI) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		agent := r.PathValue("agent")
		about, ok := agentAbout[agent]
		if !ok {
			httpx.Detail(w, http.StatusNotFound, "Unknown agent")
			return
		}
		var in struct {
			Messages []agentMsg `json:"messages"`
		}
		if err := json.NewDecoder(io.LimitReader(r.Body, 1<<20)).Decode(&in); err != nil || len(in.Messages) == 0 {
			httpx.Detail(w, http.StatusUnprocessableEntity, "messages are required")
			return
		}
		if len(in.Messages) > agentChatMaxMessages {
			in.Messages = in.Messages[len(in.Messages)-agentChatMaxMessages:]
		}
		ctx := r.Context()
		wc, _ := identity.WorkspaceFrom(ctx)
		msgs := []any{map[string]any{"role": "system", "content": agentSystem(agent, about, h.agentContext(ctx, agent), ai.now())}}
		for _, m := range in.Messages {
			if (m.Role == "user" || m.Role == "assistant") && strings.TrimSpace(m.Content) != "" {
				msgs = append(msgs, map[string]any{"role": m.Role, "content": m.Content})
			}
		}
		var actions []string
		for round := 0; round < agentChatMaxRounds; round++ {
			rec := httptest.NewRecorder()
			ai.serve(rec, ctx, wc.WorkspaceID, map[string]any{"messages": msgs, "tools": agentTools(agent), "temperature": 0.2})
			var resp struct {
				Choices []struct {
					Message struct {
						Content   string `json:"content"`
						ToolCalls []struct {
							ID       string `json:"id"`
							Function struct {
								Name      string `json:"name"`
								Arguments string `json:"arguments"`
							} `json:"function"`
						} `json:"tool_calls"`
					} `json:"message"`
				} `json:"choices"`
				Error struct {
					Message string `json:"message"`
				} `json:"error"`
			}
			if json.Unmarshal(rec.Body.Bytes(), &resp) != nil || rec.Code != http.StatusOK || len(resp.Choices) == 0 {
				msg := resp.Error.Message
				if msg == "" {
					msg = "The AI did not answer"
				}
				httpx.Detail(w, http.StatusBadGateway, msg)
				return
			}
			m := resp.Choices[0].Message
			if len(m.ToolCalls) == 0 || round == agentChatMaxRounds-1 {
				httpx.WriteJSON(w, http.StatusOK, map[string]any{"reply": m.Content, "actions": actions})
				return
			}
			calls := make([]any, 0, len(m.ToolCalls))
			for _, c := range m.ToolCalls {
				calls = append(calls, map[string]any{"id": c.ID, "type": "function",
					"function": map[string]any{"name": c.Function.Name, "arguments": c.Function.Arguments}})
			}
			msgs = append(msgs, map[string]any{"role": "assistant", "content": m.Content, "tool_calls": calls})
			for _, c := range m.ToolCalls {
				var args map[string]any
				_ = json.Unmarshal([]byte(c.Function.Arguments), &args)
				result, done := h.act(ctx, agent, c.Function.Name, args)
				if done != "" {
					actions = append(actions, done)
				}
				msgs = append(msgs, map[string]any{"role": "tool", "tool_call_id": c.ID, "content": result})
			}
		}
	}
}
