package presence

// Cross-project test: tokens signed by the REAL Math Class backend (Python) are accepted by this Go engine over real HTTP.
// Needs CHAT_E2E_FIXTURE (written by `ENGINE_FIXTURE_OUT=... pytest tests/test_chat_status_engine.py -k test_18`) and CHAT_TEST_MONGO_URI.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"
)

func init() {
	if fx := os.Getenv("CHAT_E2E_FIXTURE"); fx != "" && os.Getenv("CHAT_TEST_MONGO_URI") != "" {
		raw, err := os.ReadFile(fx)
		if err != nil {
			return
		}
		var f map[string]interface{}
		_ = json.Unmarshal(raw, &f)
		os.Setenv("CHAT_STATUS_ENABLED", "true")
		os.Setenv("CHAT_STATUS_JWT_SECRET", f["secret"].(string))
		os.Setenv("CHAT_STATUS_MONGODB_URI", os.Getenv("CHAT_TEST_MONGO_URI"))
		os.Setenv("CHAT_STATUS_DATABASE_NAME", fmt.Sprintf("cse_e2e_go_%d", time.Now().UnixNano()))
		os.Setenv("CHAT_STATUS_CORS_ORIGINS", "https://mathclass.pythonanywhere.com")
		os.Setenv("CHAT_STATUS_RATE_LIMIT", "6000")
	}
}

func TestE2EPythonTokensOverHTTP(t *testing.T) {
	fx := os.Getenv("CHAT_E2E_FIXTURE")
	if fx == "" || os.Getenv("CHAT_TEST_MONGO_URI") == "" {
		t.Skip("CHAT_E2E_FIXTURE / CHAT_TEST_MONGO_URI not set")
	}
	raw, _ := os.ReadFile(fx)
	var f map[string]interface{}
	_ = json.Unmarshal(raw, &f)
	ana, bob := int64(f["ana"].(float64)), int64(f["bob"].(float64))
	srv := httptest.NewServer(http.HandlerFunc(Serve))
	defer srv.Close()

	do := func(method, path, tok string, body interface{}) (int, map[string]interface{}, http.Header) {
		var rd io.Reader
		if body != nil {
			b, _ := json.Marshal(body)
			rd = bytes.NewReader(b)
		}
		req, _ := http.NewRequest(method, srv.URL+path, rd)
		req.Header.Set("Origin", "https://mathclass.pythonanywhere.com")
		if tok != "" {
			req.Header.Set("Authorization", "Bearer "+tok)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		var out map[string]interface{}
		_ = json.NewDecoder(resp.Body).Decode(&out)
		return resp.StatusCode, out, resp.Header
	}
	view := func(tok string, target int64) map[string]interface{} {
		_, m, _ := do("GET", fmt.Sprintf("/api/presence/user/%d", target), tok, nil)
		d, _ := m["data"].(map[string]interface{})
		return d
	}
	s := func(k string) string { return f[k].(string) }

	// preflight from the Math Class origin, with the Authorization header the browser will send
	code, _, h := do("OPTIONS", "/api/presence/heartbeat", "", nil)
	if code != 204 || h.Get("Access-Control-Allow-Origin") != "https://mathclass.pythonanywhere.com" {
		t.Fatalf("preflight: %d %v", code, h)
	}
	// Ana (public) heartbeats on two devices with a Python-issued token
	for _, c := range []string{"phone-aaaa1111", "laptop-bbbb2222"} {
		if code, m, _ := do("POST", "/api/presence/heartbeat", s("ana_status_public"), map[string]string{"connection_id": c}); code != 200 {
			t.Fatalf("heartbeat %s: %d %v", c, code, m)
		}
	}
	// Bob has a chat with Ana (peers claim) -> sees her online; Cy has none -> sees nothing
	if v := view(s("bob_status"), ana); v["visible"] != true || v["online"] != true {
		t.Fatalf("bob should see ana online: %v", v)
	}
	if v := view(s("cy_status"), ana); v["visible"] != false || v["online"] != false {
		t.Fatalf("a student with no chat must not see presence: %v", v)
	}
	// one device closes: still online; both close: offline but last seen kept
	do("POST", "/api/presence/disconnect", s("ana_status_public"), map[string]string{"connection_id": "phone-aaaa1111"})
	if view(s("bob_status"), ana)["online"] != true {
		t.Fatal("still online on the laptop")
	}
	do("POST", "/api/presence/disconnect", s("ana_status_public"), map[string]string{"connection_id": "laptop-bbbb2222"})
	if v := view(s("bob_status"), ana); v["online"] != false || v["last_seen"] == nil {
		t.Fatalf("offline with last seen expected: %v", v)
	}
	// Ana switches "show last seen" OFF in Math Class settings: her next token says so -> engine hides everything
	do("POST", "/api/presence/heartbeat", s("ana_status_private"), map[string]string{"connection_id": "phone-aaaa1111"})
	if v := view(s("bob_status"), ana); v["visible"] != false || v["online"] != false || v["last_seen"] != nil {
		t.Fatalf("private presence leaked: %v", v)
	}
	// read-only (teacher viewing as Ana): reading works, writing is refused
	if code, m, _ := do("POST", "/api/presence/heartbeat", s("ana_status_readonly"), map[string]string{"connection_id": "ro-connection1"}); code != 403 || m["error"] != "readonly" {
		t.Fatalf("readonly write: %d %v", code, m)
	}
	// an event token is not a status token
	if code, _, _ := do("POST", "/api/presence/heartbeat", s("sent_event"), nil); code != 401 {
		t.Fatalf("event token must be refused, got %d", code)
	}
	_ = bob
}

func TestHealthEndpoint(t *testing.T) {
	if os.Getenv("CHAT_E2E_FIXTURE") == "" || os.Getenv("CHAT_TEST_MONGO_URI") == "" {
		t.Skip("CHAT_E2E_FIXTURE / CHAT_TEST_MONGO_URI not set")
	}
	srv := httptest.NewServer(http.HandlerFunc(Health))
	defer srv.Close()
	resp, err := http.Get(srv.URL + "/api/health")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	var out map[string]map[string]interface{}
	_ = json.Unmarshal(body, &out)
	if resp.StatusCode != 200 || out["data"]["mongo_ok"] != true || out["data"]["config_valid"] != true {
		t.Fatalf("health: %d %s", resp.StatusCode, body)
	}
	if bytes.Contains(body, []byte("mongodb://")) || bytes.Contains(body, []byte("secret")) {
		t.Fatalf("health leaked configuration: %s", body)
	}
}
