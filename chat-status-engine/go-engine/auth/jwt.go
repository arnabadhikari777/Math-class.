// Package auth verifies the short-lived HS256 tokens issued by the Math Class backend.
//
// Rules (all enforced here, none left to the handlers):
//   - the token comes ONLY from "Authorization: Bearer ..." (never from a query string)
//   - HS256 only, strict issuer + audience, expiry REQUIRED, small clock leeway
//   - the "typ" claim must be exactly the type the endpoint asks for
//   - the student id, the read-only flag and the peer list are trusted ONLY from the signed claims
package auth

import (
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/golang-jwt/jwt/v5"
)

const (
	TypeStatus = "status"
	TypeEvent  = "event"
	MaxPeers   = 300
)

var (
	ErrMissingToken = errors.New("missing token")
	ErrInvalidToken = errors.New("invalid token")
	ErrExpiredToken = errors.New("token expired")
	ErrWrongType    = errors.New("wrong token type")
	ErrForbidden    = errors.New("forbidden")
	ErrMisconfig    = errors.New("misconfigured")
)

// Claims mirrors backend/services/chat_status_token.py.
type Claims struct {
	StudentID int64   `json:"sid"`
	ReadOnly  bool    `json:"ro"`
	Type      string  `json:"typ"`
	Peers     []int64 `json:"peers,omitempty"` // students this viewer has a chat with (the only people they may look up)
	ShowSeen  bool    `json:"pls"`             // the token owner's own "show last seen" setting (from Math Class settings)
	jwt.RegisteredClaims
}

// Bearer extracts the bearer token from the Authorization header ONLY.
func Bearer(r *http.Request) string {
	h := strings.TrimSpace(r.Header.Get("Authorization"))
	if len(h) > 7 && strings.EqualFold(h[:7], "bearer ") {
		return strings.TrimSpace(h[7:])
	}
	return ""
}

// Parse verifies a raw token string and requires it to be of type wantType.
func Parse(raw string, cfg *config.Config, wantType string) (*Claims, error) {
	if raw == "" {
		return nil, ErrMissingToken
	}
	if len(cfg.JWTSecret) < config.MinSecretLen {
		return nil, ErrMisconfig
	}
	claims := &Claims{}
	tok, err := jwt.ParseWithClaims(raw, claims, func(t *jwt.Token) (interface{}, error) {
		return cfg.JWTSecret, nil
	},
		jwt.WithValidMethods([]string{"HS256"}),
		jwt.WithIssuer(cfg.Issuer),
		jwt.WithAudience(cfg.Audience),
		jwt.WithExpirationRequired(),
		jwt.WithIssuedAt(),
		jwt.WithLeeway(5*time.Second),
	)
	if err != nil {
		if errors.Is(err, jwt.ErrTokenExpired) {
			return nil, ErrExpiredToken
		}
		return nil, ErrInvalidToken
	}
	if !tok.Valid || claims.StudentID <= 0 {
		return nil, ErrInvalidToken
	}
	if claims.Type != wantType {
		return nil, ErrWrongType
	}
	if len(claims.Peers) > MaxPeers {
		return nil, ErrInvalidToken
	}
	return claims, nil
}

// FromRequest = Bearer + Parse.
func FromRequest(r *http.Request, cfg *config.Config, wantType string) (*Claims, error) {
	return Parse(Bearer(r), cfg, wantType)
}

func RequireWrite(c *Claims) error {
	if c.ReadOnly {
		return ErrForbidden
	}
	return nil
}

// MayView reports whether the viewer is allowed to look up target at all.
func (c *Claims) MayView(target int64) bool {
	if target == c.StudentID {
		return true
	}
	for _, p := range c.Peers {
		if p == target {
			return true
		}
	}
	return false
}

// Sign is used by tests (and mirrors the Python issuer).
func Sign(cfg *config.Config, c Claims) (string, error) {
	return jwt.NewWithClaims(jwt.SigningMethodHS256, c).SignedString(cfg.JWTSecret)
}
