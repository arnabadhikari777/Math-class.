package tests

import (
	"context"
	"testing"

	"hybridquestionmaker/orchestrator/internal/runner"
)

func TestRunnerSuccess(t *testing.T) {
	out := runner.Run(context.Background(), helperEngine(t, "ok", nil, 5000, 1), pingReq())
	if out.Err != nil || out.Response == nil || out.Response.Status != "succeeded" {
		t.Fatalf("unexpected outcome: %+v", out)
	}
}

func TestRunnerFailureModes(t *testing.T) {
	cases := []struct {
		mode, code string
		retryable  bool
		timeoutMS  int
	}{
		{"crash", "engine_crashed", true, 5000},
		{"garbage", "invalid_engine_response", false, 5000},
		{"two-lines", "invalid_engine_response", false, 5000},
		{"wrong-id", "invalid_engine_response", false, 5000},
		{"hang", "engine_timeout", true, 300},
	}
	for _, c := range cases {
		t.Run(c.mode, func(t *testing.T) {
			out := runner.Run(context.Background(), helperEngine(t, c.mode, nil, c.timeoutMS, 1), pingReq())
			if out.Err == nil || out.Err.Code != c.code || out.Err.Retryable != c.retryable {
				t.Fatalf("want %s retryable=%v, got %+v", c.code, c.retryable, out.Err)
			}
		})
	}
}

func TestRunnerRejectsInvalidRequestBeforeSpawning(t *testing.T) {
	req := pingReq()
	req.RequestID = "x"
	out := runner.Run(context.Background(), helperEngine(t, "ok", nil, 5000, 1), req)
	if out.Err == nil || out.Err.Code != "invalid_request" {
		t.Fatalf("got %+v", out.Err)
	}
}

func TestRunnerContextCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	out := runner.Run(ctx, helperEngine(t, "hang", nil, 5000, 1), pingReq())
	if out.Err == nil || out.Err.Code != "cancelled" {
		t.Fatalf("got %+v", out.Err)
	}
}

func TestEngineEnvironmentIsAllowlisted(t *testing.T) {
	t.Setenv("HQM_SECRET_TEST", "super-secret")
	out := runner.Run(context.Background(), helperEngine(t, "env", nil, 5000, 1), pingReq())
	if out.Err != nil {
		t.Fatal(out.Err)
	}
	if string(out.Response.Data) != `{"secret_visible":false,"path_visible":true}` {
		t.Fatalf("env leaked or PATH missing: %s", out.Response.Data)
	}
}
