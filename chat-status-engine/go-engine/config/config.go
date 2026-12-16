// Package config loads and VALIDATES the Chat Status Engine environment (Go side).
//
// Nothing secret is hard-coded: every value comes from Vercel environment variables.
// Validate() returns every problem at once so a mis-configured deployment is obvious.
package config

import (
	"fmt"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

const MinSecretLen = 32

type Config struct {
	Enabled      bool
	MongoURI     string
	DatabaseName string
	MongoTimeout time.Duration

	JWTSecret []byte
	TokenTTL  time.Duration
	Issuer    string
	Audience  string

	HeartbeatSeconds int
	OnlineWindow     time.Duration
	ConnectionTTL    time.Duration
	BatchSize        int
	MaxConnections   int

	CORSOrigins        []string
	RateLimitPerMinute int
	MaxBodyBytes       int64

	errs []string
}

var (
	once   sync.Once
	cached *Config
)

// Get returns the process-wide configuration (loaded once per serverless instance).
func Get() *Config {
	once.Do(func() { cached = Load(os.Getenv) })
	return cached
}

// Load builds a Config from any getenv function (tests pass a map-backed one).
func Load(getenv func(string) string) *Config {
	c := &Config{}
	str := func(key, def string) string {
		if v := strings.TrimSpace(getenv(key)); v != "" {
			return v
		}
		return def
	}
	boolean := func(key string, def bool) bool {
		raw := strings.ToLower(strings.TrimSpace(getenv(key)))
		switch raw {
		case "":
			return def
		case "1", "true", "yes", "on":
			return true
		case "0", "false", "no", "off":
			return false
		}
		c.errs = append(c.errs, fmt.Sprintf("%s must be true or false", key))
		return def
	}
	integer := func(key string, def, lo, hi int) int {
		raw := strings.TrimSpace(getenv(key))
		if raw == "" {
			return def
		}
		n, err := strconv.Atoi(raw)
		if err != nil || n < lo || n > hi {
			c.errs = append(c.errs, fmt.Sprintf("%s must be a whole number from %d to %d", key, lo, hi))
			return def
		}
		return n
	}

	c.Enabled = boolean("CHAT_STATUS_ENABLED", false)
	c.MongoURI = str("CHAT_STATUS_MONGODB_URI", "")
	c.DatabaseName = str("CHAT_STATUS_DATABASE_NAME", "chat_status_engine")
	c.MongoTimeout = time.Duration(integer("CHAT_STATUS_MONGODB_TIMEOUT_MS", 5000, 500, 20000)) * time.Millisecond
	c.JWTSecret = []byte(str("CHAT_STATUS_JWT_SECRET", ""))
	c.TokenTTL = time.Duration(integer("CHAT_STATUS_TOKEN_TTL_SECONDS", 300, 60, 3600)) * time.Second
	c.Issuer = str("CHAT_STATUS_ISSUER", "arnab-math-class")
	c.Audience = str("CHAT_STATUS_AUDIENCE", "chat-status-engine")
	c.HeartbeatSeconds = integer("CHAT_STATUS_HEARTBEAT_SECONDS", 20, 5, 120)
	c.OnlineWindow = time.Duration(integer("CHAT_STATUS_ONLINE_WINDOW_SECONDS", 45, 10, 600)) * time.Second
	c.ConnectionTTL = time.Duration(integer("CHAT_STATUS_CONNECTION_TTL_SECONDS", 120, 20, 3600)) * time.Second
	c.BatchSize = integer("CHAT_STATUS_BATCH_SIZE", 50, 1, 200)
	c.MaxConnections = integer("CHAT_STATUS_MAX_CONNECTIONS_PER_USER", 10, 1, 50)
	c.RateLimitPerMinute = integer("CHAT_STATUS_RATE_LIMIT", 120, 10, 6000)
	c.MaxBodyBytes = int64(integer("CHAT_STATUS_MAX_BODY_BYTES", 8192, 512, 65536))

	for _, o := range splitCSV(getenv("CHAT_STATUS_CORS_ORIGINS")) {
		c.CORSOrigins = append(c.CORSOrigins, o)
	}
	return c
}

// Validate lists every configuration problem (variable NAMES only, never values).
// A disabled engine only needs to be well-formed; an enabled one needs everything.
func (c *Config) Validate() []string {
	problems := append([]string{}, c.errs...)
	if c.OnlineWindow > c.ConnectionTTL {
		problems = append(problems, "CHAT_STATUS_ONLINE_WINDOW_SECONDS must not exceed CHAT_STATUS_CONNECTION_TTL_SECONDS")
	}
	for _, o := range c.CORSOrigins {
		if o == "*" {
			problems = append(problems, "CHAT_STATUS_CORS_ORIGINS must list exact origins; '*' is not allowed")
			continue
		}
		u, err := url.Parse(o)
		if err != nil || (u.Scheme != "https" && !isLocalHTTP(u)) || u.Host == "" || u.Path != "" && u.Path != "/" {
			problems = append(problems, "CHAT_STATUS_CORS_ORIGINS has an invalid origin (use https://host without a path)")
		}
	}
	if !c.Enabled {
		return problems
	}
	if len(c.JWTSecret) < MinSecretLen {
		problems = append(problems, fmt.Sprintf("CHAT_STATUS_JWT_SECRET must be at least %d characters", MinSecretLen))
	}
	if c.MongoURI == "" {
		problems = append(problems, "CHAT_STATUS_MONGODB_URI is required")
	} else if !strings.HasPrefix(c.MongoURI, "mongodb://") && !strings.HasPrefix(c.MongoURI, "mongodb+srv://") {
		problems = append(problems, "CHAT_STATUS_MONGODB_URI must start with mongodb:// or mongodb+srv://")
	}
	if len(c.CORSOrigins) == 0 {
		problems = append(problems, "CHAT_STATUS_CORS_ORIGINS is required (the Math Class site origin)")
	}
	return problems
}

func (c *Config) OriginAllowed(origin string) bool {
	if origin == "" {
		return false
	}
	for _, o := range c.CORSOrigins {
		if strings.EqualFold(strings.TrimRight(o, "/"), origin) {
			return true
		}
	}
	return false
}

func isLocalHTTP(u *url.URL) bool {
	h := u.Hostname()
	return u.Scheme == "http" && (h == "localhost" || h == "127.0.0.1")
}

func splitCSV(s string) []string {
	var out []string
	for _, p := range strings.Split(s, ",") {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	return out
}
