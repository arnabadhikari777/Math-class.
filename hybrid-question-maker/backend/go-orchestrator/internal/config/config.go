// Package config reads every setting from environment variables and validates them at startup.
//
// Variable names are the ones that already exist in Math Class / the previous Hybrid Question Maker deployment
// (HYBRID_*, GEMINI_API_KEY_*, AI_GEMINI_*, INTERNAL_API_SECRET) so nothing has to be renamed on Render or in Math Class.
// Phase 2.1 adds the provider-independent AI settings (OPENAI_*, GROQ_*, AI_DEFAULT_PROVIDER, AI_FALLBACK_PROVIDERS ...; see ai.go).
// Secrets are never stored in Config in a form that could be logged by accident: the AI provider keys are only COUNTED here
// (the Python engine reads them itself from its own, explicitly allowed environment).
package config

import (
	"errors"
	"fmt"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// APIKey is an optional machine credential (scripts, health tooling). There is no admin role: the Math Class teacher is the
// only operator, and every principal sees only its own data.
type APIKey struct {
	Name string
	Key  string
}

// Gemini summarises the Gemini connection settings (kept for the existing status page; the full picture is Config.AI).
type Gemini struct {
	KeyCount        int    // number of distinct non-empty GEMINI_API_KEY_n / GEMINI_API_KEY values (the values themselves are not kept)
	DefaultModel    string // AI_GEMINI_DEFAULT_MODEL (empty = not set)
	ThinkingLevel   string // AI_GEMINI_THINKING_LEVEL
	Structured      bool   // AI_GEMINI_STRUCTURED
	MaxOutputTokens int    // AI_MAX_OUTPUT_TOKENS
}

type Config struct {
	Env  string // development | testing | production
	Addr string

	// security
	SecretKey      string
	InternalSecret string
	APIKeys        []APIKey
	AuthDisabled   bool
	AllowedOrigins []string
	RatePerMinute  int

	// MongoDB (existing connection settings, unchanged names)
	MongoURI       string
	DatabaseName   string
	MongoTimeout   time.Duration
	AllowNonEmpty  bool
	UseMemoryStore bool

	// Math Class integration (teacher single sign-on)
	SSOSecret     string
	SSOIssuer     string
	SSOAudience   string
	SessionSecret string
	SessionTTL    time.Duration
	SessionMaxAge time.Duration

	// public URL of the HQM frontend (same name and value as in Math Class's .env); its origin may always call this API
	FrontendURL string // HYBRID_FRONTEND_URL

	Gemini Gemini
	AI     AI // all AI providers (Gemini, OpenAI, Groq): keys counted, never stored

	// engines
	EnginesDir           string
	ContractsDir         string // derived: <EnginesDir>/../shared/contracts
	RequiredEngines      []string
	EnginesAutostart     bool
	EngineRetries        int
	EngineHealthInterval time.Duration

	LogLevel string

	// Warnings are non-fatal findings (for example "no AI provider key configured"). They are logged at startup.
	Warnings []string
}

func (c Config) Production() bool { return c.Env == "production" }

var (
	// dbNameRe validates MongoDB database names with legitimate rules (no "hybrid" prefix required).
	// Shared Atlas databases used by other applications are accepted.
	dbNameRe    = regexp.MustCompile(`^[A-Za-z0-9_+\-][A-Za-z0-9_+\-]{0,62}$`)
	nameRe      = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,40}$`)
	engineNameR = regexp.MustCompile(`^[a-z][a-z0-9-]{1,40}$`)
	thinking    = map[string]bool{"minimal": true, "low": true, "medium": true, "high": true, "off": true}
)

// DefaultRequiredEngines are the four engines of the Phase 1 foundation; /api/v1/health/ready needs all of them.
var DefaultRequiredEngines = []string{"gemini-engine", "answer-verification-rust", "answer-verification-cpp", "question-export"}

type problems []string

func (p *problems) add(f string, a ...any) { *p = append(*p, fmt.Sprintf(f, a...)) }

// Load parses the environment through a lookup function. Key slots can then only be probed as n = 1..AI_MAX_KEY_SLOTS; the server
// itself uses LoadFrom with the real environment so that any slot number is found exactly as the engine finds it.
func Load(env func(string) string) (Config, error) { return LoadFrom(env, nil) }

// LoadFrom is Load with an optional way to list the environment (os.Environ) for discovering key slots. All problems are
// reported together; no secret value is ever included in a message.
func LoadFrom(env func(string) string, environ func() []string) (Config, error) {
	get := func(k string) string { return strings.TrimSpace(env(k)) }
	var pr problems
	c := Config{Env: strings.ToLower(get("HYBRID_ENV"))}
	if c.Env == "" {
		c.Env = "production" // unset = strictest rules
	}
	if c.Env != "development" && c.Env != "testing" && c.Env != "production" {
		pr.add("HYBRID_ENV must be development, testing or production")
		c.Env = "production"
	}
	prod := c.Production()

	port := get("PORT") // Render sets PORT itself
	if port == "" {
		port = get("HYBRID_PORT")
	}
	if port == "" {
		port = "8080"
	}
	if n, err := strconv.Atoi(port); err != nil || n < 1 || n > 65535 {
		pr.add("PORT must be a number between 1 and 65535")
	}
	c.Addr = ":" + port
	if h := get("HYBRID_BIND"); h != "" {
		c.Addr = h + ":" + port
	}

	// ---- secrets ----
	c.SecretKey, c.InternalSecret = get("HYBRID_SECRET_KEY"), get("INTERNAL_API_SECRET")
	for _, s := range []struct{ name, v string }{{"HYBRID_SECRET_KEY", c.SecretKey}, {"INTERNAL_API_SECRET", c.InternalSecret}} {
		if prod && len(s.v) < 32 {
			pr.add("%s is required in production and must be at least 32 characters", s.name)
		}
	}
	if c.SecretKey != "" && c.SecretKey == c.InternalSecret {
		pr.add("INTERNAL_API_SECRET must differ from HYBRID_SECRET_KEY")
	}

	// ---- MongoDB ----
	c.MongoURI, c.DatabaseName = get("HYBRID_MONGODB_URI"), get("HYBRID_DATABASE_NAME")
	c.UseMemoryStore = get("HYBRID_STORE") == "memory"
	switch {
	case c.UseMemoryStore && prod:
		pr.add("HYBRID_STORE=memory is not allowed in production")
	case c.UseMemoryStore:
	case c.MongoURI == "":
		pr.add("HYBRID_MONGODB_URI is missing (required; set HYBRID_STORE=memory for local development without MongoDB)")
	case !strings.HasPrefix(c.MongoURI, "mongodb://") && !strings.HasPrefix(c.MongoURI, "mongodb+srv://"):
		pr.add("HYBRID_MONGODB_URI must start with mongodb:// or mongodb+srv://")
	case HasPlaceholder(c.MongoURI):
		pr.add("HYBRID_MONGODB_URI still contains a placeholder (<...>, USERNAME, PASSWORD or CLUSTER): paste your real Atlas connection string with the real database user and password (no < > brackets)")
	}
	if !c.UseMemoryStore {
		if c.DatabaseName == "" {
			pr.add("HYBRID_DATABASE_NAME is missing (required)")
		} else if !dbNameRe.MatchString(c.DatabaseName) || strings.ContainsAny(c.DatabaseName, `/\."$ `) || len(c.DatabaseName) > 63 {
			pr.add("HYBRID_DATABASE_NAME must be a valid MongoDB database name (1-63 characters; letters, digits, _, +, - only; no / \\ . \" $ or space)")
		}
	}
	// HYBRID_DB_ALLOW_NONEMPTY is deprecated: shared databases are always accepted.
	// The flag is still read so existing deployments that set it continue to work without error.
	c.AllowNonEmpty = get("HYBRID_DB_ALLOW_NONEMPTY") == "1"
	if c.AllowNonEmpty {
		c.Warnings = append(c.Warnings, "HYBRID_DB_ALLOW_NONEMPTY is deprecated and no longer required; shared MongoDB databases are accepted by default")
	}
	c.MongoTimeout = time.Duration(intIn(get("HYBRID_MONGO_TIMEOUT_MS"), 5000, 200, 60000, "HYBRID_MONGO_TIMEOUT_MS", &pr)) * time.Millisecond

	// ---- public URLs and CORS ----
	c.FrontendURL = originURL(get("HYBRID_FRONTEND_URL"), "HYBRID_FRONTEND_URL", prod, &pr)
	seen := map[string]bool{}
	addOrigin := func(o string) {
		if o != "" && !seen[o] {
			seen[o] = true
			c.AllowedOrigins = append(c.AllowedOrigins, o)
		}
	}
	for _, o := range strings.Split(get("HYBRID_ALLOWED_ORIGINS"), ",") {
		if o = strings.TrimRight(strings.TrimSpace(o), "/"); o != "" {
			if o == "*" && prod {
				pr.add("HYBRID_ALLOWED_ORIGINS must not contain * in production")
			}
			addOrigin(o)
		}
	}
	addOrigin(c.FrontendURL) // the HQM frontend may always call its own API; no need to list it twice

	// ---- authentication ----
	c.AuthDisabled = get("HYBRID_AUTH_DISABLED") == "1"
	if c.AuthDisabled && prod {
		pr.add("HYBRID_AUTH_DISABLED=1 is not allowed in production")
	}
	keys, err := parseKeys(get("HYBRID_API_KEYS"), prod)
	if err != nil {
		pr.add("%v", err)
	}
	c.APIKeys = keys
	c.SSOSecret = get("HYBRID_SSO_SECRET")
	c.SSOIssuer, c.SSOAudience = get("HYBRID_SSO_ISSUER"), get("HYBRID_SSO_AUDIENCE")
	if c.SSOIssuer == "" {
		c.SSOIssuer = "math-class"
	}
	if c.SSOAudience == "" {
		c.SSOAudience = "hybrid-question-maker"
	}
	if c.SSOSecret != "" && (len(c.SSOSecret) < 32 || (prod && (c.SSOSecret == c.SecretKey || c.SSOSecret == c.InternalSecret))) {
		pr.add("HYBRID_SSO_SECRET must be at least 32 characters and different from the other secrets")
	}
	// session tokens are signed with their own secret; by default one derived from HYBRID_SECRET_KEY so sessions survive a restart
	c.SessionSecret = get("HYBRID_SESSION_SECRET")
	if c.SessionSecret == "" && len(c.SecretKey) >= 32 {
		c.SessionSecret = "session:" + c.SecretKey
	}
	if c.SSOSecret != "" && len(c.SessionSecret) < 32 {
		pr.add("HYBRID_SESSION_SECRET (or a HYBRID_SECRET_KEY of 32+ characters) is required when HYBRID_SSO_SECRET is set")
	}
	c.SessionTTL = time.Duration(intIn(get("HYBRID_SESSION_MINUTES"), 120, 5, 24*60, "HYBRID_SESSION_MINUTES", &pr)) * time.Minute
	c.SessionMaxAge = time.Duration(intIn(get("HYBRID_SESSION_MAX_HOURS"), 12, 1, 72, "HYBRID_SESSION_MAX_HOURS", &pr)) * time.Hour
	if len(c.APIKeys) == 0 && c.SSOSecret == "" && !c.AuthDisabled {
		pr.add("sign-in is not configured: set HYBRID_SSO_SECRET (Math Class single sign-on) and/or HYBRID_API_KEYS, or HYBRID_AUTH_DISABLED=1 in development")
	}
	c.RatePerMinute = intIn(get("HYBRID_RATE_LIMIT_PER_MIN"), 60, 1, 10000, "HYBRID_RATE_LIMIT_PER_MIN", &pr)

	// ---- AI providers (loaded and validated here; the requests themselves are made only by the Python engine) ----
	c.AI = loadAI(get, environ, c.Env == "production", &pr, &c.Warnings)
	c.Gemini = loadGemini(get, c.AI, &pr)

	// ---- engines ----
	c.EnginesDir = get("HYBRID_ENGINES_DIR")
	if c.EnginesDir == "" {
		c.EnginesDir = "../../engines" // when started from backend/go-orchestrator
	}
	c.ContractsDir = strings.TrimRight(c.EnginesDir, "/") + "/../shared/contracts"
	c.RequiredEngines = DefaultRequiredEngines
	if raw := get("HYBRID_REQUIRED_ENGINES"); raw != "" {
		c.RequiredEngines = nil
		for _, n := range strings.Split(raw, ",") {
			if n = strings.TrimSpace(n); n == "" {
				continue
			}
			if !engineNameR.MatchString(n) {
				pr.add("HYBRID_REQUIRED_ENGINES contains an invalid engine name %q", n)
				continue
			}
			c.RequiredEngines = append(c.RequiredEngines, n)
		}
	}
	c.EnginesAutostart = get("HYBRID_ENGINES_AUTOSTART") != "0"
	c.EngineRetries = intIn(get("HYBRID_ENGINE_RETRIES"), 3, 1, 10, "HYBRID_ENGINE_RETRIES", &pr)
	c.EngineHealthInterval = time.Duration(intIn(get("HYBRID_ENGINE_HEALTH_INTERVAL_S"), 30, 5, 3600, "HYBRID_ENGINE_HEALTH_INTERVAL_S", &pr)) * time.Second

	c.LogLevel = strings.ToUpper(get("HYBRID_LOG_LEVEL"))
	if c.LogLevel == "" {
		c.LogLevel = "INFO"
	}
	switch c.LogLevel {
	case "DEBUG", "INFO", "WARNING", "WARN", "ERROR":
	default:
		pr.add("HYBRID_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
		c.LogLevel = "INFO"
	}

	if len(pr) > 0 {
		return c, errors.New("invalid configuration:\n - " + strings.Join(pr, "\n - "))
	}
	return c, nil
}

func loadGemini(get func(string) string, ai AI, pr *problems) Gemini {
	gp := ai.Providers["gemini"]
	g := Gemini{KeyCount: gp.KeyCount, DefaultModel: gp.Model}
	g.ThinkingLevel = strings.ToLower(get("AI_GEMINI_THINKING_LEVEL"))
	if g.ThinkingLevel != "" && !thinking[g.ThinkingLevel] {
		pr.add("AI_GEMINI_THINKING_LEVEL must be minimal, low, medium, high or off")
	}
	g.Structured = gp.Structured != "0" && gp.Structured != "off" && gp.Structured != "false"
	g.MaxOutputTokens = intIn(get("AI_MAX_OUTPUT_TOKENS"), 8192, 256, 65536, "AI_MAX_OUTPUT_TOKENS", pr)
	return g
}

// originURL validates a public base URL (scheme + host, no path) and returns it without a trailing slash.
func originURL(raw, name string, prod bool, pr *problems) string {
	if raw == "" {
		return ""
	}
	raw = strings.TrimRight(raw, "/")
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.Fragment != "" {
		pr.add("%s must be an origin such as https://example.onrender.com (no path, query or fragment)", name)
		return ""
	}
	if prod && u.Scheme != "https" {
		pr.add("%s must use https in production", name)
	}
	return u.Scheme + "://" + u.Host
}

// HasPlaceholder spots connection strings copied from documentation or from Atlas without filling them in
// (Atlas shows <db_password>; a real password never contains a raw < or >, they must be percent-encoded).
func HasPlaceholder(uri string) bool {
	if strings.ContainsAny(uri, "<>") {
		return true
	}
	up := strings.ToUpper(uri)
	for _, w := range []string{"USERNAME:PASSWORD", "YOUR_PASSWORD", "YOUR-PASSWORD", "YOUR_CLUSTER"} {
		if strings.Contains(up, w) {
			return true
		}
	}
	return false
}

func intIn(raw string, def, lo, hi int, name string, pr *problems) int {
	if raw == "" {
		return def
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < lo || n > hi {
		pr.add("%s must be a whole number between %d and %d", name, lo, hi)
		return def
	}
	return n
}

// parseKeys reads "name:key,name2:key2" (the key is everything after the first colon). The older "name:role:key" form is still
// accepted; the role is ignored because there are no roles any more.
func parseKeys(raw string, prod bool) ([]APIKey, error) {
	var out []APIKey
	seen := map[string]bool{}
	for _, item := range strings.Split(raw, ",") {
		item = strings.TrimSpace(item)
		if item == "" {
			continue
		}
		parts := strings.SplitN(item, ":", 2)
		if len(parts) != 2 || !nameRe.MatchString(parts[0]) {
			return nil, errors.New("HYBRID_API_KEYS entries must look like name:key")
		}
		key := parts[1]
		if legacy := strings.SplitN(key, ":", 2); len(legacy) == 2 && (legacy[0] == "admin" || legacy[0] == "user") {
			key = legacy[1]
		}
		if len(key) < 16 || (prod && len(key) < 32) {
			return nil, fmt.Errorf("API key for %q is too short (min 32 characters in production, 16 otherwise)", parts[0])
		}
		if seen[parts[0]] {
			return nil, fmt.Errorf("duplicate API key name %q", parts[0])
		}
		seen[parts[0]] = true
		out = append(out, APIKey{Name: parts[0], Key: key})
	}
	return out, nil
}

func FromOS() (Config, error) { return LoadFrom(os.Getenv, os.Environ) }
