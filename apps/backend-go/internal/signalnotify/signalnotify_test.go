package signalnotify

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

func TestFormat(t *testing.T) {
	many := make([]Item, 13)
	for i := range many {
		many[i] = Item{Company: "Acme", Type: "event", Title: fmt.Sprint("t", i)}
	}
	long := make([]Item, 10)
	for i := range long {
		long[i] = Item{Company: strings.Repeat("C", 500), Type: "competitor_news", Title: strings.Repeat("x", 1000), URL: "https://e.com/" + strings.Repeat("p", 480)}
	}
	cases := []struct {
		name  string
		items []Item
		want  []string
		not   []string
	}{
		{"basic", []Item{{Company: "Acme", Type: "competitor_news", Title: "Raised $5M - Reuters", URL: "https://x.com/a", At: 1766300000}},
			[]string{"**Acme**  `Industry news`\n-# <t:1766300000:f>\n```\nRaised $5M\n```\n-# [Reuters · Read article](<https://x.com/a>)"}, nil},
		{"no source", []Item{{Company: "A", Type: "news", Title: "Plain", URL: "https://x.com/a"}}, []string{"-# [Read article](<https://x.com/a>)"}, nil},
		{"escape", []Item{{Company: "*Evil*_co", Type: "event", Title: "@everyone `x`"}},
			[]string{`\*Evil\*\_co`, "@everyone 'x'"}, []string{"`x`"}},
		{"bad url dropped", []Item{{Company: "A", Type: "e", Title: "t", URL: "javascript:alert(1)"}}, nil, []string{"javascript", "Read article"}},
		{"paren url dropped", []Item{{Company: "A", Type: "e", Title: "t", URL: "https://x.com/a)b"}}, nil, []string{"Read article"}},
		{"cap 10", many, []string{"t9", "+3 more in GTM OS"}, []string{"t10"}},
		{"newline flattened", []Item{{Company: "A", Type: "e", Title: "a\nb"}}, []string{"```\na b\n```"}, nil},
	}
	for _, c := range cases {
		got := strings.Join(Format(c.items), "\n")
		for _, w := range c.want {
			if !strings.Contains(got, w) {
				t.Errorf("%s: missing %q in %q", c.name, w, got)
			}
		}
		for _, w := range c.not {
			if strings.Contains(got, w) {
				t.Errorf("%s: unexpected %q in %q", c.name, w, got)
			}
		}
	}
	msgs := Format(long)
	if len(msgs) < 2 || !strings.Contains(msgs[len(msgs)-1], "Read article") {
		t.Errorf("long: %d messages", len(msgs))
	}
	for _, m := range msgs {
		if len([]rune(m)) > maxChars {
			t.Errorf("message of %d chars", len([]rune(m)))
		}
	}
	if Format(nil) != nil {
		t.Error("empty")
	}
}

func TestTopicLabel(t *testing.T) {
	for _, c := range []struct{ title, company, want string }{
		{"UiPath cuts prices", "UiPath", "Alternatives"},
		{"Ops leaders summit in Paris", "Hyko", "Event"},
		{"Bank moves data on-prem under DORA", "Hyko", "Data sovereignty"},
		{"Retailer appoints new CIO", "Hyko", "New leader"},
		{"Something else entirely", "Hyko", "Industry news"},
	} {
		if got := TopicLabel(c.title, c.company); got != c.want {
			t.Errorf("%q: %q, want %q", c.title, got, c.want)
		}
	}
}

func TestFilter(t *testing.T) {
	items := []Item{{Type: "event"}, {Type: "competitor_news"}, {Type: "hiring"}}
	for _, c := range []struct {
		types string
		n     int
	}{{"", 3}, {" , ", 3}, {"event", 1}, {"Event, competitor_news", 2}, {"nope", 0}} {
		if got := len(Filter(items, c.types)); got != c.n {
			t.Errorf("%q: got %d want %d", c.types, got, c.n)
		}
	}
}

func TestDiscordURL(t *testing.T) {
	for raw, want := range map[string]bool{
		"https://discord.com/api/webhooks/1/abc":        true,
		"https://ptb.discord.com/api/webhooks/1/abc":    true,
		"https://discordapp.com/api/webhooks/1/abc":     true,
		"http://discord.com/api/webhooks/1/abc":         false,
		"https://discord.com/other":                     false,
		"https://evil.com/api/webhooks/1/abc":           false,
		"https://discord.com.evil.com/api/webhooks/1/a": false,
		"https://u@discord.com/api/webhooks/1/abc":      false,
	} {
		u, _ := url.Parse(raw)
		if DiscordURL(u) != want {
			t.Errorf("%s: want %v", raw, want)
		}
	}
}

type fakeSecrets map[string][2]string

func (f fakeSecrets) Get(_ context.Context, _, key string) (string, string, error) {
	v := f[key]
	return v[0], v[1], nil
}

func TestNotify(t *testing.T) {
	var got []map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		var m map[string]any
		_ = json.Unmarshal(b, &m)
		got = append(got, m)
		w.WriteHeader(204)
	}))
	defer srv.Close()
	now := time.Now().Unix()
	items := []Item{{Company: "Acme", Type: "event", Title: "t", At: now - 3600}, {Company: "B", Type: "hiring", Title: "h", At: now},
		{Company: "Undated", Type: "event", Title: "u"}, {Company: "Old", Type: "event", Title: "o", At: now - 100*24*3600}}
	allowAll := func(*url.URL) bool { return true }

	// posts, filtered, mentions disabled
	n := &Notifier{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{
		WebhookKey: {srv.URL, "workspace"}, TypesKey: {"event", "workspace"}}}
	n.Notify(context.Background(), "ws", items)
	if len(got) != 1 || !strings.Contains(got[0]["content"].(string), "**Acme**") || strings.Contains(got[0]["content"].(string), "**B**") ||
		strings.Contains(got[0]["content"].(string), "Undated") || strings.Contains(got[0]["content"].(string), "**Old**") ||
		fmt.Sprint(got[0]["allowed_mentions"]) != "map[parse:[]]" {
		t.Fatalf("got %v", got)
	}

	// no-ops: unset, global-only, real host check refuses httptest
	for _, n := range []*Notifier{
		{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{}},
		{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{WebhookKey: {srv.URL, "global"}}},
		{Client: srv.Client(), Secrets: fakeSecrets{WebhookKey: {srv.URL, "workspace"}}},
		{Client: srv.Client(), Secrets: fakeSecrets{WebhookKey: {"https://evil.com/api/webhooks/1/x", "workspace"}}},
	} {
		n.Notify(context.Background(), "ws", items)
	}
	if len(got) != 1 {
		t.Fatalf("unexpected posts: %d", len(got))
	}
}

func TestSend(t *testing.T) {
	status := 204
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(status) }))
	defer srv.Close()
	allowAll := func(*url.URL) bool { return true }
	ok := &Notifier{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{WebhookKey: {srv.URL, "workspace"}}}
	if err := ok.Send(context.Background(), "ws", TestMessage); err != nil {
		t.Fatal(err)
	}
	status = 404
	var se *StatusError
	if err := ok.Send(context.Background(), "ws", TestMessage); !errors.As(err, &se) || se.Status != 404 || strings.Contains(err.Error(), srv.URL) {
		t.Fatalf("got %v", err)
	}
	unset := &Notifier{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{WebhookKey: {srv.URL, "global"}}}
	if err := unset.Send(context.Background(), "ws", "x"); !errors.Is(err, ErrNoWebhook) {
		t.Fatalf("got %v", err)
	}
	guarded := &Notifier{Client: srv.Client(), Secrets: fakeSecrets{WebhookKey: {srv.URL, "workspace"}}}
	if err := guarded.Send(context.Background(), "ws", "x"); !errors.Is(err, ErrNotDiscord) {
		t.Fatalf("got %v", err)
	}
}

func TestRecent(t *testing.T) {
	now := time.Date(2026, 12, 23, 12, 0, 0, 0, time.UTC)
	items := []Item{
		{Title: "today", At: now.Unix()},
		{Title: "89 days", At: now.Add(-89 * 24 * time.Hour).Unix()},
		{Title: "91 days", At: now.Add(-91 * 24 * time.Hour).Unix()},
		{Title: "no date"},
	}
	var kept []string
	for _, it := range Recent(items, now) {
		kept = append(kept, it.Title)
	}
	if strings.Join(kept, ",") != "today,89 days" {
		t.Fatalf("kept %v", kept)
	}
}
