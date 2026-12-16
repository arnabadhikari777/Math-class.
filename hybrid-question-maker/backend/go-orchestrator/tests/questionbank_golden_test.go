package tests

import (
	"encoding/json"
	"os"
	"reflect"
	"testing"

	"hybridquestionmaker/orchestrator/internal/questionbank"
)

// The expected values were produced by the ORIGINAL Python validate_one() (see testdata/README). The Go port must give the
// same result - above all the same content_key / text_key / option_set_key hashes, which back the duplicate-protection index.
func TestQuestionBankValidatorMatchesOriginalPython(t *testing.T) {
	raw, err := os.ReadFile("testdata/questionbank_golden.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors []struct {
		Input    any            `json:"input"`
		Expected map[string]any `json:"expected"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatal(err)
	}
	for i, v := range vectors {
		got := questionbank.ValidateOne(v.Input, 0)
		b, _ := json.Marshal(got)
		var gotNorm map[string]any
		_ = json.Unmarshal(b, &gotNorm) // same JSON shapes as the expected side
		for k, want := range v.Expected {
			if !reflect.DeepEqual(gotNorm[k], want) {
				t.Errorf("vector %d key %q:\n  go     = %v\n  python = %v\n  input  = %v", i, k, gotNorm[k], want, v.Input)
			}
		}
		for k := range gotNorm {
			if _, ok := v.Expected[k]; !ok {
				t.Errorf("vector %d: Go produced extra key %q", i, k)
			}
		}
	}
	t.Logf("%d golden vectors compared", len(vectors))
}
