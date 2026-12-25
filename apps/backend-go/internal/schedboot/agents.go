package schedboot

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/debpalash/OpenGTM/apps/backend-go/internal/egress"
)

// AgentsTick is the agents' schedule: every scheduler tick it asks the agents engine (HYKO_AGENTS_URL) to start
// each agent that is due. When an agent is due stays the engine's own rule (cadence.py: Issue Radar weekly, the events
// search monthly, at the time set there, never while hibernated, catching up after downtime);
// GTM OS keeps the clock, so the engine runs no schedule thread of its own. No URL: the agents are off.
func (d Deps) AgentsTick(ctx context.Context) (any, error) {
	get := d.Getenv
	if get == nil {
		get = osGetenv
	}
	base := strings.TrimRight(get("HYKO_AGENTS_URL"), "/")
	u, err := url.Parse(base)
	if base == "" || err != nil || u.Host == "" {
		return map[string]string{}, nil
	}
	client := egress.NewOperatorClient([]string{u.Host}) // the operator-set engine; its host:port skips the private-address block
	client.Timeout = 30 * time.Second
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/api/agents/tick", nil)
	if err != nil {
		return nil, err
	}
	req.Host = "localhost" // the engine answers only requests that name it local (its guard)
	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("schedboot: agents tick: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("schedboot: agents tick: status %d", resp.StatusCode)
	}
	var out struct {
		Started map[string]string `json:"started"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&out); err != nil {
		return nil, fmt.Errorf("schedboot: agents tick: %w", err)
	}
	if len(out.Started) > 0 {
		d.log().Info("schedboot: agents started on schedule", "started", out.Started)
	}
	return out.Started, nil
}
