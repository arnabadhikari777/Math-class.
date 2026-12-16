// Package engine_manager is the single place where engine processes are registered, started, health-checked, instructed
// and stopped. Go is the only authority: an engine is a child process that talks only to this package, over its own
// stdin/stdout, and only answers when it is asked.
package engine_manager

import (
	"context"

	"hybridquestionmaker/orchestrator/internal/contracts"
)

// Engine is the interface every engine implementation (a child process, or a fake in tests) must provide.
// It is deliberately small: one request in, one response out. There is no way for an engine to ask Go - or another
// engine - to do something; communication is strictly request/response, initiated by Go.
type Engine interface {
	Manifest() contracts.Manifest
	Start(ctx context.Context) error
	// Stop asks the engine to shut down (system.shutdown) and makes sure the process is gone afterwards.
	Stop(ctx context.Context) error
	Alive() bool
	PID() int
	// Call sends exactly one request and waits for exactly one response. It never retries.
	Call(ctx context.Context, req contracts.Request) (*contracts.Response, *contracts.Error)
	// StderrTail returns the last bytes the engine wrote to stderr (already redacted), for diagnostics.
	StderrTail() string
}
