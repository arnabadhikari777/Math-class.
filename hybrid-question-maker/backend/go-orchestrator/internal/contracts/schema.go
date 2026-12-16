// Package contracts loads the shared JSON Schemas (shared/contracts/schemas) and validates every JSON message that crosses
// a process boundary: Go <-> engines and the manifests that describe them.
//
// The validator implements the subset of JSON Schema (draft 2020-12) that our contracts use. A schema that uses any
// keyword outside that subset is REJECTED when it is loaded, so a contract can never silently stop being enforced.
package contracts

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"sort"
	"strings"
	"unicode/utf8"
)

// annotation keywords: carry no validation behaviour
var annotations = map[string]bool{"$schema": true, "$id": true, "$comment": true, "title": true, "description": true, "examples": true, "default": true, "$defs": true}

// keywords the validator understands
var supported = map[string]bool{
	"type": true, "enum": true, "const": true, "required": true, "properties": true, "additionalProperties": true, "items": true,
	"minItems": true, "maxItems": true, "minLength": true, "maxLength": true, "pattern": true, "minimum": true, "maximum": true,
	"$ref": true, "allOf": true, "anyOf": true, "oneOf": true, "if": true, "then": true, "else": true, "not": true,
}

// Registry holds every schema file of a directory, addressable by file name (for example "engine-request.schema.json").
type Registry struct {
	docs     map[string]map[string]any
	patterns map[string]*regexp.Regexp
}

// LoadDir reads every *.schema.json file of dir and checks that each one only uses supported keywords.
func LoadDir(dir string) (*Registry, error) {
	files, err := filepath.Glob(filepath.Join(dir, "*.schema.json"))
	if err != nil || len(files) == 0 {
		return nil, fmt.Errorf("no *.schema.json files found in %s", dir)
	}
	r := &Registry{docs: map[string]map[string]any{}, patterns: map[string]*regexp.Regexp{}}
	for _, f := range files {
		raw, err := os.ReadFile(f)
		if err != nil {
			return nil, err
		}
		doc, err := decode(raw)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", filepath.Base(f), err)
		}
		m, ok := doc.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("%s: schema must be an object", filepath.Base(f))
		}
		r.docs[filepath.Base(f)] = m
	}
	for name, d := range r.docs {
		if err := r.checkSchema(d, name, name); err != nil {
			return nil, err
		}
	}
	return r, nil
}

// Names lists the loaded schema files (sorted).
func (r *Registry) Names() []string {
	var n []string
	for k := range r.docs {
		n = append(n, k)
	}
	sort.Strings(n)
	return n
}

func decode(raw []byte) (any, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, err
	}
	if dec.More() {
		return nil, fmt.Errorf("unexpected data after the JSON value")
	}
	return v, nil
}

// checkSchema verifies keywords (and compiles patterns) of a schema and of all schemas nested in it.
func (r *Registry) checkSchema(s any, file, path string) error {
	switch t := s.(type) {
	case bool:
		return nil
	case map[string]any:
		for k, v := range t {
			switch {
			case annotations[k]:
				if k == "$defs" {
					defs, _ := v.(map[string]any)
					for dn, dv := range defs {
						if err := r.checkSchema(dv, file, path+"/$defs/"+dn); err != nil {
							return err
						}
					}
				}
			case !supported[k]:
				return fmt.Errorf("%s: unsupported JSON Schema keyword %q at %s", file, k, path)
			}
		}
		for _, k := range []string{"items", "additionalProperties", "if", "then", "else", "not"} {
			if v, ok := t[k]; ok {
				if err := r.checkSchema(v, file, path+"/"+k); err != nil {
					return err
				}
			}
		}
		if props, ok := t["properties"].(map[string]any); ok {
			for pn, pv := range props {
				if err := r.checkSchema(pv, file, path+"/properties/"+pn); err != nil {
					return err
				}
			}
		}
		for _, k := range []string{"allOf", "anyOf", "oneOf"} {
			if arr, ok := t[k].([]any); ok {
				for i, e := range arr {
					if err := r.checkSchema(e, file, fmt.Sprintf("%s/%s/%d", path, k, i)); err != nil {
						return err
					}
				}
			}
		}
		if p, ok := t["pattern"].(string); ok {
			re, err := regexp.Compile(p)
			if err != nil {
				return fmt.Errorf("%s: bad pattern at %s: %w", file, path, err)
			}
			r.patterns[p] = re
		}
		if ref, ok := t["$ref"].(string); ok {
			if _, err := r.resolve(file, ref); err != nil {
				return fmt.Errorf("%s: %w", file, err)
			}
		}
		return nil
	default:
		return fmt.Errorf("%s: schema at %s must be an object or boolean", file, path)
	}
}

// resolve follows "#/$defs/x", "other.schema.json" or "other.schema.json#/$defs/x".
func (r *Registry) resolve(file, ref string) (any, error) {
	target, frag := file, ""
	if i := strings.Index(ref, "#"); i >= 0 {
		if i > 0 {
			target = ref[:i]
		}
		frag = ref[i+1:]
	} else {
		target = ref
	}
	doc, ok := r.docs[target]
	if !ok {
		return nil, fmt.Errorf("$ref %q points to an unknown schema file", ref)
	}
	var cur any = doc
	for _, part := range strings.Split(strings.Trim(frag, "/"), "/") {
		if part == "" {
			continue
		}
		m, ok := cur.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("$ref %q cannot be resolved", ref)
		}
		if cur, ok = m[part]; !ok {
			return nil, fmt.Errorf("$ref %q cannot be resolved", ref)
		}
	}
	return cur, nil
}

// Validate checks one JSON document against the named schema file and returns every violation (empty = valid).
func (r *Registry) Validate(schemaName string, raw []byte) ([]string, error) {
	root, ok := r.docs[schemaName]
	if !ok {
		return nil, fmt.Errorf("unknown schema %q", schemaName)
	}
	v, err := decode(raw)
	if err != nil {
		return nil, fmt.Errorf("not valid JSON: %w", err)
	}
	var errs []string
	r.check(root, schemaName, v, "$", &errs)
	return errs, nil
}

// ValidateValue is Validate for an already decoded Go value (it is re-encoded first).
func (r *Registry) ValidateValue(schemaName string, v any) ([]string, error) {
	raw, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	return r.Validate(schemaName, raw)
}

func typeOf(v any) string {
	switch t := v.(type) {
	case nil:
		return "null"
	case bool:
		return "boolean"
	case string:
		return "string"
	case json.Number:
		if _, err := t.Int64(); err == nil {
			return "integer"
		}
		if f, err := t.Float64(); err == nil && f == math.Trunc(f) && !math.IsInf(f, 0) {
			return "integer"
		}
		return "number"
	case []any:
		return "array"
	case map[string]any:
		return "object"
	}
	return "unknown"
}

func typeMatches(want string, v any) bool {
	got := typeOf(v)
	return got == want || (want == "number" && got == "integer")
}

func canon(v any) string { b, _ := json.Marshal(v); return string(b) }

func equalJSON(a, b any) bool {
	// numbers compare by value, everything else structurally
	if x, ok := a.(json.Number); ok {
		if y, ok := b.(json.Number); ok {
			fx, _ := x.Float64()
			fy, _ := y.Float64()
			return fx == fy
		}
		return false
	}
	return reflect.DeepEqual(norm(a), norm(b))
}

func norm(v any) any { var out any; _ = json.Unmarshal([]byte(canon(v)), &out); return out }

func (r *Registry) check(s any, file string, v any, path string, errs *[]string) {
	m, ok := s.(map[string]any)
	if !ok {
		if b, isBool := s.(bool); isBool && !b {
			*errs = append(*errs, path+": not allowed")
		}
		return
	}
	add := func(f string, a ...any) { *errs = append(*errs, path+": "+fmt.Sprintf(f, a...)) }

	if ref, ok := m["$ref"].(string); ok {
		if target, err := r.resolve(file, ref); err == nil {
			f := file
			if i := strings.Index(ref, "#"); i != 0 { // reference into another file keeps that file as the base
				f = strings.SplitN(ref, "#", 2)[0]
			}
			r.check(target, f, v, path, errs)
		}
	}
	if t, ok := m["type"]; ok {
		var types []string
		switch tt := t.(type) {
		case string:
			types = []string{tt}
		case []any:
			for _, x := range tt {
				if s, ok := x.(string); ok {
					types = append(types, s)
				}
			}
		}
		matched := false
		for _, want := range types {
			if typeMatches(want, v) {
				matched = true
			}
		}
		if !matched {
			add("expected %s, got %s", strings.Join(types, " or "), typeOf(v))
			return // further keywords would only produce noise
		}
	}
	if c, ok := m["const"]; ok && !equalJSON(c, v) {
		add("must equal %s", canon(c))
	}
	if e, ok := m["enum"].([]any); ok {
		found := false
		for _, x := range e {
			if equalJSON(x, v) {
				found = true
			}
		}
		if !found {
			add("must be one of %s", canon(e))
		}
	}
	switch val := v.(type) {
	case string:
		n := utf8.RuneCountInString(val)
		if lo, ok := num(m["minLength"]); ok && float64(n) < lo {
			add("shorter than %v characters", lo)
		}
		if hi, ok := num(m["maxLength"]); ok && float64(n) > hi {
			add("longer than %v characters", hi)
		}
		if p, ok := m["pattern"].(string); ok && !r.patterns[p].MatchString(val) {
			add("does not match pattern %s", p)
		}
	case json.Number:
		f, _ := val.Float64()
		if lo, ok := num(m["minimum"]); ok && f < lo {
			add("must be >= %v", lo)
		}
		if hi, ok := num(m["maximum"]); ok && f > hi {
			add("must be <= %v", hi)
		}
	case []any:
		if lo, ok := num(m["minItems"]); ok && float64(len(val)) < lo {
			add("needs at least %v items", lo)
		}
		if hi, ok := num(m["maxItems"]); ok && float64(len(val)) > hi {
			add("allows at most %v items", hi)
		}
		if it, ok := m["items"]; ok {
			for i, e := range val {
				r.check(it, file, e, fmt.Sprintf("%s[%d]", path, i), errs)
			}
		}
	case map[string]any:
		if req, ok := m["required"].([]any); ok {
			for _, k := range req {
				if ks, ok := k.(string); ok {
					if _, present := val[ks]; !present {
						add("missing required property %q", ks)
					}
				}
			}
		}
		props, _ := m["properties"].(map[string]any)
		keys := make([]string, 0, len(val))
		for k := range val {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			if ps, ok := props[k]; ok {
				r.check(ps, file, val[k], path+"."+k, errs)
				continue
			}
			switch ap := m["additionalProperties"].(type) {
			case bool:
				if !ap {
					add("unexpected property %q", k)
				}
			case map[string]any:
				r.check(ap, file, val[k], path+"."+k, errs)
			}
		}
	}
	for _, sub := range list(m["allOf"]) {
		r.check(sub, file, v, path, errs)
	}
	if any_ := list(m["anyOf"]); len(any_) > 0 {
		ok := false
		for _, sub := range any_ {
			var e []string
			r.check(sub, file, v, path, &e)
			if len(e) == 0 {
				ok = true
			}
		}
		if !ok {
			add("does not match any allowed shape")
		}
	}
	if one := list(m["oneOf"]); len(one) > 0 {
		matches := 0
		for _, sub := range one {
			var e []string
			r.check(sub, file, v, path, &e)
			if len(e) == 0 {
				matches++
			}
		}
		if matches != 1 {
			add("must match exactly one allowed shape (matched %d)", matches)
		}
	}
	if n, ok := m["not"]; ok {
		var e []string
		r.check(n, file, v, path, &e)
		if len(e) == 0 {
			add("matches a forbidden shape")
		}
	}
	if cond, ok := m["if"]; ok {
		var e []string
		r.check(cond, file, v, path, &e)
		if len(e) == 0 {
			if th, ok := m["then"]; ok {
				r.check(th, file, v, path, errs)
			}
		} else if el, ok := m["else"]; ok {
			r.check(el, file, v, path, errs)
		}
	}
}

func list(v any) []any { l, _ := v.([]any); return l }

func num(v any) (float64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	f, err := n.Float64()
	return f, err == nil
}
