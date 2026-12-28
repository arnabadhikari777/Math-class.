package session

import (
	"encoding/json"
	"strings"
	"testing"
)

func sdpJSON(s string) json.RawMessage { b, _ := json.Marshal(map[string]string{"sdp": s}); return b }

// section builds one media section of a Chrome-like SDP.
func section(kind, dir string, extra ...string) string {
	pt := "111"
	if kind == "video" {
		pt = "96"
	}
	lines := []string{"m=" + kind + " 9 UDP/TLS/RTP/SAVPF " + pt, "c=IN IP4 0.0.0.0", "a=mid:" + kind}
	if dir != "" {
		lines = append(lines, "a="+dir)
	}
	lines = append(lines, extra...)
	return strings.Join(lines, "\r\n") + "\r\n"
}

const head = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=group:BUNDLE audio video\r\na=fingerprint:sha-256 AA:BB\r\n"

func TestOneWayAudioVideo(t *testing.T) {
	aud, vid := "audio", "video"
	msid := func(k string) string { return "a=msid:stream1 " + k + "track" }
	cases := []struct {
		name, role, kind, sdp string
		prior                 []string
		ok                    bool
	}{
		{"owner offer audio+video", "caller", "offer", head + section(aud, "sendonly", msid(aud)) + section(vid, "sendonly", msid(vid)), nil, true},
		{"owner offer video first", "caller", "offer", head + section(vid, "sendonly", msid(vid)) + section(aud, "sendonly", msid(aud)), nil, true},
		{"viewer answer", "callee", "answer", head + section(aud, "recvonly") + section(vid, "recvonly"), []string{aud, vid}, true},
		{"viewer answer same order as offer (video first)", "callee", "answer", head + section(vid, "recvonly") + section(aud, "recvonly"), []string{vid, aud}, true},
		{"ice restart re-offer", "caller", "offer", head + section(aud, "sendonly") + section(vid, "sendonly"), []string{aud, vid}, true},

		{"viewer must not offer", "callee", "offer", head + section(aud, "sendonly") + section(vid, "sendonly"), nil, false},
		{"owner must not answer", "caller", "answer", head + section(aud, "recvonly") + section(vid, "recvonly"), nil, false},
		{"answer sendrecv (reverse media)", "callee", "answer", head + section(aud, "sendrecv") + section(vid, "recvonly"), nil, false},
		{"answer sendonly (viewer sends)", "callee", "answer", head + section(aud, "recvonly") + section(vid, "sendonly"), nil, false},
		{"answer audio sendrecv only", "callee", "answer", head + section(aud, "sendrecv") + section(vid, "sendrecv"), nil, false},
		{"answer inactive", "callee", "answer", head + section(aud, "inactive") + section(vid, "recvonly"), nil, false},
		{"offer sendrecv audio", "caller", "offer", head + section(aud, "sendrecv") + section(vid, "sendonly"), nil, false},
		{"offer recvonly video", "caller", "offer", head + section(aud, "sendonly") + section(vid, "recvonly"), nil, false},
		{"offer without direction", "caller", "offer", head + section(aud, "") + section(vid, "sendonly"), nil, false},
		{"offer two directions in one section", "caller", "offer", head + section(aud, "sendonly", "a=recvonly") + section(vid, "sendonly"), nil, false},
		{"video only (old protocol)", "caller", "offer", head + section(vid, "sendonly"), nil, false},
		{"audio only", "caller", "offer", head + section(aud, "sendonly"), nil, false},
		{"two video sections", "caller", "offer", head + section(vid, "sendonly") + section(vid, "sendonly"), nil, false},
		{"three sections", "caller", "offer", head + section(aud, "sendonly") + section(vid, "sendonly") + section(vid, "sendonly"), nil, false},
		{"data channel", "caller", "offer", head + section(aud, "sendonly") + section(vid, "sendonly") + "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n", nil, false},
		{"data channel only", "caller", "offer", head + "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\na=sctp-port:5000\r\n", nil, false},
		{"rejected section port 0", "callee", "answer", head + section(aud, "recvonly") + strings.Replace(section(vid, "inactive"), "m=video 9", "m=video 0", 1), nil, false},
		{"session level sendrecv", "caller", "offer", strings.Replace(head, "a=group", "a=sendrecv\r\na=group", 1) + section(aud, "sendonly") + section(vid, "sendonly"), nil, false},
		{"two streams in one section", "caller", "offer", head + section(aud, "sendonly", msid(aud), "a=msid:s2 other") + section(vid, "sendonly"), nil, false},
		{"simulcast", "caller", "offer", head + section(aud, "sendonly") + section(vid, "sendonly", "a=rid:h send", "a=simulcast:send h"), nil, false},
		{"answer order differs from offer", "callee", "answer", head + section(vid, "recvonly") + section(aud, "recvonly"), []string{aud, vid}, false},
		{"re-offer changes media order", "caller", "offer", head + section(vid, "sendonly") + section(aud, "sendonly"), []string{aud, vid}, false},
		{"unknown media kind", "caller", "offer", head + section(aud, "sendonly") + "m=text 9 UDP/TLS/RTP/SAVPF 1\r\na=sendonly\r\n", nil, false},
		{"empty sdp", "caller", "offer", "", nil, false},
	}
	for _, c := range cases {
		kinds, why := checkOneWay(c.role, c.kind, sdpJSON(c.sdp), c.prior)
		if (why == "") != c.ok {
			t.Errorf("%s: ok=%v reason=%q", c.name, why == "", why)
		}
		if c.ok && len(kinds) != 2 {
			t.Errorf("%s: kinds=%v", c.name, kinds)
		}
	}
	if _, why := checkOneWay("caller", "offer", json.RawMessage(`{"not":"sdp"}`), nil); why == "" {
		t.Error("payload without sdp must be refused")
	}
	if _, why := checkOneWay("caller", "offer", json.RawMessage(`[1,2`), nil); why == "" {
		t.Error("malformed payload must be refused")
	}
}
