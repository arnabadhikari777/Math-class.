// Package logging builds the structured (JSON) logger used by every part of the orchestrator and keeps secrets out of it.
package logging

import (
	"io"
	"log/slog"
	"regexp"
	"strings"
)

// secretKey matches attribute names whose VALUE must never be written to a log.
var secretKey = regexp.MustCompile(`(?i)(secret|token|password|passwd|api[_-]?key|authorization|credential|mongodb_uri|\buri\b)`)

var (
	mongoURI = regexp.MustCompile(`mongodb(\+srv)?://[^\s"']+`)
	bearer   = regexp.MustCompile(`(?i)bearer\s+[A-Za-z0-9._~+/=-]+`)
	jwtLike  = regexp.MustCompile(`eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}`)
	googKey  = regexp.MustCompile(`AIza[0-9A-Za-z_-]{20,}`)
)

// Redact removes connection strings, bearer tokens, JWTs and Google API keys from free text.
func Redact(s string) string {
	s = mongoURI.ReplaceAllString(s, "<mongodb-uri>")
	s = bearer.ReplaceAllString(s, "Bearer <redacted>")
	s = jwtLike.ReplaceAllString(s, "<jwt>")
	s = googKey.ReplaceAllString(s, "<api-key>")
	return s
}

// New returns a JSON logger. Level is DEBUG, INFO, WARNING/WARN or ERROR.
func New(w io.Writer, level string) *slog.Logger {
	var lv slog.Level
	switch strings.ToUpper(level) {
	case "DEBUG":
		lv = slog.LevelDebug
	case "WARN", "WARNING":
		lv = slog.LevelWarn
	case "ERROR":
		lv = slog.LevelError
	default:
		lv = slog.LevelInfo
	}
	h := slog.NewJSONHandler(w, &slog.HandlerOptions{Level: lv, ReplaceAttr: func(_ []string, a slog.Attr) slog.Attr {
		if secretKey.MatchString(a.Key) && a.Value.Kind() != slog.KindGroup {
			return slog.String(a.Key, "[redacted]")
		}
		if a.Value.Kind() == slog.KindString {
			return slog.String(a.Key, Redact(a.Value.String()))
		}
		return a
	}})
	return slog.New(h).With("service", "hqm-orchestrator")
}
