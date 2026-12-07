package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/registry"
	"hybridquestionmaker/orchestrator/internal/service"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

func logger(level string) *slog.Logger {
	var l slog.Level
	_ = l.UnmarshalText([]byte(level))
	return slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: l}))
}

// serve runs the HTTP API until SIGINT/SIGTERM. Config problems are printed (without secret values) and exit 2.
func serve(enginesFlag string, stderr io.Writer) int {
	cfg, err := config.FromOS()
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 2
	}
	if os.Getenv("HYBRID_ENGINES_DIR") == "" && enginesFlag != "" {
		cfg.EnginesDir = enginesFlag
	}
	log := logger(cfg.LogLevel)
	reg, err := registry.Discover(cfg.EnginesDir)
	if err != nil {
		log.Error("engine discovery failed", "error", err.Error())
		return 1
	}
	ws, err := workspace.Open(cfg.WorkDir)
	if err != nil {
		log.Error("work directory unavailable", "error", err.Error())
		return 1
	}
	var store jobs.Store
	var qstore questions.Store = questions.NewMemory()
	var nonces auth.NonceStore
	dbInit := "memory"
	if cfg.UseMemoryStore {
		log.Warn("using the in-memory job store: jobs are lost on restart (development only)")
		store = jobs.NewMemory()
	} else {
		if err := jobs.ValidateURI(cfg.MongoURI); err != nil { // typo in the URI: say so at once, do not retry
			fmt.Fprintln(stderr, "invalid configuration:\n - "+err.Error()+"\n   (a password with special characters such as @ : / ? # must be URL-encoded, e.g. @ becomes %40)")
			return 2
		}
		var m *jobs.Mongo
		for attempt := 1; ; attempt++ {
			ctx, cancel := context.WithTimeout(context.Background(), cfg.MongoTimeout+5*time.Second)
			m, err = jobs.ConnectMongo(ctx, cfg.MongoURI, cfg.DatabaseName, cfg.MongoTimeout, cfg.AllowNonEmpty)
			cancel()
			if err == nil || attempt >= 6 {
				break
			}
			log.Warn("MongoDB not reachable yet, retrying", "attempt", attempt, "error", err.Error(), "hint", mongoHint(err))
			time.Sleep(time.Duration(attempt) * 2 * time.Second)
		}
		if err != nil {
			log.Error("MongoDB initialisation failed", "error", err.Error(), "hint", mongoHint(err))
			return 1
		}
		defer m.Close(context.Background())
		store, dbInit = m, "ok"
		ictx, icancel := context.WithTimeout(context.Background(), cfg.MongoTimeout+10*time.Second)
		qs, qerr := questions.NewMongo(ictx, m.Database())
		if qerr == nil {
			nonces, qerr = auth.NewMongoNonces(ictx, m.Database())
		}
		icancel()
		if qerr != nil {
			log.Error("question bank initialisation failed", "error", qerr.Error(), "hint", mongoHint(qerr))
			return 1
		}
		qstore = qs
	}
	mgr := orchestrator.New(reg, store, orchestrator.RetryPolicy{MaxAttempts: cfg.EngineRetries, BaseDelay: 300 * time.Millisecond, MaxDelay: 8 * time.Second})
	mgr.SetWorkDir(ws.Root)
	svc := service.New(mgr, store, ws, service.Config{MaxJobs: cfg.MaxJobs, PageWorkers: cfg.PageWorkers, JobTimeout: cfg.JobTimeout}, log)
	if n, err := store.FailInterrupted(context.Background(), time.Now().Add(-service.StaleAfter).UTC().Format(time.RFC3339)); err == nil && n > 0 {
		log.Warn("marked orphaned jobs (no heartbeat) as failed", "count", n)
	}
	bg, stopBg := context.WithCancel(context.Background())
	defer stopBg()
	go func() { // remove work folders of old finished jobs
		t := time.NewTicker(30 * time.Minute)
		defer t.Stop()
		for {
			if n, err := ws.Cleanup(bg, store, cfg.WorkTTL, nil); err == nil && n > 0 {
				log.Info("cleaned work folders", "count", n)
			}
			select {
			case <-t.C:
			case <-bg.Done():
				return
			}
		}
	}()

	svc.SetQuestionStore(qstore)
	apiSrv := api.New(cfg, store, svc, log, dbInit)
	if nonces != nil {
		apiSrv.SetNonceStore(nonces)
	}
	srv := &http.Server{Addr: cfg.Addr, Handler: apiSrv, ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout: 15 * time.Minute, WriteTimeout: 10 * time.Minute, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 64 << 10}
	errc := make(chan error, 1)
	go func() { errc <- srv.ListenAndServe() }()
	log.Info("orchestrator started", "addr", cfg.Addr, "env", cfg.Env, "engines", len(reg.List()), "store", dbInit, "version", api.Version)
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)
	select {
	case err := <-errc:
		if !errors.Is(err, http.ErrServerClosed) {
			log.Error("server stopped", "error", err.Error())
			return 1
		}
	case s := <-sig:
		log.Info("shutting down", "signal", s.String())
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
	svc.Shutdown(ctx)
	return 0
}

// mongoHint turns a MongoDB error into a short, secret-free hint for the operator (what to check in Atlas / Render).
func mongoHint(err error) string {
	m := strings.ToLower(err.Error())
	switch {
	case strings.Contains(m, "auth") || strings.Contains(m, "scram") || strings.Contains(m, "credential"):
		return "authentication failed: check the Atlas Database User name and password in HYBRID_MONGODB_URI (URL-encode special characters in the password)"
	case strings.Contains(m, "no such host") || strings.Contains(m, "lookup") || strings.Contains(m, "dns"):
		return "host name not found: check the cluster address in HYBRID_MONGODB_URI (copy it again from Atlas > Connect)"
	case strings.Contains(m, "server selection") || strings.Contains(m, "timeout") || strings.Contains(m, "deadline") || strings.Contains(m, "connection refused") || strings.Contains(m, "i/o timeout"):
		return "MongoDB is not reachable: in Atlas > Network Access allow the Render service (0.0.0.0/0 for a quick start, or Render's outbound IPs), and make sure the cluster is running"
	case strings.Contains(m, "does not belong") || strings.Contains(m, "dedicated database"):
		return "use a dedicated database name that starts with 'hybrid' (HYBRID_DATABASE_NAME)"
	}
	return "see docs: DEPLOYMENT_GUIDE_BN.md"
}
