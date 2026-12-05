package tests

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/registry"
)

// TestMain doubles as a fake engine: the test binary re-executes itself with HQM_TEST_HELPER=1.
func TestMain(m *testing.M) {
	if os.Getenv("HQM_TEST_HELPER") == "1" {
		helper()
		return
	}
	os.Exit(m.Run())
}

func str(s string) *string { return &s }

func helper() {
	sc := bufio.NewScanner(os.Stdin)
	sc.Scan()
	var req contract.Request
	_ = json.Unmarshal(sc.Bytes(), &req)
	name := os.Getenv("HQM_TEST_NAME")
	if name == "" {
		name = "helper-engine"
	}
	resp := contract.Response{ProtocolVersion: "1", RequestID: &req.RequestID, JobID: &req.JobID,
		Engine: contract.EngineIdentity{Name: name, Version: "0.0.1"}, Operation: &req.Operation, Status: "succeeded", OK: true,
		Data: json.RawMessage(`{"pong":true}`)}
	fail := func(retryable bool) {
		resp.Status, resp.OK, resp.Data = "failed", false, nil
		resp.Error = &contract.Error{Code: "helper_failure", Message: "forced", Retryable: retryable}
	}
	switch os.Getenv("HQM_TEST_MODE") {
	case "crash":
		os.Exit(3)
	case "hang":
		time.Sleep(30 * time.Second)
	case "slow":
		time.Sleep(150 * time.Millisecond)
	case "garbage":
		fmt.Println("this is not json")
		return
	case "two-lines":
		b, _ := json.Marshal(resp)
		fmt.Println(string(b))
		fmt.Println(string(b))
		return
	case "wrong-id":
		resp.RequestID = str("req-other0001")
	case "fatal":
		fail(false)
	case "always-retryable":
		fail(true)
	case "flaky":
		path := os.Getenv("HQM_TEST_COUNTER")
		n := 0
		if b, err := os.ReadFile(path); err == nil {
			n, _ = strconv.Atoi(string(b))
		}
		n++
		_ = os.WriteFile(path, []byte(strconv.Itoa(n)), 0o600)
		if n < 3 {
			fail(true)
		}
	case "env":
		resp.Data = json.RawMessage(fmt.Sprintf(`{"secret_visible":%t,"path_visible":%t}`,
			os.Getenv("HQM_SECRET_TEST") != "", os.Getenv("PATH") != ""))
	}
	b, _ := json.Marshal(resp)
	fmt.Println(string(b))
}

// helperEngine writes an engine.json in a temp dir that runs this test binary in the given mode.
func helperEngine(t *testing.T, mode string, extraEnv map[string]string, timeoutMS, maxConc int) registry.Engine {
	t.Helper()
	dir := t.TempDir()
	env := map[string]string{"HQM_TEST_HELPER": "1", "HQM_TEST_MODE": mode}
	for k, v := range extraEnv {
		env[k] = v
	}
	exe, _ := os.Executable()
	man := contract.Manifest{Name: "helper-engine", Version: "0.0.1", Language: "other", ProtocolVersion: "1",
		Operations: []string{"ping"}, Command: []string{exe}, Env: env, TimeoutMS: timeoutMS, MaxConcurrency: maxConc}
	raw, _ := json.Marshal(man)
	if err := os.WriteFile(filepath.Join(dir, "engine.json"), raw, 0o600); err != nil {
		t.Fatal(err)
	}
	reg, err := registry.Discover(dir)
	if err != nil {
		t.Fatal(err)
	}
	e, _ := reg.Get("helper-engine")
	return e
}

func helperRegistry(t *testing.T, mode string, extraEnv map[string]string, timeoutMS, maxConc int) *registry.Registry {
	t.Helper()
	e := helperEngine(t, mode, extraEnv, timeoutMS, maxConc)
	reg, _ := registry.Discover(e.Dir)
	return reg
}

func pingReq() contract.Request {
	return contract.Request{ProtocolVersion: "1", RequestID: contract.NewID("req-"), JobID: contract.NewID("job-"), Operation: "ping"}
}
