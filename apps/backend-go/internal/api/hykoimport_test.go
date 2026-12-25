package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func feedNamed(h hykoAgents, kind string) hykoFeed {
	for _, f := range h.feeds() {
		if f.kind == kind {
			return f
		}
	}
	return hykoFeed{}
}

func TestHykoImportKeys(t *testing.T) {
	if hykoOrgKey("Malt Freelance Network", "fr") != hykoOrgKey("malt freelance-network", "FR") {
		t.Fatal("org key must ignore case and punctuation")
	}
	if hykoOrgKey("Freelance Network", "FR") == hykoOrgKey("Freelance Network", "BE") {
		t.Fatal("same name, two countries: two organisations")
	}
	if hykoPersonKey(" https://www.linkedin.com/in/Sara ") != hykoPersonKey("https://www.linkedin.com/in/sara") {
		t.Fatal("person key")
	}
	for agent, want := range map[string]string{
		"":            "radar,linkedin,starter,content,conferences",
		"linkedin":    "linkedin,starter",
		"starter":     "starter",
		"conferences": "conferences",
	} {
		var got []string
		for _, f := range (hykoAgents{}).feeds() {
			if feedOf(agent, f.kind) {
				got = append(got, f.kind)
			}
		}
		if strings.Join(got, ",") != want {
			t.Errorf("finished %q refreshes %v, want %s", agent, got, want)
		}
	}
	if nonUSPlace.FindString("Fractional CFO, Paris & London") != "Paris" || nonUSPlace.FindString("Consultant in Ukraine") != "" ||
		nonUSPlace.FindString("Ops lead, Austin TX") != "" {
		t.Fatal("place words")
	}
}

func TestHykoLinkedinLeadsFeed(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Query().Get("kind") {
		case "partner":
			_, _ = w.Write([]byte(`{"leads": [{"name": "Omar B.", "headline": "Automation agency, Dubai", "profile_url": "https://www.linkedin.com/in/omar", "kind": "partner"}]}`))
		case "lead":
			_, _ = w.Write([]byte(`{"leads": [{"name": "Sara A.", "headline": "Head of Ops", "profile_url": "https://www.linkedin.com/in/Sara",
				"topic_label": "AI agents", "kind": "lead", "reason": "Asks how to automate her reports", "post_text": "Anyone using AI agents for weekly reports?",
				"post_url": "https://lnkd.in/p", "posted_at": null, "status": "new"}]}`))
		default:
			t.Errorf("unexpected kind %q", r.URL.Query().Get("kind"))
		}
	}))
	defer up.Close()
	h := hykoAgents{base: up.URL, client: up.Client()}
	items, err := h.linkedinLeads(httptest.NewRequest("GET", "/", nil).Context())
	if err != nil || len(items) != 2 {
		t.Fatalf("items %v err %v", items, err)
	}
	if v, _ := items[0].row.Get("Why"); v != "Asks how to automate her reports" {
		t.Fatalf("why %v", v)
	}
	if v, _ := items[0].row.Get("Outside US"); v != "" {
		t.Fatalf("outside US %v", v)
	}
	if v, _ := items[1].row.Get("Outside US"); v != "Dubai" {
		t.Fatalf("outside US %v", v)
	}
	if _, ok := items[0].row.Get("Faith-related"); ok {
		t.Fatal("no faith column")
	}
	stored := map[string]string{"linkedin_url": "https://www.linkedin.com/in/Sara"}
	if got := feedNamed(h, "linkedin").rowKeys(func(k string) string { return stored[k] }); got[0] != items[0].keys[0] {
		t.Fatalf("stored row key %q does not match %q", got[0], items[0].keys[0])
	}
}

func TestHykoStarterProspectsFeed(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/api/outreach/starter/orgs":
			_, _ = w.Write([]byte(`{"orgs": [{"name": "Freelance Network", "school": "freelance network", "state": "fr", "fit": 4, "contact": "hello@fn.example", "url": "https://a"},
				{"name": "Freelance Network", "state": "BE", "url": "https://b"}]}`))
		case r.URL.Path == "/api/linkedin/leads" && r.URL.Query().Get("kind") == "starter":
			_, _ = w.Write([]byte(`{"leads": [{"name": "Lea M.", "headline": "Independent consultant, Lyon", "profile_url": "https://www.linkedin.com/in/Lea",
				"kind": "starter", "reason": "Wants agents for her research", "post_url": "https://lnkd.in/q"}]}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer up.Close()
	h := hykoAgents{base: up.URL, client: up.Client()}
	feed := feedNamed(h, "starter")
	if feed.workbook != "Starter Pack prospects" {
		t.Fatalf("workbook %q", feed.workbook)
	}
	items, err := feed.fetch(httptest.NewRequest("GET", "/", nil).Context())
	if err != nil || len(items) != 3 || items[0].keys[0] == items[1].keys[0] {
		t.Fatalf("two orgs in two countries and one person: %v %v", items, err)
	}
	for col, want := range map[string]string{"Kind": "Organisation", "Type": "freelance network", "Country": "FR", "Fit": "4", "Contact": "hello@fn.example", "Source": "https://a"} {
		if v, _ := items[0].row.Get(col); v != want {
			t.Errorf("org %s = %v, want %q", col, v, want)
		}
	}
	for col, want := range map[string]string{"Kind": "Person", "Profile": "https://www.linkedin.com/in/Lea", "Why": "Wants agents for her research", "Outside US": "Lyon"} {
		if v, _ := items[2].row.Get(col); v != want {
			t.Errorf("person %s = %v, want %q", col, v, want)
		}
	}
	org := map[string]string{"kind": "Organisation", "name": "Freelance Network", "country": "BE"}
	if got := feed.rowKeys(func(k string) string { return org[k] }); got[0] != items[1].keys[0] {
		t.Fatalf("a stored BE org must match the BE find: %q vs %q", got[0], items[1].keys[0])
	}
	person := map[string]string{"kind": "Person", "profile": "https://www.linkedin.com/in/lea"}
	if got := feed.rowKeys(func(k string) string { return person[k] }); got[0] != items[2].keys[0] {
		t.Fatalf("a stored person must match the find: %q vs %q", got[0], items[2].keys[0])
	}
}
