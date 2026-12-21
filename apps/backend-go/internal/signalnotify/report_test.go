package signalnotify

import (
	"strings"
	"testing"
	"time"
)

func TestFormatReport(t *testing.T) {
	to := time.Date(2026, 12, 21, 13, 0, 0, 0, time.UTC)
	r := Report{From: to.AddDate(0, 0, -7), To: to,
		Signals: []Item{
			{Company: "Wahed", Title: "Wahed launches new fund - Reuters", URL: "https://example.com/a"},
			{Company: "Halogen", Title: "Halogen Shariah Bitcoin ETF debuts"},
			{Company: "UCLA MSA", Title: "Muslim Students Association hosts iftar"},
			{Company: "X", Title: "Islamic finance summit announced"},
			{Company: "Y", Title: "Another bitcoin note"},
		},
		Workbooks: []Count{{"MSAs", 49}, {"Mosques", 57}},
		Audiences: []Count{{"A", 120}, {"B", 50}, {"C", 10}, {"D", 1}},
		Drafts:    2,
	}
	msgs := FormatReport(r)
	if len(msgs) != 1 {
		t.Fatalf("msgs = %d", len(msgs))
	}
	m := msgs[0]
	for _, want := range []string{
		"**Weekly GTM report** · Dec 14 – Dec 21, 2026",
		"**Signals this week:** 5",
		"Crypto & Shariah 2 · ",
		"**Wahed** `Competitor move` — Wahed launches new fund\n-# [Reuters · Read article](<https://example.com/a>)",
		"**MSAs:** 49 rows\n**Mosques:** 57 rows",
		"**Audiences:** 4 · largest: A (120) · B (50) · C (10)",
		"**Outreach drafts waiting:** 2",
	} {
		if !strings.Contains(m, want) {
			t.Errorf("missing %q in\n%s", want, m)
		}
	}
	for _, absent := range []string{"Companies added", "Enrichment runs", "Another bitcoin note", "No new activity"} {
		if strings.Contains(m, absent) {
			t.Errorf("unexpected %q", absent)
		}
	}
}

func TestFormatReportEmptyAndLong(t *testing.T) {
	to := time.Date(2026, 12, 21, 13, 0, 0, 0, time.UTC)
	msgs := FormatReport(Report{From: to.AddDate(0, 0, -7), To: to})
	if len(msgs) != 1 || !strings.HasSuffix(msgs[0], "No new activity this week.") || strings.Contains(msgs[0], "Signals") {
		t.Fatalf("empty report = %q", msgs)
	}
	long := strings.Repeat("Very long workbook name ", 3)
	r := Report{From: to.AddDate(0, 0, -7), To: to}
	for i := 0; i < 80; i++ {
		r.Workbooks = append(r.Workbooks, Count{long, int64(i)})
	}
	msgs = FormatReport(r)
	if len(msgs) < 2 {
		t.Fatalf("a long report must split, got %d message(s)", len(msgs))
	}
	for _, m := range msgs {
		if len([]rune(m)) > maxChars {
			t.Fatalf("message of %d chars", len([]rune(m)))
		}
	}
}
