package schedboot

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/queue"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/tenancy"
)

// WeeklyReportJobType posts the weekly GTM report to the workspace's Discord channel.
const WeeklyReportJobType = "discord_weekly_report"

// WeeklyReportKey is the fire key of a workspace's report for the ISO week of t.
func WeeklyReportKey(ws string, t time.Time) string {
	y, w := t.UTC().ISOWeek()
	return fmt.Sprintf("%s:%s:%04d-W%02d", WeeklyReportJobType, ws, y, w)
}

// WeeklyReportDue reports whether t is Monday 13:00 UTC or later that day.
func WeeklyReportDue(t time.Time) bool {
	t = t.UTC()
	return t.Weekday() == time.Monday && t.Hour() >= 13
}

// WeeklyReport enqueues one discord_weekly_report per workspace that saved a
// Discord webhook, once per ISO week (a job of any status under the week's fire
// key blocks a second one). The worker checks DISCORD_WEEKLY_REPORT and sends.
func (d Deps) WeeklyReport(ctx context.Context) (int, error) {
	now := d.now()
	if !WeeklyReportDue(now) {
		return 0, nil
	}
	ids, err := gen.New(d.Pool).ListWorkspaceIDs(ctx)
	if err != nil {
		return 0, fmt.Errorf("schedboot: weekly report: %w", err)
	}
	var rows perRow
	n := 0
	for _, ws := range ids {
		key := WeeklyReportKey(ws, now)
		err := tenancy.InWorkspace(ctx, d.Pool, ws, func(tx pgx.Tx) error {
			q := gen.New(tx)
			if saved, err := q.ReportWebhookSaved(ctx); err != nil || !saved {
				return err
			}
			if err := q.LockJobFireKey(ctx, key); err != nil {
				return err
			}
			if exists, err := q.JobExistsByFireKey(ctx, key); err != nil || exists {
				return err
			}
			if _, err := queue.Enqueue(ctx, tx, WeeklyReportJobType, ws, struct {
				WorkspaceID string `json:"workspace_id"`
			}{ws}, key); err != nil {
				return err
			}
			n++
			return nil
		})
		if err != nil {
			rows.add("workspace", ws, err)
		}
	}
	if err := rows.err(); err != nil {
		return n, fmt.Errorf("schedboot: weekly report: %w", err)
	}
	return n, nil
}
