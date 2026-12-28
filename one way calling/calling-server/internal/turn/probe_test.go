package turn

import (
	"context"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/goppo/calling-server/internal/auth"
)

func TestParseTURNURL(t *testing.T) {
	for _, c := range []struct {
		in, host, port, tr string
		bad                bool
	}{
		{"turn:t.example:3478?transport=udp", "t.example", "3478", "udp", false},
		{"turn:t.example", "t.example", "3478", "udp", false},
		{"turn:t.example:443?transport=tcp", "t.example", "443", "tcp", false},
		{"turns:t.example:5349?transport=tcp", "t.example", "5349", "tls", false},
		{"turns:t.example", "t.example", "5349", "tls", false},
		{"turn:[2001:db8::1]:3478", "2001:db8::1", "3478", "udp", false},
		{"https://t.example", "", "", "", true},
		{"turn:t.example?transport=sctp", "", "", "", true},
	} {
		h, p, tr, err := ParseTURNURL(c.in)
		if (err != nil) != c.bad || h != c.host || p != c.port || tr != c.tr {
			t.Errorf("%q -> %q %q %q err=%v", c.in, h, p, tr, err)
		}
	}
}

func TestDescribeNeverContainsSecrets(t *testing.T) {
	m := NewManager([]string{"stun:s:3478"}, []string{"turn:t:3478?transport=udp", "turn:t:3478?transport=tcp", "turns:t:5349?transport=tcp"},
		"SHARED-SECRET-VALUE", "static-user", "static-pass-value", time.Hour, "turnix-token-value", "")
	d := m.Describe()
	raw := fmt.Sprintf("%+v", d)
	for _, s := range []string{"SHARED-SECRET-VALUE", "static-pass-value", "turnix-token-value"} {
		if strings.Contains(raw, s) {
			t.Fatalf("summary leaks %s", s)
		}
	}
	if !d.Configured || d.CredentialMode != "shared_secret" || len(d.Transports) != 3 || d.TURNURLCount != 3 {
		t.Fatalf("%+v", d)
	}
	none := NewManager([]string{"stun:s"}, nil, "", "", "", time.Hour, "", "").Describe()
	if none.Configured || none.CredentialMode != "none" || len(none.Warnings) == 0 {
		t.Fatalf("an unconfigured TURN must be reported as such: %+v", none)
	}
}

// ---- real coturn (skipped when turnserver is not installed) --------------------------------------------------------

func freePort(t *testing.T) int {
	t.Helper()
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port
}

type coturn struct {
	plain, tls int
	secret     string
}

func startCoturn(t *testing.T, secret string) *coturn {
	t.Helper()
	bin, err := exec.LookPath("turnserver")
	if err != nil {
		t.Skip("turnserver (coturn) is not installed; skipping the real-TURN probe test")
	}
	dir := t.TempDir()
	cert, key := filepath.Join(dir, "c.pem"), filepath.Join(dir, "k.pem")
	if out, err := exec.Command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2",
		"-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1").CombinedOutput(); err != nil {
		t.Skipf("openssl unavailable: %v %s", err, out)
	}
	c := &coturn{plain: freePort(t), tls: freePort(t), secret: secret}
	conf := fmt.Sprintf("listening-ip=127.0.0.1\nrelay-ip=127.0.0.1\nlistening-port=%d\ntls-listening-port=%d\nmin-port=49200\nmax-port=49400\n"+
		"use-auth-secret\nstatic-auth-secret=%s\nrealm=camera.test\ncert=%s\npkey=%s\nno-cli\nno-dtls\nno-multicast-peers\nallow-loopback-peers\nfingerprint\nlog-file=stdout\nsimple-log\nno-software-attribute\n",
		c.plain, c.tls, secret, cert, key)
	cf := filepath.Join(dir, "turn.conf")
	if err := os.WriteFile(cf, []byte(conf), 0o600); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(bin, "-c", cf)
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = cmd.Process.Kill(); _, _ = cmd.Process.Wait() })
	for i := 0; i < 50; i++ {
		if conn, err := net.Dial("tcp", fmt.Sprintf("127.0.0.1:%d", c.plain)); err == nil {
			conn.Close()
			return c
		}
		time.Sleep(100 * time.Millisecond)
	}
	t.Fatal("coturn did not start")
	return nil
}

func TestProbeAgainstRealCoturn(t *testing.T) {
	c := startCoturn(t, "unit-test-shared-secret")
	user, pass := auth.TURNCredential(c.secret, 42, time.Hour, time.Now())
	ctx := context.Background()
	opt := ProbeOptions{Timeout: 5 * time.Second}

	for _, tc := range []struct{ name, url string }{
		{"udp", fmt.Sprintf("turn:127.0.0.1:%d?transport=udp", c.plain)},
		{"tcp", fmt.Sprintf("turn:127.0.0.1:%d?transport=tcp", c.plain)},
	} {
		r := ProbeURL(ctx, tc.url, user, pass, opt)
		if !r.OK || r.Relay == "" || r.Transport != tc.name {
			t.Errorf("%s: %+v", tc.name, r)
		}
	}
	// TLS: a self-signed certificate is rejected by default (verification is on) and accepted only when a test opts out.
	tlsURL := fmt.Sprintf("turns:localhost:%d?transport=tcp", c.tls)
	if r := ProbeURL(ctx, tlsURL, user, pass, opt); r.OK || !strings.Contains(r.Error, "TLS") {
		t.Errorf("self-signed TLS must fail verification by default: %+v", r)
	}
	opt.InsecureTLS = true
	if r := ProbeURL(ctx, tlsURL, user, pass, opt); !r.OK || r.Transport != "tls" {
		t.Errorf("tls: %+v", r)
	}
	opt.InsecureTLS = false

	// Credential validation: wrong secret, wrong password and an expired username are all rejected.
	badUser, badPass := auth.TURNCredential("some-other-secret", 42, time.Hour, time.Now())
	if r := ProbeURL(ctx, fmt.Sprintf("turn:127.0.0.1:%d", c.plain), badUser, badPass, opt); r.OK || !strings.Contains(r.Error, "401") {
		t.Errorf("credentials derived from another secret must be rejected: %+v", r)
	}
	if r := ProbeURL(ctx, fmt.Sprintf("turn:127.0.0.1:%d", c.plain), user, "wrong-password", opt); r.OK {
		t.Errorf("wrong password must be rejected: %+v", r)
	}
	expUser, expPass := auth.TURNCredential(c.secret, 42, -time.Hour, time.Now())
	if r := ProbeURL(ctx, fmt.Sprintf("turn:127.0.0.1:%d", c.plain), expUser, expPass, opt); r.OK {
		t.Errorf("an expired credential must be rejected: %+v", r)
	}
	// Unreachable server: a clear failure, not a hang.
	dead := freePort(t)
	opt.Timeout = 1500 * time.Millisecond
	start := time.Now()
	if r := ProbeURL(ctx, fmt.Sprintf("turn:127.0.0.1:%d?transport=tcp", dead), user, pass, opt); r.OK || time.Since(start) > 4*time.Second {
		t.Errorf("unreachable TURN must fail quickly: %+v", r)
	}
}

func TestManagerProbeUsesConfiguredCredentials(t *testing.T) {
	c := startCoturn(t, "manager-test-secret")
	urls := []string{fmt.Sprintf("turn:127.0.0.1:%d?transport=udp", c.plain), fmt.Sprintf("turn:127.0.0.1:%d?transport=tcp", c.plain)}
	good := NewManager([]string{"stun:s"}, urls, c.secret, "", "", time.Hour, "", "")
	res, err := good.Probe(context.Background(), ProbeOptions{Timeout: 5 * time.Second})
	if err != nil || len(res) != 2 || !res[0].OK || !res[1].OK {
		t.Fatalf("probe with the right secret: %v %+v", err, res)
	}
	if d := good.Describe(); len(d.LastProbe) != 2 || d.LastProbeAt == 0 {
		t.Fatalf("last probe must be remembered: %+v", d)
	}
	bad := NewManager([]string{"stun:s"}, urls, "not-the-turn-secret", "", "", time.Hour, "", "")
	res, err = bad.Probe(context.Background(), ProbeOptions{Timeout: 5 * time.Second})
	if err != nil || len(res) != 2 || res[0].OK || res[1].OK {
		t.Fatalf("probe with the wrong secret must fail loudly, not fall back: %v %+v", err, res)
	}
	static := NewManager(nil, urls[:1], "", "static-user", "static-pass", time.Hour, "", "")
	if res, _ := static.Probe(context.Background(), ProbeOptions{Timeout: 5 * time.Second}); len(res) != 1 || res[0].OK {
		t.Fatalf("static credentials unknown to coturn must be rejected: %+v", res)
	}
}
