// Package config reads all settings from environment variables (same names as the Flask backend where they overlap).
package config

import (
	"errors"
	"fmt"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// APIKey is an optional machine credential (scripts, health tooling). There is no admin role: the teacher is the only
// operator, and every principal sees only its own data.
type APIKey struct {
	Name string
	Key  string
}

type Config struct {
	Env            string // development | testing | production
	Addr           string
	SecretKey      string
	InternalSecret string
	MongoURI       string
	DatabaseName   string
	MongoTimeout   time.Duration
	AllowNonEmpty  bool
	AllowedOrigins []string
	EnginesDir     string
	WorkDir        string
	APIKeys        []APIKey
	AuthDisabled   bool
	// Math Class single sign-on (see internal/auth)
	SSOSecret     string
	SSOIssuer     string
	SSOAudience   string
	SessionSecret string
	SessionTTL    time.Duration
	SessionMaxAge time.Duration
	MaxFileBytes   int64
	MaxTotalBytes  int64
	MaxFiles       int
	MaxJobs        int
	PageWorkers    int
	JobTimeout     time.Duration
	WorkTTL        time.Duration
	RatePerMinute  int
	EngineRetries  int
	LogLevel       string
	UseMemoryStore bool
	// RequiredEngines must all be installed and answering for /api/v1/health/ready to report "ready".
	RequiredEngines []string
}

func (c Config) Production() bool { return c.Env == "production" }

var (
	dbNameRe = regexp.MustCompile(`^hybrid[A-Za-z0-9_-]{0,50}$`)
	nameRe   = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,40}$`)
)

type problems []string

func (p *problems) add(f string, a ...any) { *p = append(*p, fmt.Sprintf(f, a...)) }

// Load parses the environment. All problems are reported together (no secret values are ever included).
func Load(env func(string) string) (Config, error) {
	get := func(k string) string { return strings.TrimSpace(env(k)) }
	var pr problems
	c := Config{Env: strings.ToLower(get("HYBRID_ENV")), RequiredEngines: []string{"pdf-extraction", "ai-engine", "ocr-engine", "image-processing", "mcq-engine"}}
	if c.Env == "" {
		c.Env = "production"
	}
	if c.Env != "development" && c.Env != "testing" && c.Env != "production" {
		pr.add("HYBRID_ENV must be development, testing or production")
		c.Env = "production"
	}
	prod := c.Production()
	port := get("PORT")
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
	c.SecretKey, c.InternalSecret = get("HYBRID_SECRET_KEY"), get("INTERNAL_API_SECRET")
	for name, v := range map[string]string{"HYBRID_SECRET_KEY": c.SecretKey, "INTERNAL_API_SECRET": c.InternalSecret} {
		if prod && len(v) < 32 {
			pr.add("%s is required in production and must be at least 32 characters", name)
		}
	}
	if c.SecretKey != "" && c.SecretKey == c.InternalSecret {
		pr.add("INTERNAL_API_SECRET must differ from HYBRID_SECRET_KEY")
	}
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
	case hasPlaceholder(c.MongoURI):
		pr.add("HYBRID_MONGODB_URI still contains a placeholder (<...>, USERNAME, PASSWORD or CLUSTER): paste your real Atlas connection string with the real database user and password (no < > brackets)")
	}
	if !c.UseMemoryStore {
		if c.DatabaseName == "" {
			pr.add("HYBRID_DATABASE_NAME is missing (required)")
		} else if !dbNameRe.MatchString(c.DatabaseName) {
			pr.add("HYBRID_DATABASE_NAME must start with 'hybrid' (a database dedicated to this project) and use only letters, digits, _ and -")
		}
	}
	c.AllowNonEmpty = get("HYBRID_DB_ALLOW_NONEMPTY") == "1"
	c.MongoTimeout = time.Duration(intIn(get("HYBRID_MONGO_TIMEOUT_MS"), 5000, 200, 60000, "HYBRID_MONGO_TIMEOUT_MS", &pr)) * time.Millisecond
	for _, o := range strings.Split(get("HYBRID_ALLOWED_ORIGINS"), ",") {
		if o = strings.TrimRight(strings.TrimSpace(o), "/"); o != "" {
			if o == "*" && prod {
				pr.add("HYBRID_ALLOWED_ORIGINS must not contain * in production")
			}
			c.AllowedOrigins = append(c.AllowedOrigins, o)
		}
	}
	c.EnginesDir = get("HYBRID_ENGINES_DIR")
	if c.EnginesDir == "" {
		c.EnginesDir = "../.."
	}
	c.WorkDir = get("HYBRID_WORK_DIR")
	if c.WorkDir == "" {
		c.WorkDir = "work"
	}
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
	c.MaxFileBytes = int64(intIn(get("HYBRID_MAX_UPLOAD_MB"), 50, 1, 500, "HYBRID_MAX_UPLOAD_MB", &pr)) << 20
	c.MaxTotalBytes = int64(intIn(get("HYBRID_MAX_TOTAL_UPLOAD_MB"), 150, 1, 2000, "HYBRID_MAX_TOTAL_UPLOAD_MB", &pr)) << 20
	c.MaxFiles = intIn(get("HYBRID_MAX_FILES"), 20, 1, 100, "HYBRID_MAX_FILES", &pr)
	c.MaxJobs = intIn(get("HYBRID_MAX_JOBS"), 2, 1, 32, "HYBRID_MAX_JOBS", &pr)
	c.PageWorkers = intIn(get("HYBRID_PAGE_WORKERS"), 2, 1, 16, "HYBRID_PAGE_WORKERS", &pr)
	c.JobTimeout = time.Duration(intIn(get("HYBRID_JOB_TIMEOUT_MIN"), 30, 1, 720, "HYBRID_JOB_TIMEOUT_MIN", &pr)) * time.Minute
	c.WorkTTL = time.Duration(intIn(get("HYBRID_WORK_TTL_HOURS"), 24, 1, 24*30, "HYBRID_WORK_TTL_HOURS", &pr)) * time.Hour
	c.RatePerMinute = intIn(get("HYBRID_RATE_LIMIT_PER_MIN"), 30, 1, 10000, "HYBRID_RATE_LIMIT_PER_MIN", &pr)
	c.EngineRetries = intIn(get("HYBRID_ENGINE_RETRIES"), 3, 1, 10, "HYBRID_ENGINE_RETRIES", &pr)
	c.LogLevel = strings.ToUpper(get("HYBRID_LOG_LEVEL"))
	if c.LogLevel == "" {
		c.LogLevel = "INFO"
	}
	if len(pr) > 0 {
		return c, errors.New("invalid configuration:\n - " + strings.Join(pr, "\n - "))
	}
	return c, nil
}

// hasPlaceholder spots connection strings copied from documentation or from Atlas without filling them in
// (Atlas shows <db_password>; a real password never contains a raw < or >, they must be percent-encoded).
func hasPlaceholder(uri string) bool {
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

func FromOS() (Config, error) { return Load(os.Getenv) }
