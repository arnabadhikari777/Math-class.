// Package verification turns the answers of the two independent verification engines (Rust and C++) into ONE final status.
// Go is the only component that sees both answers; the engines never talk to each other.
//
// What VERIFIED means (and does not mean): both engines, using their own independent implementations, established that the
// proposed option is the only option that satisfies the machine-checkable relation (an arithmetic value or an equation)
// that accompanies the question - or that the arithmetic written in the question itself evaluates to it. It does NOT mean the
// engines understood the wording of a word problem, nor that a science, history or language answer is true: for those the
// engines answer "not_checkable" and the honest status is UNVERIFIED.
package verification

import (
	"fmt"
	"strings"

	"hybridquestionmaker/orchestrator/internal/genbank"
)

// Engine verdicts as sent by the engines.
const (
	Confirmed    = "confirmed"
	Contradicted = "contradicted"
	NotCheckable = "not_checkable"
	ErrorVerdict = "error" // set by Go when an engine could not answer
)

// Params builds the request parameters. The SAME map is sent to both engines, unchanged.
func Params(questionText string, options map[string]string, proposed string, check map[string]any) map[string]any {
	p := map[string]any{
		"contract":        "answer-verify/1",
		"question_text":   questionText,
		"options":         map[string]any{"A": options["A"], "B": options["B"], "C": options["C"], "D": options["D"]},
		"proposed_answer": proposed,
	}
	if check != nil {
		p["check"] = check
	}
	return p
}

// FromData decodes an engine's answer data into an EngineVerdict, defensively: anything unexpected becomes an error verdict.
func FromData(engine string, data map[string]any, proposed string) genbank.EngineVerdict {
	v := genbank.EngineVerdict{Engine: engine, Available: true}
	verdict, _ := data["verdict"].(string)
	switch verdict {
	case Confirmed, Contradicted, NotCheckable:
		v.Verdict = verdict
	default:
		return genbank.EngineVerdict{Engine: engine, Available: false, Verdict: ErrorVerdict, Error: "the engine sent an unknown verdict"}
	}
	v.Method, _ = data["method"].(string)
	v.Computed, _ = data["computed"].(string)
	for _, x := range anyList(data["matching_options"]) {
		if s, ok := x.(string); ok {
			v.Matching = append(v.Matching, s)
		}
	}
	for _, x := range anyList(data["evidence"]) {
		if s, ok := x.(string); ok {
			v.Evidence = append(v.Evidence, s)
		}
	}
	// defensive: "confirmed" must mean exactly the proposed option satisfied the relation
	if v.Verdict == Confirmed && !(len(v.Matching) == 1 && v.Matching[0] == proposed) {
		v.Verdict = Contradicted
		v.Evidence = append(v.Evidence, "Go: the engine said confirmed but its matching options are not exactly the proposed answer")
	}
	return v
}

func anyList(v any) []any { l, _ := v.([]any); return l }

// Failed builds the verdict of an engine that could not answer.
func Failed(engine, code, message string) genbank.EngineVerdict {
	msg := strings.TrimSpace(code + ": " + message)
	if len(msg) > 300 {
		msg = msg[:300]
	}
	return genbank.EngineVerdict{Engine: engine, Available: false, Verdict: ErrorVerdict, Error: msg}
}

// Decision is the final outcome.
type Decision struct {
	Status string
	Reason string
	// Final is the established answer ("" unless Status is VERIFIED). A final answer is NEVER derived from the AI alone.
	Final string
}

// Decide applies the rules:
//
//	both confirmed                                  -> VERIFIED
//	either contradicted                             -> NEEDS_REVIEW
//	one confirmed, the other not_checkable / failed -> NEEDS_REVIEW (they do not agree, or only one engine could check)
//	both not_checkable                              -> UNVERIFIED
//	an engine failed and the other cannot decide    -> VERIFICATION_ERROR
//	both failed                                     -> VERIFICATION_ERROR
func Decide(rust, cpp genbank.EngineVerdict, proposed string) Decision {
	rv, cv := rust.Verdict, cpp.Verdict
	switch {
	case rv == Confirmed && cv == Confirmed:
		return Decision{Status: genbank.Verified, Final: proposed, Reason: "Both verification engines independently confirmed that the proposed option is the only one that satisfies the check."}
	case rv == Contradicted && cv == Contradicted:
		return Decision{Status: genbank.NeedsReview, Reason: "Both verification engines found a problem with the proposed answer. Review the question."}
	case rv == Contradicted || cv == Contradicted:
		who := "Rust"
		if cv == Contradicted {
			who = "C++"
		}
		return Decision{Status: genbank.NeedsReview, Reason: fmt.Sprintf("The %s engine found a problem with the proposed answer and the engines do not agree. Review the question.", who)}
	case (rv == Confirmed && cv == NotCheckable) || (rv == NotCheckable && cv == Confirmed):
		return Decision{Status: genbank.NeedsReview, Reason: "Only one engine could check this answer; the engines disagree about whether it can be verified."}
	case (rv == Confirmed && cv == ErrorVerdict) || (rv == ErrorVerdict && cv == Confirmed):
		return Decision{Status: genbank.NeedsReview, Reason: "One verification engine confirmed the answer but the other was unavailable, so it is not counted as verified."}
	case rv == NotCheckable && cv == NotCheckable:
		return Decision{Status: genbank.Unverified, Reason: "The verification engines cannot independently establish this answer with deterministic methods (for example it is not a pure calculation). Teacher review is needed."}
	case rv == ErrorVerdict && cv == ErrorVerdict:
		return Decision{Status: genbank.VerificationError, Reason: "Neither verification engine could be reached."}
	default:
		return Decision{Status: genbank.VerificationError, Reason: "A verification engine was unavailable and the other could not decide, so the answer is not verified."}
	}
}
