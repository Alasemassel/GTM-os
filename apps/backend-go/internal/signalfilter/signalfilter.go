// Package signalfilter holds the pure clean-up rules the poller applies to news
// items before they become signals: the workspace's exclude terms and the
// headline normalisation used for near-duplicate detection.
package signalfilter

import (
	"regexp"
	"strings"
	"unicode"
)

// TermsKey is the non-secret workspace setting listing exclude terms (comma-separated).
const TermsKey = "SIGNAL_EXCLUDE_TERMS"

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
