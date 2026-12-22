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
