package questionbank

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"math"
	"regexp"
	"strings"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

// This file is a faithful Go port of the text helpers of the previous mcq-engine (normalize.py). The hashes produced here
// (content_key, text_key, option_set_key) MUST stay identical to the stored ones: they back the duplicate-protection index.
// tests/questionbank_golden_test.go checks it against vectors produced by the original Python code.

var keys = [4]string{"A", "B", "C", "D"}

var (
	labelRe   = regexp.MustCompile(`^\s*[\(\[]?\s*([A-Da-d]|[কখগঘ]|[১২৩৪]|[1-4])\s*[\)\]\.:]\s+`)
	zwRe      = regexp.MustCompile("[\u200b\u2060\ufeff]")
	answerRe  = regexp.MustCompile(`^(?i:\s*(?:option|ans(?:wer)?|উত্তর)?\s*[:\-]?\s*[\(\[]?\s*([A-D]|[কখগঘ]|[১২৩৪]|[1-4])\s*[\)\]]?\s*\.?)$`)
	foldPunct = regexp.MustCompile("[\\s\\.,;:!\\?\"'`\u2018\u2019\u201c\u201d]+")
	bnToKey   = map[string]string{"ক": "A", "খ": "B", "গ": "C", "ঘ": "D", "১": "A", "২": "B", "৩": "C", "৪": "D", "1": "A", "2": "B", "3": "C", "4": "D"}
	folder    = cases.Fold()
)

// pyStr mimics Python's str() for the JSON value types that can arrive here.
func pyStr(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case float64:
		if t == math.Trunc(t) && math.Abs(t) < 1e15 {
			return fmt.Sprintf("%d", int64(t))
		}
		return fmt.Sprintf("%v", t)
	}
	return fmt.Sprintf("%v", v)
}

// clean: NFC, no stray zero-width marks, single spaces inside a line, blank lines collapsed. Never touches symbols.
func clean(v any) string {
	if v == nil {
		return ""
	}
	s := norm.NFC.String(pyStr(v))
	s = zwRe.ReplaceAllString(s, "")
	s = strings.ReplaceAll(strings.ReplaceAll(s, "\r\n", "\n"), "\r", "\n")
	var out []string
	blank := false
	for _, ln := range strings.Split(s, "\n") {
		ln = strings.Join(strings.Fields(ln), " ")
		if ln != "" {
			out = append(out, ln)
			blank = false
		} else if !blank && len(out) > 0 {
			out = append(out, "")
			blank = true
		}
	}
	return strings.TrimSpace(strings.Join(out, "\n"))
}

// stripOptionLabel removes a label the model copied from the paper ("(A) 12", "ক) 12"); label is "" when none was found.
func stripOptionLabel(text string) (string, string) {
	m := labelRe.FindStringSubmatchIndex(text)
	if m == nil {
		return text, ""
	}
	rest := strings.TrimSpace(text[m[1]:])
	if rest == "" {
		return text, ""
	}
	return rest, text[m[2]:m[3]]
}

// answerKey maps 'a', '(B)', 'ক', 'Option C', 2 ... to A..D; "" when it cannot be mapped safely.
func answerKey(v any) string {
	switch t := v.(type) {
	case nil, bool:
		return ""
	case float64:
		if t == math.Trunc(t) && t >= 0 && t < 4 {
			return keys[int(t)]
		}
		return ""
	}
	s := clean(v)
	if s == "" {
		return ""
	}
	m := answerRe.FindStringSubmatch(s)
	if m == nil {
		return ""
	}
	tok := m[1]
	if up := strings.ToUpper(tok); up == "A" || up == "B" || up == "C" || up == "D" {
		return up
	}
	return bnToKey[tok]
}

// fold is the comparison form for duplicate detection only (never stored as content).
func fold(v any) string {
	s := folder.String(norm.NFKC.String(clean(v)))
	return strings.TrimSpace(foldPunct.ReplaceAllString(s, " "))
}

func sha(parts []string) string {
	h := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return hex.EncodeToString(h[:])
}

func contentKey(question string, options []string) string {
	parts := []string{fold(question)}
	for _, o := range options {
		parts = append(parts, fold(o))
	}
	return sha(parts)
}

func textKey(question string) string { return sha([]string{fold(question)}) }

func optionSetKey(question string, options []string) string {
	fs := make([]string, len(options))
	for i, o := range options {
		fs[i] = fold(o)
	}
	sortStrings(fs)
	return sha(append([]string{fold(question)}, fs...))
}

func runeLen(s string) int { return utf8.RuneCountInString(s) }

func sortStrings(a []string) {
	// Python sorts by code point; Go's string comparison is bytewise UTF-8, which orders identically.
	for i := 1; i < len(a); i++ {
		for j := i; j > 0 && a[j] < a[j-1]; j-- {
			a[j], a[j-1] = a[j-1], a[j]
		}
	}
}
