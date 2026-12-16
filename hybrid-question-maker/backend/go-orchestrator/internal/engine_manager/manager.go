package engine_manager

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
)

// State of one registered engine.
type State string

const (
	StateRegistered  State = "registered"  // known, never started
	StateStarting    State = "starting"    // process launched, handshake pending
	StateReady       State = "ready"       // answered system.health with state=ready
	StateDegraded    State = "degraded"    // answered, but reports a problem
	StateUnavailable State = "unavailable" // not running / crashed / timed out / invalid answer
	StateStopped     State = "stopped"     // stopped on purpose
)

const (
	defaultStartup = 10 * time.Second
	defaultRequest = 10 * time.Second
	restartWindow  = 5 * time.Minute
	maxRestarts    = 5 // within restartWindow
)

// Instruction is an order from Go to one engine. Only the Scheduler builds Instructions for tasks; the Manager builds the
// lifecycle ones (ping/health/shutdown) itself. Engines have no way to create or forward an Instruction.
type Instruction struct {
	TaskID    string
	Engine    string
	Operation string
	Params    map[string]any
	Timeout   time.Duration // 0 = the engine's request_timeout_ms
}

// Result of executing one instruction.
type Result struct {
	Response *contracts.Response
	Err      *contracts.Error
	Duration time.Duration
}

// HealthReport is the outcome of the last system.health call.
type HealthReport struct {
	State     State            `json:"state"`
	UptimeMS  int64            `json:"uptime_ms"`
	LatencyMS float64          `json:"latency_ms"`
	CheckedAt time.Time        `json:"checked_at"`
	Details   map[string]any   `json:"details,omitempty"`
	Error     *contracts.Error `json:"error,omitempty"`
}

// EngineStatus is the public (JSON) view of an engine.
type EngineStatus struct {
	Name        string        `json:"name"`
	Language    string        `json:"language"`
	Kind        string        `json:"kind"`
	Version     string        `json:"version"`
	Description string        `json:"description,omitempty"`
	State       State         `json:"state"`
	Alive       bool          `json:"alive"`
	PID         int           `json:"pid,omitempty"`
	RSSKB       int64         `json:"rss_kb,omitempty"`
	Operations  []string      `json:"operations"`
	Restarts    int           `json:"restarts"`
	StartedAt   *time.Time    `json:"started_at,omitempty"`
	LastError   string        `json:"last_error,omitempty"`
	Health      *HealthReport `json:"health,omitempty"`
}

type entry struct {
	eng     Engine
	startMu sync.Mutex // serialises (re)starts

	mu        sync.Mutex
	state     State
	lastError string
	startedAt time.Time
	restarts  []time.Time
	health    *HealthReport
}

// DiscoveryProblem describes an engine.json that could not be registered.
type DiscoveryProblem struct {
	Path    string `json:"path"`
	Problem string `json:"problem"`
}

// Manager owns every engine.
type Manager struct {
	reg *contracts.Registry
	log *slog.Logger

	mu      sync.RWMutex
	engines map[string]*entry
	problem []DiscoveryProblem
}

func New(reg *contracts.Registry, log *slog.Logger) *Manager {
	return &Manager{reg: reg, log: log.With("component", "engine_manager"), engines: map[string]*entry{}}
}

// ---- registration ---------------------------------------------------------------------------------------------

// Register adds an engine. Phase 1 rules: the manifest must be valid, the name unique, the lifecycle/health operations
// must be present, and NO operation beyond the Phase 1 set may be declared (future business operations are refused).
func (m *Manager) Register(e Engine) error {
	mf := e.Manifest()
	if mf.ProtocolVersion != contracts.ProtocolVersion {
		return fmt.Errorf("engine %q: unsupported protocol_version %q", mf.Name, mf.ProtocolVersion)
	}
	for _, op := range mf.Operations {
		if !contracts.InList(contracts.Phase1Operations, op) && !contracts.InList(contracts.WorkflowOperations, op) && !contracts.InList(contracts.LifecycleOperations, op) {
			return fmt.Errorf("engine %q declares operation %q, which is not a known operation (%s)", mf.Name, op, contracts.ErrPhaseBoundary)
		}
	}
	for _, need := range []string{"system.ping", "system.health", "system.shutdown"} {
		if !mf.Supports(need) {
			return fmt.Errorf("engine %q must support %s", mf.Name, need)
		}
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if _, dup := m.engines[mf.Name]; dup {
		return fmt.Errorf("engine %q is already registered", mf.Name)
	}
	m.engines[mf.Name] = &entry{eng: e, state: StateRegistered}
	m.log.Info("engine registered", "engine", mf.Name, "language", mf.Language, "version", mf.Version)
	return nil
}

// Discover registers every <dir>/<language>/<engine>/engine.json it finds. Problems are collected, never fatal.
func (m *Manager) Discover(dir string) []DiscoveryProblem {
	var problems []DiscoveryProblem
	files, _ := filepath.Glob(filepath.Join(dir, "*", "*", "engine.json"))
	sort.Strings(files)
	for _, f := range files {
		raw, err := os.ReadFile(f)
		if err == nil {
			var mf contracts.Manifest
			if mf, err = m.reg.ParseManifest(raw); err == nil {
				err = m.Register(NewProcessEngine(mf, filepath.Dir(f), m.log, m.reg.ParseResponse))
			}
		}
		if err != nil {
			problems = append(problems, DiscoveryProblem{Path: f, Problem: err.Error()})
			m.log.Warn("engine manifest rejected", "path", f, "problem", err.Error())
		}
	}
	m.mu.Lock()
	m.problem = problems
	m.mu.Unlock()
	return problems
}

func (m *Manager) Problems() []DiscoveryProblem {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return append([]DiscoveryProblem(nil), m.problem...)
}

func (m *Manager) get(name string) (*entry, bool) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	e, ok := m.engines[name]
	return e, ok
}

// Names returns the registered engine names (sorted).
func (m *Manager) Names() []string {
	m.mu.RLock()
	defer m.mu.RUnlock()
	var n []string
	for k := range m.engines {
		n = append(n, k)
	}
	sort.Strings(n)
	return n
}

// Manifest returns the manifest of a registered engine.
func (m *Manager) Manifest(name string) (contracts.Manifest, bool) {
	e, ok := m.get(name)
	if !ok {
		return contracts.Manifest{}, false
	}
	return e.eng.Manifest(), true
}

// Missing lists the names from required that are not registered.
func (m *Manager) Missing(required []string) []string {
	var out []string
	for _, n := range required {
		if _, ok := m.get(n); !ok {
			out = append(out, n)
		}
	}
	return out
}

// ---- lifecycle -------------------------------------------------------------------------------------------------

func (e *entry) set(state State, errMsg string) {
	e.mu.Lock()
	e.state = state
	if errMsg != "" {
		e.lastError = errMsg
	}
	e.mu.Unlock()
}

// Start launches the engine and performs the handshake: the engine has to answer a system.ping that Go sends.
// Starting an already running engine is a no-op.
func (m *Manager) Start(ctx context.Context, name string) error {
	e, ok := m.get(name)
	if !ok {
		return fmt.Errorf("unknown engine %q", name)
	}
	e.startMu.Lock()
	defer e.startMu.Unlock()
	return m.startLocked(ctx, name, e)
}

func (m *Manager) startLocked(ctx context.Context, name string, e *entry) error {
	if e.eng.Alive() {
		return nil
	}
	e.set(StateStarting, "")
	e.mu.Lock()
	e.restarts = append(e.restarts, time.Now()) // every start ATTEMPT counts towards the restart limit
	e.mu.Unlock()
	if err := e.eng.Start(ctx); err != nil {
		e.set(StateUnavailable, err.Error())
		return err
	}
	startup := defaultStartup
	if ms := e.eng.Manifest().StartupTimeoutMS; ms > 0 {
		startup = time.Duration(ms) * time.Millisecond
	}
	hctx, cancel := context.WithTimeout(ctx, startup)
	defer cancel()
	res := m.call(hctx, e, contracts.NewID("task-"), "system.ping", nil)
	if res.Err != nil || res.Response == nil || !res.Response.OK {
		msg := "engine did not answer the startup ping"
		if res.Err != nil {
			msg = res.Err.Message
		}
		_ = e.eng.Stop(context.Background())
		e.set(StateUnavailable, msg)
		m.log.Error("engine failed to start", "engine", name, "problem", msg, "stderr", e.eng.StderrTail())
		return errors.New("engine " + name + " failed to start: " + msg)
	}
	e.mu.Lock()
	e.state, e.startedAt, e.lastError = StateReady, time.Now(), ""
	e.mu.Unlock()
	m.log.Info("engine ready", "engine", name, "pid", e.eng.PID())
	return nil
}

// Stop shuts one engine down (system.shutdown, then close, then kill).
func (m *Manager) Stop(ctx context.Context, name string) error {
	e, ok := m.get(name)
	if !ok {
		return fmt.Errorf("unknown engine %q", name)
	}
	e.startMu.Lock()
	defer e.startMu.Unlock()
	err := e.eng.Stop(ctx)
	e.set(StateStopped, "")
	return err
}

// StartAll starts every registered engine and returns the problems (one per engine that failed).
func (m *Manager) StartAll(ctx context.Context) map[string]error {
	failed := map[string]error{}
	var mu sync.Mutex
	var wg sync.WaitGroup
	for _, n := range m.Names() {
		wg.Add(1)
		go func(n string) {
			defer wg.Done()
			if err := m.Start(ctx, n); err != nil {
				mu.Lock()
				failed[n] = err
				mu.Unlock()
			}
		}(n)
	}
	wg.Wait()
	return failed
}

func (m *Manager) StopAll(ctx context.Context) {
	var wg sync.WaitGroup
	for _, n := range m.Names() {
		wg.Add(1)
		go func(n string) { defer wg.Done(); _ = m.Stop(ctx, n) }(n)
	}
	wg.Wait()
}

// ensureRunning restarts a dead engine (at most maxRestarts times per restartWindow).
func (m *Manager) ensureRunning(ctx context.Context, name string, e *entry) *contracts.Error {
	if e.eng.Alive() {
		return nil
	}
	e.startMu.Lock()
	defer e.startMu.Unlock()
	if e.eng.Alive() {
		return nil
	}
	e.mu.Lock()
	stopped := e.state == StateStopped
	recent := 0
	for _, t := range e.restarts {
		if time.Since(t) < restartWindow {
			recent++
		}
	}
	e.mu.Unlock()
	if stopped {
		return contracts.NewError(contracts.ErrEngineUnavailable, "engine is stopped", false)
	}
	if recent >= maxRestarts {
		return contracts.NewError(contracts.ErrEngineUnavailable, "engine keeps failing: restart limit reached", false)
	}
	m.log.Warn("restarting engine", "engine", name)
	if err := m.startLocked(ctx, name, e); err != nil {
		return contracts.NewError(contracts.ErrEngineUnavailable, err.Error(), true)
	}
	return nil
}

// ---- execution --------------------------------------------------------------------------------------------------

// call sends one request and records the outcome in the engine's state. It does not restart anything.
func (m *Manager) call(ctx context.Context, e *entry, taskID, op string, params map[string]any) Result {
	started := time.Now()
	mf := e.eng.Manifest()
	req := contracts.Request{ProtocolVersion: contracts.ProtocolVersion, RequestID: contracts.NewID("req-"), TaskID: taskID, Operation: op, Params: params}
	if dl, ok := ctx.Deadline(); ok {
		if ms := int(time.Until(dl).Milliseconds()); ms > 0 {
			req.DeadlineMS = min(ms, 600000)
		}
	}
	finish := func(r Result) Result {
		r.Duration = time.Since(started)
		lvl := slog.LevelInfo
		if r.Err != nil {
			lvl = slog.LevelWarn
		}
		attrs := []any{"engine", mf.Name, "task_id", taskID, "operation", op, "duration_ms", float64(r.Duration.Microseconds()) / 1000}
		if r.Err != nil {
			attrs = append(attrs, "error_code", r.Err.Code)
		}
		m.log.Log(ctx, lvl, "engine call", attrs...)
		return r
	}
	// fail closed: Go never sends a message that violates the contract
	raw, _ := jsonMarshal(req)
	if err := m.reg.ValidateRequestBytes(raw); err != nil {
		return finish(Result{Err: contracts.NewError(contracts.ErrInvalidRequest, err.Error(), false)})
	}
	resp, cerr := e.eng.Call(ctx, req)
	if cerr != nil {
		switch cerr.Code {
		case contracts.ErrEngineTimeout, contracts.ErrEngineCrashed, contracts.ErrInvalidResponse, contracts.ErrEngineUnavailable:
			e.set(StateUnavailable, cerr.Code+": "+cerr.Message)
		}
		return finish(Result{Err: cerr})
	}
	if !resp.OK {
		return finish(Result{Response: resp, Err: resp.Error})
	}
	return finish(Result{Response: resp})
}

// Execute runs one instruction on the engine named in it. The engine is restarted first if it is not running.
// Callers: the Scheduler (tasks). Nothing else sends business instructions to engines.
func (m *Manager) Execute(ctx context.Context, ins Instruction) Result {
	e, ok := m.get(ins.Engine)
	if !ok {
		return Result{Err: contracts.NewError(contracts.ErrEngineUnavailable, "unknown engine", false)}
	}
	if !e.eng.Manifest().Supports(ins.Operation) {
		return Result{Err: contracts.NewError(contracts.ErrUnsupportedOp, "the engine does not declare this operation", false)}
	}
	if err := m.ensureRunning(ctx, ins.Engine, e); err != nil {
		return Result{Err: err}
	}
	timeout := ins.Timeout
	if timeout <= 0 {
		timeout = defaultRequest
		if ms := e.eng.Manifest().RequestTimeoutMS; ms > 0 {
			timeout = time.Duration(ms) * time.Millisecond
		}
	}
	cctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	return m.call(cctx, e, ins.TaskID, ins.Operation, ins.Params)
}

// ---- health -----------------------------------------------------------------------------------------------------

// CheckHealth sends system.health to one engine (lifecycle instruction issued by the Manager) and stores the report.
func (m *Manager) CheckHealth(ctx context.Context, name string) (HealthReport, error) {
	e, ok := m.get(name)
	if !ok {
		return HealthReport{}, fmt.Errorf("unknown engine %q", name)
	}
	rep := HealthReport{State: StateUnavailable, CheckedAt: time.Now().UTC()}
	if !e.eng.Alive() {
		e.mu.Lock()
		stopped := e.state == StateStopped
		e.mu.Unlock()
		msg := "engine process is not running"
		if stopped {
			msg = "engine is stopped"
		}
		rep.Error = contracts.NewError(contracts.ErrEngineUnavailable, msg, !stopped)
		e.mu.Lock()
		e.health = &rep
		e.mu.Unlock()
		if !stopped {
			e.set(StateUnavailable, msg)
		}
		return rep, nil
	}
	hctx, cancel := context.WithTimeout(ctx, defaultRequest)
	defer cancel()
	res := m.call(hctx, e, contracts.NewID("task-"), "system.health", nil)
	rep.LatencyMS = float64(res.Duration.Microseconds()) / 1000
	switch {
	case res.Err != nil:
		rep.Error = res.Err
	default:
		if viol, err := m.reg.ValidateValue(contracts.SchemaHealth, res.Response.Data); err != nil || len(viol) > 0 {
			rep.Error = contracts.NewError(contracts.ErrInvalidResponse, "health data violates the contract", false)
			break
		}
		rep.State = StateReady
		if s, _ := res.Response.Data["state"].(string); s == "degraded" {
			rep.State = StateDegraded
		}
		if f, ok := res.Response.Data["uptime_ms"].(float64); ok {
			rep.UptimeMS = int64(f)
		}
		rep.Details, _ = res.Response.Data["details"].(map[string]any)
	}
	e.mu.Lock()
	e.health = &rep
	e.mu.Unlock()
	e.set(rep.State, "")
	if rep.Error != nil {
		e.set(StateUnavailable, rep.Error.Code+": "+rep.Error.Message)
	}
	return rep, nil
}

// CheckAll health-checks every engine that has not been stopped on purpose.
func (m *Manager) CheckAll(ctx context.Context) {
	var wg sync.WaitGroup
	for _, n := range m.Names() {
		wg.Add(1)
		go func(n string) { defer wg.Done(); _, _ = m.CheckHealth(ctx, n) }(n)
	}
	wg.Wait()
}

// Monitor runs until ctx is cancelled: every interval it restarts engines that died (within the restart limit) and
// refreshes every health report.
func (m *Manager) Monitor(ctx context.Context, interval time.Duration, autorestart bool) {
	t := time.NewTicker(interval)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			if autorestart {
				for _, n := range m.Names() {
					if e, ok := m.get(n); ok && !e.eng.Alive() {
						_ = m.ensureRunning(ctx, n, e)
					}
				}
			}
			m.CheckAll(ctx)
		}
	}
}

// ---- reporting --------------------------------------------------------------------------------------------------

// Status returns a snapshot of every engine (sorted by name).
func (m *Manager) Status() []EngineStatus {
	var out []EngineStatus
	for _, n := range m.Names() {
		e, _ := m.get(n)
		mf := e.eng.Manifest()
		e.mu.Lock()
		st := EngineStatus{Name: mf.Name, Language: mf.Language, Kind: mf.Kind, Version: mf.Version, Description: mf.Description,
			State: e.state, Operations: append([]string(nil), mf.Operations...), LastError: e.lastError, Health: e.health}
		if !e.startedAt.IsZero() {
			t := e.startedAt
			st.StartedAt = &t
		}
		if len(e.restarts) > 1 { // the first start is not a restart
			st.Restarts = len(e.restarts) - 1
		}
		e.mu.Unlock()
		st.Alive = e.eng.Alive()
		if st.Alive {
			st.PID = e.eng.PID()
			st.RSSKB = rssKB(st.PID)
		}
		out = append(out, st)
	}
	return out
}

// RequiredReady reports which of the required engines are not currently ready.
func (m *Manager) RequiredReady(required []string) (notReady []string) {
	for _, n := range required {
		e, ok := m.get(n)
		if !ok {
			notReady = append(notReady, n)
			continue
		}
		e.mu.Lock()
		st := e.state
		e.mu.Unlock()
		if !e.eng.Alive() || (st != StateReady) {
			notReady = append(notReady, n)
		}
	}
	return notReady
}
