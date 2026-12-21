package api

import (
	"errors"
	"log/slog"
	"net/http"
	"net/url"
	"strings"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/identity"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/oauthconn"
)

// OAuth "Connect" for workspace integrations (package oauthconn). Security-sensitive: the state is single use,
// expires after 10 minutes and is bound to the workspace, the starting user and the starting browser (cookie);
// the callback only ever redirects to the fixed /settings page; codes and tokens are never logged or echoed.

// requireManage resolves the workspace and checks integrations.manage (admin, editor), like wsUpdate.
func (s integrationRoutes) requireManage(w http.ResponseWriter, r *http.Request) (string, int32, bool) {
	ws, ok := s.resolveWorkspace(w, r)
	if !ok {
		return "", 0, false
	}
	p, _ := identity.PrincipalFrom(r.Context())
	allowed, err := s.st.HasPermission(r.Context(), ws, p.User.ID, "integrations.manage", "admin", "editor")
	if err != nil {
		s.fail(w, "permission")
		return "", 0, false
	}
	if !allowed {
		httpx.Detail(w, http.StatusForbidden, "Insufficient workspace role")
		return "", 0, false
	}
	return ws, p.User.ID, true
}

// redirectURI is {PUBLIC_BASE_URL, else SSO_REDIRECT_BASE_URL}/api/integrations/oauth/callback; "" when neither
// is set (never derived from the request).
func (s integrationRoutes) redirectURI() string {
	base := strings.TrimRight(s.publicBase, "/")
	if base == "" {
		return ""
	}
	return base + oauthconn.CallbackPath
}

func (s integrationRoutes) oauthProviders(w http.ResponseWriter, r *http.Request) {
	ws, ok := s.resolveWorkspace(w, r)
	if !ok {
		return
	}
	out := []map[string]any{}
	for _, p := range oauthconn.Providers {
		st, err := oauthconn.StatusOf(r.Context(), s.integ.WS, ws, p)
		if err != nil {
			s.fail(w, "oauth status")
			return
		}
		out = append(out, map[string]any{"id": p.ID, "name": p.Name, "connectable": p.Configured() && s.redirectURI() != "",
			"connected": st.Connected, "account": st.Account, "env": p.EnvHint()})
	}
	httpx.WriteJSON(w, http.StatusOK, map[string]any{"workspace_id": ws, "providers": out})
}

func (s integrationRoutes) oauthStart(w http.ResponseWriter, r *http.Request) {
	p, found := oauthconn.Find(r.PathValue("integration_id"))
	if !found {
		httpx.Detail(w, http.StatusNotFound, "Integration not found")
		return
	}
	ws, user, ok := s.requireManage(w, r)
	if !ok {
		return
	}
	redirect := s.redirectURI()
	if !p.Configured() || redirect == "" {
		httpx.Detail(w, http.StatusConflict, "Sign-in is not configured: set "+p.EnvHint()+" and PUBLIC_BASE_URL")
		return
	}
	authURL, nonce, err := oauthconn.Start(r.Context(), s.integ.WS, ws, user, p, redirect)
	if err != nil {
		s.fail(w, "oauth start")
		return
	}
	http.SetCookie(w, &http.Cookie{Name: oauthconn.CookieName, Value: nonce, Path: oauthconn.CallbackPath,
		MaxAge: int(oauthconn.StateTTL.Seconds()), HttpOnly: true, Secure: !strings.HasPrefix(redirect, "http://"),
		SameSite: http.SameSiteLaxMode})
	httpx.WriteJSON(w, http.StatusOK, map[string]any{"url": authURL})
}

// oauthCallback is unauthenticated (the provider redirects the browser here); the state binding is the check.
func (s integrationRoutes) oauthCallback(w http.ResponseWriter, r *http.Request) {
	http.SetCookie(w, &http.Cookie{Name: oauthconn.CookieName, Value: "", Path: oauthconn.CallbackPath, MaxAge: -1, HttpOnly: true})
	q := r.URL.Query()
	done := func(param, value string) {
		w.Header().Set("Location", "/settings?tab=integrations&"+param+"="+url.QueryEscape(value)) // fixed target
		w.WriteHeader(http.StatusFound)
	}
	ws, id, nonce, ok := oauthconn.DecodeState(q.Get("state"))
	p, found := oauthconn.Find(id)
	if !ok || !found {
		done("oauth_error", "invalid_state")
		return
	}
	cookie := ""
	if c, err := r.Cookie(oauthconn.CookieName); err == nil {
		cookie = c.Value
	}
	user, verifier, err := oauthconn.Consume(r.Context(), s.integ.WS, ws, p, nonce, cookie)
	switch {
	case errors.Is(err, oauthconn.ErrBadState):
		done("oauth_error", "invalid_state")
		return
	case err != nil:
		s.logger().Error("oauth callback state", "integration", p.ID, "error_type", errType(err))
		done("oauth_error", "server_error")
		return
	}
	if q.Get("error") != "" || q.Get("code") == "" {
		done("oauth_error", "denied")
		return
	}
	// The starter must still be allowed to manage integrations here.
	if allowed, err := s.st.HasPermission(r.Context(), ws, user, "integrations.manage", "admin", "editor"); err != nil || !allowed {
		done("oauth_error", "forbidden")
		return
	}
	if err := oauthconn.Exchange(r.Context(), s.integ.WS, ws, p, q.Get("code"), verifier, s.redirectURI()); err != nil {
		s.logger().Warn("oauth code exchange failed", "integration", p.ID, "error", err.Error()) // status only, no body
		done("oauth_error", "exchange_failed")
		return
	}
	done("connected", p.ID)
}

func (s integrationRoutes) oauthDisconnect(w http.ResponseWriter, r *http.Request) {
	p, found := oauthconn.Find(r.PathValue("integration_id"))
	if !found {
		httpx.Detail(w, http.StatusNotFound, "Integration not found")
		return
	}
	ws, _, ok := s.requireManage(w, r)
	if !ok {
		return
	}
	if err := oauthconn.Disconnect(r.Context(), s.integ.WS, ws, p); err != nil {
		s.fail(w, "oauth disconnect")
		return
	}
	httpx.WriteJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func (s integrationRoutes) logger() *slog.Logger {
	if s.log != nil {
		return s.log
	}
	return slog.Default()
}
