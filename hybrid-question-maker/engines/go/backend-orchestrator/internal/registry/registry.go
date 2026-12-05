// Package registry discovers engines by finding engine.json manifests.
package registry

import (
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"sort"

	"hybridquestionmaker/orchestrator/internal/contract"
)

var skipDirs = map[string]bool{"build": true, "node_modules": true, ".venv": true, "venv": true, ".git": true, "__pycache__": true, "bin": true}

// Engine is a manifest plus the directory it was found in (commands run from there).
type Engine struct {
	contract.Manifest
	Dir string
}

type Registry struct{ engines map[string]Engine }

// Discover walks root and registers every valid engine.json. Invalid or duplicate manifests are errors.
func Discover(root string) (*Registry, error) {
	r := &Registry{engines: map[string]Engine{}}
	root, err := filepath.Abs(root) // absolute, so relative commands resolve the same for every working directory
	if err != nil {
		return nil, err
	}
	err = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if path != root && skipDirs[d.Name()] {
				return filepath.SkipDir
			}
			return nil
		}
		if d.Name() != "engine.json" {
			return nil
		}
		raw, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		var m contract.Manifest
		dec := json.NewDecoder(bytesReader(raw))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&m); err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
		if err := m.Validate(); err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
		if m.TimeoutMS == 0 {
			m.TimeoutMS = 30000
		}
		if m.MaxConcurrency == 0 {
			m.MaxConcurrency = 1
		}
		if prev, dup := r.engines[m.Name]; dup {
			return fmt.Errorf("duplicate engine %q (%s and %s)", m.Name, prev.Dir, filepath.Dir(path))
		}
		r.engines[m.Name] = Engine{Manifest: m, Dir: filepath.Dir(path)}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return r, nil
}

func (r *Registry) Get(name string) (Engine, bool) { e, ok := r.engines[name]; return e, ok }

func (r *Registry) List() []Engine {
	out := make([]Engine, 0, len(r.engines))
	for _, e := range r.engines {
		out = append(out, e)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}
