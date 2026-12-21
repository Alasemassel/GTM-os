package signalfilter

import "testing"

func TestNotEnglish(t *testing.T) {
	for _, c := range []struct {
		in   string
		want bool
	}{
		{"Is SPUS Worth Buying After A 10% Drop? - Trefis", false},
		{"Halogen Shariah Bitcoin ETF debuts as Bursa Malaysia's most traded ETF", false},
		{"Wahed launches new halal fund in São Paulo", false},
		{"Muslim Students Association hosts Iftar at UCLA", false},
		{"Ben’Imana ibaye filime ya mbere Nyarwanda yanditse amateka mu bihembo bya Oscars - KigaliToday", true},
		{"Frankie Valli na Lance Henriksen bapfuye, Filime Dune irakumirirwa – Agezweho mu myidagaduro", true},
		{"La finance islamique progresse en France pour les épargnants", true},
		{"صندوق إسلامي جديد في دبي", true},
		{"Шариатский фонд запущен в Москве", true},
		{"", false},
	} {
		if got := NotEnglish(c.in); got != c.want {
			t.Errorf("NotEnglish(%q) = %v, want %v", c.in, got, c.want)
		}
	}
}

func TestExcluded(t *testing.T) {
	terms := Terms(" Nigeria, trailer ,, Scholarship Fund ")
	for _, c := range []struct {
		in   string
		want bool
	}{
		{"Halal fund opens in Nigeria", true},
		{"NIGERIA's new sukuk", true},
		{"Dune trailer drops", true},
		{"Nigerian sukuk market grows", false}, // whole words only
		{"Trailers galore", false},
		{"New scholarship  fund for Muslim students", true},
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
	a := Normalize("Wahed Launches  New Fund! - Reuters")
	b := Normalize("wahed launches new fund - Yahoo Finance")
	if a != "wahed launches new fund" || a != b {
		t.Fatalf("%q vs %q", a, b)
	}
	if Normalize("A - B - C") != "a b" {
		t.Fatalf("%q", Normalize("A - B - C"))
	}
}
