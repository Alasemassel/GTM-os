package api

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/audit"
	"github.com/debpalash/OpenGTM/apps/backend-go/internal/httpx"
)

// Connect Claude: an admin links the runner to a Claude subscription from Settings. These routes proxy to the
// runner's /auth/* endpoints. Security-sensitive: the pasted code is forwarded only, never logged or echoed.

const claudeAuthTimeout = 90 * time.Second

// connection proxies one admin request to runnerPath. withBody forwards the JSON body (≤ 4 KiB); action, when
// set, is the audit action recorded on success.
func (h *claudeRoutes) connection(method, runnerPath string, withBody bool, action string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if h.client == nil {
			httpx.Detail(w, http.StatusServiceUnavailable, "Claude runner is not configured")
			return
		}
		var body io.Reader
		if withBody {
			b, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 4<<10))
			if err != nil || !json.Valid(b) {
				httpx.Detail(w, http.StatusUnprocessableEntity, "invalid JSON body")
				return
			}
			body = bytes.NewReader(b)
		}
		ctx, cancel := context.WithTimeout(r.Context(), claudeAuthTimeout)
		defer cancel()
		req, err := http.NewRequestWithContext(ctx, method, h.d.Config.ClaudeRunnerURL+runnerPath, body)
		if err != nil {
			httpx.Detail(w, http.StatusBadGateway, "Claude runner unavailable")
			return
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Runner-Token", h.d.Config.ClaudeRunnerToken.Reveal())
		resp, err := h.client.Do(req)
		if err != nil {
			httpx.Detail(w, http.StatusBadGateway, "Claude runner unavailable")
			return
		}
		defer resp.Body.Close()
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<16))
		if resp.StatusCode != http.StatusOK {
			var e struct {
				Error string `json:"error"`
			}
			_ = json.Unmarshal(raw, &e)
			status := resp.StatusCode
			if status < 400 || status >= 500 || status == http.StatusUnauthorized {
				// Runner faults (and a token mismatch) are a bad gateway to the browser; its 4xx are the user's.
				status = http.StatusBadGateway
			}
			if e.Error == "" || status == http.StatusBadGateway {
				e.Error = "Claude runner error (" + strconv.Itoa(resp.StatusCode) + ")"
			}
			httpx.Detail(w, status, e.Error)
			return
		}
		var out map[string]any
		if json.Unmarshal(raw, &out) != nil {
			httpx.Detail(w, http.StatusBadGateway, "Claude runner sent an invalid reply")
			return
		}
		if action != "" {
			audit.SetMetadata(r.Context(), map[string]any{"action": action})
		}
		h.mu.Lock()
		h.healthAt = time.Time{} // re-probe: runner_configured changes with the login
		h.mu.Unlock()
		httpx.WriteJSON(w, http.StatusOK, out)
	}
}
