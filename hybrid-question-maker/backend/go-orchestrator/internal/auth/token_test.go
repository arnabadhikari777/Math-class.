package auth

import (
	"context"
	"encoding/base64"
	"strings"
	"testing"
	"time"
)

var secret = []byte("0123456789abcdef0123456789abcdef")

func launch(now time.Time, mod func(*Claims)) string {
	c := Claims{Iss: "math-class", Aud: "hybrid-question-maker", Sub: "teacher-1", Name: "Teacher", Typ: TypLaunch, Iat: now.Unix(), Exp: now.Add(60 * time.Second).Unix(), Jti: RandomID(18)}
	if mod != nil {
		mod(&c)
	}
	return Sign(secret, c)
}

var want = Want{Issuer: "math-class", Audience: "hybrid-question-maker", Typ: TypLaunch, MaxLife: MaxLaunchWindow}

func TestVerifyAcceptsAGoodToken(t *testing.T) {
	now := time.Now()
	c, err := Verify(secret, launch(now, nil), now, want)
	if err != nil || c.Sub != "teacher-1" {
		t.Fatalf("got %v %v", c, err)
	}
}

func TestVerifyRejectsEverythingElse(t *testing.T) {
	now := time.Now()
	good := launch(now, nil)
	parts := strings.Split(good, ".")
	none := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"none","typ":"JWT"}`)) + "." + parts[1] + "."
	cases := map[string]string{
		"empty":             "",
		"garbage":           "abc",
		"two parts":         parts[0] + "." + parts[1],
		"alg none":          none,
		"bad signature":     parts[0] + "." + parts[1] + "." + strings.Repeat("A", len(parts[2])),
		"tampered payload":  parts[0] + "." + base64.RawURLEncoding.EncodeToString([]byte(`{"iss":"math-class","aud":"hybrid-question-maker","sub":"evil","typ":"launch","iat":1,"exp":9999999999,"jti":"aaaaaaaaaaaaaaaaaaaa"}`)) + "." + parts[2],
		"wrong issuer":      launch(now, func(c *Claims) { c.Iss = "other" }),
		"wrong audience":    launch(now, func(c *Claims) { c.Aud = "other" }),
		"wrong type":        launch(now, func(c *Claims) { c.Typ = TypSession }),
		"expired":           launch(now.Add(-10*time.Minute), nil),
		"from the future":   launch(now.Add(10*time.Minute), nil),
		"exp before iat":    launch(now, func(c *Claims) { c.Exp = c.Iat - 1 }),
		"too long a life":   launch(now, func(c *Claims) { c.Exp = c.Iat + 3600 }),
		"no subject":        launch(now, func(c *Claims) { c.Sub = " " }),
		"short nonce":       launch(now, func(c *Claims) { c.Jti = "x" }),
		"signed by another": Sign([]byte("another-secret-another-secret-123"), Claims{Iss: "math-class", Aud: "hybrid-question-maker", Sub: "t", Typ: TypLaunch, Iat: now.Unix(), Exp: now.Unix() + 60, Jti: RandomID(18)}),
		"huge":              strings.Repeat("a", 5000),
	}
	for name, tok := range cases {
		if _, err := Verify(secret, tok, now, want); err != ErrInvalid {
			t.Errorf("%s: expected ErrInvalid, got %v", name, err)
		}
	}
	if _, err := Verify(nil, good, now, want); err != ErrInvalid {
		t.Error("an empty secret must reject everything")
	}
}

func TestSmallClockSkewIsTolerated(t *testing.T) {
	now := time.Now()
	if _, err := Verify(secret, launch(now.Add(3*time.Second), nil), now, want); err != nil {
		t.Errorf("3 s skew should pass: %v", err)
	}
	if _, err := Verify(secret, launch(now.Add(-62*time.Second), nil), now, want); err != nil {
		t.Errorf("token 2 s past expiry is inside the leeway: %v", err)
	}
	if _, err := Verify(secret, launch(now.Add(-70*time.Second), nil), now, want); err == nil {
		t.Error("token 10 s past expiry must fail")
	}
}

func TestNonceIsSingleUse(t *testing.T) {
	n := NewMemoryNonces()
	ctx := context.Background()
	if first, _ := n.Use(ctx, "abc", time.Now().Add(time.Minute)); !first {
		t.Fatal("first use must succeed")
	}
	if again, _ := n.Use(ctx, "abc", time.Now().Add(time.Minute)); again {
		t.Fatal("second use must be refused")
	}
	if other, _ := n.Use(ctx, "def", time.Now().Add(time.Minute)); !other {
		t.Fatal("another id is independent")
	}
}

func TestSessionTokensAreNotLaunchTokens(t *testing.T) {
	now := time.Now()
	s := Sign(secret, Claims{Iss: "hybrid-question-maker", Aud: "hybrid-api", Sub: "teacher-1", Typ: TypSession, Iat: now.Unix(), Exp: now.Add(time.Hour).Unix(), AuthTime: now.Unix()})
	if _, err := Verify(secret, s, now, Want{Issuer: "hybrid-question-maker", Audience: "hybrid-api", Typ: TypSession}); err != nil {
		t.Fatal(err)
	}
	if _, err := Verify(secret, s, now, want); err != ErrInvalid {
		t.Fatal("a session token must never pass as a launch token")
	}
}
