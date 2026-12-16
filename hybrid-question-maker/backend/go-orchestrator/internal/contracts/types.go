package contracts

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

// ProtocolVersion is the Go <-> engine wire protocol (JSON Lines over stdin/stdout). Version 1 belonged to the cancelled
// Hybrid Question Maker architecture and is not accepted any more.
const ProtocolVersion = "2"

// Schema file names (see shared/contracts/schemas).
const (
	SchemaRequest  = "engine-request.schema.json"
	SchemaResponse = "engine-response.schema.json"
	SchemaManifest = "engine-manifest.schema.json"
	SchemaHealth   = "health.schema.json"
	SchemaError    = "error.schema.json"
	SchemaEnvelope = "api-envelope.schema.json"
)

// Error codes shared by engines, the Engine Manager, the Scheduler and the HTTP API.
const (
	ErrInvalidJSON        = "invalid_json"
	ErrInvalidRequest     = "invalid_request"
	ErrUnsupportedVersion = "unsupported_protocol"
	ErrUnsupportedOp      = "unsupported_operation"
	ErrPhaseBoundary      = "phase_boundary"
	ErrInternal           = "internal_error"
	ErrEngineUnavailable  = "engine_unavailable"
	ErrEngineTimeout      = "engine_timeout"
	ErrEngineCrashed      = "engine_crashed"
	ErrInvalidResponse    = "invalid_engine_response"
	ErrTaskRejected       = "task_rejected"
	ErrCancelled          = "cancelled"
)

// Error is the one error shape used everywhere (engine responses, scheduler results, API errors).
type Error struct {
	Code      string         `json:"code"`
	Message   string         `json:"message"`
	Retryable bool           `json:"retryable"`
	Details   map[string]any `json:"details,omitempty"`
}

func (e *Error) Error() string { return e.Code + ": " + e.Message }

func NewError(code, msg string, retryable bool) *Error {
	return &Error{Code: code, Message: msg, Retryable: retryable}
}

// Request is what Go sends to an engine (one JSON line).
type Request struct {
	ProtocolVersion string         `json:"protocol_version"`
	RequestID       string         `json:"request_id"`
	TaskID          string         `json:"task_id"`
	Operation       string         `json:"operation"`
	Params          map[string]any `json:"params,omitempty"`
	DeadlineMS      int            `json:"deadline_ms,omitempty"`
}

type EngineInfo struct {
	Name     string `json:"name"`
	Version  string `json:"version"`
	Language string `json:"language"`
}

// Response is what an engine answers (one JSON line).
type Response struct {
	ProtocolVersion string         `json:"protocol_version"`
	RequestID       *string        `json:"request_id"`
	Engine          EngineInfo     `json:"engine"`
	OK              bool           `json:"ok"`
	Status          string         `json:"status"`
	Data            map[string]any `json:"data"`
	Error           *Error         `json:"error"`
}

// NewID returns prefix + 16 random hex characters; it always satisfies the id pattern of the schemas.
func NewID(prefix string) string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return prefix + hex.EncodeToString(b)
}

// Manifest mirrors engine-manifest.schema.json.
type Manifest struct {
	Name             string            `json:"name"`
	Version          string            `json:"version"`
	Language         string            `json:"language"`
	Kind             string            `json:"kind"`
	Description      string            `json:"description,omitempty"`
	ProtocolVersion  string            `json:"protocol_version"`
	Operations       []string          `json:"operations"`
	Command          []string          `json:"command"`
	Env              map[string]string `json:"env,omitempty"`
	EnvPassthrough   []string          `json:"env_passthrough,omitempty"`
	StartupTimeoutMS int               `json:"startup_timeout_ms,omitempty"`
	RequestTimeoutMS int               `json:"request_timeout_ms,omitempty"`
}

func (m Manifest) Supports(op string) bool {
	for _, o := range m.Operations {
		if o == op {
			return true
		}
	}
	return false
}

func violations(prefix string, v []string) error {
	if len(v) == 0 {
		return nil
	}
	return fmt.Errorf("%s: %s", prefix, strings.Join(v, "; "))
}

// ValidateRequestBytes checks a raw request line against the request schema.
func (r *Registry) ValidateRequestBytes(raw []byte) error {
	v, err := r.Validate(SchemaRequest, raw)
	if err != nil {
		return err
	}
	return violations("request", v)
}

// ParseResponse validates one raw engine line against the response schema and decodes it.
// Anything that is not exactly the contract is an error (the Manager reports it as invalid_engine_response).
func (r *Registry) ParseResponse(raw []byte) (*Response, error) {
	v, err := r.Validate(SchemaResponse, raw)
	if err != nil {
		return nil, err
	}
	if err := violations("response", v); err != nil {
		return nil, err
	}
	var resp Response
	if err := json.Unmarshal(raw, &resp); err != nil {
		return nil, errors.New("response cannot be decoded")
	}
	return &resp, nil
}

// ParseManifest validates and decodes an engine.json file.
func (r *Registry) ParseManifest(raw []byte) (Manifest, error) {
	var m Manifest
	v, err := r.Validate(SchemaManifest, raw)
	if err != nil {
		return m, err
	}
	if err := violations("manifest", v); err != nil {
		return m, err
	}
	if err := json.Unmarshal(raw, &m); err != nil {
		return m, err
	}
	return m, nil
}

// Operations. Phase 1 knows only these; everything else (generation, verification, export ...) belongs to later phases.
var (
	// Phase1Operations may be scheduled as tasks.
	Phase1Operations = []string{"system.ping", "system.health", "system.describe"}
	// WorkflowOperations are the Phase 2 business operations. They can only be scheduled by the orchestrator's own workflows
	// (Scheduler.Run); the public POST /tasks endpoint still accepts only the Phase 1 system operations.
	WorkflowOperations = []string{"question.generate", "answer.verify"}
	// LifecycleOperations are sent by the Engine Manager itself (never by a task).
	LifecycleOperations = []string{"system.shutdown"}
)

func InList(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}
