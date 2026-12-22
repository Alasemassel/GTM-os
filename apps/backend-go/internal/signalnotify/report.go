package signalnotify

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/db/gen"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/tenancy"
)

// WeeklyKey is the optional, non-secret on/off switch of the weekly report (blank = on).
const WeeklyKey = "DISCORD_WEEKLY_REPORT"

// ReportWorkbooks are the workbooks whose row counts the report lists (case-insensitive names).
var ReportWorkbooks = []string{"finance & ops leaders", "sales leaders", "hr & marketing leaders", "cios & it leaders (sovereignty)", "consultancies & agencies", "starter pack candidates"}

// Count is a named number.
type Count struct {
	Name string
	N    int64
}

// Report is one workspace's last seven days. Zero values are omitted from the message.
type Report struct {
	From, To       time.Time
	Signals        []Item // this week's signals, newest first
	CompaniesAdded int64
	Workbooks      []Count
	Audiences      []Count // all audiences, largest first
	Drafts         int64   // outreach sequences in draft status
	Enrichments    int64   // workbook runs completed this week
}

// CollectReport reads the report for the workspace tx is scoped to (tenancy.InWorkspace).
func CollectReport(ctx context.Context, tx pgx.Tx, ws string, now time.Time) (Report, error) {
	now = now.UTC()
	r := Report{From: now.AddDate(0, 0, -7), To: now}
	q := gen.New(tx)
	since := pgtype.Timestamp{Time: r.From, Valid: true}
	sigs, err := q.SignalsSince(ctx, float64(r.From.Unix()))
	if err != nil {
		return r, fmt.Errorf("report signals: %w", err)
	}
	for _, s := range sigs {
		r.Signals = append(r.Signals, Item{Company: s.Company.String, Type: s.SignalType.String, Title: s.Title.String,
			URL: s.SourceUrl.String, At: int64(s.CreatedAt.Float64)})
	}
	if r.CompaniesAdded, err = q.ReportCompaniesAddedSince(ctx, since); err != nil {
		return r, fmt.Errorf("report companies: %w", err)
	}
	wbs, err := q.ReportWorkbookRows(ctx, ReportWorkbooks)
	if err != nil {
		return r, fmt.Errorf("report workbooks: %w", err)
	}
	for _, w := range wbs {
		r.Workbooks = append(r.Workbooks, Count{w.Name, w.TotalRows})
	}
	auds, err := q.ReportAudienceSizes(ctx)
	if err != nil {
		return r, fmt.Errorf("report audiences: %w", err)
	}
	for _, a := range auds {
		r.Audiences = append(r.Audiences, Count{a.Name, int64(a.MemberCount)})
	}
	if r.Drafts, err = q.ReportDraftSequences(ctx); err != nil {
		return r, fmt.Errorf("report drafts: %w", err)
	}
	if r.Enrichments, err = q.ReportEnrichmentRunsSince(ctx, gen.ReportEnrichmentRunsSinceParams{WorkspaceID: ws, Cutoff: since}); err != nil {
		return r, fmt.Errorf("report enrichment runs: %w", err)
	}
	return r, nil
}

// FormatReport renders the report as one or more messages of at most 1900 characters.
func FormatReport(r Report) []string {
	lines := []string{fmt.Sprintf("**Weekly GTM report** · %s – %s", r.From.Format("Jan 2"), r.To.Format("Jan 2, 2006"))}
	if n := len(r.Signals); n > 0 {
		lines = append(lines, fmt.Sprintf("**Signals this week:** %d", n))
		by := map[string]int{}
		for _, s := range r.Signals {
			by[TopicLabel(s.Title, s.Company)]++
		}
		labels := make([]string, 0, len(by))
		for l := range by {
			labels = append(labels, l)
		}
		sort.Slice(labels, func(i, j int) bool {
			if by[labels[i]] != by[labels[j]] {
				return by[labels[i]] > by[labels[j]]
			}
			return labels[i] < labels[j]
		})
		var parts []string
		for _, l := range labels[:min(4, len(labels))] {
			parts = append(parts, fmt.Sprintf("%s %d", l, by[l]))
		}
		lines = append(lines, strings.Join(parts, " · "))
		for _, s := range r.Signals[:min(3, n)] {
			lines = append(lines, compact(s))
		}
	}
	if r.CompaniesAdded > 0 {
		lines = append(lines, fmt.Sprintf("**Companies added:** %d", r.CompaniesAdded))
	}
	for _, w := range r.Workbooks {
		lines = append(lines, fmt.Sprintf("**%s:** %d rows", escape(cut(w.Name, 60)), w.N))
	}
	if n := len(r.Audiences); n > 0 {
		var parts []string
		for _, a := range r.Audiences[:min(3, n)] {
			parts = append(parts, fmt.Sprintf("%s (%d)", escape(cut(a.Name, 40)), a.N))
		}
		lines = append(lines, fmt.Sprintf("**Audiences:** %d · largest: %s", n, strings.Join(parts, " · ")))
	}
	if r.Drafts > 0 {
		lines = append(lines, fmt.Sprintf("**Outreach drafts waiting:** %d", r.Drafts))
	}
	if r.Enrichments > 0 {
		lines = append(lines, fmt.Sprintf("**Enrichment runs completed:** %d", r.Enrichments))
	}
	if len(lines) == 1 {
		lines = append(lines, "No new activity this week.")
	}
	msgs := []string{""}
	for _, l := range lines {
		l = cut(l, maxChars)
		last := &msgs[len(msgs)-1]
		switch {
		case *last == "":
			*last = l
		case len([]rune(*last))+1+len([]rune(l)) > maxChars:
			msgs = append(msgs, l)
		default:
			*last += "\n" + l
		}
	}
	return msgs
}

// compact is one headline line: company, topic label, headline, then the small link.
func compact(it Item) string {
	company := it.Company
	if company == "" {
		company = "Unknown company"
	}
	title, source := splitSource(strings.Join(strings.Fields(it.Title), " "))
	return "**" + escape(cut(company, 60)) + "** `" + TopicLabel(title, it.Company) + "` — " + escape(cut(title, maxTitle)) + link(it.URL, source)
}

// SendReport collects the workspace's report and posts it to its own webhook.
func (n *Notifier) SendReport(ctx context.Context, pool *pgxpool.Pool, ws string, now time.Time) error {
	if hook, err := n.workspaceValue(ctx, ws, WebhookKey); err != nil || hook == "" {
		if err != nil {
			return errors.New("signalnotify: webhook lookup failed")
		}
		return ErrNoWebhook
	}
	var r Report
	if err := tenancy.InWorkspace(ctx, pool, ws, func(tx pgx.Tx) (err error) {
		r, err = CollectReport(ctx, tx, ws, now)
		return err
	}); err != nil {
		return err
	}
	for _, msg := range FormatReport(r) {
		if err := n.Send(ctx, ws, msg); err != nil {
			return err
		}
	}
	return nil
}

// WeeklyEnabled reports whether the workspace left the weekly report on (anything but "off").
func (n *Notifier) WeeklyEnabled(ctx context.Context, ws string) bool {
	v, err := n.workspaceValue(ctx, ws, WeeklyKey)
	return err == nil && !strings.EqualFold(v, "off")
}
