package destdeliver

import "testing"

func TestSlackCompatibleURL(t *testing.T) {
	for in, want := range map[string]string{
		"https://discord.com/api/webhooks/123/abc":        "https://discord.com/api/webhooks/123/abc/slack",
		"https://discord.com/api/webhooks/123/abc/":       "https://discord.com/api/webhooks/123/abc/slack",
		"https://discord.com/api/webhooks/123/abc/slack":  "https://discord.com/api/webhooks/123/abc/slack",
		"https://discordapp.com/api/webhooks/1/t?wait=1":  "https://discordapp.com/api/webhooks/1/t/slack?wait=1",
		"https://ptb.discord.com/api/webhooks/1/t":        "https://ptb.discord.com/api/webhooks/1/t/slack",
		"https://hooks.slack.com/services/T/B/x":          "https://hooks.slack.com/services/T/B/x",
		"https://evil.example/api/webhooks/1/t":           "https://evil.example/api/webhooks/1/t",
		"https://discord.com.evil.example/api/webhooks/1": "https://discord.com.evil.example/api/webhooks/1",
		"https://discord.com/other/path":                  "https://discord.com/other/path",
	} {
		if got := slackCompatibleURL(in); got != want {
			t.Errorf("%s: got %s, want %s", in, got, want)
		}
	}
}
