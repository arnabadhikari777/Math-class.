// Package runner executes one engine request over stdin/stdout with timeout and output limits.
package runner

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/registry"
)

const (
	MaxResponseBytes = 16 << 20
	maxStderrBytes   = 64 << 10
)

// Outcome is what one process run produced. Response is nil when the run itself failed (see Err).
type Outcome struct {
	Response *contract.Response
	Stderr   string
	Duration time.Duration
	Err      *contract.Error // process-level failure: timeout, crash, bad output
}

// Only these variables of the orchestrator's environment reach engines (no secrets leak by default).
var passEnv = []string{"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT"}

// Options carries per-run settings that are not part of the wire protocol.
type Options struct {
	WorkDir string // exported to the engine as HYBRID_WORK_DIR (all file refs are relative to it)
}

func buildEnv(e registry.Engine, opt Options) []string {
	var env []string
	for _, k := range passEnv {
		if v, ok := os.LookupEnv(k); ok {
			env = append(env, k+"="+v)
		}
	}
	for _, k := range e.EnvPassthrough { // explicit allow-list per engine (e.g. AI provider keys for ai-engine only)
		if v, ok := os.LookupEnv(k); ok && v != "" {
			env = append(env, k+"="+v)
		}
	}
	for k, v := range e.Env {
		env = append(env, k+"="+v)
	}
	if opt.WorkDir != "" {
		env = append(env, "HYBRID_WORK_DIR="+opt.WorkDir)
	}
	return env
}

func resolveCommand(e registry.Engine) []string {
	argv := append([]string(nil), e.Command...)
	if strings.ContainsAny(argv[0], `/\`) && !filepath.IsAbs(argv[0]) {
		argv[0] = filepath.Join(e.Dir, argv[0])
	}
	return argv
}

func procErr(code, msg string, retryable bool) *contract.Error {
	return &contract.Error{Code: code, Message: msg, Retryable: retryable}
}

// Run starts the engine process, sends the request as one JSON line, closes stdin and reads one response line.
func Run(ctx context.Context, e registry.Engine, req contract.Request) Outcome {
	return RunWith(ctx, e, req, Options{})
}

// RunWith is Run with per-run options (work directory).
func RunWith(ctx context.Context, e registry.Engine, req contract.Request, opt Options) Outcome {
	started := time.Now()
	done := func(o Outcome) Outcome { o.Duration = time.Since(started); return o }
	if err := req.Validate(); err != nil {
		return done(Outcome{Err: procErr("invalid_request", err.Error(), false)})
	}
	timeout := time.Duration(e.TimeoutMS) * time.Millisecond
	if req.Limits != nil && req.Limits.TimeoutMS > 0 {
		if t := time.Duration(req.Limits.TimeoutMS) * time.Millisecond; t < timeout {
			timeout = t
		}
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()

	argv := resolveCommand(e)
	cmd := exec.CommandContext(ctx, argv[0], argv[1:]...)
	cmd.Dir = e.Dir
	cmd.Env = buildEnv(e, opt)
	cmd.WaitDelay = 2 * time.Second
	payload, _ := json.Marshal(req)
	cmd.Stdin = bytes.NewReader(append(payload, '\n'))
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &limitedWriter{w: &stdout, max: MaxResponseBytes}
	cmd.Stderr = &limitedWriter{w: &stderr, max: maxStderrBytes, silent: true}

	runErr := cmd.Run()
	out := Outcome{Stderr: stderr.String()}
	switch {
	case errors.Is(ctx.Err(), context.DeadlineExceeded):
		out.Err = procErr("engine_timeout", "Engine exceeded its time limit", true)
		return done(out)
	case ctx.Err() != nil:
		out.Err = procErr("cancelled", "Request was cancelled", false)
		return done(out)
	case errors.Is(runErr, errTooLarge):
		out.Err = procErr("response_too_large", "Engine response exceeded the size limit", false)
		return done(out)
	case runErr != nil:
		out.Err = procErr("engine_crashed", "Engine process failed to run or exited abnormally", true)
		return done(out)
	}
	resp, perr := parseResponse(stdout.Bytes(), e, req)
	out.Response, out.Err = resp, perr
	return done(out)
}

func parseResponse(raw []byte, e registry.Engine, req contract.Request) (*contract.Response, *contract.Error) {
	bad := func(msg string) (*contract.Response, *contract.Error) {
		return nil, procErr("invalid_engine_response", msg, false)
	}
	var lines [][]byte
	sc := bufio.NewScanner(bytes.NewReader(raw))
	sc.Buffer(make([]byte, 0, 64<<10), MaxResponseBytes)
	for sc.Scan() {
		if len(bytes.TrimSpace(sc.Bytes())) > 0 {
			lines = append(lines, append([]byte(nil), sc.Bytes()...))
		}
	}
	if len(lines) != 1 {
		return bad("engine must write exactly one JSON line")
	}
	var resp contract.Response
	dec := json.NewDecoder(bytes.NewReader(lines[0]))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&resp); err != nil {
		return bad("response is not valid per the contract")
	}
	if _, err := dec.Token(); err != io.EOF {
		return bad("trailing data after response")
	}
	switch {
	case resp.ProtocolVersion != contract.ProtocolVersion:
		return bad("wrong protocol_version")
	case resp.Engine.Name != e.Name:
		return bad("response engine name does not match the manifest")
	case resp.RequestID == nil || *resp.RequestID != req.RequestID || resp.JobID == nil || *resp.JobID != req.JobID:
		return bad("response ids do not match the request")
	case resp.Status != "succeeded" && resp.Status != "failed":
		return bad("unknown status")
	case resp.OK != (resp.Status == "succeeded"):
		return bad("ok does not match status")
	case resp.Status == "failed" && resp.Error == nil:
		return bad("failed response without error")
	}
	return &resp, nil
}

var errTooLarge = errors.New("output too large")

type limitedWriter struct {
	w      *bytes.Buffer
	max    int
	silent bool // truncate instead of failing
}

func (l *limitedWriter) Write(p []byte) (int, error) {
	if l.w.Len()+len(p) > l.max {
		if l.silent {
			l.w.Write(p[:max(0, l.max-l.w.Len())])
			return len(p), nil
		}
		return 0, errTooLarge
	}
	return l.w.Write(p)
}
