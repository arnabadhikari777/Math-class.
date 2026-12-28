package signaling

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/goppo/calling-server/internal/auth"
	"github.com/goppo/calling-server/internal/config"
	"github.com/goppo/calling-server/internal/native"
	"github.com/goppo/calling-server/internal/session"
	"github.com/goppo/calling-server/internal/turn"
)

// newCameraEnv builds the server exactly as main() does for production: camera tokens only.
func newCameraEnv(t *testing.T, mut func(*config.Config)) *env {
	t.Helper()
	if err := native.Init(); err != nil {
		t.Fatal(err)
	}
	cfg := &config.Config{Secret: secret, AllowedOrigins: []string{origin}, STUNURLs: []string{"stun:stun.example:3478"},
		TURNCredTTL: time.Hour, RequireNative: true, TokenMaxAge: 5 * time.Minute, MaxSessionSeconds: 3600, RateLimitPerMinute: 600, TrustProxy: true}
	if mut != nil {
		mut(cfg)
	}
	scfg := session.DefaultConfig()
	scfg.ResendAfter = 200 * time.Millisecond
	mgr := session.NewManager(scfg)
	tm := turn.NewManager(cfg.STUNURLs, cfg.TURNURLs, cfg.TURNSharedSecret, cfg.TURNStaticUser, cfg.TURNStaticPass, cfg.TURNCredTTL, cfg.TurnixAPIToken, "")
	val := auth.NewValidator(secret, cfg.TokenMaxAge)
	val.AllowOnly("camera")
	val.SetMaxSession(time.Duration(cfg.MaxSessionSeconds) * time.Second)
	ts := httptest.NewServer(New(cfg, val, mgr, tm, nil).Handler())
	t.Cleanup(ts.Close)
	return &env{ts: ts, mgr: mgr, cfg: cfg}
}

func mintCam(callID string, uid, pid int64, role string, until time.Duration) string {
	now := time.Now()
	return auth.Sign(secret, auth.Claims{Version: 1, UserID: uid, PeerID: pid, Conv: 1, CallType: "camera", CallID: callID, Role: role,
		JTI: fmt.Sprintf("jti-%016d", jtiCounter.Add(1)), IssuedAt: now.Unix(), Exp: now.Add(time.Minute).Unix(), Until: now.Add(until).Unix()})
}

func avSDP(dir string) string {
	m := func(kind, pt string) string {
		return "m=" + kind + " 9 UDP/TLS/RTP/SAVPF " + pt + "\r\nc=IN IP4 0.0.0.0\r\na=mid:" + kind + "\r\na=" + dir + "\r\n"
	}
	return "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=group:BUNDLE audio video\r\na=fingerprint:sha-256 AA:BB\r\n" + m("audio", "111") + m("video", "96")
}

func TestCameraAudioVideoOneWayOverWebSocket(t *testing.T) {
	e := newCameraEnv(t, nil)
	owner := e.must(t, mintCam("cam-1", 10, 20, "caller", 10*time.Minute))
	viewer := e.must(t, mintCam("cam-1", 20, 10, "callee", 10*time.Minute))
	owner.next("welcome")
	viewer.next("welcome")

	// The viewer may not start a stream, whatever it claims.
	viewer.send(map[string]any{"type": "offer", "id": "v1", "payload": payload(avSDP("sendonly"))})
	if m := viewer.next("error"); m["code"] != "one_way_violation" {
		t.Fatalf("viewer offer must be refused: %v", m)
	}
	// Video-only (the previous protocol), audio-only and send/receive offers from the owner are refused.
	owner.send(map[string]any{"type": "offer", "id": "o0", "payload": payload(strings.Replace(avSDP("sendonly"), "m=audio", "m=application", 1))})
	if m := owner.next("error"); m["code"] != "one_way_violation" {
		t.Fatalf("m=application must be refused: %v", m)
	}
	owner.send(map[string]any{"type": "offer", "id": "o1", "payload": payload(avSDP("sendrecv"))})
	if m := owner.next("error"); m["code"] != "one_way_violation" {
		t.Fatalf("sendrecv offer must be refused: %v", m)
	}
	// The correct offer goes through and reaches the viewer.
	owner.send(map[string]any{"type": "offer", "id": "o2", "payload": payload(avSDP("sendonly"))})
	owner.next("queued")
	if got := viewer.next("offer"); got["from"] == nil {
		t.Fatalf("viewer must receive the offer: %v", got)
	}
	// The viewer may only answer receive-only.
	viewer.send(map[string]any{"type": "answer", "id": "a1", "payload": payload(avSDP("sendrecv"))})
	if m := viewer.next("error"); m["code"] != "one_way_violation" {
		t.Fatalf("sendrecv answer must be refused: %v", m)
	}
	viewer.send(map[string]any{"type": "answer", "id": "a2", "payload": payload(avSDP("recvonly"))})
	viewer.next("queued")
	owner.next("answer")
	// The owner must never answer.
	owner.send(map[string]any{"type": "answer", "id": "o3", "payload": payload(avSDP("recvonly"))})
	if m := owner.next("error"); m["code"] == nil {
		t.Fatalf("owner answer must be refused: %v", m)
	}
}

func TestCameraEngineRefusesTwoWayTokens(t *testing.T) {
	e := newCameraEnv(t, nil)
	for _, typ := range []string{"voice", "video"} {
		if _, resp, err := e.dial(t, mint("call-"+typ, 1, 2, "caller", typ), origin); err == nil || resp == nil || resp.StatusCode != 401 {
			t.Fatalf("%s token must be refused by the camera engine (err=%v)", typ, err)
		}
	}
	// A camera token whose "until" is beyond the cap or already past is refused too.
	if _, resp, err := e.dial(t, mintCam("c-far", 1, 2, "caller", 3*time.Hour), origin); err == nil || resp.StatusCode != 401 {
		t.Fatal("until beyond the session cap must be refused")
	}
	if _, resp, err := e.dial(t, mintCam("c-past", 1, 2, "caller", -time.Minute), origin); err == nil || resp.StatusCode != 401 {
		t.Fatal("expired until must be refused")
	}
}

func signRevoke(body []byte, key []byte) string {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("revoke\n"))
	mac.Write(body)
	return hex.EncodeToString(mac.Sum(nil))
}

func postRevoke(t *testing.T, e *env, body []byte, sig string) (int, map[string]any) {
	t.Helper()
	req, _ := http.NewRequest("POST", e.ts.URL+"/revoke", bytes.NewReader(body))
	req.Header.Set("X-Camera-Signature", sig)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&out)
	return resp.StatusCode, out
}

func TestRevokeEndsLiveSessionAndBlocksNewTokens(t *testing.T) {
	e := newCameraEnv(t, nil)
	owner := e.must(t, mintCam("cam-r", 10, 20, "caller", 10*time.Minute))
	viewer := e.must(t, mintCam("cam-r", 20, 10, "callee", 10*time.Minute))
	owner.next("welcome")
	viewer.next("welcome")

	body := func(call, reason string, ts int64) []byte {
		b, _ := json.Marshal(map[string]any{"call_id": call, "reason": reason, "ts": ts})
		return b
	}
	now := time.Now().Unix()
	if code, _ := postRevoke(t, e, body("cam-r", "teacher_revoked", now), "00"); code != 401 {
		t.Fatalf("bad signature must be 401, got %d", code)
	}
	wrongKey := signRevoke(body("cam-r", "teacher_revoked", now), []byte("another-secret-another-secret-xxxxx"))
	if code, _ := postRevoke(t, e, body("cam-r", "teacher_revoked", now), wrongKey); code != 401 {
		t.Fatalf("signature from another secret must be 401, got %d", code)
	}
	old := body("cam-r", "teacher_revoked", now-600)
	if code, _ := postRevoke(t, e, old, signRevoke(old, secret)); code != 401 {
		t.Fatalf("stale timestamp must be refused, got %d", code)
	}
	owner.expectNone("session_end", 150*time.Millisecond) // nothing above may have ended the session
	// A GET is not accepted.
	if r, _ := http.Get(e.ts.URL + "/revoke"); r.StatusCode != 405 {
		t.Fatalf("GET /revoke must be 405, got %d", r.StatusCode)
	}

	good := body("cam-r", "teacher_revoked", now)
	code, out := postRevoke(t, e, good, signRevoke(good, secret))
	if code != 200 || out["found"] != true {
		t.Fatalf("revoke: %d %v", code, out)
	}
	if m := owner.next("session_end"); m["reason"] != "teacher_revoked" {
		t.Fatalf("owner must be told immediately: %v", m)
	}
	if m := viewer.next("session_end"); m["reason"] != "teacher_revoked" {
		t.Fatalf("viewer must be told immediately: %v", m)
	}
	// A token that was minted just before the revocation can no longer open the session.
	if _, resp, err := e.dial(t, mintCam("cam-r", 10, 20, "caller", 10*time.Minute), origin); err == nil || resp.StatusCode != 410 {
		t.Fatalf("a fresh token for a revoked session must be refused with 410 (err=%v)", err)
	}
	// Revoking a session nobody joined yet also blocks it.
	pre := body("cam-never", "denied", now)
	if code, out := postRevoke(t, e, pre, signRevoke(pre, secret)); code != 200 || out["found"] != false {
		t.Fatalf("pre-revoke: %d %v", code, out)
	}
	if _, resp, err := e.dial(t, mintCam("cam-never", 10, 20, "caller", time.Minute), origin); err == nil || resp.StatusCode != 410 {
		t.Fatal("pre-revoked session must not open")
	}
}

func TestRateLimitAndTurnStatus(t *testing.T) {
	e := newCameraEnv(t, func(c *config.Config) {
		c.RateLimitPerMinute = 5
		c.TURNURLs = []string{"turn:t.example:3478?transport=udp", "turns:t.example:5349?transport=tcp"}
		c.TURNSharedSecret = "super-secret-shared-value"
	})
	get := func(path, tok, xff string) (int, string) {
		req, _ := http.NewRequest("GET", e.ts.URL+path, nil)
		req.Header.Set("X-Call-Token", tok)
		if xff != "" {
			req.Header.Set("X-Forwarded-For", xff)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		var b bytes.Buffer
		_, _ = b.ReadFrom(resp.Body)
		return resp.StatusCode, b.String()
	}
	tok := mintCam("cam-ts", 1, 2, "caller", time.Minute)
	if code, _ := get("/turn-status", "", "198.51.100.1"); code != 401 {
		t.Fatalf("/turn-status without a token must be 401, got %d", code)
	}
	code, body := get("/turn-status", tok, "198.51.100.2")
	if code != 200 || !strings.Contains(body, `"credential_mode":"shared_secret"`) || !strings.Contains(body, `"turn_configured":true`) ||
		!strings.Contains(body, `"tls"`) || !strings.Contains(body, `"udp"`) {
		t.Fatalf("turn-status: %d %s", code, body)
	}
	if strings.Contains(body, "super-secret-shared-value") {
		t.Fatal("/turn-status must never leak the shared secret")
	}
	// /ice returns short-lived credentials derived from the secret, never the secret itself.
	code, body = get("/ice", tok, "198.51.100.3")
	if code != 200 || strings.Contains(body, "super-secret-shared-value") || !strings.Contains(body, `"turn_configured":true`) || !strings.Contains(body, `"credential"`) {
		t.Fatalf("ice: %d %s", code, body)
	}
	// Budget of 5 per minute per client IP; another IP is unaffected.
	var last int
	for i := 0; i < 8; i++ {
		last, _ = get("/ice", tok, "203.0.113.50")
	}
	if last != 429 {
		t.Fatalf("expected 429 after the budget is used, got %d", last)
	}
	if code, _ := get("/ice", tok, "203.0.113.51"); code != 200 {
		t.Fatalf("a different client must not be limited, got %d", code)
	}
	// A forged left-hand X-Forwarded-For entry does not dodge the limit (the right-most entry counts).
	if code, _ := get("/ice", tok, "9.9.9.9, 203.0.113.50"); code != 429 {
		t.Fatalf("forged XFF must not reset the limit, got %d", code)
	}
}

func TestTurnRequiredRefusesStunOnly(t *testing.T) {
	e := newCameraEnv(t, func(c *config.Config) { c.TURNRequired = true })
	req, _ := http.NewRequest("GET", e.ts.URL+"/ice", nil)
	req.Header.Set("X-Call-Token", mintCam("cam-tr", 1, 2, "caller", time.Minute))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	if resp.StatusCode != 503 {
		t.Fatalf("TURN_REQUIRED without credentials must not silently return STUN only, got %d", resp.StatusCode)
	}
}
