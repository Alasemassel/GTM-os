// Package oauthconn connects a workspace's Google Sheets, HubSpot, Airtable and Salesforce integrations through
// the provider's OAuth sign-in. The tokens are workspace secrets (secrets.Resolver, encrypted): the access token
// lands in the key the integration client already reads (GOOGLE_SHEETS_TOKEN, HUBSPOT_TOKEN, ...), so the clients
// are unchanged, and secrets.TokenHook (installed by init) refreshes it before it expires. A pasted token without
// a refresh token keeps working as before.
//
// The pending sign-in (state) is a workspace secret too (<Key>_OAUTH_STATE): one per workspace and provider, single
// use, 10 minutes, bound to the user who started it and to the browser that started it (HttpOnly cookie).
// Codes and tokens are never logged.
package oauthconn

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/egress"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/secrets"
)

// Provider is one OAuth-connectable integration.
type Provider struct {
	ID        string // the registry.json integration id
	Name      string
	EnvPrefix string // <EnvPrefix>_OAUTH_CLIENT_ID / _SECRET
	Key       string // secret key prefix: <Key>_REFRESH_TOKEN, _TOKEN_EXPIRES_AT, _OAUTH_ACCOUNT, _OAUTH_STATE
	TokenKey  string // the secret the integration client reads the access token from
	AuthURL   string
	TokenURL  string
	RevokeURL string // best-effort revoke on disconnect ("" = none)
	Scopes    string
	Extra     url.Values
	PKCE      bool // S256
	BasicAuth bool // client credentials in an Authorization: Basic header instead of the form
}

// Providers is the fixed catalogue (code, not configuration).
var Providers = []Provider{
	{ID: "sheets", Name: "Google", EnvPrefix: "GOOGLE", Key: "GOOGLE_SHEETS", TokenKey: "GOOGLE_SHEETS_TOKEN",
		AuthURL: "https://accounts.google.com/o/oauth2/v2/auth", TokenURL: "https://oauth2.googleapis.com/token",
		RevokeURL: "https://oauth2.googleapis.com/revoke",
		Scopes:    "https://www.googleapis.com/auth/spreadsheets openid email",
		Extra:     url.Values{"access_type": {"offline"}, "prompt": {"consent"}}},
	{ID: "hubspot", Name: "HubSpot", EnvPrefix: "HUBSPOT", Key: "HUBSPOT", TokenKey: "HUBSPOT_TOKEN",
		AuthURL: "https://app.hubspot.com/oauth/authorize", TokenURL: "https://api.hubapi.com/oauth/v1/token",
		Scopes: "crm.objects.contacts.write crm.objects.contacts.read crm.objects.companies.write"},
	{ID: "airtable", Name: "Airtable", EnvPrefix: "AIRTABLE", Key: "AIRTABLE", TokenKey: "AIRTABLE_TOKEN",
		AuthURL: "https://airtable.com/oauth2/v1/authorize", TokenURL: "https://airtable.com/oauth2/v1/token",
		Scopes: "data.records:read data.records:write schema.bases:read", PKCE: true, BasicAuth: true},
	{ID: "salesforce", Name: "Salesforce", EnvPrefix: "SALESFORCE", Key: "SALESFORCE", TokenKey: "SALESFORCE_ACCESS_TOKEN",
		AuthURL: "https://login.salesforce.com/services/oauth2/authorize", TokenURL: "https://login.salesforce.com/services/oauth2/token",
		Scopes: "api refresh_token"},
}

// salesforceInstanceKey receives the token response's instance_url (crm.Salesforce validates it on use).
const salesforceInstanceKey = "SALESFORCE_INSTANCE_URL"

const (
	StateTTL      = 10 * time.Minute
	refreshMargin = 2 * time.Minute
	// defaultLifetime is assumed when a token response has no expires_in (Salesforce).
	defaultLifetime = time.Hour
	// CookieName carries the browser binding of a pending sign-in.
	CookieName = "opengtm_oauth"
	// CallbackPath is the redirect URI path registered with every provider.
	CallbackPath = "/api/integrations/oauth/callback"
)

// Package hooks; tests replace them.
var (
	HTTP   = egress.NewClient(nil) // token endpoints are fixed public hosts
	Getenv = os.Getenv
	Now    = time.Now
)

func init() { secrets.TokenHook = refreshHook }

// Find returns the provider with integration id.
func Find(id string) (Provider, bool) {
	for _, p := range Providers {
		if p.ID == id {
			return p, true
		}
	}
	return Provider{}, false
}

// ForTokenKey returns the provider whose access token feeds key.
func ForTokenKey(key string) (Provider, bool) {
	for _, p := range Providers {
		if p.TokenKey == key {
			return p, true
		}
	}
	return Provider{}, false
}

func (p Provider) clientID() string {
	return strings.TrimSpace(Getenv(p.EnvPrefix + "_OAUTH_CLIENT_ID"))
}
func (p Provider) clientSecret() string {
	return strings.TrimSpace(Getenv(p.EnvPrefix + "_OAUTH_CLIENT_SECRET"))
}

// EnvHint names the environment pair an operator sets to make p connectable.
func (p Provider) EnvHint() string { return p.EnvPrefix + "_OAUTH_CLIENT_ID/SECRET" }

// Configured reports whether the operator set p's client credentials.
func (p Provider) Configured() bool { return p.clientID() != "" && p.clientSecret() != "" }

func (p Provider) refreshKey() string { return p.Key + "_REFRESH_TOKEN" }
func (p Provider) expiryKey() string  { return p.Key + "_TOKEN_EXPIRES_AT" }
func (p Provider) accountKey() string { return p.Key + "_OAUTH_ACCOUNT" }
func (p Provider) stateKey() string   { return p.Key + "_OAUTH_STATE" }

// wsGet reads a workspace-level secret only (never global or environment).
func wsGet(ctx context.Context, r *secrets.Resolver, ws, key string) (string, error) {
	v, src, err := r.Get(ctx, ws, key)
	if err != nil || src != secrets.SourceWorkspace {
		return "", err
	}
	return v, nil
}

// Status is a provider's connection in one workspace.
type Status struct {
	Connected bool
	Account   string
}

// StatusOf reports whether ws holds an OAuth refresh token for p.
func StatusOf(ctx context.Context, r *secrets.Resolver, ws string, p Provider) (Status, error) {
	rt, err := wsGet(ctx, r, ws, p.refreshKey())
	if err != nil || rt == "" {
		return Status{}, err
	}
	acct, err := wsGet(ctx, r, ws, p.accountKey())
	return Status{Connected: true, Account: acct}, err
}

type pending struct {
	NonceHash string `json:"n"`
	User      int32  `json:"u"`
	Verifier  string `json:"v,omitempty"`
	Expires   int64  `json:"e"`
}

func randToken() string {
	b := make([]byte, 32)
	_, _ = rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

func hash(s string) string { h := sha256.Sum256([]byte(s)); return hex.EncodeToString(h[:]) }

// Challenge is the PKCE S256 code_challenge of verifier.
func Challenge(verifier string) string {
	h := sha256.Sum256([]byte(verifier))
	return base64.RawURLEncoding.EncodeToString(h[:])
}

// Start records a pending sign-in for (ws, p, user) and returns the authorization URL and the nonce the
// caller sets as the CookieName cookie. A newer Start replaces an unfinished one.
func Start(ctx context.Context, r *secrets.Resolver, ws string, user int32, p Provider, redirectURI string) (authURL, nonce string, err error) {
	nonce = randToken()
	pd := pending{NonceHash: hash(nonce), User: user, Expires: Now().Add(StateTTL).Unix()}
	q := url.Values{
		"response_type": {"code"}, "client_id": {p.clientID()}, "redirect_uri": {redirectURI},
		"scope": {p.Scopes}, "state": {EncodeState(ws, p.ID, nonce)},
	}
	for k, v := range p.Extra {
		q[k] = v
	}
	if p.PKCE {
		pd.Verifier = randToken()
		q.Set("code_challenge", Challenge(pd.Verifier))
		q.Set("code_challenge_method", "S256")
	}
	raw, _ := json.Marshal(pd)
	if err := r.Set(ctx, ws, p.stateKey(), string(raw)); err != nil {
		return "", "", fmt.Errorf("oauthconn: save state: %w", err)
	}
	return p.AuthURL + "?" + q.Encode(), nonce, nil
}

// EncodeState is <nonce>.<base64url workspace>.<provider id>.
func EncodeState(ws, provider, nonce string) string {
	return nonce + "." + base64.RawURLEncoding.EncodeToString([]byte(ws)) + "." + provider
}

// DecodeState splits a state parameter.
func DecodeState(state string) (ws, provider, nonce string, ok bool) {
	parts := strings.Split(state, ".")
	if len(parts) != 3 || parts[0] == "" || parts[2] == "" {
		return "", "", "", false
	}
	b, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil || len(b) == 0 {
		return "", "", "", false
	}
	return string(b), parts[2], parts[0], true
}

// ErrBadState is any state that is unknown, used, expired or from another browser.
var ErrBadState = errors.New("oauthconn: invalid or expired sign-in")

// Consume validates and burns the pending sign-in for (ws, p): it is cleared before any check, so a state is
// usable once. cookieNonce is the CookieName cookie of the callback request. It returns the starting user and
// the PKCE verifier.
func Consume(ctx context.Context, r *secrets.Resolver, ws string, p Provider, nonce, cookieNonce string) (user int32, verifier string, err error) {
	l := lockFor(ws, p.ID)
	l.Lock()
	defer l.Unlock()
	raw, err := wsGet(ctx, r, ws, p.stateKey())
	if err != nil {
		return 0, "", err
	}
	if raw == "" {
		return 0, "", ErrBadState
	}
	if err := r.Clear(ctx, ws, p.stateKey()); err != nil {
		return 0, "", err
	}
	var pd pending
	if json.Unmarshal([]byte(raw), &pd) != nil || Now().Unix() > pd.Expires ||
		subtle.ConstantTimeCompare([]byte(pd.NonceHash), []byte(hash(nonce))) != 1 ||
		subtle.ConstantTimeCompare([]byte(nonce), []byte(cookieNonce)) != 1 {
		return 0, "", ErrBadState
	}
	return pd.User, pd.Verifier, nil
}

type tokenResponse struct {
	AccessToken  string `json:"access_token"`
	RefreshToken string `json:"refresh_token"`
	ExpiresIn    int64  `json:"expires_in"`
	IDToken      string `json:"id_token"`
	InstanceURL  string `json:"instance_url"`
}

// postToken calls p's token endpoint. Error strings carry the HTTP status only, never the body.
func postToken(ctx context.Context, p Provider, form url.Values) (tokenResponse, error) {
	var tr tokenResponse
	if p.BasicAuth {
		form.Del("client_secret")
	} else {
		form.Set("client_secret", p.clientSecret())
	}
	form.Set("client_id", p.clientID())
	cctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(cctx, http.MethodPost, p.TokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return tr, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Accept", "application/json")
	if p.BasicAuth {
		req.SetBasicAuth(url.QueryEscape(p.clientID()), url.QueryEscape(p.clientSecret()))
	}
	resp, err := HTTP.Do(req)
	if err != nil {
		return tr, fmt.Errorf("oauthconn: %s token endpoint unreachable", p.ID)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if resp.StatusCode != http.StatusOK {
		return tr, fmt.Errorf("oauthconn: %s token endpoint answered %d", p.ID, resp.StatusCode)
	}
	if json.Unmarshal(body, &tr) != nil || tr.AccessToken == "" {
		return tr, fmt.Errorf("oauthconn: %s token response has no access token", p.ID)
	}
	return tr, nil
}

// save stores a token response for ws. A response without a refresh token keeps the stored one.
func save(ctx context.Context, r *secrets.Resolver, ws string, p Provider, tr tokenResponse) error {
	life := time.Duration(tr.ExpiresIn) * time.Second
	if life <= 0 {
		life = defaultLifetime
	}
	kv := [][2]string{
		{p.TokenKey, tr.AccessToken},
		{p.refreshKey(), tr.RefreshToken},
		{p.expiryKey(), strconv.FormatInt(Now().Add(life).Unix(), 10)},
	}
	if p.ID == "salesforce" {
		kv = append(kv, [2]string{salesforceInstanceKey, tr.InstanceURL})
	}
	for _, e := range kv {
		if err := r.Set(ctx, ws, e[0], e[1]); err != nil {
			return fmt.Errorf("oauthconn: save %s: %w", e[0], err)
		}
	}
	return nil
}

// Exchange trades an authorization code for tokens and stores them for ws.
func Exchange(ctx context.Context, r *secrets.Resolver, ws string, p Provider, code, verifier, redirectURI string) error {
	form := url.Values{"grant_type": {"authorization_code"}, "code": {code}, "redirect_uri": {redirectURI}}
	if verifier != "" {
		form.Set("code_verifier", verifier)
	}
	tr, err := postToken(ctx, p, form)
	if err != nil {
		return err
	}
	if tr.RefreshToken == "" {
		return fmt.Errorf("oauthconn: %s returned no refresh token", p.ID)
	}
	if err := save(ctx, r, ws, p, tr); err != nil {
		return err
	}
	if acct := idTokenEmail(tr.IDToken); acct != "" {
		return r.Set(ctx, ws, p.accountKey(), acct)
	}
	return nil
}

// idTokenEmail reads the email claim of an OpenID ID token WITHOUT verifying it: display only, never trusted.
func idTokenEmail(tok string) string {
	parts := strings.Split(tok, ".")
	if len(parts) != 3 {
		return ""
	}
	b, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return ""
	}
	var c struct {
		Email string `json:"email"`
	}
	_ = json.Unmarshal(b, &c)
	return c.Email
}

// Disconnect clears p's OAuth secrets for ws (the access token too) and best-effort revokes the refresh token.
func Disconnect(ctx context.Context, r *secrets.Resolver, ws string, p Provider) error {
	rt, err := wsGet(ctx, r, ws, p.refreshKey())
	if err != nil {
		return err
	}
	keys := []string{p.TokenKey, p.refreshKey(), p.expiryKey(), p.accountKey(), p.stateKey()}
	if p.ID == "salesforce" {
		keys = append(keys, salesforceInstanceKey)
	}
	for _, k := range keys {
		if err := r.Clear(ctx, ws, k); err != nil {
			return fmt.Errorf("oauthconn: clear %s: %w", k, err)
		}
	}
	if rt != "" && p.RevokeURL != "" {
		cctx, cancel := context.WithTimeout(ctx, 5*time.Second)
		defer cancel()
		req, _ := http.NewRequestWithContext(cctx, http.MethodPost, p.RevokeURL, strings.NewReader(url.Values{"token": {rt}}.Encode()))
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		if resp, err := HTTP.Do(req); err == nil {
			resp.Body.Close()
		}
	}
	return nil
}

// ponytail: per-process locks; several API/worker instances may refresh the same token concurrently (harmless
// for Google/HubSpot/Salesforce; Airtable rotates refresh tokens, so a loser may need a reconnect). Upgrade to a
// pg_advisory_xact_lock keyed on (ws, provider) if that bites.
var locks sync.Map

func lockFor(ws, provider string) *sync.Mutex {
	m, _ := locks.LoadOrStore(ws+"\x00"+provider, &sync.Mutex{})
	return m.(*sync.Mutex)
}

// refreshHook is secrets.TokenHook: for an OAuth-connected workspace it returns an access token valid for at
// least refreshMargin, refreshing it first when needed. "" means "not OAuth-connected, resolve as before".
// A failed refresh falls back to the stored access token (the vendor call then reports the 401).
func refreshHook(ctx context.Context, r *secrets.Resolver, ws, key string) (string, error) {
	p, ok := ForTokenKey(key)
	if !ok || ws == "" {
		return "", nil
	}
	fresh := func() (access, refresh string, valid bool, err error) {
		if refresh, err = wsGet(ctx, r, ws, p.refreshKey()); err != nil || refresh == "" {
			return "", "", false, err
		}
		if access, err = wsGet(ctx, r, ws, p.TokenKey); err != nil {
			return "", "", false, err
		}
		exp, _ := wsGet(ctx, r, ws, p.expiryKey())
		at, _ := strconv.ParseInt(exp, 10, 64)
		return access, refresh, access != "" && Now().Add(refreshMargin).Unix() < at, nil
	}
	access, refresh, valid, err := fresh()
	if err != nil || refresh == "" || valid {
		return access, err
	}
	l := lockFor(ws, p.ID)
	l.Lock()
	defer l.Unlock()
	if access, refresh, valid, err = fresh(); err != nil || refresh == "" || valid { // another caller refreshed
		return access, err
	}
	if !p.Configured() {
		return access, nil
	}
	tr, err := postToken(ctx, p, url.Values{"grant_type": {"refresh_token"}, "refresh_token": {refresh}})
	if err != nil {
		return access, nil
	}
	_ = save(ctx, r, ws, p, tr) // unsaved: the next call refreshes again
	return tr.AccessToken, nil
}
