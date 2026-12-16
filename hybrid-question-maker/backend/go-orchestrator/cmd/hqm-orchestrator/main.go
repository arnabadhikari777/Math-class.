// Command hqm-orchestrator is the Go system controller of Hybrid Question Maker 2.0.
//
//	hqm-orchestrator serve         run the HTTP API and the Engine Manager (production entry point)
//	hqm-orchestrator check-config  validate the environment and print a secret-free summary (no network access)
//	hqm-orchestrator engines       discover and list engine manifests (no engine is started)
//	hqm-orchestrator version
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/logging"
)

func main() { os.Exit(run(os.Args[1:], os.Stdout, os.Stderr)) }

func run(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("hqm-orchestrator", flag.ContinueOnError)
	fs.SetOutput(stderr)
	if err := fs.Parse(args); err != nil {
		return 2
	}
	cmd := "serve"
	if fs.NArg() > 0 {
		cmd = fs.Arg(0)
	}
	switch cmd {
	case "version":
		fmt.Fprintln(stdout, api.Version)
		return 0
	case "serve":
		return serve(stderr)
	case "check-config":
		return checkConfig(stdout, stderr)
	case "engines":
		return listEngines(stdout, stderr)
	}
	fmt.Fprintln(stderr, "usage: hqm-orchestrator serve|check-config|engines|version")
	return 2
}

// checkConfig validates the environment. It prints what is configured - never a secret value.
func checkConfig(stdout, stderr io.Writer) int {
	cfg, err := config.FromOS()
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	summary := map[string]any{
		"environment": cfg.Env, "address": cfg.Addr, "database_name": cfg.DatabaseName, "mongodb_uri_set": cfg.MongoURI != "",
		"memory_store": cfg.UseMemoryStore, "sso_configured": cfg.SSOSecret != "", "sso_issuer": cfg.SSOIssuer, "sso_audience": cfg.SSOAudience,
		"allowed_origins": cfg.AllowedOrigins, "frontend_url": cfg.FrontendURL,
		"gemini":      map[string]any{"configured": cfg.Gemini.KeyCount > 0, "key_count": cfg.Gemini.KeyCount, "default_model": cfg.Gemini.DefaultModel},
		"ai":          aiSummary(cfg.AI),
		"engines_dir": cfg.EnginesDir, "required_engines": cfg.RequiredEngines, "log_level": cfg.LogLevel, "warnings": cfg.Warnings,
	}
	enc := json.NewEncoder(stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(summary)
	return 0
}

// aiSummary describes the AI provider configuration: names, counts and models only - never a key.
func aiSummary(a config.AI) map[string]any {
	provs := map[string]any{}
	for _, n := range config.KnownProviders {
		p := a.Providers[n]
		provs[n] = map[string]any{"configured": p.KeyCount > 0, "key_count": p.KeyCount, "model": p.Model, "structured": p.Structured}
	}
	return map[string]any{"default_provider": a.DefaultProvider, "fallback_enabled": a.FallbackEnabled, "order": a.Order(), "configured_order": a.Configured(), "providers": provs}
}

func listEngines(stdout, stderr io.Writer) int {
	cfg, err := config.FromOS()
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	reg, err := contracts.LoadDir(cfg.ContractsDir + "/schemas")
	if err != nil {
		fmt.Fprintln(stderr, "contracts:", err)
		return 1
	}
	mgr := engine_manager.New(reg, logging.New(io.Discard, "ERROR"))
	problems := mgr.Discover(cfg.EnginesDir)
	for _, st := range mgr.Status() {
		fmt.Fprintf(stdout, "%s\t%s\t%s\t%s\toperations=%v\n", st.Name, st.Version, st.Language, st.Kind, st.Operations)
	}
	for _, p := range problems {
		fmt.Fprintf(stderr, "PROBLEM %s: %s\n", p.Path, p.Problem)
	}
	if len(problems) > 0 {
		return 1
	}
	return 0
}
