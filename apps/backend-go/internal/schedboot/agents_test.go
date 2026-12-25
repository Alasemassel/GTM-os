package schedboot

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestAgentsTick(t *testing.T) {
	var host, path string
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		host, path = r.Host, r.Method+" "+r.URL.Path
		_, _ = w.Write([]byte(`{"started": {"radar": "schedule"}}`))
	}))
	defer up.Close()
	d := Deps{Getenv: func(k string) string { return map[string]string{"HYKO_AGENTS_URL": up.URL + "/"}[k] }}
	got, err := d.AgentsTick(context.Background())
	if err != nil || got.(map[string]string)["radar"] != "schedule" || host != "localhost" || path != "POST /api/agents/tick" {
		t.Fatalf("got %v %v host %q path %q", got, err, host, path)
	}
	off := Deps{Getenv: func(string) string { return "" }}
	if got, err := off.AgentsTick(context.Background()); err != nil || len(got.(map[string]string)) != 0 {
		t.Fatalf("no agents URL: %v %v", got, err)
	}
}
