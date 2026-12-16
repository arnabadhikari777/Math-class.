package auth

import (
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/golang-jwt/jwt/v5"
)

const secret = "0123456789abcdef0123456789abcdef-test"

func cfg() *config.Config {
	return config.Load(func(k string) string {
		return map[string]string{"CHAT_STATUS_JWT_SECRET": secret}[k]
	})
}

func claims(typ string, ttl time.Duration) Claims {
	now := time.Now()
	return Claims{StudentID: 7, Type: typ, ShowSeen: true, Peers: []int64{8},
		RegisteredClaims: jwt.RegisteredClaims{Issuer: "arnab-math-class", Audience: jwt.ClaimStrings{"chat-status-engine"},
			IssuedAt: jwt.NewNumericDate(now), ExpiresAt: jwt.NewNumericDate(now.Add(ttl))}}
}

func TestValidTokenAndPeers(t *testing.T) {
	tok, _ := Sign(cfg(), claims(TypeStatus, time.Minute))
	c, err := Parse(tok, cfg(), TypeStatus)
	if err != nil || c.StudentID != 7 || !c.MayView(8) || !c.MayView(7) || c.MayView(9) {
		t.Fatalf("unexpected: %v %+v", err, c)
	}
}

func TestExpiredWrongTypeWrongAudience(t *testing.T) {
	exp, _ := Sign(cfg(), claims(TypeStatus, -time.Minute))
	if _, err := Parse(exp, cfg(), TypeStatus); err != ErrExpiredToken {
		t.Fatalf("want expired, got %v", err)
	}
	ev, _ := Sign(cfg(), claims(TypeEvent, time.Minute))
	if _, err := Parse(ev, cfg(), TypeStatus); err != ErrWrongType {
		t.Fatalf("an event token must not work as a status token, got %v", err)
	}
	bad := claims(TypeStatus, time.Minute)
	bad.Audience = jwt.ClaimStrings{"someone-else"}
	tk, _ := Sign(cfg(), bad)
	if _, err := Parse(tk, cfg(), TypeStatus); err != ErrInvalidToken {
		t.Fatalf("wrong audience must fail, got %v", err)
	}
}

func TestNoExpiryHS512AndNoneAreRejected(t *testing.T) {
	c := claims(TypeStatus, time.Minute)
	c.ExpiresAt = nil
	noExp, _ := Sign(cfg(), c)
	if _, err := Parse(noExp, cfg(), TypeStatus); err == nil {
		t.Fatal("token without exp must fail")
	}
	hs512, _ := jwt.NewWithClaims(jwt.SigningMethodHS512, claims(TypeStatus, time.Minute)).SignedString(cfg().JWTSecret)
	if _, err := Parse(hs512, cfg(), TypeStatus); err == nil {
		t.Fatal("HS512 must fail")
	}
	none, _ := jwt.NewWithClaims(jwt.SigningMethodNone, claims(TypeStatus, time.Minute)).SignedString(jwt.UnsafeAllowNoneSignatureType)
	if _, err := Parse(none, cfg(), TypeStatus); err == nil {
		t.Fatal("alg none must fail")
	}
}

func TestWrongSecretAndShortServerSecret(t *testing.T) {
	other := config.Load(func(k string) string { return map[string]string{"CHAT_STATUS_JWT_SECRET": strings.Repeat("z", 40)}[k] })
	tk, _ := Sign(other, claims(TypeStatus, time.Minute))
	if _, err := Parse(tk, cfg(), TypeStatus); err != ErrInvalidToken {
		t.Fatalf("forged signature must fail, got %v", err)
	}
	weak := config.Load(func(k string) string { return map[string]string{"CHAT_STATUS_JWT_SECRET": "short"}[k] })
	if _, err := Parse(tk, weak, TypeStatus); err != ErrMisconfig {
		t.Fatalf("short server secret must be refused, got %v", err)
	}
}

func TestTokenInQueryStringIsIgnored(t *testing.T) {
	tk, _ := Sign(cfg(), claims(TypeStatus, time.Minute))
	r := httptest.NewRequest("GET", "/api/presence/user/8?token="+tk, nil)
	if _, err := FromRequest(r, cfg(), TypeStatus); err != ErrMissingToken {
		t.Fatalf("query-string tokens must be ignored, got %v", err)
	}
	r2 := httptest.NewRequest("GET", "/x", nil)
	r2.Header.Set("Authorization", "Bearer "+tk)
	if _, err := FromRequest(r2, cfg(), TypeStatus); err != nil {
		t.Fatalf("bearer header must work, got %v", err)
	}
}
