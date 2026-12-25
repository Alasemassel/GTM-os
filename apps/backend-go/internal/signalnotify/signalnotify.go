// Package signalnotify posts a short alert to the workspace's own Discord channel
// (workspace secret DISCORD_WEBHOOK_URL) when a watch poll inserts new signals.
// It is best-effort: every failure is logged (status only, never the URL, which
// carries a token) and swallowed.
package signalnotify

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

const (
	// WebhookKey is the workspace secret holding the Discord webhook URL.
	WebhookKey = "DISCORD_WEBHOOK_URL"
	// TypesKey is the optional, non-secret comma-separated list of signal types to post.
	TypesKey = "DISCORD_SIGNAL_TYPES"

	// MaxAge is the oldest signal Discord gets: older news, or news with no date of its own, stays in GTM OS only.
	MaxAge = 90 * 24 * time.Hour

	maxLines    = 10
	maxChars    = 1900
	maxTitle    = 120
	postTimeout = 5 * time.Second
)

// Item is one inserted signal.
type Item struct {
	Company, Type, Title, URL string
	// At is the signal time in Unix seconds (0 = unknown); shown in each reader's own time zone.
	At int64
}

var massMention = regexp.MustCompile(`(?i)@(everyone|here)`)

// escape neutralises Discord markdown and mentions in untrusted text.
func escape(s string) string {
	s = strings.Join(strings.Fields(s), " ") // no newlines: one line per signal
	s = massMention.ReplaceAllString(s, "$1")
	var b strings.Builder
	for _, r := range s {
		if strings.ContainsRune("\\*_~`|>@<[]", r) {
			b.WriteByte('\\')
		}
		b.WriteRune(r)
	}
	return b.String()
}

func cut(s string, n int) string {
	if r := []rune(s); len(r) > n {
		return string(r[:n-1]) + "…"
	}
	return s
}

// topics mirrors apps/web/src/lib/signal-brief.ts (TOPICS): the same label the
// Signals page shows, picked from the headline and company. Keep the two in sync.
var topics = []struct {
	label string
	re    *regexp.Regexp
}{
	{"Data sovereignty", regexp.MustCompile(`(?i)sovereign|data residency|\bgdpr\b|\bnis ?2\b|\bdora\b|ai act|on-?prem|air-?gapped|cloud act`)},
	{"Alternatives", regexp.MustCompile(`(?i)\b(n8n|uipath|lindy|relevance ai|copilot studio|agentforce|dust\.tt)\b`)},
	{"New leader", regexp.MustCompile(`(?i)\bnew (cio|coo|cto|cfo|chief)\b|appoints?|appointed|named (cio|coo|cfo|chief)|joins as`)},
	{"Event", regexp.MustCompile(`(?i)conference|summit|forum|expo|meetup|symposium|salon|convention`)},
	{"Ops & automation hiring", regexp.MustCompile(`(?i)hiring|recruit|job opening|automation (engineer|specialist|lead)|operations manager|revops`)},
	{"AI at work", regexp.MustCompile(`(?i)\bai\b|artificial intelligence|agentic|\bllms?\b|generative|automation`)},
}

// TopicLabel is the Signals page label for a signal ("Industry news" when no rule matches).
func TopicLabel(title, company string) string {
	h := title + " " + company
	for _, t := range topics {
		if t.re.MatchString(h) {
			return t.label
		}
	}
	return "Industry news"
}

// block renders one signal: company and type, the headline in a code box, then a
// small clickable "source · Read article" link (Discord -# subtext; <url> keeps the
// preview off). A code box cannot hold a clickable link, hence the separate line.
func block(it Item) string {
	company := it.Company
	if company == "" {
		company = "Unknown company"
	}
	title, source := splitSource(strings.Join(strings.Fields(it.Title), " "))
	// Inside a code box only backticks matter; mentions never ping (allowed_mentions is empty).
	title = strings.ReplaceAll(cut(title, maxTitle), "`", "'")
	b := "**" + escape(cut(company, 60)) + "**  `" + TopicLabel(title, it.Company) + "`"
	if it.At > 0 {
		b += fmt.Sprintf("\n-# <t:%d:f>", it.At) // Discord renders it as a date and time in the reader's time zone
	}
	b += "\n```\n" + title + "\n```"
	return b + link(it.URL, source)
}

// link is the small "source · Read article" line for a safe http(s) URL ("" otherwise).
func link(raw, source string) string {
	if u, err := url.Parse(raw); err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" ||
		strings.ContainsAny(raw, "<>() \t\r\n") || len(raw) > 500 {
		return ""
	}
	label := "Read article"
	if source != "" {
		label = escape(cut(source, 40)) + " · " + label
	}
	return "\n-# [" + label + "](<" + raw + ">)"
}

// splitSource splits Google News' "Headline - Source" into its two parts.
func splitSource(title string) (string, string) {
	if i := strings.LastIndex(title, " - "); i > 0 && len([]rune(title[i+3:])) <= 40 {
		return title[:i], title[i+3:]
	}
	return title, ""
}

// Format renders the items as one or more messages (each within 1900 characters):
// at most 10 signal blocks in total, then a "+N more" line.
func Format(items []Item) []string {
	if len(items) == 0 {
		return nil
	}
	msgs := []string{""}
	shown := 0
	for _, it := range items {
		if shown == maxLines {
			break
		}
		blk := block(it)
		last := &msgs[len(msgs)-1]
		switch {
		case *last == "":
			*last = blk
		case len([]rune(*last))+2+len([]rune(blk)) > maxChars-40:
			msgs = append(msgs, blk)
		default:
			*last += "\n\n" + blk
		}
		shown++
	}
	if rest := len(items) - shown; rest > 0 {
		msgs[len(msgs)-1] += fmt.Sprintf("\n\n+%d more in GTM OS", rest)
	}
	return msgs
}

// Recent keeps the items with a date of their own (At > 0) from the last MaxAge before now.
func Recent(items []Item, now time.Time) []Item {
	oldest := now.Add(-MaxAge).Unix()
	var out []Item
	for _, it := range items {
		if it.At > 0 && it.At >= oldest {
			out = append(out, it)
		}
	}
	return out
}

// Filter keeps the items whose type is listed in types (comma-separated; blank keeps all).
func Filter(items []Item, types string) []Item {
	want := map[string]bool{}
	for _, t := range strings.Split(types, ",") {
		if t = strings.ToLower(strings.TrimSpace(t)); t != "" {
			want[t] = true
		}
	}
	if len(want) == 0 {
		return items
	}
	var out []Item
	for _, it := range items {
		if want[strings.ToLower(it.Type)] {
			out = append(out, it)
		}
	}
	return out
}

// DiscordURL reports whether raw is an https Discord webhook URL.
func DiscordURL(u *url.URL) bool {
	host := strings.ToLower(u.Hostname())
	ok := host == "discord.com" || host == "discordapp.com" ||
		strings.HasSuffix(host, ".discord.com") || strings.HasSuffix(host, ".discordapp.com")
	return ok && u.Scheme == "https" && u.User == nil && strings.HasPrefix(u.Path, "/api/webhooks/")
}

// SecretGetter is secrets.Resolver.Get: value plus its source ("workspace", "global", ...).
type SecretGetter interface {
	Get(ctx context.Context, ws, key string) (value, source string, err error)
}

// Notifier posts signal alerts. Client must be an egress-guarded client.
type Notifier struct {
	Secrets SecretGetter
	Client  *http.Client
	Log     *slog.Logger
	// Allowed is a test seam for the URL check (nil: DiscordURL).
	Allowed func(*url.URL) bool
}

func (n *Notifier) log() *slog.Logger {
	if n.Log != nil {
		return n.Log
	}
	return slog.Default()
}

// workspaceValue returns a workspace-level setting only (never a global fallback).
func (n *Notifier) workspaceValue(ctx context.Context, ws, key string) (string, error) {
	v, src, err := n.Secrets.Get(ctx, ws, key)
	if err != nil || src != "workspace" {
		return "", err
	}
	return strings.TrimSpace(v), nil
}

// TestMessage is the text of the Settings "Send test message" button.
const TestMessage = "GTM OS test message: Discord alerts are connected for this workspace."

// ErrNoWebhook means the workspace has no DISCORD_WEBHOOK_URL of its own.
var ErrNoWebhook = errors.New("signalnotify: no Discord webhook saved")

// ErrNotDiscord means the saved URL is not a Discord webhook URL.
var ErrNotDiscord = errors.New("signalnotify: not a Discord webhook URL")

// StatusError is a non-2xx answer (Status 0: the request itself failed).
type StatusError struct{ Status int }

func (e *StatusError) Error() string {
	return fmt.Sprintf("signalnotify: discord answered %d", e.Status)
}

// Notify posts one message for items to the workspace's Discord webhook. No
// webhook saved: no-op. Never returns an error.
func (n *Notifier) Notify(ctx context.Context, ws string, items []Item) {
	if n == nil || n.Secrets == nil || n.Client == nil || len(items) == 0 {
		return
	}
	types, err := n.workspaceValue(ctx, ws, TypesKey)
	if err != nil {
		n.log().Warn("signal notify: signal types lookup failed", "workspace_id", ws)
		return
	}
	if items = Recent(Filter(items, types), time.Now()); len(items) == 0 {
		return
	}
	for _, msg := range Format(items) {
		if err = n.Send(ctx, ws, msg); err != nil {
			break
		}
	}
	var se *StatusError
	switch {
	case err == nil, errors.Is(err, ErrNoWebhook):
	case errors.As(err, &se):
		n.log().Warn("signal notify: post failed", "workspace_id", ws, "status", se.Status)
	default:
		n.log().Warn("signal notify: skipped", "workspace_id", ws, "reason", err.Error())
	}
}

// Send posts content to the workspace's own Discord webhook (no global fallback).
// Errors never contain the URL.
func (n *Notifier) Send(ctx context.Context, ws, content string) error {
	hook, err := n.workspaceValue(ctx, ws, WebhookKey)
	if err != nil {
		return errors.New("signalnotify: webhook lookup failed")
	}
	if hook == "" {
		return ErrNoWebhook
	}
	u, err := url.Parse(hook)
	allowed := n.Allowed
	if allowed == nil {
		allowed = DiscordURL
	}
	if err != nil || !allowed(u) {
		return ErrNotDiscord
	}
	body, _ := json.Marshal(map[string]any{"content": content, "allowed_mentions": map[string]any{"parse": []string{}}})
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), postTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u.String(), bytes.NewReader(body))
	if err != nil {
		return &StatusError{}
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := n.Client.Do(req)
	if err != nil {
		return &StatusError{} // the transport error embeds the URL: drop it
	}
	resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return &StatusError{Status: resp.StatusCode}
	}
	return nil
}
