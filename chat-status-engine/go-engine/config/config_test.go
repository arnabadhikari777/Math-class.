package config

import (
	"strings"
	"testing"
)

func env(m map[string]string) func(string) string { return func(k string) string { return m[k] } }

func TestDisabledNeedsNothing(t *testing.T) {
	if p := Load(env(nil)).Validate(); len(p) != 0 {
		t.Fatalf("disabled engine must validate, got %v", p)
	}
}

func TestEnabledRequiresSecretsAndOrigins(t *testing.T) {
	p := strings.Join(Load(env(map[string]string{"CHAT_STATUS_ENABLED": "true"})).Validate(), "|")
	for _, want := range []string{"CHAT_STATUS_JWT_SECRET", "CHAT_STATUS_MONGODB_URI", "CHAT_STATUS_CORS_ORIGINS"} {
		if !strings.Contains(p, want) {
			t.Errorf("missing complaint about %s in %q", want, p)
		}
	}
}

func TestShortSecretAndWildcardRejected(t *testing.T) {
	c := Load(env(map[string]string{"CHAT_STATUS_ENABLED": "true", "CHAT_STATUS_JWT_SECRET": "short",
		"CHAT_STATUS_MONGODB_URI": "mongodb://x", "CHAT_STATUS_CORS_ORIGINS": "*"}))
	p := strings.Join(c.Validate(), "|")
	if !strings.Contains(p, "at least 32") || !strings.Contains(p, "'*' is not allowed") {
		t.Fatalf("expected secret + wildcard complaints, got %q", p)
	}
}

func TestBadNumbersFallBackAndReport(t *testing.T) {
	c := Load(env(map[string]string{"CHAT_STATUS_TOKEN_TTL_SECONDS": "99999", "CHAT_STATUS_RATE_LIMIT": "abc"}))
	if len(c.Validate()) != 2 {
		t.Fatalf("want 2 problems, got %v", c.Validate())
	}
	if c.TokenTTL.Seconds() != 300 {
		t.Fatalf("invalid TTL must fall back to default")
	}
}

func TestOnlineWindowCannotExceedConnectionTTL(t *testing.T) {
	c := Load(env(map[string]string{"CHAT_STATUS_ONLINE_WINDOW_SECONDS": "100", "CHAT_STATUS_CONNECTION_TTL_SECONDS": "50"}))
	if len(c.Validate()) == 0 {
		t.Fatal("expected a window/ttl complaint")
	}
}

func TestOriginMatchingIsExact(t *testing.T) {
	c := Load(env(map[string]string{"CHAT_STATUS_CORS_ORIGINS": "https://a.pythonanywhere.com/, https://b.example"}))
	if !c.OriginAllowed("https://a.pythonanywhere.com") || c.OriginAllowed("https://evil.com") ||
		c.OriginAllowed("https://a.pythonanywhere.com.evil.com") || c.OriginAllowed("") {
		t.Fatal("origin allow-list is not exact")
	}
}
