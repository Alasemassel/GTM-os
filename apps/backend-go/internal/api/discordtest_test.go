package api

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/signalnotify"
)

type discordSecrets map[string]string

func (d discordSecrets) Get(_ context.Context, _, key string) (string, string, error) {
	if v := d[key]; v != "" {
		return v, "workspace", nil
	}
	return "", "default", nil
}

func TestWriteDiscordTest(t *testing.T) {
	status := 204
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(status) }))
	defer srv.Close()
	allowAll := func(*url.URL) bool { return true }
	send := func(sec discordSecrets, allowed func(*url.URL) bool) *httptest.ResponseRecorder {
		n := &signalnotify.Notifier{Secrets: sec, Client: srv.Client(), Allowed: allowed}
		rec := httptest.NewRecorder()
		writeDiscordTest(rec, n.Send(context.Background(), "ws", signalnotify.TestMessage))
		return rec
	}
	set := discordSecrets{signalnotify.WebhookKey: srv.URL}
	cases := []struct {
		name   string
		status int
		sec    discordSecrets
		allow  func(*url.URL) bool
		code   int
		body   string
	}{
		{"ok", 204, set, allowAll, 200, `"ok":true`},
		{"unset", 204, discordSecrets{}, allowAll, 409, "Save a Discord webhook first"},
		{"refused", 403, set, allowAll, 502, "Discord answered 403"},
		{"not discord", 204, set, nil, 502, "not a Discord webhook"},
	}
	for _, c := range cases {
		status = c.status
		rec := send(c.sec, c.allow)
		if rec.Code != c.code || !strings.Contains(rec.Body.String(), c.body) {
			t.Errorf("%s: %d %s", c.name, rec.Code, rec.Body.String())
		}
	}
}
