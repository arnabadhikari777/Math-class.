package tests

import (
	"strings"
	"testing"

	"hybridquestionmaker/orchestrator/internal/config"
)

func envOf(m map[string]string) func(string) string { return func(k string) string { return m[k] } }

func validProd() map[string]string {
	return map[string]string{
		"HYBRID_ENV": "production", "HYBRID_SECRET_KEY": strings.Repeat("a", 40), "INTERNAL_API_SECRET": strings.Repeat("b", 40),
		"HYBRID_SSO_SECRET": strings.Repeat("c", 40), "HYBRID_MONGODB_URI": "mongodb+srv://user:pw@cluster0.example.mongodb.net/?retryWrites=true",
		"HYBRID_DATABASE_NAME": "hybrid_question_maker", "HYBRID_FRONTEND_URL": "https://hqm-web.onrender.com",
		"HYBRID_ALLOWED_ORIGINS": "https://mathclass.pythonanywhere.com", "GEMINI_API_KEY_1": "AIzaFAKEKEYFAKEKEYFAKEKEYFAKEKEY12345", "PORT": "10000",
	}
}

func TestConfigValidProduction(t *testing.T) {
	c, err := config.Load(envOf(validProd()))
	if err != nil {
		t.Fatal(err)
	}
	if c.Addr != ":10000" || c.DatabaseName != "hybrid_question_maker" || c.SSOIssuer != "math-class" || c.SSOAudience != "hybrid-question-maker" {
		t.Errorf("unexpected defaults: %+v", c)
	}
	if len(c.AllowedOrigins) != 2 { // Math Class origin + the HQM frontend, added automatically
		t.Errorf("allowed origins: %v", c.AllowedOrigins)
	}
	if c.Gemini.KeyCount != 1 || len(c.RequiredEngines) != 4 || c.ContractsDir == "" {
		t.Errorf("gemini/engines: %+v", c)
	}
}

func TestConfigRejectsMissingAndInvalidValues(t *testing.T) {
	cases := map[string]func(map[string]string){
		"missing secret":        func(m map[string]string) { delete(m, "HYBRID_SECRET_KEY") },
		"short secret":          func(m map[string]string) { m["HYBRID_SECRET_KEY"] = "short" },
		"same secrets":          func(m map[string]string) { m["INTERNAL_API_SECRET"] = m["HYBRID_SECRET_KEY"] },
		"missing mongo uri":     func(m map[string]string) { delete(m, "HYBRID_MONGODB_URI") },
		"mongo placeholder":     func(m map[string]string) { m["HYBRID_MONGODB_URI"] = "mongodb+srv://user:<db_password>@c.example.net/" },
		"not a mongo uri":       func(m map[string]string) { m["HYBRID_MONGODB_URI"] = "postgres://x" },
		"missing db name":       func(m map[string]string) { delete(m, "HYBRID_DATABASE_NAME") },
		"db name with slash":    func(m map[string]string) { m["HYBRID_DATABASE_NAME"] = "foo/bar" },
		"db name with space":    func(m map[string]string) { m["HYBRID_DATABASE_NAME"] = "my database" },
		"db name with dollar":   func(m map[string]string) { m["HYBRID_DATABASE_NAME"] = "db$name" },
		"memory store in prod":  func(m map[string]string) { m["HYBRID_STORE"] = "memory" },
		"auth disabled in prod": func(m map[string]string) { m["HYBRID_AUTH_DISABLED"] = "1" },
		"http frontend in prod": func(m map[string]string) { m["HYBRID_FRONTEND_URL"] = "http://hqm-web.onrender.com" },
		"frontend with path":    func(m map[string]string) { m["HYBRID_FRONTEND_URL"] = "https://hqm-web.onrender.com/app" },
		"wildcard origin":       func(m map[string]string) { m["HYBRID_ALLOWED_ORIGINS"] = "*" },
		"short sso secret":      func(m map[string]string) { m["HYBRID_SSO_SECRET"] = "tooshort" },
		"bad port":              func(m map[string]string) { m["PORT"] = "99999" },
		"bad log level":         func(m map[string]string) { m["HYBRID_LOG_LEVEL"] = "LOUD" },
		"bad thinking level":    func(m map[string]string) { m["AI_GEMINI_THINKING_LEVEL"] = "extreme" },
		"bad engine name":       func(m map[string]string) { m["HYBRID_REQUIRED_ENGINES"] = "Bad Name" },
		"no sign-in at all":     func(m map[string]string) { delete(m, "HYBRID_SSO_SECRET") },
		"bad env value":         func(m map[string]string) { m["HYBRID_ENV"] = "staging" },
		"bad max tokens":        func(m map[string]string) { m["AI_MAX_OUTPUT_TOKENS"] = "12" },
	}
	for name, mutate := range cases {
		m := validProd()
		mutate(m)
		if _, err := config.Load(envOf(m)); err == nil {
			t.Errorf("%s: expected a configuration error", name)
		}
	}
}

func TestConfigErrorsNeverContainSecrets(t *testing.T) {
	m := validProd()
	m["HYBRID_MONGODB_URI"] = "mongodb+srv://admin:SuperSecretPw@<cluster>.example.net/"
	m["HYBRID_SECRET_KEY"] = "tiny-but-secret"
	_, err := config.Load(envOf(m))
	if err == nil {
		t.Fatal("expected an error")
	}
	for _, leak := range []string{"SuperSecretPw", "tiny-but-secret", strings.Repeat("c", 40)} {
		if strings.Contains(err.Error(), leak) {
			t.Fatalf("configuration error leaks a secret: %v", err)
		}
	}
}

func TestGeminiSettingsAreLoadedWithoutKeepingKeys(t *testing.T) {
	m := validProd()
	m["GEMINI_API_KEY_2"], m["GEMINI_API_KEY_3"], m["AI_GEMINI_DEFAULT_MODEL"] = "k2", "k3", "gemini-3-flash"
	c, err := config.Load(envOf(m))
	if err != nil || c.Gemini.KeyCount != 3 || c.Gemini.DefaultModel != "gemini-3-flash" {
		t.Fatalf("%v %+v", err, c.Gemini)
	}
	delete(m, "GEMINI_API_KEY_1")
	delete(m, "GEMINI_API_KEY_2")
	delete(m, "GEMINI_API_KEY_3")
	c, err = config.Load(envOf(m))
	if err != nil || c.Gemini.KeyCount != 0 || len(c.Warnings) == 0 {
		t.Fatalf("a missing Gemini key is a warning in Phase 1, not an error: %v %+v", err, c.Warnings)
	}
}

func TestDevelopmentMemoryMode(t *testing.T) {
	c, err := config.Load(envOf(map[string]string{"HYBRID_ENV": "development", "HYBRID_STORE": "memory", "HYBRID_AUTH_DISABLED": "1"}))
	if err != nil || !c.UseMemoryStore {
		t.Fatalf("%v", err)
	}
}

// Phase 1.1: database names no longer need a "hybrid" prefix. Any legitimate MongoDB name is accepted.
func TestConfigAcceptsSharedDatabaseNames(t *testing.T) {
	for _, name := range []string{"production", "mathclass_shared", "app_db", "MyApp-DB_1", "a"} {
		m := validProd()
		m["HYBRID_DATABASE_NAME"] = name
		c, err := config.Load(envOf(m))
		if err != nil {
			t.Errorf("name %q should be accepted: %v", name, err)
			continue
		}
		if c.DatabaseName != name {
			t.Errorf("got %q want %q", c.DatabaseName, name)
		}
	}
}

// HYBRID_DB_ALLOW_NONEMPTY is deprecated but still accepted without error.
func TestConfigAllowNonEmptyDeprecated(t *testing.T) {
	m := validProd()
	m["HYBRID_DB_ALLOW_NONEMPTY"] = "1"
	c, err := config.Load(envOf(m))
	if err != nil {
		t.Fatal(err)
	}
	if !c.AllowNonEmpty {
		t.Error("AllowNonEmpty should still be set for compatibility")
	}
	found := false
	for _, w := range c.Warnings {
		if strings.Contains(w, "HYBRID_DB_ALLOW_NONEMPTY") {
			found = true
		}
	}
	if !found {
		t.Error("expected a deprecation warning for HYBRID_DB_ALLOW_NONEMPTY")
	}
}
