// Package signalfilter holds the pure clean-up rules the poller applies to news
// items before they become signals: the workspace's exclude and include terms,
// and the headline normalisation and word overlap used for near-duplicate
// detection. Headlines in any language are kept (France and the Middle East are
// in scope).
package signalfilter

import (
	"regexp"
	"strings"
	"unicode"
)

// TermsKey is the non-secret workspace setting listing exclude terms (comma-separated).
const TermsKey = "SIGNAL_EXCLUDE_TERMS"

// IncludeKey is the non-secret workspace setting listing the topics a signal must mention (comma-separated; blank
// is DefaultInclude).
const IncludeKey = "SIGNAL_INCLUDE_TERMS"

// DefaultInclude is empty: with no include terms set, every headline a watch matched is kept. A workspace narrows
// its news by setting Signal filters -> Keep only headlines mentioning.
const DefaultInclude = ""

// stopWords are common English and French words: they never make two headlines the same story (SameStory). They
// are not a language check; headlines in any language are kept.
var stopWords = set("a an the and or but of to in on at for from with by as is are was were be been has have had " +
	"will would can could should may might not no new after before over under into about than this that these those " +
	"it its his her their our your who what why how when where which more most up down out off amid says say said " +
	"gets get top best first last vs " +
	"le la les un une des du de au aux et ou mais est sont pour par sur dans avec sans sous chez qui que quoi dont " +
	"son sa ses leur leurs nouveau nouvelle nouveaux plus moins comme entre vers selon apres avant")

func set(words string) map[string]bool {
	m := map[string]bool{}
	for _, w := range strings.Fields(words) {
		m[w] = true
	}
	return m
}

// Terms parses the comma-separated exclude list (lowercased, blanks dropped).
func Terms(raw string) []string {
	var out []string
	for _, t := range strings.Split(raw, ",") {
		if t = strings.ToLower(strings.Join(strings.Fields(t), " ")); t != "" {
			out = append(out, t)
		}
	}
	return out
}

// competitors are the agent builders and automation platforms gtm/ICP.md names: news about them is kept even when
// it names a skip word. Only distinctive names: "Make" and "Dust" are everyday words, so they are left out.
var competitors = Terms("lindy, relevance ai, gumloop, mindstudio, sim ai, vellum, stack ai, botpress, copilot studio, " +
	"openai agent builder, le chat, n8n, zapier, activepieces, make.com, dust.tt")

// Skipped reports whether text names one of the skip terms and no competitor.
func Skipped(text string, terms []string) bool {
	return Excluded(text, terms) && !Excluded(text, competitors)
}

// Relevant reports whether text mentions one of include (whole words or phrases); no include terms keeps all.
func Relevant(text string, include []string) bool {
	return len(include) == 0 || Excluded(text, include)
}

// storyWords are a normalised headline's telling words: no common English or French words, nothing under three
// letters.
func storyWords(norm string) map[string]bool {
	out := map[string]bool{}
	for _, w := range strings.Fields(norm) {
		if len([]rune(w)) >= 3 && !stopWords[w] {
			out[w] = true
		}
	}
	return out
}

// SameStory reports whether two normalised headlines tell the same story in other words: at least four telling words
// in common, making up 60% of the shorter one.
// ponytail: word overlap, no AI; it cannot tell a series ("guide to X", "guide to Y") from a repeat.
func SameStory(a, b string) bool {
	wa, wb := storyWords(a), storyWords(b)
	shared := 0
	for w := range wa {
		if wb[w] {
			shared++
		}
	}
	return shared >= 4 && float64(shared) >= 0.6*float64(min(len(wa), len(wb)))
}

// Excluded reports whether text contains one of terms as a whole word or phrase (case-insensitive).
func Excluded(text string, terms []string) bool {
	text = strings.ToLower(strings.Join(strings.Fields(text), " "))
	for _, t := range terms {
		for i := 0; ; {
			j := strings.Index(text[i:], t)
			if j < 0 {
				break
			}
			j += i
			if !wordAt(text, j-1, true) && !wordAt(text, j+len(t), false) {
				return true
			}
			i = j + 1
		}
	}
	return false
}

// wordAt reports whether the rune ending (before=true) or starting at byte i is a letter or digit.
func wordAt(s string, i int, before bool) bool {
	if i < 0 || i >= len(s) {
		return false
	}
	var r rune
	if before {
		rs := []rune(s[:i+1])
		r = rs[len(rs)-1]
	} else {
		r = []rune(s[i:])[0]
	}
	return unicode.IsLetter(r) || unicode.IsDigit(r)
}

var nonWord = regexp.MustCompile(`[^\p{L}\p{N}]+`)

// Normalize is the near-duplicate key: lowercase, the " - Publisher" suffix
// removed, punctuation and whitespace collapsed to single spaces.
func Normalize(title string) string {
	t := strings.Join(strings.Fields(title), " ")
	if i := strings.LastIndex(t, " - "); i > 0 && len([]rune(t[i+3:])) <= 40 {
		t = t[:i]
	}
	return strings.TrimSpace(nonWord.ReplaceAllString(strings.ToLower(t), " "))
}
