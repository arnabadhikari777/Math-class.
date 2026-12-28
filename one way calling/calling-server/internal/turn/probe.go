package turn

// Real TURN reachability probe: performs a genuine RFC 5766 Allocate (with long-term credentials) against every
// configured TURN URL over its own transport (UDP, TCP or TLS) and immediately releases the allocation again.
// It needs no media and no browser, so an operator can prove on the Render host that the copied TURN credentials
// are accepted by the provider. It is the only way this service can report "TURN really works", and it never
// returns secrets.

import (
	"context"
	"crypto/hmac"
	"crypto/md5" // #nosec G501 -- mandated by the STUN long-term credential mechanism (RFC 5389 §15.4)
	"crypto/rand"
	"crypto/sha1" // #nosec G505 -- mandated by STUN MESSAGE-INTEGRITY
	"crypto/tls"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/url"
	"strings"
	"time"
)

type ProbeResult struct {
	URL       string `json:"url"`
	Transport string `json:"transport"` // udp | tcp | tls
	OK        bool   `json:"ok"`
	Error     string `json:"error,omitempty"`
	LatencyMs int64  `json:"latency_ms"`
	Relay     string `json:"relay,omitempty"`
}

type ProbeOptions struct {
	Timeout     time.Duration // per URL, default 6s
	InsecureTLS bool          // tests only; the server never sets it
}

const (
	stunCookie        = 0x2112A442
	attrUsername      = 0x0006
	attrIntegrity     = 0x0008
	attrErrorCode     = 0x0009
	attrLifetime      = 0x000D
	attrRealm         = 0x0014
	attrNonce         = 0x0015
	attrXorRelayed    = 0x0016
	attrReqTransport  = 0x0019
	typeAllocate      = 0x0003
	typeAllocateOK    = 0x0103
	typeAllocateErr   = 0x0113
	typeRefresh       = 0x0004
	headerLen         = 20
	maxStunMessageLen = 2048
)

// ParseTURNURL splits turn:/turns: URLs into host, port and transport (udp, tcp, tls).
func ParseTURNURL(raw string) (host, port, transport string, err error) {
	var secure bool
	switch {
	case strings.HasPrefix(raw, "turns:"):
		secure = true
	case strings.HasPrefix(raw, "turn:"):
	default:
		return "", "", "", fmt.Errorf("%q is not a turn: or turns: URL", raw)
	}
	rest := raw[strings.Index(raw, ":")+1:]
	u, perr := url.Parse("//" + rest)
	if perr != nil || u.Hostname() == "" {
		return "", "", "", fmt.Errorf("cannot parse %q", raw)
	}
	port = u.Port()
	if port == "" {
		port = "3478"
		if secure {
			port = "5349"
		}
	}
	transport = "udp"
	if secure {
		transport = "tls"
	}
	switch strings.ToLower(u.Query().Get("transport")) {
	case "tcp":
		if !secure {
			transport = "tcp"
		}
	case "udp", "":
	default:
		return "", "", "", fmt.Errorf("unsupported transport in %q", raw)
	}
	return u.Hostname(), port, transport, nil
}

type attr struct {
	t uint16
	v []byte
}

func newTxID() [12]byte {
	var id [12]byte
	_, _ = rand.Read(id[:])
	return id
}

func pad4(n int) int { return (n + 3) &^ 3 }

func buildMessage(msgType uint16, tx [12]byte, attrs []attr, key []byte) []byte {
	body := make([]byte, 0, 128)
	for _, a := range attrs {
		h := make([]byte, 4)
		binary.BigEndian.PutUint16(h[0:], a.t)
		binary.BigEndian.PutUint16(h[2:], uint16(len(a.v)))
		body = append(body, h...)
		body = append(body, a.v...)
		body = append(body, make([]byte, pad4(len(a.v))-len(a.v))...)
	}
	extra := 0
	if key != nil {
		extra = 24
	}
	msg := make([]byte, headerLen, headerLen+len(body)+extra)
	binary.BigEndian.PutUint16(msg[0:], msgType)
	binary.BigEndian.PutUint16(msg[2:], uint16(len(body)+extra))
	binary.BigEndian.PutUint32(msg[4:], stunCookie)
	copy(msg[8:], tx[:])
	msg = append(msg, body...)
	if key != nil {
		mac := hmac.New(sha1.New, key) // #nosec G401
		mac.Write(msg)
		sum := mac.Sum(nil)
		h := make([]byte, 4)
		binary.BigEndian.PutUint16(h[0:], attrIntegrity)
		binary.BigEndian.PutUint16(h[2:], 20)
		msg = append(msg, h...)
		msg = append(msg, sum...)
	}
	return msg
}

func parseAttrs(msg []byte) (map[uint16][]byte, error) {
	if len(msg) < headerLen {
		return nil, errors.New("short STUN message")
	}
	n := int(binary.BigEndian.Uint16(msg[2:]))
	if headerLen+n > len(msg) || binary.BigEndian.Uint32(msg[4:]) != stunCookie {
		return nil, errors.New("malformed STUN message")
	}
	out := map[uint16][]byte{}
	b := msg[headerLen : headerLen+n]
	for len(b) >= 4 {
		t, l := binary.BigEndian.Uint16(b), int(binary.BigEndian.Uint16(b[2:]))
		if 4+l > len(b) {
			return nil, errors.New("malformed STUN attribute")
		}
		out[t] = b[4 : 4+l]
		next := 4 + pad4(l)
		if next > len(b) {
			next = len(b)
		}
		b = b[next:]
	}
	return out, nil
}

type stunConn struct {
	c       net.Conn
	stream  bool
	timeout time.Duration
}

func (s *stunConn) roundTrip(req []byte, tx [12]byte) ([]byte, error) {
	attempts := 1
	if !s.stream {
		attempts = 3 // UDP may drop packets
	}
	var lastErr error
	for i := 0; i < attempts; i++ {
		_ = s.c.SetDeadline(time.Now().Add(s.timeout / time.Duration(attempts)))
		if _, err := s.c.Write(req); err != nil {
			return nil, err
		}
		for {
			resp, err := s.read()
			if err != nil {
				lastErr = err
				break
			}
			if len(resp) >= headerLen && string(resp[8:20]) == string(tx[:]) {
				return resp, nil
			}
		}
	}
	return nil, fmt.Errorf("no answer from TURN server: %w", lastErr)
}

func (s *stunConn) read() ([]byte, error) {
	if !s.stream {
		buf := make([]byte, maxStunMessageLen)
		n, err := s.c.Read(buf)
		return buf[:n], err
	}
	h := make([]byte, headerLen)
	if _, err := io.ReadFull(s.c, h); err != nil {
		return nil, err
	}
	n := int(binary.BigEndian.Uint16(h[2:]))
	if n > maxStunMessageLen {
		return nil, errors.New("oversized STUN message")
	}
	b := make([]byte, n)
	if _, err := io.ReadFull(s.c, b); err != nil {
		return nil, err
	}
	return append(h, b...), nil
}

func errorCode(v []byte) int {
	if len(v) < 4 {
		return 0
	}
	return int(v[2]&7)*100 + int(v[3])
}

func xorAddr(v []byte, tx [12]byte) string {
	if len(v) < 8 {
		return ""
	}
	port := binary.BigEndian.Uint16(v[2:]) ^ uint16(stunCookie>>16)
	ck := make([]byte, 4)
	binary.BigEndian.PutUint32(ck, stunCookie)
	if v[1] == 1 {
		ip := net.IPv4(v[4]^ck[0], v[5]^ck[1], v[6]^ck[2], v[7]^ck[3])
		return net.JoinHostPort(ip.String(), fmt.Sprint(port))
	}
	if v[1] == 2 && len(v) >= 20 {
		mask := append(ck, tx[:]...)
		ip := make(net.IP, 16)
		for i := range ip {
			ip[i] = v[4+i] ^ mask[i]
		}
		return net.JoinHostPort(ip.String(), fmt.Sprint(port))
	}
	return ""
}

func dial(ctx context.Context, host, port, transport string, opt ProbeOptions) (*stunConn, error) {
	d := net.Dialer{Timeout: opt.Timeout}
	addr := net.JoinHostPort(host, port)
	switch transport {
	case "udp":
		c, err := d.DialContext(ctx, "udp", addr)
		if err != nil {
			return nil, err
		}
		return &stunConn{c: c, timeout: opt.Timeout}, nil
	case "tcp":
		c, err := d.DialContext(ctx, "tcp", addr)
		if err != nil {
			return nil, err
		}
		return &stunConn{c: c, stream: true, timeout: opt.Timeout}, nil
	default:
		raw, err := d.DialContext(ctx, "tcp", addr)
		if err != nil {
			return nil, err
		}
		tc := tls.Client(raw, &tls.Config{ServerName: host, MinVersion: tls.VersionTLS12, InsecureSkipVerify: opt.InsecureTLS}) // #nosec G402 -- only set by tests
		_ = tc.SetDeadline(time.Now().Add(opt.Timeout))
		if err := tc.Handshake(); err != nil {
			_ = raw.Close()
			return nil, fmt.Errorf("TLS handshake failed: %w", err)
		}
		return &stunConn{c: tc, stream: true, timeout: opt.Timeout}, nil
	}
}

// ProbeURL runs one authenticated Allocate (and a zero-lifetime Refresh to release it) against a TURN URL.
func ProbeURL(ctx context.Context, rawURL, username, password string, opt ProbeOptions) ProbeResult {
	if opt.Timeout <= 0 {
		opt.Timeout = 6 * time.Second
	}
	res := ProbeResult{URL: rawURL}
	start := time.Now()
	fail := func(format string, a ...any) ProbeResult {
		res.Error = fmt.Sprintf(format, a...)
		res.LatencyMs = time.Since(start).Milliseconds()
		return res
	}
	host, port, transport, err := ParseTURNURL(rawURL)
	if err != nil {
		return fail("%v", err)
	}
	res.Transport = transport
	sc, err := dial(ctx, host, port, transport, opt)
	if err != nil {
		return fail("cannot connect: %v", err)
	}
	defer sc.c.Close()

	reqTransport := attr{attrReqTransport, []byte{17, 0, 0, 0}}
	tx := newTxID()
	first, err := sc.roundTrip(buildMessage(typeAllocate, tx, []attr{reqTransport}, nil), tx)
	if err != nil {
		return fail("%v", err)
	}
	attrs, err := parseAttrs(first)
	if err != nil {
		return fail("%v", err)
	}
	switch binary.BigEndian.Uint16(first) {
	case typeAllocateOK:
		// A server that allocates without credentials is open; report success but flag it.
		res.OK, res.Relay, res.Error = true, xorAddr(attrs[attrXorRelayed], tx), "warning: server accepted an allocation without authentication"
		res.LatencyMs = time.Since(start).Milliseconds()
		return res
	case typeAllocateErr:
		if errorCode(attrs[attrErrorCode]) != 401 {
			return fail("unexpected TURN error %d on first Allocate", errorCode(attrs[attrErrorCode]))
		}
	default:
		return fail("unexpected STUN response type 0x%04x", binary.BigEndian.Uint16(first))
	}
	realm, nonce := attrs[attrRealm], attrs[attrNonce]
	if len(realm) == 0 || len(nonce) == 0 {
		return fail("TURN server did not send realm/nonce")
	}
	sum := md5.Sum([]byte(username + ":" + string(realm) + ":" + password)) // #nosec G401
	key := sum[:]
	auth := []attr{{attrUsername, []byte(username)}, {attrRealm, realm}, {attrNonce, nonce}}

	tx = newTxID()
	resp, err := sc.roundTrip(buildMessage(typeAllocate, tx, append([]attr{reqTransport}, auth...), key), tx)
	if err != nil {
		return fail("%v", err)
	}
	attrs, err = parseAttrs(resp)
	if err != nil {
		return fail("%v", err)
	}
	switch binary.BigEndian.Uint16(resp) {
	case typeAllocateOK:
		res.OK, res.Relay = true, xorAddr(attrs[attrXorRelayed], tx)
	case typeAllocateErr:
		switch code := errorCode(attrs[attrErrorCode]); code {
		case 401:
			return fail("TURN credentials rejected (401): username/secret do not match the TURN server")
		case 438:
			return fail("stale nonce (438); retry")
		case 486:
			return fail("TURN allocation quota reached (486)")
		default:
			return fail("TURN error %d", code)
		}
	default:
		return fail("unexpected STUN response type 0x%04x", binary.BigEndian.Uint16(resp))
	}
	res.LatencyMs = time.Since(start).Milliseconds()

	// Release the allocation (best effort): Refresh with LIFETIME=0.
	tx = newTxID()
	rel := []attr{{attrLifetime, []byte{0, 0, 0, 0}}}
	_, _ = sc.roundTrip(buildMessage(typeRefresh, tx, append(rel, auth...), key), tx)
	return res
}

// ---- Manager integration ------------------------------------------------------------------------------------------

// Summary is what /turn-status reports: whether credentials are loaded, never the credentials themselves.
type Summary struct {
	ActiveProvider string        `json:"active_provider"`
	Configured     bool          `json:"turn_configured"`
	CredentialMode string        `json:"credential_mode"` // shared_secret | static | turnix_api | none
	TURNURLCount   int           `json:"turn_url_count"`
	STUNURLCount   int           `json:"stun_url_count"`
	Transports     []string      `json:"transports"`
	Warnings       []string      `json:"warnings,omitempty"`
	LastProbe      []ProbeResult `json:"last_probe,omitempty"`
	LastProbeAt    int64         `json:"last_probe_at,omitempty"`
}

func (m *Manager) Describe() Summary {
	m.mu.RLock()
	defer m.mu.RUnlock()
	s := Summary{ActiveProvider: m.settings.ActiveProvider, STUNURLCount: len(m.STUNURLs), TURNURLCount: len(m.TURNURLs),
		CredentialMode: "none", Transports: []string{}, LastProbe: m.lastProbe, LastProbeAt: m.lastProbeAt}
	seen := map[string]bool{}
	for _, u := range m.TURNURLs {
		if _, _, tr, err := ParseTURNURL(u); err == nil && !seen[tr] {
			seen[tr] = true
			s.Transports = append(s.Transports, tr)
		}
	}
	switch s.ActiveProvider {
	case ProviderTurnix:
		s.Configured = m.TurnixToken != ""
		if s.Configured {
			s.CredentialMode = "turnix_api"
		} else {
			s.Warnings = append(s.Warnings, "Turnix is the active provider but TURNIX_API_TOKEN is not set")
		}
	default:
		s.Configured = m.meteredOK()
		switch {
		case !s.Configured:
			s.Warnings = append(s.Warnings, "no TURN server configured: only STUN is offered, so some mobile/strict networks cannot connect")
		case m.TURNSharedSecret != "":
			s.CredentialMode = "shared_secret"
			if m.TURNStaticUser != "" || m.TURNStaticPass != "" {
				s.Warnings = append(s.Warnings, "TURN_SHARED_SECRET and TURN_STATIC_USERNAME/PASSWORD are both set; the shared secret is used")
			}
		default:
			s.CredentialMode = "static"
		}
		if s.Configured && !seen["tls"] {
			s.Warnings = append(s.Warnings, "no turns: (TLS) URL configured; networks that only allow port 443 may fail")
		}
		if s.Configured && !seen["udp"] && !seen["tcp"] && !seen["tls"] {
			s.Warnings = append(s.Warnings, "no valid TURN URL found")
		}
	}
	return s
}

// Probe fetches credentials for the active provider exactly like /ice does and runs an Allocate against every TURN URL.
func (m *Manager) Probe(ctx context.Context, opt ProbeOptions) ([]ProbeResult, error) {
	servers, _, configured, err := m.ICEServers(ctx, 1)
	if err != nil {
		return nil, err
	}
	if !configured {
		return nil, errors.New("no TURN provider configured; nothing to probe")
	}
	var out []ProbeResult
	for _, srv := range servers {
		user, _ := srv["username"].(string)
		pass, _ := srv["credential"].(string)
		if user == "" {
			continue // a STUN-only entry
		}
		for _, u := range urlList(srv["urls"]) {
			if strings.HasPrefix(u, "turn:") || strings.HasPrefix(u, "turns:") {
				out = append(out, ProbeURL(ctx, u, user, pass, opt))
			}
		}
	}
	m.mu.Lock()
	m.lastProbe, m.lastProbeAt = out, time.Now().Unix()
	m.mu.Unlock()
	return out, nil
}

func urlList(v any) []string {
	switch t := v.(type) {
	case string:
		return []string{t}
	case []string:
		return t
	case []any:
		var o []string
		for _, x := range t {
			if s, ok := x.(string); ok {
				o = append(o, s)
			}
		}
		return o
	}
	return nil
}
