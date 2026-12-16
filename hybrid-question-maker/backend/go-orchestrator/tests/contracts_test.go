package tests

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"hybridquestionmaker/orchestrator/internal/contracts"
)

func readShared(t *testing.T, rel string) []byte {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(repoRoot(), "shared", "contracts", rel))
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestAllSchemasLoad(t *testing.T) {
	names := testRegistry(t).Names()
	for _, want := range []string{"engine-request.schema.json", "engine-response.schema.json", "engine-manifest.schema.json", "error.schema.json", "health.schema.json", "api-envelope.schema.json"} {
		found := false
		for _, n := range names {
			found = found || n == want
		}
		if !found {
			t.Errorf("schema %s was not loaded", want)
		}
	}
}

func TestDocumentedExamplesValidateAgainstTheirSchemas(t *testing.T) {
	reg := testRegistry(t)
	for _, f := range []string{"system.ping", "system.health", "system.describe", "system.shutdown"} {
		v, err := reg.Validate(contracts.SchemaRequest, readShared(t, "requests/"+f+".json"))
		if err != nil || len(v) > 0 {
			t.Errorf("requests/%s.json: %v %v", f, err, v)
		}
	}
	for _, f := range []string{"succeeded.ping", "succeeded.health", "failed.unsupported-operation", "failed.invalid-json"} {
		v, err := reg.Validate(contracts.SchemaResponse, readShared(t, "responses/"+f+".json"))
		if err != nil || len(v) > 0 {
			t.Errorf("responses/%s.json: %v %v", f, err, v)
		}
	}
}

func TestInvalidMessagesAreRejected(t *testing.T) {
	reg := testRegistry(t)
	base := `{"protocol_version":"2","request_id":"req-0000001","task_id":"task-0000001","operation":"system.ping"`
	bad := map[string]string{
		"not json":            `{nope`,
		"protocol 1":          strings.Replace(base, `"2"`, `"1"`, 1) + `}`,
		"missing task":        `{"protocol_version":"2","request_id":"req-0000001","operation":"system.ping"}`,
		"unknown field":       base + `,"x":1}`,
		"short id":            strings.Replace(base, "req-0000001", "r1", 1) + `}`,
		"uppercase operation": strings.Replace(base, "system.ping", "System.Ping", 1) + `}`,
		"no dot":              strings.Replace(base, "system.ping", "ping", 1) + `}`,
		"params array":        base + `,"params":[]}`,
		"deadline zero":       base + `,"deadline_ms":0}`,
		"deadline string":     base + `,"deadline_ms":"5"}`,
	}
	for name, raw := range bad {
		v, err := reg.Validate(contracts.SchemaRequest, []byte(raw))
		if err == nil && len(v) == 0 {
			t.Errorf("%s: invalid request was accepted", name)
		}
	}
	if err := reg.ValidateRequestBytes([]byte(base + `}`)); err != nil {
		t.Fatalf("valid request rejected: %v", err)
	}
	badResp := map[string]string{
		"ok with error":        `{"protocol_version":"2","request_id":"req-0000001","engine":{"name":"e1","version":"0.1.0","language":"python"},"ok":true,"status":"succeeded","data":{},"error":{"code":"x_y","message":"m","retryable":false}}`,
		"failed without error": `{"protocol_version":"2","request_id":"req-0000001","engine":{"name":"e1","version":"0.1.0","language":"python"},"ok":false,"status":"failed","data":null,"error":null}`,
		"status mismatch":      `{"protocol_version":"2","request_id":"req-0000001","engine":{"name":"e1","version":"0.1.0","language":"python"},"ok":true,"status":"failed","data":{},"error":null}`,
		"unknown language":     `{"protocol_version":"2","request_id":"req-0000001","engine":{"name":"e1","version":"0.1.0","language":"c"},"ok":true,"status":"succeeded","data":{},"error":null}`,
		"error extra field":    `{"protocol_version":"2","request_id":null,"engine":{"name":"e1","version":"0.1.0","language":"rust"},"ok":false,"status":"failed","data":null,"error":{"code":"x_y","message":"m","retryable":false,"stack":"..."}}`,
	}
	for name, raw := range badResp {
		if _, err := reg.ParseResponse([]byte(raw)); err == nil {
			t.Errorf("%s: invalid response was accepted", name)
		}
	}
}

func TestSchemaWithUnsupportedKeywordIsRefused(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "x.schema.json"), []byte(`{"type":"object","patternProperties":{"^a":{"type":"string"}}}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := contracts.LoadDir(dir); err == nil || !strings.Contains(err.Error(), "unsupported JSON Schema keyword") {
		t.Fatalf("a schema keyword the validator cannot enforce must be refused at load time, got %v", err)
	}
}

func TestManifestValidation(t *testing.T) {
	reg := testRegistry(t)
	good := `{"name":"demo-engine","version":"0.1.0","language":"rust","kind":"verification","protocol_version":"2","operations":["system.ping"],"command":["./x"]}`
	if _, err := reg.ParseManifest([]byte(good)); err != nil {
		t.Fatal(err)
	}
	for name, raw := range map[string]string{
		"c language":    strings.Replace(good, `"rust"`, `"c"`, 1),
		"old protocol":  strings.Replace(good, `"protocol_version":"2"`, `"protocol_version":"1"`, 1),
		"empty command": strings.Replace(good, `["./x"]`, `[]`, 1),
		"bad name":      strings.Replace(good, "demo-engine", "Demo Engine", 1),
		"extra":         strings.Replace(good, `"kind"`, `"role":"admin","kind"`, 1),
	} {
		if _, err := reg.ParseManifest([]byte(raw)); err == nil {
			t.Errorf("%s: invalid manifest accepted", name)
		}
	}
}
