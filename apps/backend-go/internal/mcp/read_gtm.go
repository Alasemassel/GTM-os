package mcp

import (
	"context"
	"encoding/json"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/mcp/pyjson"
)

// Read-only GTM tools (records:read): audiences, their members, signals and
// audience destinations. Like the other extra reads they run through
// Deps.RunInWorkspace bound to the token's workspace. list_destinations never
// returns config or field_map: those can carry credential references.
const (
	listAudiencesDefault = 50
	listAudiencesMax     = 200
	audienceMembersDef   = 50
	audienceMembersMax   = 200
	listSignalsDefault   = 50
	listSignalsMax       = 200
	maxAudienceIDLen     = 64
	maxSignalTypeLen     = 64
)

var gtmReadSpecs = []ToolSpec{
	{
		Name: "list_audiences", Capability: CapRecordsRead,
		Description: "List the audiences in this workspace (saved selections of companies or people): id, name, record type, member count and refresh health, most recently updated first.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"limit", pyjson.NewObj("type", "integer", "description", "Max audiences (default 50, max 200)", "default", int64(listAudiencesDefault)),
		)),
	},
	{
		Name: "get_audience_members", Capability: CapRecordsRead,
		Description: "List the current members of one audience, newest first: the company or person record they point to, a snapshot of their fields, and when they joined.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"audience_id", pyjson.NewObj("type", "string", "description", "The audience ID"),
			"limit", pyjson.NewObj("type", "integer", "description", "Max members (default 50, max 200)", "default", int64(audienceMembersDef)),
			"offset", pyjson.NewObj("type", "integer", "description", "Pagination offset (default 0)", "default", int64(0)),
		), "required", []any{"audience_id"}),
	},
	{
		Name: "list_signals", Capability: CapRecordsRead,
		Description: "List intent signals detected in this workspace (hiring, funding, company changes...), newest first, optionally filtered by signal type or to unread signals only.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"signal_type", pyjson.NewObj("type", "string", "description", "Only this signal type, e.g. hiring"),
			"unread_only", pyjson.NewObj("type", "boolean", "description", "Only signals not yet marked read (default false)", "default", false),
			"limit", pyjson.NewObj("type", "integer", "description", "Max signals (default 50, max 200)", "default", int64(listSignalsDefault)),
			"offset", pyjson.NewObj("type", "integer", "description", "Pagination offset (default 0)", "default", int64(0)),
		)),
	},
	{
		Name: "list_destinations", Capability: CapRecordsRead,
		Description: "List where audiences are delivered (CRM, sequencer, Slack, webhook, sheet...): name, type, enabled, health and the counts of the latest run. Connection settings are never returned.",
		InputSchema: pyjson.NewObj("type", "object", "properties", pyjson.NewObj(
			"audience_id", pyjson.NewObj("type", "string", "description", "Only destinations of this audience"),
		)),
	},
}

func gtmReadTools(d Deps) []Tool {
	return []Tool{
		{Name: "list_audiences", Capability: CapRecordsRead, Handler: func(ctx context.Context, c Ctx, a Args) (string, error) {
			return listAudiences(ctx, d, c, a)
		}},
		{Name: "get_audience_members", Capability: CapRecordsRead, Handler: func(ctx context.Context, c Ctx, a Args) (string, error) {
			return getAudienceMembers(ctx, d, c, a)
		}},
		{Name: "list_signals", Capability: CapRecordsRead, Handler: func(ctx context.Context, c Ctx, a Args) (string, error) {
			return listSignals(ctx, d, c, a)
		}},
		{Name: "list_destinations", Capability: CapRecordsRead, Handler: func(ctx context.Context, c Ctx, a Args) (string, error) {
			return listDestinations(ctx, d, c, a)
		}},
	}
}

func textOrNil(t pgtype.Text) any {
	if !t.Valid {
		return nil
	}
	return t.String
}

func int4OrNil(n pgtype.Int4) any {
	if !n.Valid {
		return nil
	}
	return n.Int32
}

func tsOrNil(t pgtype.Timestamp) any {
	if !t.Valid {
		return nil
	}
	return isoOrNil(&t.Time)
}

func rawOrNil(b []byte) json.RawMessage {
	if len(b) == 0 {
		return json.RawMessage("null")
	}
	return b
}

func marshalString(v any) (string, error) {
	b, err := json.Marshal(v)
	return string(b), err
}

// offsetArg reads an optional non-negative offset; a non-empty msg is the tool error.
func offsetArg(a Args) (int64, string) {
	n, ok, err := a.Int("offset")
	if err != nil || (ok && n < 0) {
		return 0, "offset must be a non-negative integer"
	}
	return n, ""
}

func listAudiences(ctx context.Context, d Deps, c Ctx, a Args) (string, error) {
	limit, msg := boundedLimit(a, listAudiencesDefault, listAudiencesMax)
	if msg != "" {
		return errJSON(msg), nil
	}
	var rows []gen.Audience
	err := d.RunInWorkspace(ctx, c.WorkspaceID, func(tx pgx.Tx) error {
		var e error
		rows, e = gen.New(tx).AudCrudList(ctx, gen.AudCrudListParams{WorkspaceID: c.WorkspaceID, RowLimit: int32(limit)})
		return e
	})
	if err != nil {
		return "", err
	}
	type audience struct {
		ID             string `json:"id"`
		Name           string `json:"name"`
		Description    string `json:"description"`
		RecordType     string `json:"record_type"`
		MemberCount    int32  `json:"member_count"`
		RefreshEnabled bool   `json:"refresh_enabled"`
		RefreshHealth  string `json:"refresh_health"`
		RefreshedAt    any    `json:"refreshed_at"`
		UpdatedAt      any    `json:"updated_at"`
	}
	out := make([]audience, 0, len(rows))
	for _, r := range rows {
		out = append(out, audience{r.ID, r.Name, r.Description, r.RecordType, r.MemberCount,
			r.RefreshEnabled, r.RefreshHealth, tsOrNil(r.RefreshedAt), tsOrNil(r.UpdatedAt)})
	}
	return marshalString(map[string]any{"audiences": out, "count": len(out)})
}

func getAudienceMembers(ctx context.Context, d Deps, c Ctx, a Args) (string, error) {
	id, ok, err := a.String("audience_id")
	if err != nil {
		return errJSON("audience_id must be a string"), nil
	}
	if !ok || id == "" {
		return errJSON("audience_id is required"), nil
	}
	if len(id) > maxAudienceIDLen {
		return errJSON("audience_id must be at most 64 characters"), nil
	}
	limit, msg := boundedLimit(a, audienceMembersDef, audienceMembersMax)
	if msg != "" {
		return errJSON(msg), nil
	}
	offset, msg := offsetArg(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	var found bool
	var rows []gen.AudReadMembersRow
	err = d.RunInWorkspace(ctx, c.WorkspaceID, func(tx pgx.Tx) error {
		q := gen.New(tx)
		var e error
		if found, e = q.AudReadExists(ctx, gen.AudReadExistsParams{ID: id, WorkspaceID: c.WorkspaceID}); e != nil || !found {
			return e
		}
		rows, e = q.AudReadMembers(ctx, gen.AudReadMembersParams{
			WorkspaceID: c.WorkspaceID, AudienceID: id, RowOffset: int32(offset), RowLimit: int32(limit)})
		return e
	})
	if err != nil {
		return "", err
	}
	if !found {
		return errJSON("Audience not found"), nil
	}
	type member struct {
		ID              int32           `json:"id"`
		CompanyEntityID any             `json:"company_entity_id"`
		PersonEntityID  any             `json:"person_entity_id"`
		LeadID          any             `json:"lead_id"`
		Snapshot        json.RawMessage `json:"snapshot"`
		JoinedAt        any             `json:"joined_at"`
		LastSeenAt      any             `json:"last_seen_at"`
	}
	out := make([]member, 0, len(rows))
	for _, r := range rows {
		out = append(out, member{r.ID, textOrNil(r.CompanyEntityID), textOrNil(r.PersonEntityID),
			int4OrNil(r.LeadID), rawOrNil(r.Snapshot), tsOrNil(r.JoinedAt), tsOrNil(r.LastSeenAt)})
	}
	return marshalString(map[string]any{"audience_id": id, "members": out, "count": len(out), "limit": limit, "offset": offset})
}

func listSignals(ctx context.Context, d Deps, c Ctx, a Args) (string, error) {
	signalType, _, err := a.String("signal_type")
	if err != nil {
		return errJSON("signal_type must be a string"), nil
	}
	if len(signalType) > maxSignalTypeLen {
		return errJSON("signal_type must be at most 64 characters"), nil
	}
	unreadOnly := false
	if v, ok := a.get("unread_only"); ok {
		if unreadOnly, ok = v.(bool); !ok {
			return errJSON("unread_only must be a boolean"), nil
		}
	}
	limit, msg := boundedLimit(a, listSignalsDefault, listSignalsMax)
	if msg != "" {
		return errJSON(msg), nil
	}
	offset, msg := offsetArg(a)
	if msg != "" {
		return errJSON(msg), nil
	}
	var rows []gen.Signal
	err = d.RunInWorkspace(ctx, c.WorkspaceID, func(tx pgx.Tx) error {
		var e error
		rows, e = gen.New(tx).ListSignals(ctx, gen.ListSignalsParams{
			SignalType: pgtype.Text{String: signalType, Valid: signalType != ""},
			UnreadOnly: pgtype.Bool{Bool: unreadOnly, Valid: unreadOnly},
			PageOffset: int32(offset), PageLimit: int32(limit)})
		return e
	})
	if err != nil {
		return "", err
	}
	type signal struct {
		ID              string `json:"id"`
		Company         any    `json:"company"`
		SignalType      any    `json:"signal_type"`
		Title           any    `json:"title"`
		Description     any    `json:"description"`
		Source          any    `json:"source"`
		SourceURL       any    `json:"source_url"`
		Weight          any    `json:"weight"`
		Read            bool   `json:"read"`
		CreatedAt       any    `json:"created_at"`
		CompanyEntityID any    `json:"company_entity_id"`
		PersonEntityID  any    `json:"person_entity_id"`
		LeadID          any    `json:"lead_id"`
	}
	out := make([]signal, 0, len(rows))
	for _, r := range rows {
		var created any
		if r.CreatedAt.Valid {
			t := time.Unix(0, int64(r.CreatedAt.Float64*float64(time.Second)))
			created = isoOrNil(&t)
		}
		out = append(out, signal{r.ID, textOrNil(r.Company), textOrNil(r.SignalType), textOrNil(r.Title),
			textOrNil(r.Description), textOrNil(r.Source), textOrNil(r.SourceUrl), int4OrNil(r.Weight),
			r.Read.Valid && r.Read.Bool, created, textOrNil(r.CompanyEntityID), textOrNil(r.PersonEntityID), int4OrNil(r.LeadID)})
	}
	return marshalString(map[string]any{"signals": out, "count": len(out), "limit": limit, "offset": offset})
}

func listDestinations(ctx context.Context, d Deps, c Ctx, a Args) (string, error) {
	audienceID, _, err := a.String("audience_id")
	if err != nil {
		return errJSON("audience_id must be a string"), nil
	}
	if len(audienceID) > maxAudienceIDLen {
		return errJSON("audience_id must be at most 64 characters"), nil
	}
	var rows []gen.DestListWithLatestRunRow
	err = d.RunInWorkspace(ctx, c.WorkspaceID, func(tx pgx.Tx) error {
		var e error
		rows, e = gen.New(tx).DestListWithLatestRun(ctx, gen.DestListWithLatestRunParams{WorkspaceID: c.WorkspaceID, AudienceID: audienceID})
		return e
	})
	if err != nil {
		return "", err
	}
	type lastRun struct {
		Status     any `json:"status"`
		Attempted  any `json:"attempted"`
		Succeeded  any `json:"succeeded"`
		Failed     any `json:"failed"`
		Skipped    any `json:"skipped"`
		Error      any `json:"error"`
		FinishedAt any `json:"finished_at"`
	}
	type destination struct {
		ID              string   `json:"id"`
		AudienceID      string   `json:"audience_id"`
		Name            string   `json:"name"`
		DestinationType string   `json:"destination_type"`
		Enabled         bool     `json:"enabled"`
		HealthStatus    string   `json:"health_status"`
		LastError       any      `json:"last_error"`
		LastSuccessAt   any      `json:"last_success_at"`
		LastRun         *lastRun `json:"last_run"`
	}
	out := make([]destination, 0, len(rows))
	for _, r := range rows {
		var run *lastRun
		if r.RunID.Valid {
			run = &lastRun{textOrNil(r.RunStatus), int4OrNil(r.RunAttempted), int4OrNil(r.RunSucceeded),
				int4OrNil(r.RunFailed), int4OrNil(r.RunSkipped), textOrNil(r.RunError), tsOrNil(r.RunFinishedAt)}
		}
		out = append(out, destination{r.ID, r.AudienceID, r.Name, r.DestinationType, r.Enabled,
			r.HealthStatus, textOrNil(r.LastError), tsOrNil(r.LastSuccessAt), run})
	}
	return marshalString(map[string]any{"destinations": out, "count": len(out)})
}
