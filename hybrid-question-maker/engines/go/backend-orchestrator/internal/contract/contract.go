// Package contract mirrors shared/contracts/engine-*.schema.json (protocol version 1).
package contract

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
)

const ProtocolVersion = "1"

var (
	idRe   = regexp.MustCompile(`^[A-Za-z0-9._-]{8,64}$`)
	opRe   = regexp.MustCompile(`^[a-z][a-z0-9_]{1,63}$`)
	nameRe = regexp.MustCompile(`^[a-z][a-z0-9-]{1,40}$`)
)

type Ref struct {
	ID        string `json:"id"`
	Kind      string `json:"kind"` // file | inline | job_output
	Path      string `json:"path,omitempty"`
	Data      string `json:"data,omitempty"`
	JobID     string `json:"job_id,omitempty"`
	MediaType string `json:"media_type,omitempty"`
	SHA256    string `json:"sha256,omitempty"`
	SizeBytes *int64 `json:"size_bytes,omitempty"`
}

type Input struct {
	Refs   []Ref          `json:"refs,omitempty"`
	Params map[string]any `json:"params,omitempty"`
}

type Limits struct {
	TimeoutMS int `json:"timeout_ms,omitempty"`
}

type Request struct {
	ProtocolVersion string  `json:"protocol_version"`
	RequestID       string  `json:"request_id"`
	JobID           string  `json:"job_id"`
	Operation       string  `json:"operation"`
	Input           *Input  `json:"input,omitempty"`
	Limits          *Limits `json:"limits,omitempty"`
}

type EngineIdentity struct {
	Name    string `json:"name"`
	Version string `json:"version"`
}

type Error struct {
	Code      string         `json:"code"`
	Message   string         `json:"message"`
	Retryable bool           `json:"retryable"`
	Details   map[string]any `json:"details,omitempty"`
}

func (e *Error) Error() string { return e.Code + ": " + e.Message }

type Metadata struct {
	StartedAt  string   `json:"started_at,omitempty"`
	DurationMS float64  `json:"duration_ms,omitempty"`
	Warnings   []string `json:"warnings,omitempty"`
}

type Response struct {
	ProtocolVersion string          `json:"protocol_version"`
	RequestID       *string         `json:"request_id"`
	JobID           *string         `json:"job_id"`
	Engine          EngineIdentity  `json:"engine"`
	Operation       *string         `json:"operation"`
	Status          string          `json:"status"` // succeeded | failed
	OK              bool            `json:"ok"`
	Data            json.RawMessage `json:"data,omitempty"`
	OutputRefs      []Ref           `json:"output_refs,omitempty"`
	Error           *Error          `json:"error,omitempty"`
	Metadata        *Metadata       `json:"metadata,omitempty"`
}

type Manifest struct {
	Name              string            `json:"name"`
	Version           string            `json:"version"`
	Language          string            `json:"language"`
	ProtocolVersion   string            `json:"protocol_version"`
	Operations        []string          `json:"operations"`
	PlannedOperations []string          `json:"planned_operations,omitempty"`
	Command           []string          `json:"command"`
	Env               map[string]string `json:"env,omitempty"`
	EnvPassthrough    []string          `json:"env_passthrough,omitempty"` // names only; values come from the orchestrator environment
	TimeoutMS         int               `json:"timeout_ms,omitempty"`
	MaxConcurrency    int               `json:"max_concurrency,omitempty"`
}

func (m Manifest) Supports(op string) bool {
	for _, o := range m.Operations {
		if o == op {
			return true
		}
	}
	return false
}

func (m Manifest) Validate() error {
	switch {
	case !nameRe.MatchString(m.Name):
		return errors.New("invalid name")
	case m.Version == "":
		return errors.New("missing version")
	case m.ProtocolVersion != ProtocolVersion:
		return fmt.Errorf("unsupported protocol_version %q", m.ProtocolVersion)
	case len(m.Operations) == 0:
		return errors.New("operations must not be empty")
	case len(m.Command) == 0:
		return errors.New("command must not be empty")
	}
	for _, o := range m.Operations {
		if !opRe.MatchString(o) {
			return fmt.Errorf("invalid operation %q", o)
		}
	}
	return nil
}

func (r Request) Validate() error {
	switch {
	case r.ProtocolVersion != ProtocolVersion:
		return errors.New("unsupported protocol_version")
	case !idRe.MatchString(r.RequestID):
		return errors.New("invalid request_id")
	case !idRe.MatchString(r.JobID):
		return errors.New("invalid job_id")
	case !opRe.MatchString(r.Operation):
		return errors.New("invalid operation")
	}
	return nil
}

// NewID returns prefix + 16 random hex characters (always a valid id).
func NewID(prefix string) string {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return prefix + hex.EncodeToString(b)
}
