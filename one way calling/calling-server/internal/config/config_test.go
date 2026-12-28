package config

import (
	"strings"
	"testing"
)

func set(t *testing.T, kv map[string]string) {
	for _, k := range []string{"CAMERA_HMAC_SECRET", "ALLOWED_ORIGINS", "TURN_URLS", "TURN_SHARED_SECRET", "TURN_STATIC_USERNAME", "TURN_STATIC_PASSWORD", "REQUIRE_NATIVE", "TURN_REQUIRED", "ACTIVE_TURN_PROVIDER", "TURNIX_API_TOKEN", "CAMERA_MAX_SESSION_SECONDS", "RATE_LIMIT_PER_MINUTE", "TRUST_PROXY", "TURN_CREDENTIAL_TTL_SECONDS"} {
		t.Setenv(k, "")
	}
	for k, v := range kv {
		t.Setenv(k, v)
	}
}

const good = "0123456789abcdef0123456789abcdef"

func TestValidConfig(t *testing.T) {
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://me.pythonanywhere.com, http://localhost:5000/"})
	c, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if !c.OriginAllowed("https://me.pythonanywhere.com") || !c.OriginAllowed("http://localhost:5000") || c.OriginAllowed("https://evil.example") ||
		c.OriginAllowed("https://me.pythonanywhere.com.evil.example") || c.OriginAllowed("") || !c.RequireNative {
		t.Fatalf("%+v", c)
	}
}

func TestUnsafeConfigIsRefused(t *testing.T) {
	cases := map[string]map[string]string{
		"no secret":        {"ALLOWED_ORIGINS": "https://a.example"},
		"short secret":     {"CAMERA_HMAC_SECRET": "short", "ALLOWED_ORIGINS": "https://a.example"},
		"no origins":       {"CAMERA_HMAC_SECRET": good},
		"wildcard":         {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "*"},
		"wildcard host":    {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://*.example.com"},
		"http remote":      {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "http://a.example"},
		"origin with path": {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example/app"},
		"turn no secret":   {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "TURN_URLS": "turn:t.example:3478"},
		"turn bad scheme":  {"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "TURN_URLS": "http://t.example", "TURN_SHARED_SECRET": "x"},
	}
	for name, env := range cases {
		set(t, env)
		if _, err := Load(); err == nil {
			t.Errorf("%s: must be refused", name)
		} else if strings.Contains(err.Error(), good) {
			t.Errorf("%s: error must not leak the secret", name)
		}
	}
}

func TestTurnVariablesKeepTheChatWebNames(t *testing.T) {
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example",
		"STUN_URLS": "stun:s.example:3478", "TURN_URLS": "turn:t.example:3478?transport=udp,turns:t.example:5349?transport=tcp",
		"TURN_SHARED_SECRET": "shared", "TURN_STATIC_USERNAME": "u", "TURN_STATIC_PASSWORD": "p",
		"TURN_CREDENTIAL_TTL_SECONDS": "1800", "TURNIX_API_TOKEN": "tok", "ACTIVE_TURN_PROVIDER": "TURNIX"})
	c, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(c.TURNURLs) != 2 || c.TURNSharedSecret != "shared" || c.TURNStaticUser != "u" || c.TURNStaticPass != "p" ||
		c.TURNCredTTL.Seconds() != 1800 || c.TurnixAPIToken != "tok" || c.ActiveTurnProvider != "turnix" || len(c.STUNURLs) != 1 {
		t.Fatalf("%+v", c)
	}
}

func TestTurnRequiredAndDefaults(t *testing.T) {
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "TURN_REQUIRED": "true"})
	if _, err := Load(); err == nil {
		t.Fatal("TURN_REQUIRED without any provider must be refused")
	}
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "TURN_REQUIRED": "true",
		"TURN_URLS": "turn:t.example:3478", "TURN_SHARED_SECRET": "x"})
	if _, err := Load(); err != nil {
		t.Fatal(err)
	}
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "CAMERA_MAX_SESSION_SECONDS": "99999"})
	c, _ := Load()
	if c.MaxSessionSeconds != 3600 || c.RateLimitPerMinute != 60 || !c.TrustProxy || c.TURNRequired {
		t.Fatalf("defaults wrong: %+v", c)
	}
}

func TestCommentIsNeverTakenAsASecret(t *testing.T) {
	// godotenv reads "KEY=   # help" as the value "# help": public text that must not work as a secret.
	set(t, map[string]string{"CAMERA_HMAC_SECRET": "# >= 32 random chars, the same value as Unpredictable Class", "ALLOWED_ORIGINS": "https://a.example"})
	if _, err := Load(); err == nil {
		t.Fatal("a comment was accepted as CAMERA_HMAC_SECRET")
	}
	set(t, map[string]string{"CAMERA_HMAC_SECRET": good, "ALLOWED_ORIGINS": "https://a.example", "ADMIN_PASSWORD": "# optional: enables /admin"})
	c, err := Load()
	if err != nil || c.AdminPassword != "" {
		t.Fatal("a comment was accepted as ADMIN_PASSWORD", err)
	}
}
