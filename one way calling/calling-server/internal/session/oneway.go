package session

import (
	"encoding/json"
	"strings"
)

// One-way audio + video policy for camera sessions (publisher = caller = camera owner, viewer = callee).
//
//   offer  (caller only): exactly one m=audio and one m=video, each "a=sendonly", one stream each.
//   answer (callee only): the same two sections in the same order, each "a=recvonly".
//
// Everything else is refused: data channels (m=application), extra or rejected (port 0) media sections, any
// sendrecv / inactive / mixed direction, session-level direction attributes, simulcast and multiple streams per
// section, an offer from the viewer, an answer from the owner, and an answer whose sections differ from the offer.
// The check is purely structural; it does not trust anything the client says about itself.

type sdpSection struct {
	kind  string // audio | video
	dirs  []string
	msids int
}

// checkOneWay returns the media kinds in SDP order and an empty reason when the message is allowed.
// offerKinds is the kind list of the last accepted offer (nil before the first offer).
func checkOneWay(role, msgType string, payload json.RawMessage, offerKinds []string) ([]string, string) {
	want := "sendonly"
	switch {
	case msgType == "offer" && role == "caller":
	case msgType == "answer" && role == "callee":
		want = "recvonly"
	default:
		return nil, "wrong_sender_for_" + msgType
	}
	var body struct {
		SDP string `json:"sdp"`
	}
	if json.Unmarshal(payload, &body) != nil || body.SDP == "" {
		return nil, "no_sdp"
	}
	var secs []*sdpSection
	var cur *sdpSection
	for _, line := range strings.FieldsFunc(body.SDP, func(r rune) bool { return r == '\r' || r == '\n' }) {
		switch {
		case strings.HasPrefix(line, "m="):
			f := strings.Fields(line[2:])
			if len(f) < 3 || (f[0] != "audio" && f[0] != "video") {
				return nil, "media_kind_not_allowed:" + firstWord(line)
			}
			if f[1] == "0" {
				return nil, "media_section_rejected"
			}
			cur = &sdpSection{kind: f[0]}
			secs = append(secs, cur)
			if len(secs) > 2 {
				return nil, "too_many_media_sections"
			}
		case line == "a=sendrecv" || line == "a=sendonly" || line == "a=recvonly" || line == "a=inactive":
			if cur == nil {
				return nil, "session_level_direction"
			}
			cur.dirs = append(cur.dirs, strings.TrimPrefix(line, "a="))
		case strings.HasPrefix(line, "a=msid:"):
			if cur != nil {
				cur.msids++
			}
		case strings.HasPrefix(line, "a=simulcast") || strings.HasPrefix(line, "a=rid:"):
			return nil, "simulcast_not_allowed"
		case strings.HasPrefix(line, "a=sctp") || strings.HasPrefix(line, "a=max-message-size"):
			return nil, "data_channel_not_allowed"
		}
	}
	if len(secs) != 2 || secs[0].kind == secs[1].kind {
		return nil, "need_exactly_one_audio_and_one_video"
	}
	kinds := []string{secs[0].kind, secs[1].kind}
	for _, s := range secs {
		if len(s.dirs) != 1 || s.dirs[0] != want {
			return nil, "direction_must_be_" + want + "_for_" + s.kind
		}
		if s.msids > 1 {
			return nil, "more_than_one_stream_for_" + s.kind
		}
	}
	if offerKinds != nil && msgType == "answer" && (offerKinds[0] != kinds[0] || offerKinds[1] != kinds[1]) {
		return nil, "answer_does_not_match_offer"
	}
	if offerKinds != nil && msgType == "offer" && (offerKinds[0] != kinds[0] || offerKinds[1] != kinds[1]) {
		return nil, "reoffer_changes_media"
	}
	return kinds, ""
}

func firstWord(line string) string {
	f := strings.Fields(line)
	if len(f) == 0 {
		return ""
	}
	return strings.TrimPrefix(f[0], "m=")
}
