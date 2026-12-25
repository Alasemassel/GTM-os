package signalfilter

import "testing"

func TestExcluded(t *testing.T) {
	terms := Terms(" Nigeria, trailer ,, Scholarship Fund ")
	for _, c := range []struct {
		in   string
		want bool
	}{
		{"AI lab opens in Nigeria", true},
		{"NIGERIA's new AI act", true},
		{"Dune trailer drops", true},
		{"Nigerian AI market grows", false}, // whole words only
		{"Trailers galore", false},
		{"New scholarship  fund for AI students", true},
		{"Scholarship news", false},
		{"Nothing to see", false},
	} {
		if got := Excluded(c.in, terms); got != c.want {
			t.Errorf("Excluded(%q) = %v, want %v", c.in, got, c.want)
		}
	}
	if Excluded("anything", nil) {
		t.Error("no terms must exclude nothing")
	}
}

func TestNormalize(t *testing.T) {
	a := Normalize("UiPath Launches  New Agents! - Reuters")
	b := Normalize("uipath launches new agents - Yahoo Finance")
	if a != "uipath launches new agents" || a != b {
		t.Fatalf("%q vs %q", a, b)
	}
	if Normalize("A - B - C") != "a b" {
		t.Fatalf("%q", Normalize("A - B - C"))
	}
}

func TestRelevant(t *testing.T) {
	if !Relevant("anything", Terms(DefaultInclude)) || !Relevant("anything", nil) {
		t.Error("no include terms keep everything")
	}
	include := Terms("AI agent, automation, no-code, agentic, self-hosted")
	for _, c := range []struct {
		in   string
		want bool
	}{
		{"UiPath bets on agentic automation - Reuters", true},
		{"A no-code AI agent builder raises its Series A", true},
		{"BNP Paribas moves AI workloads to self-hosted models", true},
		{"Dune trailer drops this week - Variety", false},
		{"Automations galore", false}, // whole words only
	} {
		if got := Relevant(c.in, include); got != c.want {
			t.Errorf("Relevant(%q) = %v, want %v", c.in, got, c.want)
		}
	}
}

func TestSameStory(t *testing.T) {
	same := [][2]string{
		{"UiPath launches agentic automation platform for banks in Europe - Reuters",
			"UiPath unveils agentic automation platform for European banks - TechCrunch"},
		{"Mistral lance une plateforme d'agents IA souveraine pour les entreprises - Les Echos",
			"Mistral lance sa plateforme d'agents IA souveraine pour entreprises - BFM"},
	}
	for _, p := range same {
		if !SameStory(Normalize(p[0]), Normalize(p[1])) {
			t.Errorf("same story: %q / %q", p[0], p[1])
		}
	}
	different := [][2]string{
		{"Zapier launches new AI agents - Reuters", "Gumloop launches new AI agents - Reuters"},
		{"n8n raises Series C to grow its automation platform", "Activepieces open-sources its automation platform"},
		{"Le nouveau plan pour les PME et les ETI - Les Echos", "Le nouveau plan pour les banques et les assureurs - Le Monde"},
	}
	for _, p := range different {
		if SameStory(Normalize(p[0]), Normalize(p[1])) {
			t.Errorf("different stories: %q / %q", p[0], p[1])
		}
	}
}

func TestSkippedKeepsCompetitors(t *testing.T) {
	terms := Terms("nigeria, trailer")
	if !Skipped("Lagos fintech raises seed round in Nigeria", terms) {
		t.Error("a skip word skips")
	}
	if Skipped("Zapier opens an office in Nigeria", terms) {
		t.Error("competitor news is kept despite a skip word")
	}
	if !Skipped("Make your own trailer", terms) {
		t.Error("an everyday word is not a competitor")
	}
}
