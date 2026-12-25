package poller

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/signalfilter"
)

// dupWindow is how far back a headline counts as already seen.
const dupWindow = 14 * 24 * time.Hour

// signalID is the deterministic signal id EmitEvents inserts ev under.
func signalID(w WatchRow, ev DetectedEvent) string {
	var rc *string
	if w.ResolvedCIK != "" {
		rc = &w.ResolvedCIK
	}
	return SignalEventID(w.WorkspaceID, w.Kind, StableCompanyID(rc, w.Target), ev.SignalType, ev.NaturalEventID)
}

// cleanEvents drops headlines matching the workspace's exclude terms (unless
// they name a competitor), headlines that name none of its include terms
// (off-topic; no include terms keeps all), and repeats: the same story as a
// signal of the last 14 days or an earlier item of this batch (same normalised
// headline, or signalfilter.SameStory). A re-polled item (same signal id) is
// left to EmitEvents, which counts it as a dupe. tx is the workspace's; it holds
// the workspace's signal lock until it commits, so two watches polled at once
// cannot both save one story.
func cleanEvents(ctx context.Context, tx pgx.Tx, w WatchRow, evs []DetectedEvent, terms, include []string, now time.Time) ([]DetectedEvent, int, error) {
	if _, err := tx.Exec(ctx, `SELECT pg_advisory_xact_lock(hashtextextended('signals:' || $1::text, 0))`, w.WorkspaceID); err != nil {
		return nil, 0, fmt.Errorf("poller: signal lock: %w", err)
	}
	recent, err := gen.New(tx).SignalsSince(ctx, float64(now.Add(-dupWindow).Unix()))
	if err != nil {
		return nil, 0, fmt.Errorf("poller: recent signals: %w", err)
	}
	seen := map[string]string{} // normalised headline -> signal id
	for _, r := range recent {
		if k := signalfilter.Normalize(r.Title.String); k != "" {
			seen[k] = r.ID
		}
	}
	var keep []DetectedEvent
	skipped := 0
	for _, ev := range evs {
		key := signalfilter.Normalize(ev.Title)
		id := signalID(w, ev)
		prev, dup := seen[key]
		if key != "" && !dup {
			for k, sid := range seen {
				if sid != id && signalfilter.SameStory(key, k) {
					prev, dup = sid, true
					break
				}
			}
		}
		if signalfilter.Skipped(ev.Title+" "+ev.Source, terms) ||
			!signalfilter.Relevant(ev.Title+" "+ev.Description, include) || (key != "" && dup && prev != id) {
			skipped++
			continue
		}
		if key != "" {
			seen[key] = id
		}
		keep = append(keep, ev)
	}
	return keep, skipped, nil
}
