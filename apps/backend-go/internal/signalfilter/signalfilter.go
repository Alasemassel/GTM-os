// Package signalfilter holds the pure clean-up rules the poller applies to news
// items before they become signals: a conservative non-English check, the
// workspace's exclude terms, and the headline normalisation used for
// near-duplicate detection.
package signalfilter

import (
	"regexp"
	"strings"
	"unicode"
)

// TermsKey is the non-secret workspace setting listing exclude terms (comma-separated).
const TermsKey = "SIGNAL_EXCLUDE_TERMS"

var english = set("a an the and or but of to in on at for from with by as is are was were be been has have had will would can could should may might not no new after before over under into about than this that these those it its his her their our your who what why how when where which more most up down out off amid says say said gets get top best first last vs")

// foreign is a short list of common function words of other languages (French,
// Spanish, Portuguese, Italian, German, Dutch, Turkish, Indonesian/Malay,
// Kinyarwanda/Swahili). Two of them in a headline with no English function
// words marks it as foreign.
var foreign = set("le les des du et est une sur pour dans avec qui el los las del y que por con para una es ao os das dos não em il di che per dei della der die das und ist nicht mit von zu auf ein eine het een van voor ve bir için ile bu yang dan dengan untuk dari ini ya mu na bya kwa wa za cya ku ni yo iyo muri")

func set(words string) map[string]bool {
	m := map[string]bool{}
	for _, w := range strings.Fields(words) {
		m[w] = true
	}
	return m
}

var wordRE = regexp.MustCompile(`[\p{L}\p{N}']+`)

// NotEnglish reports whether a headline is clearly not English. It keeps
// anything doubtful (an English headline with a foreign name stays).
func NotEnglish(title string) bool {
	letters, nonLatin := 0, 0
	for _, r := range title {
		if unicode.IsLetter(r) {
			letters++
			if !unicode.Is(unicode.Latin, r) {
				nonLatin++
			}
		}
	}
	if letters == 0 {
		return false
	}
	if nonLatin*10 >= letters*3 { // ponytail: 30% non-Latin letters; a mostly-Latin headline with a name in another script stays
		return true
	}
	words := wordRE.FindAllString(strings.ToLower(strings.ReplaceAll(title, "’", "'")), -1)
	if len(words) < 4 {
		return false
	}
	eng, marks := 0, 0
	for _, w := range words {
		if english[w] {
			eng++
		}
		if foreign[w] || hasDiacritic(w) {
			marks++
		}
	}
	return eng*10 < len(words) && marks >= 2
}

func hasDiacritic(w string) bool {
	for _, r := range w {
		if r > unicode.MaxASCII && unicode.Is(unicode.Latin, r) {
			return true
		}
	}
	return false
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
