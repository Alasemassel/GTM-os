package oauthconn

import (
	"context"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/secrets"
)

type memStore struct {
	mu sync.Mutex
	m  map[string]string
}

func (s *memStore) AppSetting(context.Context, string) (string, error) { return "", nil }
func (s *memStore) WorkspaceSetting(_ context.Context, ws, key string) (string, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	v, ok := s.m[ws+"/"+key]
	return v, ok, nil
}
func (s *memStore) SetWorkspaceSetting(_ context.Context, ws, key, value string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.m[ws+"/"+key] = value
	return nil
}

func newResolver(t *testing.T) *secrets.Resolver {
	t.Helper()
	env, err := secrets.NewEnvelope(secrets.Config{MasterKey: "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=", AppEnv: "test"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	return secrets.NewResolver(env, &memStore{m: map[string]string{}}, func(string) string { return "" })
}

// setup points every provider at a fake token endpoint and sets client credentials.
func setup(t *testing.T, h http.HandlerFunc) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(h)
	old, oldHTTP, oldEnv, oldNow := append([]Provider(nil), Providers...), HTTP, Getenv, Now
	for i := range Providers {
		Providers[i].TokenURL = srv.URL + "/token"
		Providers[i].RevokeURL = ""
	}
	HTTP = srv.Client()
	Getenv = func(k string) string {
		if strings.HasSuffix(k, "_OAUTH_CLIENT_ID") || strings.HasSuffix(k, "_OAUTH_CLIENT_SECRET") {
			return "cid-" + k
		}
		return ""
	}
	t.Cleanup(func() { srv.Close(); Providers, HTTP, Getenv, Now = old, oldHTTP, oldEnv, oldNow })
	return srv
}

func TestChallengeS256(t *testing.T) {
	if got := Challenge("dBjftJeZ4CVP-mJ92K1RYa1Lx3l4HtvRu8GW7j4mJ8E"); got != "EFRdv46UAksp9W-o0lA3FDsedwW3bju6AvT2mgGOsZA" { // base64url(sha256(v)), computed independently
		t.Fatal(got)
	}
}

func TestStateRoundTrip(t *testing.T) {
	ws, p, n, ok := DecodeState(EncodeState("ws.1", "sheets", "abc"))
	if !ok || ws != "ws.1" || p != "sheets" || n != "abc" {
		t.Fatal(ws, p, n, ok)
	}
	for _, bad := range []string{"", "a.b", "a..c", ".d3M.x", "a.!!.x"} {
		if _, _, _, ok := DecodeState(bad); ok {
			t.Errorf("%q decoded", bad)
		}
	}
}

func TestStartConsume(t *testing.T) {
	setup(t, func(w http.ResponseWriter, r *http.Request) {})
	ctx := context.Background()
	at, _ := Find("airtable")
	res := newResolver(t)
	start := func(ws string) (string, string) {
		u, nonce, err := Start(ctx, res, ws, 7, at, "https://app.test/cb")
		if err != nil {
			t.Fatal(err)
		}
		return u, nonce
	}
	u, nonce := start("ws1")
	pu, _ := url.Parse(u)
	q := pu.Query()
	if q.Get("code_challenge_method") != "S256" || q.Get("redirect_uri") != "https://app.test/cb" || q.Get("client_id") != "cid-AIRTABLE_OAUTH_CLIENT_ID" {
		t.Fatal(u)
	}
	if ws, id, n, _ := DecodeState(q.Get("state")); ws != "ws1" || id != "airtable" || n != nonce {
		t.Fatal(q.Get("state"))
	}
	// wrong browser cookie burns the state
	if _, _, err := Consume(ctx, res, "ws1", at, nonce, "other"); err != ErrBadState {
		t.Fatal(err)
	}
	if _, _, err := Consume(ctx, res, "ws1", at, nonce, nonce); err != ErrBadState {
		t.Fatal("state reusable after a failed attempt:", err)
	}
	// happy path, then single use
	_, nonce = start("ws1")
	user, verifier, err := Consume(ctx, res, "ws1", at, nonce, nonce)
	if err != nil || user != 7 || verifier == "" {
		t.Fatal(user, verifier, err)
	}
	if _, _, err := Consume(ctx, res, "ws1", at, nonce, nonce); err != ErrBadState {
		t.Fatal("second use:", err)
	}
	// another workspace's state does not exist here
	_, nonce = start("ws1")
	if _, _, err := Consume(ctx, res, "ws2", at, nonce, nonce); err != ErrBadState {
		t.Fatal("wrong workspace:", err)
	}
	// expired
	_, nonce = start("ws1")
	Now = func() time.Time { return time.Now().Add(StateTTL + time.Second) }
	if _, _, err := Consume(ctx, res, "ws1", at, nonce, nonce); err != ErrBadState {
		t.Fatal("expired:", err)
	}
}

func TestExchangeAndRefresh(t *testing.T) {
	var calls []url.Values
	var auth []string
	idTok := "x." + base64.RawURLEncoding.EncodeToString([]byte(`{"email":"ops@example.com"}`)) + ".y"
	setup(t, func(w http.ResponseWriter, r *http.Request) {
		_ = r.ParseForm()
		calls = append(calls, r.PostForm)
		auth = append(auth, r.Header.Get("Authorization"))
		w.Header().Set("Content-Type", "application/json")
		if r.PostForm.Get("grant_type") == "authorization_code" {
			_, _ = w.Write([]byte(`{"access_token":"at-1","refresh_token":"rt-1","expires_in":3600,"id_token":"` + idTok + `"}`))
			return
		}
		_, _ = w.Write([]byte(`{"access_token":"at-2","expires_in":3600}`))
	})
	ctx := context.Background()
	r := newResolver(t)
	p, _ := Find("sheets")
	if err := Exchange(ctx, r, "ws1", p, "code-1", "", "https://app.test/cb"); err != nil {
		t.Fatal(err)
	}
	if f := calls[0]; f.Get("code") != "code-1" || f.Get("client_secret") != "cid-GOOGLE_OAUTH_CLIENT_SECRET" || f.Get("redirect_uri") != "https://app.test/cb" {
		t.Fatal(f)
	}
	if st, _ := StatusOf(ctx, r, "ws1", p); !st.Connected || st.Account != "ops@example.com" {
		t.Fatal(st)
	}
	// fresh token: no refresh call
	if v, err := r.Credential(ctx, "ws1", "GOOGLE_SHEETS_TOKEN"); v != "at-1" || err != nil || len(calls) != 1 {
		t.Fatal(v, err, len(calls))
	}
	// within 2 minutes of expiry: refreshed once, refresh token kept
	Now = func() time.Time { return time.Now().Add(59 * time.Minute) }
	if v, _ := r.Credential(ctx, "ws1", "GOOGLE_SHEETS_TOKEN"); v != "at-2" || len(calls) != 2 || calls[1].Get("refresh_token") != "rt-1" {
		t.Fatal(v, len(calls))
	}
	if v, _ := r.Credential(ctx, "ws1", "GOOGLE_SHEETS_TOKEN"); v != "at-2" || len(calls) != 2 {
		t.Fatal("refreshed twice", v, len(calls))
	}
	// other workspaces and pasted tokens are untouched
	_ = r.Set(ctx, "ws2", "GOOGLE_SHEETS_TOKEN", "pasted")
	if v, _ := r.Credential(ctx, "ws2", "GOOGLE_SHEETS_TOKEN"); v != "pasted" {
		t.Fatal(v)
	}
	// disconnect clears everything
	if err := Disconnect(ctx, r, "ws1", p); err != nil {
		t.Fatal(err)
	}
	if v, _ := r.Credential(ctx, "ws1", "GOOGLE_SHEETS_TOKEN"); v != "" {
		t.Fatal("token survived disconnect")
	}
	// Airtable authenticates with Basic and sends the PKCE verifier
	at, _ := Find("airtable")
	if err := Exchange(ctx, r, "ws1", at, "c", "ver", "https://app.test/cb"); err != nil {
		t.Fatal(err)
	}
	last := len(calls) - 1
	if !strings.HasPrefix(auth[last], "Basic ") || calls[last].Get("client_secret") != "" || calls[last].Get("code_verifier") != "ver" {
		t.Fatal(auth[last], calls[last])
	}
}

func TestExchangeErrorHasNoBody(t *testing.T) {
	setup(t, func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(400)
		_, _ = w.Write([]byte(`{"error":"invalid_grant","secret":"leak-me"}`))
	})
	p, _ := Find("hubspot")
	err := Exchange(context.Background(), newResolver(t), "ws1", p, "c", "", "https://app.test/cb")
	if err == nil || strings.Contains(err.Error(), "leak-me") {
		t.Fatal(err)
	}
}
