// Package auth implements the Math Class -> Hybrid single sign-on:
//
//	Math Class (logged-in teacher) --signed launch token, ~60 s, single use--> Hybrid /auth/sso/exchange
//	Hybrid verifies signature, issuer, audience, lifetime and nonce --> short-lived signed session token
//
// Tokens are compact HS256 JWTs built with the standard library only. Both secrets stay on the servers.
package auth

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"time"
)

const (
	TypLaunch  = "launch"
	TypSession = "session"

	Leeway          = 5 * time.Second
	MaxLaunchWindow = 120 * time.Second // a launch token claiming a longer life is rejected even if correctly signed
)

// ErrInvalid is the ONLY error shown to callers: it never says which check failed (no oracle for attackers).
var ErrInvalid = errors.New("invalid or expired token")

type Claims struct {
	Iss      string `json:"iss"`
	Aud      string `json:"aud"`
	Sub      string `json:"sub"`
	Name     string `json:"name,omitempty"`
	Typ      string `json:"typ"`
	Iat      int64  `json:"iat"`
	Exp      int64  `json:"exp"`
	Jti      string `json:"jti,omitempty"`
	AuthTime int64  `json:"auth_time,omitempty"`
}

var b64 = base64.RawURLEncoding

const header = `{"alg":"HS256","typ":"JWT"}`

func sign(secret []byte, signing string) string {
	m := hmac.New(sha256.New, secret)
	m.Write([]byte(signing))
	return b64.EncodeToString(m.Sum(nil))
}

// Sign builds a token (used for sessions here and by tests; Math Class has its own signer in Python).
func Sign(secret []byte, c Claims) string {
	payload, _ := json.Marshal(c)
	signing := b64.EncodeToString([]byte(header)) + "." + b64.EncodeToString(payload)
	return signing + "." + sign(secret, signing)
}

// Want lists what a token must be.
type Want struct {
	Issuer, Audience, Typ string
	MaxLife               time.Duration // 0 = no extra limit
}

// Verify checks structure, algorithm (exactly HS256: "none" and friends are rejected), signature in constant time,
// issuer, audience, type, subject, lifetime and clock. It returns ErrInvalid for every failure.
func Verify(secret []byte, token string, now time.Time, w Want) (Claims, error) {
	var c Claims
	if len(secret) == 0 || len(token) > 4096 {
		return c, ErrInvalid
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return c, ErrInvalid
	}
	hb, err := b64.DecodeString(parts[0])
	if err != nil {
		return c, ErrInvalid
	}
	var h struct {
		Alg string `json:"alg"`
		Typ string `json:"typ"`
	}
	if json.Unmarshal(hb, &h) != nil || h.Alg != "HS256" {
		return c, ErrInvalid
	}
	want := sign(secret, parts[0]+"."+parts[1])
	if subtle.ConstantTimeCompare([]byte(want), []byte(parts[2])) != 1 {
		return c, ErrInvalid
	}
	pb, err := b64.DecodeString(parts[1])
	if err != nil || json.Unmarshal(pb, &c) != nil {
		return Claims{}, ErrInvalid
	}
	t := now.Unix()
	switch {
	case c.Iss != w.Issuer, c.Aud != w.Audience, c.Typ != w.Typ, strings.TrimSpace(c.Sub) == "", len(c.Sub) > 100:
		return Claims{}, ErrInvalid
	case c.Exp == 0 || c.Iat == 0, t > c.Exp+int64(Leeway.Seconds()), t < c.Iat-int64(Leeway.Seconds()), c.Exp <= c.Iat:
		return Claims{}, ErrInvalid
	case w.MaxLife > 0 && time.Duration(c.Exp-c.Iat)*time.Second > w.MaxLife:
		return Claims{}, ErrInvalid
	case w.Typ == TypLaunch && (len(c.Jti) < 16 || len(c.Jti) > 128):
		return Claims{}, ErrInvalid
	}
	return c, nil
}

// ---- single use (replay protection) ----------------------------------------------------------------

// NonceStore remembers launch-token ids. Use returns true only the FIRST time an id is presented.
type NonceStore interface {
	Use(ctx context.Context, jti string, expires time.Time) (bool, error)
}

type MemoryNonces struct {
	mu   sync.Mutex
	seen map[string]time.Time
}

func NewMemoryNonces() *MemoryNonces { return &MemoryNonces{seen: map[string]time.Time{}} }

func (m *MemoryNonces) Use(_ context.Context, jti string, expires time.Time) (bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	now := time.Now()
	for k, e := range m.seen { // bounded: entries die with their token
		if now.After(e) {
			delete(m.seen, k)
		}
	}
	if _, dup := m.seen[jti]; dup {
		return false, nil
	}
	if len(m.seen) > 10000 {
		return false, errors.New("nonce table full")
	}
	m.seen[jti] = expires.Add(Leeway)
	return true, nil
}

// RandomID returns n random bytes as hex-free base64url text.
func RandomID(n int) string {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return b64.EncodeToString(b)
}
