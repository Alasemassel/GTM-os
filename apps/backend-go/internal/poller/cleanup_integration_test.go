//go:build integration

package poller

import (
	"context"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/tenancy"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/testpg"
)

// A foreign headline, an excluded term, a near-duplicate of a recent signal and a
// same-batch near-duplicate are skipped; only the good item is inserted.
func TestPollSkipsForeignExcludedAndDuplicateHeadlines(t *testing.T) {
	const ws, wid, lead = "ws-signal-clean", "w-signal-clean", 8_100_001
	pool := testpg.NewAppPool(t, 10)
	ctx := context.Background()
	now := time.Unix(1_800_000_000, 0)
	clean := func() {
		_ = tenancy.InWorkspace(ctx, pool, ws, func(tx pgx.Tx) error {
			for _, q := range []string{`DELETE FROM watch_subscriptions`, `DELETE FROM signals`, `DELETE FROM leads`} {
				_, _ = tx.Exec(ctx, q)
			}
			return nil
		})
	}
	clean()
	t.Cleanup(clean)
	testpg.FreeIDs(t, "leads", lead)
	if err := tenancy.InWorkspace(ctx, pool, ws, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, `INSERT INTO watch_subscriptions (id, workspace_id, kind, target, signal_types, "interval",
			config, enabled, cursor, consecutive_failures) VALUES ($1,$2,'feed','Acme','[]'::json,'daily','{}'::json,true,'{"bootstrapped": true}'::json,0)`, wid, ws); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO leads (id, workspace_id, company) VALUES ($1,$2,'Acme')`, lead, ws); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `INSERT INTO signals (id, workspace_id, company, signal_type, title, created_at, read)
			VALUES ('old-1', $1, 'Acme', 'news', 'Wahed Launches New Fund - Yahoo Finance', $2, false)`, ws, float64(now.Add(-24*time.Hour).Unix()))
		return err
	}); err != nil {
		t.Fatal(err)
	}
	ev := func(id, title string) DetectedEvent {
		return DetectedEvent{SignalType: "news", NaturalEventID: id, Title: title, Source: "google_news", OccurredAt: float64(now.Unix())}
	}
	evs := []DetectedEvent{
		ev("1", "Ben’Imana ibaye filime ya mbere Nyarwanda yanditse amateka mu bihembo bya Oscars - KigaliToday"),
		ev("2", "Dune trailer drops this week - Variety"),
		ev("3", "Wahed launches new fund! - Reuters"),
		ev("4", "Halogen Shariah Bitcoin ETF debuts as Bursa Malaysia's most traded ETF - The Edge"),
		ev("5", "Halogen Shariah Bitcoin ETF debuts as Bursa Malaysia's most traded ETF - Yahoo"),
	}
	d := HandlerDeps{terms: []string{"nigeria", "trailer"}}
	d.Pool = pool
	d.Now = func() time.Time { return now }
	d.Fetch = func(context.Context, string, PyWatch, int64, bool) ([]DetectedEvent, map[string]any, bool, error) {
		return evs, map[string]any{}, true, nil
	}
	out, err := d.pollOneSource(ctx, wid, ws, "feed", "fk-clean", lead)
	if err != nil {
		t.Fatal(err)
	}
	if out.inserted != 1 || out.skipped != 4 || len(out.items) != 1 || out.items[0].Title != evs[3].Title {
		t.Fatalf("outcome = %+v", out)
	}
	var n int
	_ = tenancy.InWorkspace(ctx, pool, ws, func(tx pgx.Tx) error {
		return tx.QueryRow(ctx, `SELECT count(*) FROM signals`).Scan(&n)
	})
	if n != 2 {
		t.Fatalf("signals = %d, want the old one and the good one", n)
	}
	// A re-poll of the good item is a dupe (same id), not a skip.
	evs = evs[3:4]
	if out, err = d.pollOneSource(ctx, wid, ws, "feed", "fk-clean-2", lead); err != nil || out.dupe != 1 || out.skipped != 0 {
		t.Fatalf("re-poll = %+v, %v", out, err)
	}
}
