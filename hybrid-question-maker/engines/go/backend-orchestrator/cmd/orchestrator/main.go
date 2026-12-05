// Command orchestrator - the Go backend orchestrator.
//
//	orchestrator serve            run the HTTP API (production entry point)
//	orchestrator engines|ping|check|version   Phase 1.1 CLI helpers (engine discovery and protocol checks)
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"time"

	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/registry"
)

const version = "0.2.0"

func main() { os.Exit(run(os.Args[1:], os.Stdout, os.Stderr)) }

func run(args []string, stdout, stderr *os.File) int {
	fs := flag.NewFlagSet("orchestrator", flag.ContinueOnError)
	fs.SetOutput(stderr)
	def := os.Getenv("HYBRID_ENGINES_DIR")
	if def == "" {
		def = "../.." // = engines/ when run from engines/go/backend-orchestrator
	}
	dir := fs.String("engines", def, "directory searched for engine.json manifests")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	rest := fs.Args()
	if len(rest) == 0 {
		fmt.Fprintln(stderr, "usage: orchestrator [-engines DIR] serve|version|engines|ping <engine>|check")
		return 2
	}
	if rest[0] == "version" {
		fmt.Fprintln(stdout, version)
		return 0
	}
	if rest[0] == "serve" {
		return serve(*dir, stderr)
	}
	reg, err := registry.Discover(*dir)
	if err != nil {
		fmt.Fprintln(stderr, "engine discovery failed:", err)
		return 1
	}
	mgr := orchestrator.New(reg, jobs.NewMemory(), orchestrator.RetryPolicy{MaxAttempts: 1})
	ping := func(name string) (bool, string) {
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		job, resp, err := mgr.Run(ctx, orchestrator.Spec{Engine: name, Operation: "ping"})
		if err != nil {
			return false, err.Error()
		}
		if job.Status != jobs.Succeeded {
			msg := string(job.Status)
			if job.Error != nil {
				msg += ": " + job.Error.Code
			}
			return false, msg
		}
		b, _ := json.Marshal(resp)
		return true, string(b)
	}
	switch rest[0] {
	case "engines":
		for _, e := range reg.List() {
			fmt.Fprintf(stdout, "%s\t%s\t%s\toperations=%v\tplanned=%v\n", e.Name, e.Version, e.Language, e.Operations, e.PlannedOperations)
		}
		return 0
	case "ping":
		if len(rest) != 2 {
			fmt.Fprintln(stderr, "usage: orchestrator ping <engine>")
			return 2
		}
		ok, msg := ping(rest[1])
		fmt.Fprintln(stdout, msg)
		if !ok {
			return 1
		}
		return 0
	case "check":
		code := 0
		for _, e := range reg.List() {
			ok, msg := ping(e.Name)
			status := "OK"
			if !ok {
				status, code = "FAIL ("+msg+")", 1
			}
			fmt.Fprintf(stdout, "%-18s %s\n", e.Name, status)
		}
		return code
	}
	fmt.Fprintln(stderr, "unknown command:", rest[0])
	return 2
}
