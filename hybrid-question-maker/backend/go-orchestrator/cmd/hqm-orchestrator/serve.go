package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/database"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/logging"
	"hybridquestionmaker/orchestrator/internal/qsets"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

func serve(stderr io.Writer) int {
	cfg, err := config.FromOS()
	if err != nil {
		fmt.Fprintln(stderr, err) // contains no secret values
		return 1
	}
	log := logging.New(os.Stdout, cfg.LogLevel)
	for _, w := range cfg.Warnings {
		log.Warn("configuration warning", "warning", w)
	}
	reg, err := contracts.LoadDir(cfg.ContractsDir + "/schemas")
	if err != nil {
		log.Error("cannot load the JSON contracts", "dir", cfg.ContractsDir, "error", err.Error())
		return 1
	}
	log.Info("contracts loaded", "schemas", reg.Names())

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	deps := api.Deps{Cfg: cfg, Log: log, Contracts: reg}
	var db *database.DB
	var gstore genbank.Store
	var cstore curriculum.Store
	var crefs curriculum.QuestionRefs
	if cfg.UseMemoryStore {
		gm := genbank.NewMemory()
		gstore, cstore, crefs = gm, curriculum.NewMemory(), gm
		log.Warn("HYBRID_STORE=memory: development mode, nothing is stored in MongoDB")
		deps.Questions, deps.DBInit = questionbank.NewMemory(), "memory"
	} else {
		if err := database.ValidateURI(cfg.MongoURI); err != nil {
			log.Error("invalid MongoDB settings", "error", err.Error())
			return 1
		}
		for attempt := 1; ; attempt++ {
			cctx, cancel := context.WithTimeout(ctx, cfg.MongoTimeout+2*time.Second)
			db, err = database.Connect(cctx, cfg.MongoURI, cfg.DatabaseName, cfg.MongoTimeout)
			cancel()
			if err == nil {
				break
			}
			log.Error("MongoDB connection failed", "attempt", attempt, "error", err.Error())
			if attempt >= 3 || ctx.Err() != nil {
				return 1
			}
			time.Sleep(time.Duration(attempt) * 2 * time.Second)
		}
		defer func() {
			c, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			_ = db.Close(c)
		}()
		deps.DB = db
		ictx, cancel := context.WithTimeout(ctx, 30*time.Second)
		rep, ierr := db.SafeInit(ictx, cfg.AllowNonEmpty)
		cancel()
		if ierr != nil {
			log.Error("database initialisation failed", "error", ierr.Error())
			deps.DBInit = "failed: " + ierr.Error()
		} else {
			deps.DBInit = "ok"
			log.Info("database ready", "database", db.Name(), "created_collections", rep.CreatedCollections, "existing_collections_kept", rep.ExistingKept)
		}
		if ierr == nil {
			qctx, cancel := context.WithTimeout(ctx, 30*time.Second)
			store, qerr := questionbank.NewMongo(qctx, db.Database())
			nonces, nerr := database.NewMongoNonces(qctx, db)
			cancel()
			if qerr != nil || nerr != nil {
				log.Error("cannot prepare the question bank / sign-in nonce store", "question_bank", fmt.Sprint(qerr), "nonces", fmt.Sprint(nerr))
				deps.DBInit = "failed: indexes"
			} else {
				deps.Questions, deps.Nonces = store, nonces
			}
			pctx, pcancel := context.WithTimeout(ctx, 30*time.Second)
			gmongo, gerr := genbank.NewMongo(pctx, db.Database())
			cmongo, cerr := curriculum.NewMongo(pctx, db.Database())
			pcancel()
			if gerr != nil || cerr != nil {
				log.Error("cannot prepare the Phase 2 collections", "questions", fmt.Sprint(gerr), "categories", fmt.Sprint(cerr))
				deps.DBInit = "failed: phase2 indexes"
			} else {
				gstore, cstore, crefs = gmongo, cmongo, gmongo
			}
		}
	}
	if deps.Nonces == nil {
		deps.Nonces = auth.NewMemoryNonces()
	}

	mgr := engine_manager.New(reg, log)
	problems := mgr.Discover(cfg.EnginesDir)
	log.Info("engines discovered", "engines", mgr.Names(), "problems", len(problems))
	if missing := mgr.Missing(cfg.RequiredEngines); len(missing) > 0 {
		log.Error("required engines are not installed", "missing", missing)
	}
	if cfg.EnginesAutostart {
		for name, serr := range mgr.StartAll(ctx) {
			log.Error("engine did not start", "engine", name, "error", serr.Error())
		}
	}
	go mgr.Monitor(ctx, cfg.EngineHealthInterval, cfg.EnginesAutostart)
	deps.Manager = mgr
	deps.Scheduler = scheduler.New(mgr, cfg.EngineRetries, log)
	if gstore != nil && cstore != nil {
		// A restart cannot be running any job. Keep what was already saved, release the sets, remove empty ones (genbank.RecoverInterrupted).
		n, rerr := genbank.RecoverInterrupted(ctx, gstore, time.Now().UTC())
		if rerr != nil {
			log.Error("could not repair generation jobs interrupted by a restart; marking them failed", "error", rerr.Error())
			// never leave a job "running": it would block that teacher's next generation for ever
			if m, ierr := gstore.InterruptActiveJobs(ctx, time.Now().UTC()); ierr != nil {
				log.Error("could not mark interrupted generation jobs as failed", "error", ierr.Error())
			} else {
				n += m
			}
		}
		if n > 0 {
			log.Warn("generation jobs interrupted by a restart were repaired", "jobs", n)
		}
		cat := curriculum.NewService(cstore, crefs)
		deps.Curriculum = cat
		deps.Generation = generation.New(cat, gstore, deps.Scheduler, reg, log)
		deps.Sets = qsets.New(gstore, cat)
	}

	srv := &http.Server{Addr: cfg.Addr, Handler: api.New(deps), ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 30 * time.Second,
		WriteTimeout: 60 * time.Second, IdleTimeout: 120 * time.Second, MaxHeaderBytes: 32 << 10}
	errc := make(chan error, 1)
	go func() { errc <- srv.ListenAndServe() }()
	log.Info("hqm-orchestrator listening", "addr", cfg.Addr, "version", api.Version, "phase", api.Phase, "environment", cfg.Env)

	code := 0
	select {
	case <-ctx.Done():
		log.Info("shutdown requested")
	case err := <-errc:
		if !errors.Is(err, http.ErrServerClosed) {
			log.Error("server stopped", "error", err.Error())
			code = 1
		}
	}
	sctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	_ = srv.Shutdown(sctx)
	mgr.StopAll(sctx)
	log.Info("stopped")
	return code
}
