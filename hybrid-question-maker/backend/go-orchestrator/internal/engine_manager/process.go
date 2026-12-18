package engine_manager

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/logging"
)

const minPatternPrefix = 8 // shortest prefix a "PREFIX*" pass-through pattern may have

var envName = regexp.MustCompile(`^[A-Z][A-Z0-9_]*$`)

const (
	maxLineBytes  = 1 << 20 // an engine response line larger than 1 MiB is a protocol violation in Phase 1
	maxStderrTail = 8 << 10
)

// baseEnv is all an engine inherits from Go's environment. Secrets are NOT inherited: an engine only receives the names
// listed in its own manifest (env_passthrough) - for example only the AI engine gets the AI provider settings and keys.
// An entry ending in "*" is a prefix pattern (e.g. GEMINI_API_KEY* = GEMINI_API_KEY and GEMINI_API_KEY_<any number>), so the
// number of key slots is not limited by a fixed list. The manifest schema only allows a pattern with a prefix of at least 8
// characters, so a pattern can never be broad enough to leak unrelated variables.
var baseEnv = []string{"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP", "SYSTEMROOT", "JAVA_HOME"}

// ProcessEngine runs one engine as a long-lived child process speaking JSON Lines (protocol v2) over stdin/stdout.
type ProcessEngine struct {
	m   contracts.Manifest
	dir string
	log *slog.Logger
	env func(string) (string, bool) // environment lookup (os.LookupEnv; replaced in tests)
	// environ lists the whole environment as NAME=value (os.Environ); used only to expand "PREFIX*" pass-through patterns.
	environ func() []string
	// parse validates one raw response line against the shared schema (provided by the Manager).
	parse func(raw []byte) (*contracts.Response, error)

	mu     sync.Mutex // serialises Start/Stop/Call: one request in flight per process
	cmd    *exec.Cmd
	stdin  io.WriteCloser
	lines  chan lineMsg
	exited chan struct{}
	dead   atomic.Bool
	up     atomic.Bool // set by Start, cleared by the reaper; lets Alive() answer while a call is in flight
	tail   *tailBuffer
	pid    atomic.Int64
}

type lineMsg struct {
	b   []byte
	err error
}

// NewProcessEngine creates (but does not start) an engine. dir is the directory of its engine.json; relative commands and
// the working directory are resolved against it.
func NewProcessEngine(m contracts.Manifest, dir string, log *slog.Logger, parse func([]byte) (*contracts.Response, error)) *ProcessEngine {
	return &ProcessEngine{m: m, dir: dir, log: log.With("engine", m.Name), env: os.LookupEnv, environ: os.Environ, parse: parse, tail: &tailBuffer{max: maxStderrTail}}
}

func (p *ProcessEngine) Manifest() contracts.Manifest { return p.m }
func (p *ProcessEngine) PID() int                     { return int(p.pid.Load()) }
func (p *ProcessEngine) StderrTail() string           { return p.tail.String() }

func (p *ProcessEngine) Alive() bool { return p.up.Load() && !p.dead.Load() }

func (p *ProcessEngine) aliveLocked() bool { return p.cmd != nil && p.Alive() }

func (p *ProcessEngine) buildEnv() []string {
	var env []string
	for _, k := range baseEnv {
		if v, ok := p.env(k); ok {
			env = append(env, k+"="+v)
		}
	}
	passed := map[string]bool{}
	for _, k := range p.m.EnvPassthrough { // explicit allow-list per engine
		if prefix, isPattern := strings.CutSuffix(k, "*"); isPattern {
			if len(prefix) < minPatternPrefix {
				continue // defence in depth: the manifest schema refuses such a pattern too
			}
			for _, kv := range p.environ() {
				name, val, found := strings.Cut(kv, "=")
				if found && val != "" && strings.HasPrefix(name, prefix) && envName.MatchString(name) && !passed[name] {
					passed[name] = true
					env = append(env, name+"="+val)
				}
			}
			continue
		}
		if v, ok := p.env(k); ok && v != "" && !passed[k] {
			passed[k] = true
			env = append(env, k+"="+v)
		}
	}
	for k, v := range p.m.Env {
		env = append(env, k+"="+v)
	}
	return env
}

// Start launches the process. The engine must stay silent until Go sends it a request.
func (p *ProcessEngine) Start(ctx context.Context) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.aliveLocked() {
		return nil
	}
	argv := append([]string(nil), p.m.Command...)
	if strings.ContainsAny(argv[0], `/\`) && !filepath.IsAbs(argv[0]) {
		argv[0] = filepath.Join(p.dir, argv[0])
	}
	cmd := exec.Command(argv[0], argv[1:]...)
	cmd.Dir = p.dir
	cmd.Env = p.buildEnv()
	setProcessGroup(cmd)
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return errors.New("cannot start engine process: " + logging.Redact(err.Error()))
	}
	p.cmd, p.stdin = cmd, stdin
	p.lines = make(chan lineMsg, 8)
	p.exited = make(chan struct{})
	p.dead.Store(false)
	p.up.Store(true)
	p.pid.Store(int64(cmd.Process.Pid))
	p.tail.reset()
	lines, exited := p.lines, p.exited
	// cmd.Wait closes the pipes, so it must only run AFTER both readers have drained them (see os/exec docs); otherwise a crash
	// can surface as a read error and output written just before exit can be lost.
	var readers sync.WaitGroup
	readers.Add(2)

	go func() { // stdout: one JSON object per line
		defer readers.Done()
		sc := bufio.NewScanner(stdout)
		sc.Buffer(make([]byte, 0, 64<<10), maxLineBytes)
		for sc.Scan() {
			b := append([]byte(nil), sc.Bytes()...)
			if len(strings.TrimSpace(string(b))) == 0 {
				continue
			}
			lines <- lineMsg{b: b}
		}
		err := sc.Err()
		if err == nil || errors.Is(err, os.ErrClosed) {
			err = io.EOF
		}
		lines <- lineMsg{err: err}
	}()
	go func() { // stderr: diagnostics only
		defer readers.Done()
		sc := bufio.NewScanner(stderr)
		sc.Buffer(make([]byte, 0, 4<<10), 64<<10)
		for sc.Scan() {
			l := logging.Redact(sc.Text())
			p.tail.write(l + "\n")
			if strings.Contains(l, `"ai_token_usage"`) { // token counts only: visible at the default log level
				p.log.Info("ai token usage", "line", l)
			} else {
				p.log.Debug("engine stderr", "line", l)
			}
		}
	}()
	go func() { // reaper
		readers.Wait()
		_ = cmd.Wait()
		p.dead.Store(true)
		p.up.Store(false)
		close(exited)
	}()
	p.log.Info("engine process started", "pid", cmd.Process.Pid, "command", filepath.Base(argv[0]))
	return nil
}

func (p *ProcessEngine) kill() {
	if p.cmd != nil {
		killProcessGroup(p.cmd)
	}
}

// Call sends one request line and waits for one response line.
func (p *ProcessEngine) Call(ctx context.Context, req contracts.Request) (*contracts.Response, *contracts.Error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if !p.aliveLocked() {
		return nil, contracts.NewError(contracts.ErrEngineUnavailable, "engine process is not running", true)
	}
	// Anything the engine said without being asked is a protocol violation: engines must not act on their own.
	select {
	case m := <-p.lines:
		if m.err == nil {
			p.kill()
			return nil, contracts.NewError(contracts.ErrInvalidResponse, "engine wrote output without being instructed by Go", false)
		}
		return nil, contracts.NewError(contracts.ErrEngineCrashed, "engine process ended unexpectedly", true)
	default:
	}
	payload, err := json.Marshal(req)
	if err != nil {
		return nil, contracts.NewError(contracts.ErrInvalidRequest, "request cannot be encoded", false)
	}
	if _, err := p.stdin.Write(append(payload, '\n')); err != nil {
		p.kill()
		return nil, contracts.NewError(contracts.ErrEngineCrashed, "cannot write to engine process", true)
	}
	select {
	case m := <-p.lines:
		if m.err != nil {
			if errors.Is(m.err, io.EOF) {
				return nil, contracts.NewError(contracts.ErrEngineCrashed, "engine process ended before answering", true)
			}
			p.kill()
			return nil, contracts.NewError(contracts.ErrInvalidResponse, "engine response line is too long or unreadable", false)
		}
		return p.decode(m.b, req)
	case <-ctx.Done():
		p.kill() // the protocol state is unknown after a timeout: never reuse the process
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return nil, contracts.NewError(contracts.ErrEngineTimeout, "engine did not answer in time", true)
		}
		return nil, contracts.NewError(contracts.ErrCancelled, "request was cancelled", false)
	case <-p.exited:
		return nil, contracts.NewError(contracts.ErrEngineCrashed, "engine process exited while handling the request", true)
	}
}

func (p *ProcessEngine) decode(line []byte, req contracts.Request) (*contracts.Response, *contracts.Error) {
	bad := func(msg string) (*contracts.Response, *contracts.Error) {
		return nil, contracts.NewError(contracts.ErrInvalidResponse, msg, false)
	}
	resp, err := p.parse(line)
	if err != nil {
		return bad("engine response violates the contract")
	}
	switch {
	case resp.RequestID == nil || *resp.RequestID != req.RequestID:
		return bad("response request_id does not match the request")
	case resp.Engine.Name != p.m.Name:
		return bad("response engine name does not match the manifest")
	}
	return resp, nil
}

// Stop asks politely (system.shutdown), then closes stdin, then kills if the process is still there.
func (p *ProcessEngine) Stop(ctx context.Context) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.cmd == nil || p.dead.Load() {
		return nil
	}
	req := contracts.Request{ProtocolVersion: contracts.ProtocolVersion, RequestID: contracts.NewID("req-"), TaskID: contracts.NewID("task-"), Operation: "system.shutdown"}
	if payload, err := json.Marshal(req); err == nil {
		_, _ = p.stdin.Write(append(payload, '\n'))
	}
	_ = p.stdin.Close()
	wait := 3 * time.Second
	if dl, ok := ctx.Deadline(); ok && time.Until(dl) < wait {
		wait = time.Until(dl)
	}
	select {
	case <-p.exited:
	case <-time.After(wait):
		p.kill()
		select {
		case <-p.exited:
		case <-time.After(2 * time.Second):
			return errors.New("engine process did not exit")
		}
	}
	p.log.Info("engine process stopped")
	return nil
}

// ---- small helpers ---------------------------------------------------------------------------------------------

type tailBuffer struct {
	mu  sync.Mutex
	max int
	b   []byte
}

func (t *tailBuffer) write(s string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.b = append(t.b, s...)
	if len(t.b) > t.max {
		t.b = t.b[len(t.b)-t.max:]
	}
}
func (t *tailBuffer) reset()         { t.mu.Lock(); t.b = nil; t.mu.Unlock() }
func (t *tailBuffer) String() string { t.mu.Lock(); defer t.mu.Unlock(); return string(t.b) }
