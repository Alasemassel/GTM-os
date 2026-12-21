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
)

func TestFormat(t *testing.T) {
	many := make([]Item, 13)
	for i := range many {
		many[i] = Item{Company: "Acme", Type: "event", Title: fmt.Sprint("t", i)}
	}
	long := make([]Item, 10)
	for i := range long {
		long[i] = Item{Company: strings.Repeat("C", 500), Type: "competitor_news", Title: strings.Repeat("x", 1000), URL: "https://e.com/" + strings.Repeat("p", 280)}
	}
	cases := []struct {
		name  string
		items []Item
		want  []string
		not   []string
	}{
		{"basic", []Item{{Company: "Acme", Type: "competitor_news", Title: "Raised", URL: "https://x.com/a"}},
			[]string{"New signals (1)\n• **Acme** · competitor news — Raised <https://x.com/a>"}, nil},
		{"escape", []Item{{Company: "*Evil*_co", Type: "event", Title: "@everyone hi @here `x` ~y~ |z| >q <@123>"}},
			[]string{`\*Evil\*\_co`, "everyone hi here", "\\`x\\`", `\~y\~`, `\|z\|`, `\>q`, `\<\@123\>`}, []string{"@everyone", "@here"}},
		{"bad url dropped", []Item{{Company: "A", Type: "e", Title: "t", URL: "javascript:alert(1)"}}, nil, []string{"javascript"}},
		{"cap 10", many, []string{"New signals (13)", "t9", "+3 more in GTM OS"}, []string{"t10"}},
		{"newline flattened", []Item{{Company: "A", Type: "e", Title: "a\nb"}}, []string{"— a b"}, nil},
	}
	for _, c := range cases {
		got := Format(c.items)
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
	if got := Format(long); len([]rune(got)) > maxChars || !strings.Contains(got, "more in GTM OS") {
		t.Errorf("long: %d chars, %q", len([]rune(got)), got[len(got)-30:])
	}
	if Format(nil) != "" {
		t.Error("empty")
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
	items := []Item{{Company: "Acme", Type: "event", Title: "t"}, {Company: "B", Type: "hiring", Title: "h"}}
	allowAll := func(*url.URL) bool { return true }

	// posts, filtered, mentions disabled
	n := &Notifier{Client: srv.Client(), Allowed: allowAll, Secrets: fakeSecrets{
		WebhookKey: {srv.URL, "workspace"}, TypesKey: {"event", "workspace"}}}
	n.Notify(context.Background(), "ws", items)
	if len(got) != 1 || !strings.Contains(got[0]["content"].(string), "New signals (1)") ||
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
