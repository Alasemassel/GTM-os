//go:build integration

package mcp

import (
	"context"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

// seedGTM adds one audience with two members, two signals and one destination
// (whose config holds a fake secret) to each workspace of the read-more env.
func seedGTM(t *testing.T, e *readMoreEnv) {
	t.Helper()
	for _, ws := range []string{e.ws, e.other} {
		if err := e.d.RunInWorkspace(context.Background(), ws, func(tx pgx.Tx) error {
			for _, s := range []string{
				`INSERT INTO audiences (id, workspace_id, name, description, filters, member_count, record_type)
				   VALUES ($1::text||'-aud', $1::text, 'Hiring SaaS '||$1::text, 'test', '{}'::json, 2, 'company')`,
				`INSERT INTO audience_members (workspace_id, audience_id, lead_id, snapshot)
				   VALUES ($1::text, $1::text||'-aud', NULL, '{"name":"Acme"}'::json),
				          ($1::text, $1::text||'-aud', NULL, '{"name":"Globex"}'::json)`,
				`INSERT INTO signals (id, workspace_id, company, signal_type, title, weight, created_at, read)
				   VALUES ($1::text||'-s1', $1::text, 'Acme', 'hiring', 'Hiring 5 AEs', 3, 1797400000, false),
				          ($1::text||'-s2', $1::text, 'Globex', 'funding', 'Series B', 5, 1797300000, true)`,
				`INSERT INTO audience_destinations (id, workspace_id, audience_id, name, destination_type, config, field_map)
				   VALUES ($1::text||'-dst', $1::text, $1::text||'-aud', 'Slack alerts', 'slack',
				           '{"webhook_secret_ref":"SECRET-SHOULD-NOT-LEAK"}'::json, '{"a":"b"}'::json)`,
			} {
				if _, err := tx.Exec(context.Background(), s, ws); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		for _, ws := range []string{e.ws, e.other} {
			_ = e.d.RunInWorkspace(context.Background(), ws, func(tx pgx.Tx) error {
				for _, q := range []string{`DELETE FROM signals`, `DELETE FROM audiences`} {
					_, _ = tx.Exec(context.Background(), q+` WHERE workspace_id=$1`, ws)
				}
				return nil
			})
		}
	})
}

func TestGTMReadToolsAreWorkspaceScoped(t *testing.T) {
	e := newReadMoreEnv(t)
	seedGTM(t, e)

	aud := e.call(t, "list_audiences", Args{})
	if aud["count"].(float64) != 1 {
		t.Fatalf("list_audiences: %v", aud)
	}
	a0 := aud["audiences"].([]any)[0].(map[string]any)
	if a0["id"] != e.ws+"-aud" || a0["record_type"] != "company" || a0["member_count"].(float64) != 2 {
		t.Fatalf("audience row: %v", a0)
	}

	mem := e.call(t, "get_audience_members", Args{"audience_id": e.ws + "-aud"})
	if mem["count"].(float64) != 2 {
		t.Fatalf("members: %v", mem)
	}
	if m := e.call(t, "get_audience_members", Args{"audience_id": e.ws + "-aud", "limit": 1}); m["count"].(float64) != 1 {
		t.Fatalf("members limit: %v", m)
	}
	// Another workspace's audience reads as not found, never its members.
	if foreign := e.call(t, "get_audience_members", Args{"audience_id": e.other + "-aud"}); foreign["error"] != "Audience not found" {
		t.Fatalf("foreign audience members: %v", foreign)
	}

	sig := e.call(t, "list_signals", Args{})
	if sig["count"].(float64) != 2 {
		t.Fatalf("signals: %v", sig)
	}
	if first := sig["signals"].([]any)[0].(map[string]any); first["title"] != "Hiring 5 AEs" || first["created_at"] == nil {
		t.Fatalf("signals not newest first or missing time: %v", first)
	}
	if hiring := e.call(t, "list_signals", Args{"signal_type": "hiring"}); hiring["count"].(float64) != 1 {
		t.Fatalf("signal_type filter: %v", hiring)
	}
	if unread := e.call(t, "list_signals", Args{"unread_only": true}); unread["count"].(float64) != 1 ||
		unread["signals"].([]any)[0].(map[string]any)["read"] != false {
		t.Fatalf("unread_only filter: %v", unread)
	}

	dst := e.call(t, "list_destinations", Args{})
	if dst["count"].(float64) != 1 {
		t.Fatalf("destinations: %v", dst)
	}
	d0 := dst["destinations"].([]any)[0].(map[string]any)
	if d0["destination_type"] != "slack" || d0["last_run"] != nil {
		t.Fatalf("destination row: %v", d0)
	}
	if _, ok := d0["config"]; ok {
		t.Fatal("list_destinations returned config")
	}
	if byAud := e.call(t, "list_destinations", Args{"audience_id": e.other + "-aud"}); byAud["count"].(float64) != 0 {
		t.Fatalf("foreign destinations by audience: %v", byAud)
	}

	// Nothing from the other workspace, and no secret, anywhere in the output.
	for _, name := range []string{"list_audiences", "list_signals", "list_destinations"} {
		for _, tl := range extraReadTools(e.d) {
			if tl.Name != name {
				continue
			}
			text, err := tl.Handler(context.Background(), e.ctx(), Args{})
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(text, e.other) || strings.Contains(text, "SECRET-SHOULD-NOT-LEAK") {
				t.Fatalf("%s leaked: %s", name, text)
			}
		}
	}
}
