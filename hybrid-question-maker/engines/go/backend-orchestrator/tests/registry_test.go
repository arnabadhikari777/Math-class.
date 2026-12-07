package tests

import (
	"os"
	"path/filepath"
	"testing"

	"hybridquestionmaker/orchestrator/internal/registry"
)

const enginesRoot = "../../.." // engines/

func TestDiscoverRealEngines(t *testing.T) {
	reg, err := registry.Discover(enginesRoot)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{"pdf-extraction": "python", "ai-engine": "python", "ocr-engine": "cpp", "image-processing": "cpp", "mcq-engine": "python"}
	got := reg.List()
	if len(got) != len(want) {
		t.Fatalf("expected %d engines, found %d", len(want), len(got))
	}
	for _, e := range got {
		if want[e.Name] != e.Language {
			t.Errorf("%s: unexpected language %q", e.Name, e.Language)
		}
		if !e.Supports("ping") || !e.Supports("describe") || len(e.Operations) <= 2 {
			t.Errorf("%s: manifest incomplete (Phase 2 engines must implement operations beyond ping/describe)", e.Name)
		}
	}
}

func writeManifest(t *testing.T, dir, name, body string) {
	t.Helper()
	d := filepath.Join(dir, name)
	_ = os.MkdirAll(d, 0o700)
	if err := os.WriteFile(filepath.Join(d, "engine.json"), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestDiscoverRejectsBadManifests(t *testing.T) {
	good := `{"name":"abc-engine","version":"0.1.0","language":"other","protocol_version":"1","operations":["ping"],"command":["x"]}`
	bad := map[string]string{
		"bad-protocol":  `{"name":"abc-engine","version":"0.1.0","language":"other","protocol_version":"2","operations":["ping"],"command":["x"]}`,
		"no-operations": `{"name":"abc-engine","version":"0.1.0","language":"other","protocol_version":"1","operations":[],"command":["x"]}`,
		"unknown-field": `{"name":"abc-engine","version":"0.1.0","language":"other","protocol_version":"1","operations":["ping"],"command":["x"],"oops":1}`,
		"bad-name":      `{"name":"Bad Name","version":"0.1.0","language":"other","protocol_version":"1","operations":["ping"],"command":["x"]}`,
		"not-json":      `{`,
	}
	for name, body := range bad {
		dir := t.TempDir()
		writeManifest(t, dir, "e", body)
		if _, err := registry.Discover(dir); err == nil {
			t.Errorf("%s: expected an error", name)
		}
	}
	dir := t.TempDir()
	writeManifest(t, dir, "a", good)
	writeManifest(t, dir, "b", good)
	if _, err := registry.Discover(dir); err == nil {
		t.Error("duplicate engine names must be rejected")
	}
	dir = t.TempDir()
	writeManifest(t, dir, "ok", good)
	writeManifest(t, dir, "build/ignored", `{`) // build/ is skipped
	if reg, err := registry.Discover(dir); err != nil || len(reg.List()) != 1 {
		t.Fatalf("%v", err)
	}
}
