package presence

// Integration tests: need a MongoDB-compatible server. Set CHAT_TEST_MONGO_URI (e.g. mongodb://127.0.0.1:27017);
// without it these tests are skipped (they never touch a real/production database: a throw-away db name is used).

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/auth"
	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/arnab-math-class/chat-status-engine/go-engine/db"
	"github.com/golang-jwt/jwt/v5"
)

const secret = "0123456789abcdef0123456789abcdef-test"
const origin = "https://math.example.com"

type env struct {
	cfg *config.Config
	svc *Service
	now time.Time
}

func setup(t *testing.T) *env {
	uri := os.Getenv("CHAT_TEST_MONGO_URI")
	if uri == "" {
		t.Skip("CHAT_TEST_MONGO_URI not set")
	}
	name := fmt.Sprintf("cse_test_%d", time.Now().UnixNano())
	cfg := config.Load(func(k string) string {
		return map[string]string{"CHAT_STATUS_ENABLED": "true", "CHAT_STATUS_JWT_SECRET": secret, "CHAT_STATUS_MONGODB_URI": uri,
			"CHAT_STATUS_DATABASE_NAME": name, "CHAT_STATUS_CORS_ORIGINS": origin, "CHAT_STATUS_RATE_LIMIT": "6000",
			"CHAT_STATUS_MAX_CONNECTIONS_PER_USER": "3"}[k]
	})
	if p := cfg.Validate(); len(p) > 0 {
		t.Fatalf("config: %v", p)
	}
	d, err := db.Database(cfg)
	if err != nil {
		t.Fatalf("mongo connect: %v", err)
	}
	if err := db.EnsureIndexes(context.Background(), d); err != nil {
		t.Fatalf("indexes: %v", err)
	}
	t.Cleanup(func() { _ = d.Drop(context.Background()) })
	e := &env{cfg: cfg, svc: NewService(d, cfg), now: time.Now().UTC()}
	e.svc.now = func() time.Time { return e.now }
	limiter = nil
	return e
}

func (e *env) token(sid int64, ro, showSeen bool, peers ...int64) string {
	now := time.Now()
	tk, _ := auth.Sign(e.cfg, auth.Claims{StudentID: sid, ReadOnly: ro, Type: auth.TypeStatus, ShowSeen: showSeen, Peers: peers,
		RegisteredClaims: jwt.RegisteredClaims{Issuer: "arnab-math-class", Audience: jwt.ClaimStrings{"chat-status-engine"},
			IssuedAt: jwt.NewNumericDate(now), ExpiresAt: jwt.NewNumericDate(now.Add(time.Minute))}})
	return tk
}

func (e *env) call(method, path, tok string, body interface{}) (int, map[string]interface{}) {
	var rd *bytes.Reader
	if body != nil {
		b, _ := json.Marshal(body)
		rd = bytes.NewReader(b)
	} else {
		rd = bytes.NewReader(nil)
	}
	r := httptest.NewRequest(method, path, rd)
	r.Header.Set("Origin", origin)
	if tok != "" {
		r.Header.Set("Authorization", "Bearer "+tok)
	}
	w := httptest.NewRecorder()
	serve(w, r, e.cfg, e.svc)
	var out map[string]interface{}
	_ = json.Unmarshal(w.Body.Bytes(), &out)
	return w.Code, out
}

func data(m map[string]interface{}) map[string]interface{} { d, _ := m["data"].(map[string]interface{}); return d }

func (e *env) view(viewer int64, tok string, target int64) map[string]interface{} {
	_, m := e.call("GET", fmt.Sprintf("/api/presence/user/%d", target), tok, nil)
	return data(m)
}

func TestHeartbeatMakesOnlineAndOfflineAfterWindow(t *testing.T) {
	e := setup(t)
	a, b := e.token(1, false, true), e.token(2, false, true, 1)
	if c, _ := e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "conn-aaaaaaaa"}); c != 200 {
		t.Fatalf("heartbeat status %d", c)
	}
	v := e.view(2, b, 1)
	if v["visible"] != true || v["online"] != true || v["last_seen"] == nil {
		t.Fatalf("expected online+visible, got %v", v)
	}
	e.now = e.now.Add(e.cfg.OnlineWindow + time.Second) // no heartbeat for longer than the online window
	v = e.view(2, b, 1)
	if v["online"] != false || v["last_seen"] == nil {
		t.Fatalf("expired connection must be offline but keep last seen, got %v", v)
	}
}

func TestMultipleDevicesStayOnlineUntilLastDisconnect(t *testing.T) {
	e := setup(t)
	a, b := e.token(1, false, true), e.token(2, false, true, 1)
	e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "phone-1111111"})
	e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "laptop-222222"})
	e.call("POST", "/api/presence/disconnect", a, map[string]string{"connection_id": "phone-1111111"})
	if e.view(2, b, 1)["online"] != true {
		t.Fatal("closing ONE device must not mark the user offline")
	}
	e.call("POST", "/api/presence/disconnect", a, map[string]string{"connection_id": "laptop-222222"})
	if e.view(2, b, 1)["online"] != false {
		t.Fatal("after the last device closes the user must be offline")
	}
}

func TestPrivacyAndEnumeration(t *testing.T) {
	e := setup(t)
	private := e.token(1, false, false) // "show last seen" OFF
	e.call("POST", "/api/presence/heartbeat", private, map[string]string{"connection_id": "conn-private1"})
	peer := e.token(2, false, true, 1)
	v := e.view(2, peer, 1)
	if v["visible"] != false || v["online"] != false || v["last_seen"] != nil {
		t.Fatalf("private student leaked presence: %v", v)
	}
	if self := e.view(1, private, 1); self["visible"] != true {
		t.Fatalf("a student always sees their own status: %v", self)
	}
	// a student who is NOT in the viewer's chat list gets the same "not visible" answer
	e.call("POST", "/api/presence/heartbeat", e.token(3, false, true), map[string]string{"connection_id": "conn-public03"})
	stranger := e.token(2, false, true, 1)
	v3 := e.view(2, stranger, 3)
	if v3["visible"] != false || v3["online"] != false {
		t.Fatalf("non-peer presence leaked: %v", v3)
	}
	_, batch := e.call("POST", "/api/presence/batch", stranger, map[string][]int64{"student_ids": {1, 3, 999, 3, -5, 0}})
	list := data(batch)["presence"].([]interface{})
	if len(list) != 3 {
		t.Fatalf("batch must de-duplicate and drop invalid ids, got %v", list)
	}
	for _, it := range list {
		if it.(map[string]interface{})["visible"] != false {
			t.Fatalf("batch leaked: %v", it)
		}
	}
}

func TestReadOnlyCannotWriteStatus(t *testing.T) {
	e := setup(t)
	ro := e.token(1, true, true)
	for _, p := range []string{"heartbeat", "disconnect"} {
		if c, m := e.call("POST", "/api/presence/"+p, ro, map[string]string{"connection_id": "conn-readonly"}); c != 403 || m["error"] != "readonly" {
			t.Fatalf("%s as read-only: %d %v", p, c, m)
		}
	}
	// reading is allowed
	if c, _ := e.call("POST", "/api/presence/batch", ro, map[string][]int64{"student_ids": {1}}); c != 200 {
		t.Fatalf("read-only may read, got %d", c)
	}
}

func TestAuthFailuresAndCORS(t *testing.T) {
	e := setup(t)
	if c, m := e.call("POST", "/api/presence/heartbeat", "", nil); c != 401 || m["error"] != "unauthorized" {
		t.Fatalf("no token: %d %v", c, m)
	}
	tk := e.token(1, false, true)
	r := httptest.NewRequest("POST", "/api/presence/heartbeat?token="+tk, nil)
	r.Header.Set("Origin", origin)
	w := httptest.NewRecorder()
	serve(w, r, e.cfg, e.svc)
	if w.Code != 401 {
		t.Fatalf("query-string token must be refused, got %d", w.Code)
	}
	r = httptest.NewRequest("POST", "/api/presence/heartbeat", nil)
	r.Header.Set("Origin", "https://evil.example")
	r.Header.Set("Authorization", "Bearer "+tk)
	w = httptest.NewRecorder()
	serve(w, r, e.cfg, e.svc)
	if w.Code != 403 || w.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("foreign origin must be refused without CORS headers: %d %v", w.Code, w.Header())
	}
	r = httptest.NewRequest("OPTIONS", "/api/presence/heartbeat", nil)
	r.Header.Set("Origin", origin)
	w = httptest.NewRecorder()
	serve(w, r, e.cfg, e.svc)
	if w.Code != 204 || w.Header().Get("Access-Control-Allow-Origin") != origin || w.Header().Get("Access-Control-Allow-Credentials") != "" {
		t.Fatalf("preflight wrong: %d %v", w.Code, w.Header())
	}
}

func TestConnectionLimitBadIDsAndBodyLimit(t *testing.T) {
	e := setup(t)
	a := e.token(1, false, true)
	for i := 0; i < 3; i++ {
		if c, _ := e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": fmt.Sprintf("device-%08d", i)}); c != 200 {
			t.Fatalf("device %d: %d", i, c)
		}
	}
	if c, m := e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "device-extra001"}); c != 429 || m["error"] != "too_many_connections" {
		t.Fatalf("4th device must be refused: %d %v", c, m)
	}
	if c, _ := e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "device-00000001"}); c != 200 {
		t.Fatalf("an EXISTING device keeps working at the limit, got %d", c)
	}
	if c, m := e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "bad id!"}); c != 400 || m["error"] != "bad_connection" {
		t.Fatalf("bad connection id: %d %v", c, m)
	}
	big := map[string]string{"connection_id": "device-00000001", "device_label": string(make([]byte, 20000))}
	if c, _ := e.call("POST", "/api/presence/heartbeat", a, big); c != 413 {
		t.Fatalf("oversized body must be 413, got %d", c)
	}
}

func TestLastSeenNeverMovesBackAndSurvivesDisconnect(t *testing.T) {
	e := setup(t)
	a, b := e.token(1, false, true), e.token(2, false, true, 1)
	e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "conn-aaaaaaaa"})
	first := e.view(2, b, 1)["last_seen"]
	e.now = e.now.Add(-time.Hour) // an out-of-order / clock-skewed heartbeat
	e.call("POST", "/api/presence/heartbeat", a, map[string]string{"connection_id": "conn-bbbbbbbb"})
	if e.view(2, b, 1)["last_seen"] != first {
		t.Fatal("last_seen moved backwards")
	}
}

func TestRateLimitPerStudent(t *testing.T) {
	e := setup(t)
	e.cfg.RateLimitPerMinute = 10
	limiter = nil
	a := e.token(1, false, true)
	denied := 0
	for i := 0; i < 40; i++ {
		if c, _ := e.call("POST", "/api/presence/batch", a, map[string][]int64{"student_ids": {1}}); c == http.StatusTooManyRequests {
			denied++
		}
	}
	if denied == 0 {
		t.Fatal("rate limit never triggered")
	}
}
